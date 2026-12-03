import re
import secrets

from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, logout_user
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.orm import aliased, selectinload

from ...audit import audit
from ...errors import fail
from ...extensions import db
from ...models import (INTERNAL_ROLES, Agency, Client, Employee, Employer, PasswordResetToken, User,
                       UserScope, UserSectionPermission)
from ...scope import PORTFOLIO_NAMES, employer_scope, ensure_employer_access, is_unscoped_admin, references
from ...security import (ACTIONS, default_section_permissions, hash_password, load_section_permissions,
                         permitted_sections, save_section_permissions)
from ...web import ROLE_LABELS, SECTION_PAGES, form_result, optional_int, positive_int

EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
CREATABLE_ROLES = ("admin", "personalas", "kam", "agentura", "klientas")


def section_choices(role):
    return [(key, SECTION_PAGES[key][1]) for key in permitted_sections(role)]


# --------------------------------------------------------------------------- list
def list_accounts(user):
    query = select(User).options(selectinload(User.scopes).selectinload(UserScope.agency),
                                 selectinload(User.scopes).selectinload(UserScope.client),
                                 selectinload(User.scopes).selectinload(UserScope.employer),
                                 selectinload(User.employee))
    if not is_unscoped_admin(user):
        agency_scope, client_scope = aliased(UserScope), aliased(UserScope)
        agency_check = exists().where(agency_scope.user_id == User.id, agency_scope.agency_id == Agency.id,
                                      employer_scope(user, Agency.employer_id))
        client_check = exists().where(client_scope.user_id == User.id, client_scope.client_id == Client.id,
                                      employer_scope(user, Client.employer_id))
        external = ((User.role == "agentura") & agency_check) | ((User.role == "klientas") & client_check)
        if user.role == "admin":
            portfolio_scope = aliased(UserScope)
            employee_check = exists().where(Employee.id == User.employee_id, employer_scope(user, Employee.employer_id))
            internal_check = exists().where(portfolio_scope.user_id == User.id,
                                            employer_scope(user, portfolio_scope.employer_id))
            query = query.where(or_(User.id == user.id, (User.role == "darbuotojas") & employee_check, external,
                                    User.role.in_(INTERNAL_ROLES) & internal_check))
        else:
            query = query.where(User.role.in_(("agentura", "klientas")), external)
    users = db.session.scalars(query.order_by(User.created_at.desc(), User.id.desc()).limit(1000)).all()

    permissions = {}
    if user.role == "admin" and users:
        rows = db.session.scalars(select(UserSectionPermission).where(
            UserSectionPermission.user_id.in_([item.id for item in users]))).all()
        for row in rows:
            permissions.setdefault(row.user_id, {})[row.section] = {a: int(getattr(row, "allow_" + a)) for a in ACTIONS}

    accounts = []
    for item in users:
        agencies = sorted({scope.agency.name for scope in item.scopes if scope.agency})
        clients = sorted({scope.client.name for scope in item.scopes if scope.client})
        portfolios = sorted({(scope.employer.id, scope.employer.name) for scope in item.scopes if scope.employer},
                            key=lambda pair: pair[1])
        access = {section: dict.fromkeys(ACTIONS, 0) for section in permitted_sections(item.role)}
        if item.role == "admin":
            access = default_section_permissions("admin")
        else:
            access.update({k: v for k, v in permissions.get(item.id, {}).items() if k in access})
        accounts.append({
            "user": item, "agencies": ", ".join(agencies), "clients": ", ".join(clients),
            "portfolios": ", ".join(name for _id, name in portfolios),
            "portfolio_ids": [pid for pid, _name in portfolios],
            "agency_id": max((s.agency_id for s in item.scopes if s.agency_id), default=None),
            "client_id": max((s.client_id for s in item.scopes if s.client_id), default=None),
            "employee_code": item.employee.employee_code if item.employee else None,
            "section_permissions": access,
        })
    return accounts


def _access_text(account):
    user = account["user"]
    if user.role == "admin" and not account["portfolio_ids"]:
        return "All portfolios"
    if user.role in INTERNAL_ROLES:
        return account["portfolios"] or "No portfolio access"
    return account["agencies"] or account["clients"] or account["employee_code"] or "Not assigned"


