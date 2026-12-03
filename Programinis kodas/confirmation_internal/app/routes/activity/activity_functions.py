import json

from flask import render_template
from flask_login import current_user
from sqlalchemy import select

from ...audit import audit_section, metadata_dict
from ...extensions import db
from ...models import AuditLog, Confirmation, User
from ...scope import employer_scope, is_unscoped_admin
from ...security import has_permission

SHOWN = 400
HIDDEN_FOR_NON_ADMIN = ("permissions", "section_permissions")


def activity_rows(user):
    query = (select(AuditLog.id, AuditLog.confirmation_id, AuditLog.action, AuditLog.meta, AuditLog.created_at,
                    User.full_name.label("actor"))
             .outerjoin(User, User.id == AuditLog.actor_user_id)
             .where(AuditLog.action.not_in(("login", "logout"))))
    if not is_unscoped_admin(user):
        query = query.join(Confirmation, Confirmation.id == AuditLog.confirmation_id).where(
            employer_scope(user, Confirmation.employer_id))
    rows = db.session.execute(query.order_by(AuditLog.id.desc()).limit(5000)).all()
    visible = []
    for row in rows:
        section = audit_section(row.action, row.confirmation_id)
        if not section or not has_permission(user, section, "view"):
            continue
        metadata = metadata_dict(row.meta)
        if user.role != "admin":
            for key in HIDDEN_FOR_NON_ADMIN:
                metadata.pop(key, None)
        details = " · ".join(f"{key}: {json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value}"
                             for key, value in metadata.items())
        visible.append({"created_at": row.created_at, "actor": row.actor, "action": row.action,
                        "confirmation_id": row.confirmation_id, "details": details})
        if len(visible) >= SHOWN:
            break
    return visible


def activity_page():
    return render_template("activity/activity.html", entries=activity_rows(current_user))
