from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import case, func, select
from sqlalchemy.orm import selectinload

from ...audit import audit
from ...errors import fail
from ...extensions import db
from ...models import Agency, Client, Confirmation, Employer, EndClient
from ...scope import PORTFOLIO_NAMES, employer_scope, ensure_employer_access
from ...web import form_result, positive_int, text

MODELS = {"agency": Agency, "client": Client, "end_client": EndClient}
LABELS = {"agency": "Agency", "client": "Client", "end_client": "End client"}


def model_for(kind):
    if kind not in MODELS:
        fail("Unknown organization type", 422)
    return MODELS[kind]


# --------------------------------------------------------------------------- list
def list_organizations(user):
    order = case({name: index for index, name in enumerate(PORTFOLIO_NAMES)}, value=func.upper(Employer.name), else_=99)
    employers = db.session.scalars(select(Employer).where(func.upper(Employer.name).in_(PORTFOLIO_NAMES),
                                                          employer_scope(user, Employer.id))
                                   .order_by(order, Employer.id)).all()
    agencies = db.session.scalars(select(Agency).options(selectinload(Agency.employer))
                                  .where(employer_scope(user, Agency.employer_id))
                                  .order_by(Agency.is_active.desc(), Agency.name)).all()
    clients = db.session.scalars(select(Client).options(selectinload(Client.employer), selectinload(Client.agency),
                                                        selectinload(Client.end_clients))
                                 .where(employer_scope(user, Client.employer_id))
                                 .order_by(Client.is_active.desc(), Client.name)).all()
    end_clients = db.session.scalars(select(EndClient).options(selectinload(EndClient.client)).join(Client)
                                     .where(employer_scope(user, Client.employer_id))
                                     .order_by(EndClient.is_active.desc(), EndClient.name)).all()
    return {"employers": employers, "agencies": agencies, "clients": clients, "end_clients": end_clients}


def organizations_page():
    data = list_organizations(current_user)
    return render_template("organizations/organizations.html", **data,
                           active_employers=[e for e in data["employers"] if e.is_active],
                           active_agencies=[a for a in data["agencies"] if a.is_active],
                           active_clients=[c for c in data["clients"] if c.is_active])


# --------------------------------------------------------------------------- validation
def parent_id(form, field, model, optional=False, existing_id=None):
    raw = form.get(field)
    if raw in ("", None) and optional:
        return None
    value = positive_int(raw, field.replace("_", " "))
    if not db.session.scalar(select(model.id).where(model.id == value,
                                                    model.is_active.is_(True) | (model.id == (existing_id or 0)))):
        fail(f"The chosen {field.replace('_id', '')} is not active", 422)
    return value


def employer_choice(user, form):
    employer_id = parent_id(form, "employer_id", Employer)
    ensure_employer_access(user, employer_id)
    employer = db.session.get(Employer, employer_id)
    if not employer.is_active or str(employer.name).upper() not in PORTFOLIO_NAMES:
        fail("Choose an available portfolio as Employer", 422)
    return employer_id


def validate_agency_employer(agency_id, employer_id):
    if agency_id is None:
        return
    agency = db.session.get(Agency, agency_id)
    if agency is None or not agency.is_active or agency.employer_id != employer_id:
        fail("Agency and client must use the same Employer", 422)


def organization_data(user, kind, form, previous=None):
    data = {"name": text(form, "name", 180, required=True)}
    if kind in ("agency", "client"):
        data["employer_id"] = employer_choice(user, form)
        if kind == "client":
            data["agency_id"] = parent_id(form, "agency_id", Agency, optional=True,
                                          existing_id=previous.agency_id if previous else None)
            validate_agency_employer(data["agency_id"], data["employer_id"])
    elif kind == "end_client":
        data["client_id"] = parent_id(form, "client_id", Client, existing_id=previous.client_id if previous else None)
        client = db.session.get(Client, data["client_id"])
        ensure_employer_access(user, client.employer_id)
        if previous is not None and previous.is_same_as_client:
            data["name"] = client.name
    return data


def is_duplicate(kind, data, exclude_id=0):
    model = model_for(kind)
    query = select(model.id).where(func.lower(model.name) == data["name"].lower(), model.id != exclude_id)
    if kind in ("agency", "client"):
        query = query.where(model.employer_id == data["employer_id"])
    if kind == "client":
        query = query.where(Client.agency_id.is_(None) if data["agency_id"] is None else Client.agency_id == data["agency_id"])
    if kind == "end_client":
        query = query.where(EndClient.client_id == data["client_id"])
    return db.session.scalar(query.limit(1)) is not None


def add_end_client(client_id, name, same_as_client):
    if is_duplicate("end_client", {"name": name, "client_id": client_id}):
        fail("This end client already exists for the client", 409)
    end_client = EndClient(client_id=client_id, name=name, is_same_as_client=same_as_client)
    db.session.add(end_client)
    db.session.flush()
    return end_client.id


# --------------------------------------------------------------------------- create
def create_organization(user, form):
    kind = form.get("type", "")
    model = model_for(kind)
    data = organization_data(user, kind, form)
    if is_duplicate(kind, data):
        fail("An organization with that name already exists in this scope", 409)
    end_client_name = None
    if kind == "client":
        mode = form.get("end_client_mode", "same")
        if mode not in ("same", "different"):
            fail("Choose how the end client is defined", 422)
        end_client_name = data["name"] if mode == "same" else text(form, "end_client_name", 180, required=True,
                                                                  label="end client name")
    record = model(**data)
    db.session.add(record)
    db.session.flush()
    end_client_id = add_end_client(record.id, end_client_name, end_client_name == data["name"]) if kind == "client" else None
    audit(None, user.id, "organization_created", {"type": kind, "id": record.id, "name": data["name"],
                                                  "end_client_id": end_client_id})
    db.session.commit()
    return kind, record


