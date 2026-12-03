import json

from flask import has_request_context, request

from .extensions import db
from .models import AuditLog


def audit(confirmation_id, user_id, action, metadata=None):
    db.session.add(AuditLog(
        confirmation_id=confirmation_id, actor_user_id=user_id, action=action,
        meta=metadata or {}, ip_address=request.remote_addr if has_request_context() else None))


def audit_section(action, confirmation_id=None):
    action = str(action or "")
    if action.startswith("account_") or action in ("employee_account_created", "password_changed"):
        return "accounts"
    if action.startswith("organization_"):
        return "organizations"
    if action.startswith("profession_") or action.startswith("cla_"):
        return "settings"
    if action.startswith("employee_"):
        return "employees"
    if confirmation_id:
        return "confirmations"
    return None


def metadata_dict(value):
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
