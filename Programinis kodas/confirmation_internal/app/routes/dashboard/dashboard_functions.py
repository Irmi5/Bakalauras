from flask import render_template
from flask_login import current_user

from ...security import has_permission
from ..confirmations.confirmations_functions import list_confirmations


def dashboard_page():
    rows = list_confirmations(current_user, limit=500) if has_permission(current_user, "confirmations", "view") else []
    stats = {"total": len(rows), "draft": 0, "pending": 0, "changes_required": 0, "approved": 0, "transferred": 0}
    for row in rows:
        if row.status in stats:
            stats[row.status] += 1
    return render_template("dashboard/dashboard.html", stats=stats, rows=rows[:8])
