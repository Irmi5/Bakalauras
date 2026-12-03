import hashlib
import re
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import quote

from flask import current_app, redirect, render_template, request, session, url_for
from flask_login import current_user, login_user, logout_user
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from ...audit import audit
from ...errors import AppError, fail
from ...extensions import db
from ...logger import get_logger
from ...models import PasswordResetRateLimit, PasswordResetToken, User
from ...security import check_password, hash_password, password_problem, rotate_csrf_token
from ...web import first_page_for

logger = get_logger()

INACTIVE_MESSAGE = "Your account is inactive. Please contact your administrator."
LOCKED_MESSAGE = "Your account is locked. Please contact your administrator."
INVALID_MESSAGE = "Invalid email address or password."
RESET_GENERIC_MESSAGE = "If an eligible account exists, a password reset link will be sent to the registered email address."
RESET_INVALID_MESSAGE = "This password reset link is invalid or has expired. Please request a new one."
EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


def _after_login_url(user):
    return url_for("auth.change_password") if user.must_change_password else first_page_for(user)


# --------------------------------------------------------------------------- sign in / out
def login_page():
    if current_user.is_authenticated:
        return redirect(_after_login_url(current_user))
    return render_template("auth/login.html")


def authenticate(email, password):
    max_failures = current_app.config["MAX_FAILED_LOGINS"]
    user = db.session.scalar(select(User).where(User.email == email).with_for_update())
    outcome = None
    if user is None or user.role not in current_app.config["PORTAL_ROLES"]:
        outcome = (INVALID_MESSAGE, 401)
    elif not user.active:
        outcome = (INACTIVE_MESSAGE, 403)
    elif user.is_locked:
        outcome = (LOCKED_MESSAGE, 423)
    elif check_password(password, user.password_hash):
        if user.failed_login_attempts:
            user.failed_login_attempts = 0
        db.session.commit()
        return user
    else:
        failures = min(max_failures, int(user.failed_login_attempts) + 1)
        user.failed_login_attempts = failures
        if failures >= max_failures:
            user.is_locked = True
            user.locked_at = func.utc_timestamp()
            user.session_version = User.session_version + 1
            outcome = (LOCKED_MESSAGE, 423)
        else:
            outcome = (f"{INVALID_MESSAGE} Attempts remaining: {max_failures - failures}.", 401)
    db.session.commit()
    fail(*outcome)


def login_submit():
    email = str(request.form.get("email") or "").strip().lower()
    password = str(request.form.get("password") or "")
    try:
        user = authenticate(email, password)
    except AppError as error:
        return render_template("auth/login.html", error=error.message, email=email), error.status
    session.clear()
    session.permanent = True
    login_user(user, remember=False)
    rotate_csrf_token()
    return redirect(_after_login_url(user))


def logout():
    logout_user()
    session.clear()
    return redirect(url_for("auth.login"))


# --------------------------------------------------------------------------- change password
def change_password_page():
    if not current_user.must_change_password:
        return redirect(first_page_for(current_user))
    return render_template("auth/change_password.html")


def change_password_submit():
    old = str(request.form.get("current_password") or "")
    new = str(request.form.get("new_password") or "")
    confirm = str(request.form.get("confirm_password") or "")
    user = current_user._get_current_object()
    if not check_password(old, user.password_hash):
        return render_template("auth/change_password.html", error="Current password is incorrect"), 401
    problem = password_problem(new, confirm) or ("Choose a password different from the current one." if new == old else None)
    if problem:
        return render_template("auth/change_password.html", error=problem), 422
    user.password_hash = hash_password(new)
    user.must_change_password = False
    user.session_version = int(user.session_version) + 1
    audit(None, user.id, "password_changed")
    db.session.commit()
    session.clear()
    session.permanent = True
    login_user(user, remember=False)  # the new session_version keeps this session valid
    rotate_csrf_token()
    return redirect(first_page_for(user))

# --------------------------------------------------------------------------- password reset
def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def _mail_configured():
    config = current_app.config
    return bool(config["SMTP_HOST"] and config["SMTP_FROM"] and (config["SMTP_SSL"] or config["SMTP_STARTTLS"]))

def _send_reset_email(email, token):
    config = current_app.config
    link = config["PUBLIC_BASE_URL"] + url_for("auth.reset_password") + "?token=" + quote(token, safe="")
    message = EmailMessage()
    message["From"] = config["SMTP_FROM"]
    message["To"] = email
    message["Subject"] = "Laista password reset"
    message.set_content(
        f"A password reset was requested for your Laista {config['PORTAL'].capitalize()} account.\n\n"
        f"Use the following link to set a new password:\n{link}\n\n"
        "The link expires in 30 minutes and can only be used once.\n"
        "If you did not request a password reset, ignore this email.\n\nLaista Workspace")
    context = ssl.create_default_context()
    if config["SMTP_SSL"]:
        smtp = smtplib.SMTP_SSL(config["SMTP_HOST"], config["SMTP_PORT"], timeout=15, context=context)
    else:
        smtp = smtplib.SMTP(config["SMTP_HOST"], config["SMTP_PORT"], timeout=15)
    with smtp:
        if not config["SMTP_SSL"]:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
        if config["SMTP_USER"]:
            smtp.login(config["SMTP_USER"], config["SMTP_PASSWORD"])
        smtp.send_message(message)