def accounts_page(notice=None, highlight=None):
    search = (request.args.get("q") or "").strip().lower()
    accounts = list_accounts(current_user)
    for account in accounts:
        account["access_text"] = _access_text(account)
        account["pills"] = [(title, [action.capitalize() for action in ACTIONS if account["section_permissions"].get(key, {}).get(action)])
                            for key, title in section_choices(account["user"].role)]
        account["pills"] = [(title, granted) for title, granted in account["pills"] if granted]
    if search:
        def matches(account):
            user = account["user"]
            values = (user.full_name, user.email, user.role, ROLE_LABELS.get(user.role), account["agencies"],
                      account["clients"], account["portfolios"], account["employee_code"],
                      "locked" if user.is_locked else "", "active" if user.active else "inactive")
            return any(search in str(value or "").lower() for value in values)
        shown = [account for account in accounts if matches(account)]
    else:
        shown = accounts
    refs = references(current_user)
    role = request.args.get("role") if request.args.get("role") in CREATABLE_ROLES else "agentura"
    return render_template(
        "accounts/accounts.html", accounts=shown, total=len(accounts), search=search, refs=refs,
        portfolio_employers=[e for e in refs["employers"] if str(e.name).upper() in PORTFOLIO_NAMES],
        roles=CREATABLE_ROLES if current_user.role == "admin" else ("agentura", "klientas"),
        selected_role=role, selected_agency=request.args.get("agency_id", type=int),
        selected_client=request.args.get("client_id", type=int), section_choices=section_choices,
        defaults={r: default_section_permissions(r) for r in CREATABLE_ROLES},
        highlight=highlight or request.args.get("created", type=int), notice=notice)


# --------------------------------------------------------------------------- form parsing
def parse_section_permissions(form, role, prefix="perm__"):
    if role == "admin":
        return default_section_permissions("admin")
    result = {}
    for section in permitted_sections(role):
        rights = {action: int(form.get(f"{prefix}{section}__{action}") == "1") for action in ACTIONS}
        if any(rights[action] for action in ("create", "edit", "delete")):
            rights["view"] = 1
        result[section] = rights
    if not any(rights["view"] for rights in result.values()):
        fail("Select at least one View permission.", 422)
    return result


def parse_portfolio_ids(form, role):
    if role not in INTERNAL_ROLES:
        return []
    try:
        values = sorted({int(value) for value in form.getlist("portfolio_ids")})
    except ValueError:
        fail("Invalid portfolio selection", 422)
    if not values or len(values) > len(PORTFOLIO_NAMES) or any(value < 1 for value in values):
        fail("Select at least one permitted portfolio", 422)
    found = db.session.scalars(select(Employer.id).where(Employer.id.in_(values), Employer.is_active.is_(True),
                                                         func.upper(Employer.name).in_(PORTFOLIO_NAMES))).all()
    if len(found) != len(values):
        fail("A selected portfolio is unavailable", 422)
    return values


def save_portfolio_ids(user_id, portfolio_ids):
    db.session.execute(UserScope.__table__.delete().where(UserScope.user_id == user_id, UserScope.employer_id.is_not(None)))
    for employer_id in portfolio_ids:
        db.session.add(UserScope(user_id=user_id, employer_id=employer_id))


def initial_password():
    return current_app.config["INITIAL_PASSWORD"] or secrets.token_urlsafe(12)


# --------------------------------------------------------------------------- create
def create_account(user, form):
    email = str(form.get("email") or "").strip().lower()
    name = str(form.get("full_name") or "").strip()
    role = form.get("role")
    if user.role != "admin" and role not in ("agentura", "klientas"):
        fail("Only Admin can create Admin, Personnel or KAM accounts", 403)
    if role not in CREATABLE_ROLES:
        fail("Employee accounts cannot be created from the Personnel portal", 403)
    if not EMAIL_PATTERN.fullmatch(email) or len(email) > 190 or not name or len(name) > 180:
        fail("Check name, email and role", 422)
    if db.session.scalar(select(User.id).where(User.email == email)):
        fail("This email address is already used by another account", 409)
    agency_id = optional_int(form.get("agency_id"), "agency")
    client_id = optional_int(form.get("client_id"), "client")
    parent = None
    if role == "agentura":
        parent = db.session.scalar(select(Agency).where(Agency.id == (agency_id or 0), Agency.is_active.is_(True)))
        if parent is None:
            fail("Choose an active agency", 422)
    if role == "klientas":
        parent = db.session.scalar(select(Client).where(Client.id == (client_id or 0), Client.is_active.is_(True)))
        if parent is None:
            fail("Choose an active client", 422)
    if parent is not None:
        ensure_employer_access(user, parent.employer_id)
    permissions = (parse_section_permissions(form, role, prefix=f"perm_{role}__") if user.role == "admin"
                   else default_section_permissions(role))
    portfolio_ids = parse_portfolio_ids(form, role) if user.role == "admin" else []

    password = initial_password()
    account = User(full_name=name, email=email, password_hash=hash_password(password), role=role,
                   created_by=user.id, must_change_password=True)
    db.session.add(account)
    db.session.flush()
    save_section_permissions(account.id, permissions)
    if role == "agentura":
        db.session.add(UserScope(user_id=account.id, agency_id=parent.id))
    if role == "klientas":
        db.session.add(UserScope(user_id=account.id, client_id=parent.id))
    if role in INTERNAL_ROLES:
        save_portfolio_ids(account.id, portfolio_ids)
    audit(None, user.id, "account_created", {"account_id": account.id, "role": role, "portfolio_ids": portfolio_ids,
                                             "section_permissions": permissions})
    db.session.commit()
    return account, None if current_app.config["INITIAL_PASSWORD"] else password


