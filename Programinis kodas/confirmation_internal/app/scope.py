from sqlalchemy import exists, false, func, select, true
from sqlalchemy.orm import aliased

from .errors import fail
from .extensions import db
from .models import (INTERNAL_ROLES, Agency, Client, Confirmation, Employee, Employer, EndClient,
                     UserScope)

PORTFOLIO_NAMES = ("RETIVA", "RINOTA", "RINTEMA", "COSTERRA")


def is_unscoped_admin(user):
    if user.role != "admin":
        return False
    return db.session.scalar(select(UserScope.id).where(
        UserScope.user_id == user.id, UserScope.employer_id.is_not(None)).limit(1)) is None

def employer_scope(user, employer_column):
    if is_unscoped_admin(user):
        return true()
    if user.role in INTERNAL_ROLES:
        scope = aliased(UserScope)
        return exists().where(scope.user_id == user.id, scope.employer_id == employer_column)
    return false()

def confirmation_scope(user, model=Confirmation):
    if user.role in INTERNAL_ROLES:
        return employer_scope(user, model.employer_id)
    scope = aliased(UserScope)
    if user.role == "agentura":
        return exists().where(scope.user_id == user.id, scope.agency_id == model.agency_id)
    if user.role == "klientas":
        return exists().where(scope.user_id == user.id, scope.client_id == model.client_id)
    if user.role == "darbuotojas":
        return (model.employee_id == (user.employee_id or 0)) & model.status.in_(("approved", "transferred"))
    return false()

def ensure_employer_access(user, employer_id):
    allowed = db.session.scalar(select(Employer.id).where(Employer.id == employer_id,
                                                          employer_scope(user, Employer.id)))
    if not allowed:
        fail("Portfolio access denied", 403)

def get_confirmation(user, record_id, lock=False):
    query = select(Confirmation).where(Confirmation.id == record_id, confirmation_scope(user))
    if lock:
        query = query.with_for_update()
    record = db.session.scalar(query)
    if record is None:
        fail("Confirmation not found or access denied", 404)
    return record

def confirmation_dict(record):
    data = record.as_dict()
    data.update(
        employer_name=record.employer.name,
        agency_name=record.agency.name if record.agency else None,
        client_name=record.client.name,
        end_client_name=record.end_client.name,
        employee_code=record.employee.employee_code,
        master_end_client_kvk=record.end_client.kvk,
        master_end_client_btw=record.end_client.btw,
    )
    data["end_client_kvk"] = data.get("end_client_kvk") or record.end_client.kvk
    data["end_client_btw"] = data.get("end_client_btw") or record.end_client.btw
    return data

def portfolio_employers(user, active_only=True):
    query = select(Employer).where(func.upper(Employer.name).in_(PORTFOLIO_NAMES), employer_scope(user, Employer.id))
    if active_only:
        query = query.where(Employer.is_active.is_(True))
    rows = list(db.session.scalars(query))
    order = {name: index for index, name in enumerate(PORTFOLIO_NAMES)}
    return sorted(rows, key=lambda row: order.get(str(row.name).upper(), 99))

def references(user):
    agencies = db.session.scalars(select(Agency).where(Agency.is_active.is_(True), employer_scope(user, Agency.employer_id))
                                  .order_by(Agency.name)).all()
    clients = db.session.scalars(select(Client).where(Client.is_active.is_(True), employer_scope(user, Client.employer_id))
                                 .order_by(Client.name)).all()
    end_clients = db.session.scalars(select(EndClient).join(Client).where(
        EndClient.is_active.is_(True), employer_scope(user, Client.employer_id)).order_by(EndClient.name)).all()
    employees = db.session.scalars(select(Employee).where(employer_scope(user, Employee.employer_id))
                                   .order_by(Employee.id.desc()).limit(2000)).all()
    employers = db.session.scalars(select(Employer).where(Employer.is_active.is_(True), employer_scope(user, Employer.id))
                                   .order_by(Employer.name)).all()
    return {"employers": employers, "agencies": agencies, "clients": clients,
            "end_clients": end_clients, "employees": employees}