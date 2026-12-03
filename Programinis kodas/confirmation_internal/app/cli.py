import re

import click
from sqlalchemy import select

from .extensions import db
from .models import User
from .security import default_section_permissions, hash_password, save_section_permissions

EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


def register_cli(app):
    app.cli.add_command(create_admin)


@click.command("create-admin")
@click.argument("name")
@click.argument("email")
@click.argument("password")
def create_admin(name, email, password):
    name, email = name.strip(), email.strip().lower()
    if not name or not EMAIL_PATTERN.fullmatch(email) or len(password) < 12:
        raise click.UsageError("Provide a name, a valid email and a password with at least 12 characters.")
    existing = db.session.scalar(select(User).where(User.email == email))
    if existing:
        raise click.UsageError(f"The account already exists. User ID: {existing.id}, role: {existing.role}")
    user = User(full_name=name, email=email, password_hash=hash_password(password), role="admin")
    db.session.add(user)
    db.session.flush()
    save_section_permissions(user.id, default_section_permissions("admin"))
    db.session.commit()
    click.echo(f"Admin account created: {user.email} (ID {user.id})")