def create_account_submit():
    def run():
        account, password = create_account(current_user, request.form)
        if password:
            notice = (f"Account created for {account.email}. Temporary password: {password} — give it to the user "
                      "securely; it must be changed at first sign-in.")
            return accounts_page(notice=notice, highlight=account.id)
        flash("Account created successfully. The new account is now shown in Registered accounts.")
        return redirect(url_for("accounts.accounts", created=account.id))
    return form_result(url_for("accounts.accounts"), run)


# --------------------------------------------------------------------------- edit
def _editable_account(user, account_id):
    account = next((item for item in list_accounts(user) if item["user"].id == account_id), None)
    if account is None:
        fail("Account not found", 404)
    if user.role != "admin" and account["user"].role not in ("agentura", "klientas"):
        fail("Only Admin can manage Admin, Personnel, KAM and employee accounts", 403)
    return account


def edit_page(account_id, notice=None, temporary_password=None):
    account = _editable_account(current_user, account_id)
    refs = references(current_user)
    return render_template(
        "accounts/edit.html", account=account, target=account["user"], refs=refs,
        portfolio_employers=[e for e in refs["employers"] if str(e.name).upper() in PORTFOLIO_NAMES],
        sections=section_choices(account["user"].role), notice=notice, temporary_password=temporary_password,
        max_failures=current_app.config["MAX_FAILED_LOGINS"])


def update_account(user, account_id, form):
    account = db.session.get(User, account_id)
    if account is None:
        fail("Account not found", 404)
    if user.role != "admin" and account.role not in ("agentura", "klientas"):
        fail("Only Admin can manage Admin, Personnel, KAM and employee accounts", 403)
    if str(form.get("active", "")) not in ("0", "1"):
        fail("Choose an account status", 422)
    active = form.get("active") == "1"
    if account.id == user.id and not active:
        fail("You cannot deactivate your own account", 409)
    role = account.role
    agency_id = client_id = employee_id = None
    if role == "agentura":
        agency_id = positive_int(form.get("agency_id"), "agency")
        if not db.session.scalar(select(Agency.id).where(Agency.id == agency_id, Agency.is_active.is_(True))):
            fail("The chosen agency is not active", 422)
    if role == "klientas":
        client_id = positive_int(form.get("client_id"), "client")
        if not db.session.scalar(select(Client.id).where(Client.id == client_id, Client.is_active.is_(True))):
            fail("The chosen client is not active", 422)
    if role == "darbuotojas":
        employee_id = optional_int(form.get("employee_id"), "employee")
        employee = db.session.get(Employee, employee_id) if employee_id else None
        if employee is None:
            fail("Select a valid employee", 422)
        ensure_employer_access(user, employee.employer_id)
        if account.employee_id and account.employee_id != employee_id:
            previous = db.session.get(Employee, account.employee_id)
            if previous is not None:
                ensure_employer_access(user, previous.employer_id)
    permissions = parse_section_permissions(form, role) if user.role == "admin" else load_section_permissions(account)
    portfolio_ids = parse_portfolio_ids(form, role) if user.role == "admin" else []
    if role in ("agentura", "klientas"):
        original = db.session.execute(
            select(func.coalesce(Agency.employer_id, Client.employer_id)).select_from(UserScope)
            .outerjoin(Agency, Agency.id == UserScope.agency_id).outerjoin(Client, Client.id == UserScope.client_id)
            .where(UserScope.user_id == account.id).limit(1)).scalar()
        if not original:
            fail("Account access denied", 403)
        ensure_employer_access(user, original)
        target = db.session.get(Agency, agency_id) if role == "agentura" else db.session.get(Client, client_id)
        ensure_employer_access(user, target.employer_id)

    account.active = active
    account.employee_id = employee_id
    if user.role == "admin":
        save_section_permissions(account.id, permissions)
    db.session.execute(UserScope.__table__.delete().where(UserScope.user_id == account.id))
    if agency_id:
        db.session.add(UserScope(user_id=account.id, agency_id=agency_id))
    if client_id:
        db.session.add(UserScope(user_id=account.id, client_id=client_id))
    if role in INTERNAL_ROLES:
        save_portfolio_ids(account.id, portfolio_ids)
    audit(None, user.id, "account_access_updated", {
        "account_id": account.id, "role": role, "active": int(active), "agency_id": agency_id, "client_id": client_id,
        "employee_id": employee_id, "portfolio_ids": portfolio_ids if user.role == "admin" else None,
        "section_permissions": permissions if user.role == "admin" else None})
    db.session.commit()
    flash("Account access saved.")
    return redirect(url_for("accounts.accounts"))


