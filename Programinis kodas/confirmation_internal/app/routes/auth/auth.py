from flask import Blueprint
from flask_login import login_required

from . import auth_functions

bp = Blueprint("auth", __name__)


@bp.get("/")
def login():
    return auth_functions.login_page()


@bp.post("/")
def login_submit():
    return auth_functions.login_submit()


@bp.post("/logout")
def logout():
    return auth_functions.logout()


@bp.get("/change-password")
@login_required
def change_password():
    return auth_functions.change_password_page()


@bp.post("/change-password")
@login_required
def change_password_submit():
    return auth_functions.change_password_submit()


@bp.get("/forgot-password")
def forgot_password():
    return auth_functions.forgot_password_page()


@bp.post("/forgot-password")
def forgot_password_submit():
    return auth_functions.forgot_password_submit()


@bp.get("/reset-password")
def reset_password():
    return auth_functions.reset_password_page()


@bp.post("/reset-password")
def reset_password_submit():
    return auth_functions.reset_password_submit()