def _throttled(scope, limit):
    window_expired = PasswordResetRateLimit.window_started_at < func.utc_timestamp() - text("INTERVAL 15 MINUTE")
    statement = mysql_insert(PasswordResetRateLimit).values(
        scope_key=scope, attempt_count=1, window_started_at=func.utc_timestamp())
    statement = statement.on_duplicate_key_update([
        ("attempt_count", func.if_(window_expired, 1, PasswordResetRateLimit.attempt_count + 1)),
        ("window_started_at", func.if_(window_expired, func.utc_timestamp(), PasswordResetRateLimit.window_started_at)),
    ])
    db.session.execute(statement)
    count = db.session.scalar(select(PasswordResetRateLimit.attempt_count).where(PasswordResetRateLimit.scope_key == scope))
    return int(count) > limit

def forgot_password_page():
    return render_template("auth/forgot_password.html")

def forgot_password_submit():
    if not _mail_configured():
        return render_template("auth/forgot_password.html",
                               error="Password reset is not configured. Please contact the administrator."), 503
    email = str(request.form.get("email") or "").strip().lower()
    if len(email) > 190 or not EMAIL_PATTERN.fullmatch(email):
        return render_template("auth/forgot_password.html", error="Enter a valid email address"), 422
    portal = current_app.config["PORTAL"]
    ip_limited = _throttled(_digest(f"reset-ip-{portal}-{request.remote_addr or 'unknown'}"), 100)
    email_limited = _throttled(_digest("reset-email-" + email), 3)
    db.session.commit()
    done = render_template("auth/forgot_password.html", message=RESET_GENERIC_MESSAGE)
    if ip_limited or email_limited:
        return done
    user = db.session.scalar(select(User).where(User.email == email))
    if user is None or not user.active or user.is_locked or user.role not in current_app.config["PORTAL_ROLES"]:
        return done
    token = secrets.token_urlsafe(48)
    digest = _digest(token)
    db.session.add(PasswordResetToken(user_id=user.id, portal=portal, token_hash=digest,
                                      expires_at=func.date_add(func.utc_timestamp(), text("INTERVAL 30 MINUTE"))))
    db.session.commit()
    try:
        _send_reset_email(user.email, token)
    except (OSError, smtplib.SMTPException, ValueError):
        logger.exception("Password reset email delivery failed")
        db.session.execute(update(PasswordResetToken).where(PasswordResetToken.token_hash == digest)
                           .values(used_at=func.utc_timestamp()))
        db.session.commit()
    return done

def reset_password_page():
    token = request.args.get("token")
    if token:
        session["reset_token"] = token
        return redirect(url_for("auth.reset_password"))
    if not session.get("reset_token"):
        return render_template("auth/reset_password.html",
                               error="The password reset link is incomplete. Please request a new one.", disabled=True)
    return render_template("auth/reset_password.html")

def reset_password_submit():
    token = str(session.get("reset_token") or "")
    password = str(request.form.get("new_password") or "")
    confirm = str(request.form.get("confirm_password") or "")
    if not 30 <= len(token) <= 180 or not re.fullmatch(r"[A-Za-z0-9_\-]+", token):
        return render_template("auth/reset_password.html", error=RESET_INVALID_MESSAGE, disabled=True), 422
    problem = password_problem(password, confirm)
    if problem:
        return render_template("auth/reset_password.html", error=problem), 422
    portal = current_app.config["PORTAL"]
    row = db.session.execute(
        select(PasswordResetToken, User).join(User, User.id == PasswordResetToken.user_id)
        .where(PasswordResetToken.token_hash == _digest(token), PasswordResetToken.portal == portal,
               PasswordResetToken.used_at.is_(None), PasswordResetToken.expires_at > func.utc_timestamp())
        .with_for_update()).first()
    if row is None or not row.User.active or row.User.is_locked or row.User.role not in current_app.config["PORTAL_ROLES"]:
        db.session.rollback()
        session.pop("reset_token", None)
        return render_template("auth/reset_password.html", error=RESET_INVALID_MESSAGE, disabled=True), 422
    user = row.User
    if check_password(password, user.password_hash):
        db.session.rollback()
        return render_template("auth/reset_password.html", error="Choose a new password different from the previous one."), 422
    user.password_hash = hash_password(password)
    user.must_change_password = False
    user.session_version = int(user.session_version) + 1
    db.session.execute(update(PasswordResetToken).where(PasswordResetToken.user_id == user.id,
                                                        PasswordResetToken.used_at.is_(None))
                       .values(used_at=func.utc_timestamp()))
    db.session.commit()
    session.clear()
    return render_template("auth/reset_password.html", message="Your password has been updated. You can now sign in.", done=True)
