from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user

from ...documents import document_response, has_pdf
from ...pdf_template import is_retiva
from ...scope import confirmation_dict, get_confirmation


def document_page(record_id):
    record = confirmation_dict(get_confirmation(current_user, record_id))
    if record["status"] not in ("approved", "transferred"):
        flash("The record must be approved or transferred before a document is available.", "error")
        return redirect(url_for("confirmations.view", record_id=record_id))
    lang = "nl" if request.args.get("lang") == "nl" else "en"
    retiva = is_retiva(record)
    frame_args = {"format": "pdf", "inline": 1} if retiva else {"format": "html"}
    return render_template("documents/document.html", record=record, lang=lang, retiva=retiva,
                           frame_url=url_for("documents.file", record_id=record_id, lang=lang, **frame_args),
                           pdf_url=url_for("documents.file", record_id=record_id, format="pdf", lang=lang),
                           has_pdf=has_pdf(record))


def document_file(record_id):
    record = confirmation_dict(get_confirmation(current_user, record_id))
    return document_response(record, request.args.get("format", "html"), request.args.get("lang", "en"),
                             inline=request.args.get("inline") == "1")