def update_account_submit(account_id):
    return form_result(url_for("accounts.edit", account_id=account_id), update_account, current_user, account_id,
                       request.form)


def _require_admin(message):
    if current_user.role != "admin":
        fail(message, 403)


def change_email_submit(account_id):
    def run():
        _require_admin("Only Admin can change account email addresses")
        email = str(request.form.get("email") or "").strip().lower()
        if len(email) > 190 or not EMAIL_PATTERN.fullmatch(email):
            fail("Enter a valid email address", 422)
        account = db.session.scalar(select(User).where(User.id == account_id).with_for_update())
        if account is None:
            fail("Account not found", 404)
        if account.email.lower() == email:
            flash("Email address has not changed.")
            return redirect(url_for("accounts.edit", account_id=account_id))
        if db.session.scalar(select(User.id).where(User.email == email, User.id != account_id)):
            fail("This email address is already used by another account", 409)
        account.email = email
        account.session_version = int(account.session_version) + 1
        db.session.execute(update(PasswordResetToken).where(PasswordResetToken.user_id == account_id,
                                                            PasswordResetToken.used_at.is_(None))
                           .values(used_at=func.utc_timestamp()))
        audit(None, current_user.id, "account_email_changed", {"account_id": account_id})
        db.session.commit()
        if account_id == current_user.id:
            logout_user()
            return redirect(url_for("auth.login"))
        flash("Email updated. The user must sign in with the new address.")
        return redirect(url_for("accounts.edit", account_id=account_id))
    return form_result(url_for("accounts.edit", account_id=account_id), run)


def reset_password_submit(account_id):
    def run():
        _require_admin("Only Admin can reset account passwords")
        if account_id == current_user.id:
            fail("Use Change password to update your own password", 409)
        account = db.session.scalar(select(User).where(User.id == account_id).with_for_update())
        if account is None:
            fail("Account not found", 404)
        temporary = secrets.token_urlsafe(24)
        account.password_hash = hash_password(temporary)
        account.must_change_password = True
        account.failed_login_attempts = 0
        account.session_version = int(account.session_version) + 1
        db.session.execute(update(PasswordResetToken).where(PasswordResetToken.user_id == account_id,
                                                            PasswordResetToken.used_at.is_(None))
                           .values(used_at=func.utc_timestamp()))
        audit(None, current_user.id, "account_password_reset_by_admin", {"account_id": account_id})
        db.session.commit()
        notes = []
        if account.is_locked:
            notes.append("The account remains locked until you unlock it.")
        if not account.active:
            notes.append("The account remains inactive until reactivated.")
        return edit_page(account_id, notice=" ".join(["Temporary password generated. Give it securely to the user."] + notes),
                         temporary_password=temporary)
    return form_result(url_for("accounts.edit", account_id=account_id), run)


def lock_submit(account_id):
    def run():
        _require_admin("Only Admin can lock or unlock accounts")
        locked = request.form.get("locked")
        if locked not in ("0", "1"):
            fail("Choose a valid lock status", 422)
        locked = locked == "1"
        if account_id == current_user.id and locked:
            fail("You cannot lock your own account", 409)
        account = db.session.scalar(select(User).where(User.id == account_id).with_for_update())
        if account is None:
            fail("Account not found", 404)
        if bool(account.is_locked) != locked:
            account.is_locked = locked
            account.failed_login_attempts = 0
            account.locked_at = func.utc_timestamp() if locked else None
            account.session_version = int(account.session_version) + 1
            audit(None, current_user.id, "account_locked" if locked else "account_unlocked", {"account_id": account_id})
        db.session.commit()
        flash("Account locked. Sign-in is disabled." if locked else "Account unlocked. The user may try signing in again.")
        return redirect(url_for("accounts.edit", account_id=account_id))
    return form_result(url_for("accounts.edit", account_id=account_id), run)