def create_submit():
    to_accounts = request.form.get("return_to") == "accounts"
    back = url_for("accounts.accounts") if to_accounts else url_for("organizations.organizations")

    def run():
        kind, record = create_organization(current_user, request.form)
        if to_accounts and kind in ("agency", "client"):
            flash(f"{LABELS[kind]} created and selected for the new account.")
            role, field = ("agentura", "agency_id") if kind == "agency" else ("klientas", "client_id")
            return redirect(url_for("accounts.accounts", role=role, **{field: record.id}))
        flash(f"{LABELS[kind]} created. You can now assign its accounts or use it in confirmations.")
        return redirect(url_for("organizations.organizations"))
    return form_result(back, run)


# --------------------------------------------------------------------------- edit
def _load(kind, org_id):
    record = db.session.get(model_for(kind), org_id)
    if record is None:
        fail("Organization not found", 404)
    employer_id = record.client.employer_id if kind == "end_client" else record.employer_id
    ensure_employer_access(current_user, employer_id)
    return record


def edit_page(kind, org_id):
    record = _load(kind, org_id)
    data = list_organizations(current_user)
    has_same = kind == "client" and any(item.is_same_as_client for item in record.end_clients)
    return render_template("organizations/edit.html", kind=kind, label=LABELS[kind], record=record, has_same=has_same,
                           employers=[e for e in data["employers"] if e.is_active],
                           agencies=[a for a in data["agencies"] if a.is_active], clients=data["clients"])


def update_organization(user, kind, org_id, form):
    record = _load(kind, org_id)
    data = organization_data(user, kind, form, record)
    if is_duplicate(kind, data, org_id):
        fail("An organization with that name already exists in this scope", 409)
    if kind == "agency" and record.employer_id != data["employer_id"]:
        if db.session.scalar(select(Client.id).where(Client.agency_id == org_id, Client.employer_id != data["employer_id"]).limit(1)):
            fail("Cannot change Employer while an agency has clients assigned to a different Employer", 409)
    if kind == "client" and db.session.scalar(select(Confirmation.id).where(Confirmation.client_id == org_id).limit(1)):
        if record.employer_id != data["employer_id"]:
            fail("Cannot change Employer for a client with confirmations. Create a new client instead.", 409)
        if (record.agency_id or 0) != (data["agency_id"] or 0):
            fail("Cannot change the agency of a client with confirmations. Create a separate client instead.", 409)
    if kind == "end_client" and record.client_id != data["client_id"]:
        if db.session.scalar(select(Confirmation.id).where(Confirmation.end_client_id == org_id).limit(1)):
            fail("Cannot move an end client with confirmations. Create a separate end client instead.", 409)
    if str(form.get("is_active", "")) not in ("0", "1"):
        fail("Choose an active status", 422)
    data["is_active"] = form.get("is_active") == "1"
    if data["is_active"] and kind == "client":
        if not db.session.scalar(select(Employer.id).where(Employer.id == data["employer_id"], Employer.is_active.is_(True))):
            fail("The internal employer is inactive", 422)
        if data["agency_id"] and not db.session.scalar(select(Agency.id).where(Agency.id == data["agency_id"],
                                                                              Agency.is_active.is_(True))):
            fail("Activate the agency first", 422)
    if data["is_active"] and kind == "end_client":
        if not db.session.scalar(select(Client.id).where(Client.id == data["client_id"], Client.is_active.is_(True))):
            fail("Activate the client first", 422)

    changed = [key for key, value in data.items() if str(getattr(record, key) or "") != str(value or "")]
    add_same = kind == "client" and form.get("ensure_same_end_client") == "1"
    if changed or add_same:
        for key, value in data.items():
            setattr(record, key, value)
        if kind == "client":
            same = db.session.scalar(select(EndClient).where(EndClient.client_id == org_id,
                                                             EndClient.is_same_as_client.is_(True)).limit(1))
            if same is not None:
                if db.session.scalar(select(EndClient.id).where(EndClient.client_id == org_id, EndClient.id != same.id,
                                                                func.lower(EndClient.name) == data["name"].lower()).limit(1)):
                    fail("An end client already uses the new client name", 409)
                same.name = data["name"]
            elif add_same:
                matching = db.session.scalar(select(EndClient).where(EndClient.client_id == org_id,
                                                                     func.lower(EndClient.name) == data["name"].lower()).limit(1))
                if matching is not None:
                    matching.is_same_as_client = True
                else:
                    add_end_client(org_id, data["name"], True)
        audit(None, user.id, "organization_updated", {"type": kind, "id": org_id, "changed_fields": changed,
                                                      "create_same_end_client": add_same})
        db.session.commit()
    flash(f"{LABELS[kind]} saved.")
    return redirect(url_for("organizations.organizations"))


def update_submit(kind, org_id):
    return form_result(url_for("organizations.edit", kind=kind, org_id=org_id), update_organization,
                       current_user, kind, org_id, request.form)
