import json
from decimal import Decimal, InvalidOperation

from .config import Config

FIELD_DEFINITIONS = json.loads(Config.FIELD_DEFINITIONS_PATH.read_text(encoding="utf-8"))
FIELDS = FIELD_DEFINITIONS["fields"]
REQUIRED = FIELD_DEFINITIONS["required"]
BY_NAME = {item["name"]: item for item in FIELDS}

GROUPS = (("employee", "Employee details"), ("assignment", "Assignment and work location"),
          ("pay", "Pay and allowances"), ("notes", "Additional information"))

CONTEXT_LABELS = {"employer_id": "Employer", "agency_id": "Agency", "client_id": "Client",
                  "end_client_id": "End client", "employee_id": "Employee",
                  "end_client_kvk": "End client KVK number", "end_client_btw": "End client BTW number"}


def field_names():
    return [item["name"] for item in FIELDS]


def label(name):
    if name in BY_NAME:
        return BY_NAME[name]["label"]
    return CONTEXT_LABELS.get(name) or str(name or "").replace("_", " ").capitalize()


def display_value(definition, raw):
    value = definition.get("fixed_text") or raw
    if definition["type"] == "yesno":
        return "Yes" if value == "yes" else "No"
    if value is None or str(value).strip() == "":
        return "—"
    if definition["type"] == "time":
        return str(value)[:5]
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)


def grouped_values(record):
    result = []
    for group_id, title in GROUPS:
        items = [{"name": item["name"], "label": item["label"], "value": display_value(item, record.get(item["name"]))}
                 for item in FIELDS if item["group"] == group_id]
        result.append((title, items))
    return result


def _decimal(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def validate_submit(record):
    missing = [key for key in REQUIRED if str(record.get(key) or "").strip() == ""]
    for key in ("employer_id", "client_id", "end_client_id"):
        if not record.get(key):
            missing.append(key)
    for switch, dependent in (("time_reduction", "time_reduction_percent"), ("travel_costs", "travel_cost_amount"),
                              ("travel_time", "travel_time_amount")):
        if record.get(switch) == "yes" and record.get(dependent) in (None, ""):
            missing.append(dependent)
    for switch, dependent in (("travel_costs", "travel_cost_unit"), ("travel_time", "travel_time_unit")):
        if record.get(switch) == "yes" and not record.get(dependent):
            missing.append(dependent)
    if record.get("start_date") and record.get("end_date") and str(record["end_date"]) < str(record["start_date"]):
        missing.append("end_date")
    for key in ("gross_hourly_salary", "net_hourly_salary", "hours_week"):
        number = _decimal(record.get(key)) if record.get(key) not in (None, "") else None
        if number is not None and number <= 0:
            missing.append(key)
    if record.get("doc_id_copy") != "yes":
        missing.append("doc_id_copy")
    return list(dict.fromkeys(missing))
