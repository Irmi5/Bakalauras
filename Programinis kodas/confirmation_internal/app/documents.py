import html as html_module
import json
import re
from datetime import date
from pathlib import Path, PureWindowsPath

from flask import current_app, make_response, render_template, send_file
from sqlalchemy import select

from .errors import AppError, fail
from .extensions import db
from .fields import FIELDS, GROUPS
from .models import Document
from .pdf_template import create_confirmation_pdf, is_retiva

SNAPSHOT_GROUP_NAMES = {"employee": "Employee details", "assignment": "Assignment & work location",
                        "pay": "Pay & allowances", "notes": "Additional information"}


def translations_nl():
    return json.loads(Path(current_app.config["TRANSLATIONS_NL_PATH"]).read_text(encoding="utf-8"))


def documents_dir():
    return Path(current_app.config["STORAGE_PATH"]) / "documents"


def render_document(record, lang="en"):
    translations = translations_nl() if lang == "nl" else {}
    groups = []
    for group_id, _title in GROUPS:
        name = SNAPSHOT_GROUP_NAMES[group_id]
        items = []
        for definition in FIELDS:
            if definition["group"] != group_id:
                continue
            raw = definition.get("fixed_text") or record.get(definition["name"])
            if definition["type"] == "yesno":
                raw = "Yes" if raw == "yes" else "No"
            value = str(raw) if raw is not None else ""
            if lang == "nl" and definition["type"] == "yesno":
                value = {"Yes": "Ja", "No": "Nee"}[value]
            items.append({"label": translations.get(definition["label"], definition["label"]), "value": value})
        groups.append({"name": translations.get(name, name), "items": items})
    css = (Path(current_app.static_folder) / "css" / "document-snapshot.css").read_text(encoding="utf-8")
    return render_template("document_snapshot.html", record=record, groups=groups, labels=translations,
                           lang=lang, today=date.today().isoformat(), snapshot_css=css)


def pdf_from_html(html):
    try:
        from weasyprint import HTML
        return HTML(string=html).write_pdf()
    except (ImportError, OSError):
        return None


def resolve_document_path(stored_path):
    target = documents_dir().resolve()
    stored = Path(stored_path)
    filename = PureWindowsPath(stored_path).name if "\\" in stored_path else stored.name
    candidate = stored.resolve() if stored.is_file() else target / filename
    if candidate.is_file() and candidate.parent == target:
        return candidate
    fail("Document snapshot is unavailable", 404)


def latest_document(record_id, document_type):
    return db.session.scalar(select(Document).where(Document.confirmation_id == record_id,
                                                    Document.document_type == document_type)
                             .order_by(Document.id.desc()).limit(1))


def has_pdf(record):
    return is_retiva(record) or latest_document(record["id"], "pdf") is not None


def _translate_snapshot(html):
    translations = translations_nl()

    def translate(match):
        name, attrs, value = match.group(1), match.group(2) or "", match.group(3)
        plain = html_module.unescape(value)
        return f"<{name}{attrs}>{html_module.escape(translations.get(plain, plain), quote=True)}</{name}>"

    html = re.sub(r"<(th|h1|h2|p|title)(\s[^>]*)?>([^<>]*)</\1>", translate, html)
    return (html.replace("<td>Approved</td>", "<td>Goedgekeurd</td>").replace("<td>Yes</td>", "<td>Ja</td>")
            .replace("<td>No</td>", "<td>Nee</td>").replace('<html lang="en">', '<html lang="nl">'))


def _no_store(response):
    response.headers["Cache-Control"] = "no-store, private"
    return response


def document_response(record, output_format="html", lang="en", inline=False):
    if record["status"] not in ("approved", "transferred"):
        fail("Only approved or transferred confirmations have a published document", 409)
    lang = "nl" if lang == "nl" else "en"
    if output_format == "pdf" and is_retiva(record):
        response = make_response(create_confirmation_pdf(record))
        response.headers["Content-Type"] = "application/pdf"
        disposition = "inline" if inline else "attachment"
        response.headers["Content-Disposition"] = f'{disposition}; filename="{record["reference_code"]}-retiva.pdf"'
        return _no_store(response)
    snapshot = latest_document(record["id"], "html")
    if snapshot is None:
        fail("Document snapshot is unavailable", 404)
    html = resolve_document_path(snapshot.protected_path).read_text(encoding="utf-8")
    if lang == "nl":
        html = _translate_snapshot(html)
    if output_format == "pdf":
        if lang == "en":
            stored_pdf = latest_document(record["id"], "pdf")
            if stored_pdf is not None:
                try:
                    path = resolve_document_path(stored_pdf.protected_path)
                    return _no_store(send_file(path, as_attachment=True, download_name=path.name,
                                               mimetype="application/pdf"))
                except AppError:
                    pass
        pdf = pdf_from_html(html)
        if pdf is None:
            fail("PDF generation is not installed. Use Print / Save as PDF.", 404)
        response = make_response(pdf)
        response.headers["Content-Type"] = "application/pdf"
        response.headers["Content-Disposition"] = f'attachment; filename="{Path(snapshot.protected_path).stem}-{lang}.pdf"'
        return _no_store(response)
    response = make_response(html)
    response.headers["Content-Type"] = "text/html; charset=utf-8"
    response.headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
                                                   "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
    return _no_store(response)
