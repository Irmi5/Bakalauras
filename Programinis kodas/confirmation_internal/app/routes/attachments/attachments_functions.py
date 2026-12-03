import re
from pathlib import Path

from flask import current_app, send_file
from flask_login import current_user

from ...errors import fail
from ...extensions import db
from ...models import ConfirmationAttachment
from ...scope import get_confirmation

EXTENSIONS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".png", ".jpg", ".jpeg", ".txt"}


def download(attachment_id):
    attachment = db.session.get(ConfirmationAttachment, attachment_id)
    if attachment is None:
        fail("Attachment not found", 404)
    record = get_confirmation(current_user, attachment.confirmation_id)
    extension = Path(attachment.stored_name).suffix.lower()
    if extension not in EXTENSIONS or not re.fullmatch(r"[0-9a-f]{32}" + re.escape(extension), attachment.stored_name):
        fail("Attachment unavailable", 404)
    path = Path(current_app.config["STORAGE_PATH"]) / "attachments" / str(record.id) / attachment.stored_name
    if not path.is_file():
        fail("Attachment file is missing", 404)
    response = send_file(path, as_attachment=True, download_name=attachment.filename,
                         mimetype=attachment.content_type, conditional=False)
    response.headers["Cache-Control"] = "no-store, private"
    return response
