from decimal import Decimal, InvalidOperation

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from ...audit import audit
from ...errors import fail
from ...extensions import db
from ...models import PROFESSION_TRANSLATIONS, Cla, ClaRule, Profession
from ...security import has_permission
from ...web import form_result, positive_int

PROFESSION_FIELDS = ("english_name",) + PROFESSION_TRANSLATIONS
SALARY_KEYS = ("gross_min", "gross_max", "net_min", "net_max")
SALARY_LABELS = {"gross_min": "Gross min", "gross_max": "Gross max", "net_min": "Net min", "net_max": "Net max"}
MAX_RULES = 300
BLANK_RULE_ROWS = 5


# --------------------------------------------------------------------------- page
def _pretty(value):
    if value is None:
        return ""
    text = format(Decimal(value), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _cla_matches(item, search, rules, salary, salary_field):
    count = len(item.rules)
    if (rules == "with" and not count) or (rules == "without" and count):
        return False
    filled = sum(getattr(item, key) is not None for key in SALARY_KEYS)
    if salary == "any" and filled == 0:
        return False
    if salary not in ("all", "any") and str(filled) != salary:
        return False
    if ":" in salary_field:
        field, state = salary_field.split(":", 1)
        if field in SALARY_KEYS:
            present = getattr(item, field) is not None
            if (state == "set" and not present) or (state == "missing" and present):
                return False
    if not search:
        return True
    terms = [item.name, item.cla_number] + [getattr(item, key) for key in SALARY_KEYS]
    for rule in item.rules:
        terms += [rule.title, _pretty(rule.percentage), _pretty(rule.percentage) + "%"]
    return any(search in str(term or "").lower() for term in terms)


def settings_page():
    args = request.args
    tab = "cla" if args.get("tab") == "cla" else "professions"
    search = (args.get("q") or "").strip().lower()[:120]
    professions = db.session.scalars(select(Profession).order_by(Profession.english_name)).all()
    clas = db.session.scalars(select(Cla).options(selectinload(Cla.rules)).order_by(Cla.name)).all()
    filters = {"rules": args.get("rules", "all"), "salary": args.get("salary", "all"),
               "salary_field": args.get("salary_field", "all")}
    if tab == "professions":
        shown_professions = [p for p in professions if search in p.english_name.lower()]
        shown_clas = clas
    else:
        shown_professions = professions
        shown_clas = [c for c in clas if _cla_matches(c, search, filters["rules"], filters["salary"], filters["salary_field"])]
    return render_template(
        "settings/settings.html", tab=tab, search=search, filters=filters, professions=shown_professions,
        profession_total=len(professions), clas=shown_clas, cla_total=len(clas), translations=PROFESSION_TRANSLATIONS,
        salary_keys=SALARY_KEYS, salary_labels=SALARY_LABELS, pretty=_pretty,
        can_create=has_permission(current_user, "settings", "create"),
        can_edit=has_permission(current_user, "settings", "edit"),
        can_delete=has_permission(current_user, "settings", "delete"))


# --------------------------------------------------------------------------- professions
def clean_profession(form):
    record = {}
    for key in PROFESSION_FIELDS:
        value = (form.get(key) or "").strip()
        if len(value) > 180 or len(value.encode("utf-8")) > 720:
            fail(f"Value is too long: {key}", 422)
        record[key] = value or None
    if not record["english_name"]:
        fail("English profession name is required", 422)
    return record


def _profession_exists(name, exclude_id=0):
    return db.session.scalar(select(Profession.id).where(func.lower(Profession.english_name) == name.lower(),
                                                         Profession.id != exclude_id).limit(1)) is not None


def profession_create_submit():
    def run():
        name = (request.form.get("english_name") or "").strip()
        fields = clean_profession({"english_name": name})
        if _profession_exists(fields["english_name"]):
            fail("This English profession already exists", 409)
        profession = Profession(**fields)
        db.session.add(profession)
        try:
            db.session.flush()
        except IntegrityError:
            fail("This English profession already exists", 409)
        audit(None, current_user.id, "profession_created", {"id": profession.id, "english_name": fields["english_name"]})
        db.session.commit()
        flash(f'Profession "{fields["english_name"]}" added. You can now add its translations.')
        return redirect(url_for("settings.profession_edit", profession_id=profession.id))
    return form_result(url_for("settings.settings"), run)


def _profession(profession_id):
    profession = db.session.get(Profession, profession_id)
    if profession is None:
        fail("Profession was not found", 404)
    return profession


def profession_edit_page(profession_id):
    return render_template("settings/profession.html", profession=_profession(profession_id),
                           translations=PROFESSION_TRANSLATIONS,
                           can_edit=has_permission(current_user, "settings", "edit"),
                           can_delete=has_permission(current_user, "settings", "delete"))


def profession_update_submit(profession_id):
    def run():
        profession = db.session.scalar(select(Profession).where(Profession.id == profession_id).with_for_update())
        if profession is None:
            fail("Profession was not found", 404)
        fields = clean_profession(request.form)
        if _profession_exists(fields["english_name"], profession_id):
            fail("This English profession already exists", 409)
        changed = [key for key in PROFESSION_FIELDS if (getattr(profession, key) or None) != fields[key]]
        for key, value in fields.items():
            setattr(profession, key, value)
        if changed:
            audit(None, current_user.id, "profession_updated", {"id": profession_id, "english_name": fields["english_name"],
                                                                "changed_fields": changed})
        try:
            db.session.commit()
        except IntegrityError:
            fail("This English profession already exists", 409)
        flash("Profession and translations saved successfully.")
        return redirect(url_for("settings.settings"))
    return form_result(url_for("settings.profession_edit", profession_id=profession_id), run)


def profession_delete_submit(profession_id):
    def run():
        profession = db.session.scalar(select(Profession).where(Profession.id == profession_id).with_for_update())
        if profession is None:
            fail("Profession was not found", 404)
        name = profession.english_name
        db.session.delete(profession)
        audit(None, current_user.id, "profession_deleted", {"id": profession_id, "english_name": name})
        db.session.commit()
        flash(f'Profession "{name}" deleted.')
        return redirect(url_for("settings.settings"))
    return form_result(url_for("settings.settings"), run)


# --------------------------------------------------------------------------- CLA validation
def clean_name(value):
    name = " ".join(str(value or "").split())
    if not name:
        fail("CLA name is required", 422)
    if len(name) > 180:
        fail("CLA name must not exceed 180 characters", 422)
    return name


def clean_cla_number(value):
    number = " ".join(str(value or "").split())
    if len(number) > 80:
        fail("CLA number must not exceed 80 characters", 422)
    return number or None


def _decimal(raw, message):
    try:
        number = Decimal(str(raw).strip().replace(",", "."))
    except InvalidOperation:
        fail(message, 422)
    if not number.is_finite():
        fail(message, 422)
    return number


def clean_percentage(value):
    if str(value or "").strip() == "":
        fail("Every rule must have a percentage", 422)
    number = _decimal(value, "Enter a valid percentage for every rule")
    if number < 0 or number > Decimal("9999.999"):
        fail("Rule percentage must be between 0 and 9999.999", 422)
    if number.as_tuple().exponent < -3:
        fail("Rule percentage supports up to 3 decimal places", 422)
    return number.quantize(Decimal("0.001"))


def clean_salary_limit(value, label):
    if str(value or "").strip() == "":
        return None
    number = _decimal(value, f"Invalid {label}")
    if number < 0 or number > Decimal("99999999.99") or number.as_tuple().exponent < -2:
        fail(f"{label} must be a positive hourly amount with up to 2 decimal places", 422)
    return number.quantize(Decimal("0.01"))


def clean_salary_ranges(form):
    salary = {key: clean_salary_limit(form.get(key), key.replace("_", " ")) for key in SALARY_KEYS}
    for prefix in ("gross", "net"):
        lower, upper = salary[f"{prefix}_min"], salary[f"{prefix}_max"]
        if lower is not None and upper is not None and lower > upper:
            fail(f"{prefix.capitalize()} minimum salary must not exceed maximum salary", 422)
    return salary


def clean_rules(form):
    ids, titles, percentages = form.getlist("rule_id"), form.getlist("rule_title"), form.getlist("rule_percentage")
    if not (len(ids) == len(titles) == len(percentages)):
        fail("Invalid CLA rules list", 422)
    removed = set(form.getlist("remove_rule"))
    cleaned, seen = [], set()
    for raw_id, raw_title, raw_percentage in zip(ids, titles, percentages):
        raw_id = raw_id.strip()
        if raw_id and raw_id in removed:
            continue
        title = " ".join(raw_title.split())
        if not raw_id and not title and not raw_percentage.strip():
            continue
        if not title:
            fail("Every rule must have a title", 422)
        if len(title) > 500:
            fail("Rule title must not exceed 500 characters", 422)
        rule_id = positive_int(raw_id, "rule ID") if raw_id else None
        if rule_id is not None:
            if rule_id in seen:
                fail("Duplicate rule ID", 422)
            seen.add(rule_id)
        cleaned.append({"id": rule_id, "title": title, "percentage": clean_percentage(raw_percentage)})
    if len(cleaned) > MAX_RULES:
        fail(f"A CLA can have at most {MAX_RULES} rules", 422)
    return cleaned


def _cla_exists(name, exclude_id=0):
    return db.session.scalar(select(Cla.id).where(func.lower(Cla.name) == name.lower(), Cla.id != exclude_id).limit(1)) is not None


def _salary_audit(source):
    return {key: str(source[key]) if source[key] is not None else None for key in SALARY_KEYS}


# --------------------------------------------------------------------------- CLA actions
def cla_create_submit():
    def run():
        name = clean_name(request.form.get("name"))
        number = clean_cla_number(request.form.get("cla_number"))
        if _cla_exists(name):
            fail("A CLA with this name already exists", 409)
        cla = Cla(name=name, cla_number=number)
        db.session.add(cla)
        db.session.flush()
        audit(None, current_user.id, "cla_created", {"id": cla.id, "name": name, "cla_number": number, "rules_count": 0,
                                                     "salary_ranges": dict.fromkeys(SALARY_KEYS)})
        db.session.commit()
        flash(f'CLA "{name}" created. Add its rules and percentages in the editor.')
        return redirect(url_for("settings.cla_edit", cla_id=cla.id))
    return form_result(url_for("settings.settings", tab="cla"), run)


def cla_edit_page(cla_id):
    cla = db.session.scalar(select(Cla).options(selectinload(Cla.rules)).where(Cla.id == cla_id))
    if cla is None:
        fail("CLA not found", 404)
    return render_template("settings/cla.html", cla=cla, blank_rows=BLANK_RULE_ROWS, salary_keys=SALARY_KEYS,
                           pretty=_pretty, can_edit=has_permission(current_user, "settings", "edit"),
                           can_delete=has_permission(current_user, "settings", "delete"))


def cla_update_submit(cla_id):
    def run():
        version = positive_int(request.form.get("version"), "CLA version")
        name = clean_name(request.form.get("name"))
        number = clean_cla_number(request.form.get("cla_number"))
        salary = clean_salary_ranges(request.form)
        rules = clean_rules(request.form)
        cla = db.session.scalar(select(Cla).where(Cla.id == cla_id).with_for_update())
        if cla is None:
            fail("CLA not found", 404)
        if int(cla.version) != version:
            fail("This CLA was modified by another user. Reopen it to see the latest changes.", 409)
        if _cla_exists(name, cla_id):
            fail("A CLA with this name already exists", 409)
        current = {rule.id: rule for rule in db.session.scalars(
            select(ClaRule).where(ClaRule.cla_id == cla_id).with_for_update())}
        requested = {rule["id"] for rule in rules if rule["id"] is not None}
        if not requested.issubset(current):
            fail("One of the rules no longer belongs to this CLA. Reopen it to continue.", 409)
        previous = {"name": cla.name, "cla_number": cla.cla_number, **{key: getattr(cla, key) for key in SALARY_KEYS}}
        cla.name, cla.cla_number, cla.version = name, number, Cla.version + 1
        for key, value in salary.items():
            setattr(cla, key, value)
        for position, rule in enumerate(rules):
            if rule["id"] is None:
                db.session.add(ClaRule(cla_id=cla_id, title=rule["title"], percentage=rule["percentage"], position=position))
            else:
                existing = current[rule["id"]]
                existing.title, existing.percentage, existing.position = rule["title"], rule["percentage"], position
        removed = set(current) - requested
        for rule_id in removed:
            db.session.delete(current[rule_id])
        audit(None, current_user.id, "cla_updated", {
            "id": cla_id, "name": name, "previous_name": previous["name"], "cla_number": number,
            "previous_cla_number": previous["cla_number"], "rule_count": len(rules),
            "rules_added": sum(rule["id"] is None for rule in rules), "rules_deleted": len(removed),
            "salary_ranges": _salary_audit(salary), "previous_salary_ranges": _salary_audit(previous)})
        try:
            db.session.commit()
        except IntegrityError:
            fail("A CLA with this name already exists", 409)
        flash(f'CLA "{name}" salary ranges and {len(rules)} rules saved.')
        return redirect(url_for("settings.cla_edit", cla_id=cla_id))
    return form_result(url_for("settings.cla_edit", cla_id=cla_id), run)


def cla_delete_submit(cla_id):
    def run():
        cla = db.session.scalar(select(Cla).where(Cla.id == cla_id).with_for_update())
        if cla is None:
            fail("CLA not found", 404)
        name, number = cla.name, cla.cla_number
        db.session.delete(cla)  # rules are removed by the cascade
        audit(None, current_user.id, "cla_deleted", {"id": cla_id, "name": name, "cla_number": number})
        db.session.commit()
        flash(f'CLA "{name}" deleted.')
        return redirect(url_for("settings.settings", tab="cla"))
    return form_result(url_for("settings.settings", tab="cla"), run)
