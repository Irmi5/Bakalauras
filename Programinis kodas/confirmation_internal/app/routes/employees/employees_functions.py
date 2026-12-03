from flask import render_template, request, url_for
from flask_login import current_user
from sqlalchemy import exists, func, select

from ...documents import document_response
from ...errors import fail
from ...extensions import db
from ...models import (Agency, AssignmentHistory, Client, Confirmation, ConfirmationAttachment, Employee, Employer,
                       EndClient)
from ...scope import PORTFOLIO_NAMES, confirmation_dict, employer_scope, get_confirmation, portfolio_employers
from ...web import positive_int
from ..attachments.attachments_functions import download

PAGE_SIZE = 100
SEARCH_LIMIT = 40


# --------------------------------------------------------------------------- folder lookups
def selected_employer(value):
    employer_id = positive_int(value, "portfolio")
    employer = db.session.scalar(select(Employer).where(
        Employer.id == employer_id, Employer.is_active.is_(True), func.upper(Employer.name).in_(PORTFOLIO_NAMES),
        employer_scope(current_user, Employer.id)))
    if employer is None:
        fail("Portfolio not found or access denied", 404)
    return employer


def selected_agency(employer_id, value):
    agency_id = positive_int(value, "agency", allow_zero=True)
    if agency_id == 0:
        return None
    agency = db.session.scalar(select(Agency).where(Agency.id == agency_id, Agency.employer_id == employer_id,
                                                    Agency.is_active.is_(True)))
    if agency is None:
        fail("Agency not found", 404)
    return agency


def _agency_match(agency):
    return Client.agency_id.is_(None) if agency is None else Client.agency_id == agency.id


def selected_client(employer_id, agency, value):
    client_id = positive_int(value, "client")
    client = db.session.scalar(select(Client).where(Client.id == client_id, Client.employer_id == employer_id,
                                                    _agency_match(agency), Client.is_active.is_(True)))
    if client is None:
        fail("Client not found", 404)
    return client


def _has_confirmation_with(client_id):
    return exists().where(Confirmation.employee_id == Employee.id, Confirmation.employer_id == Employee.employer_id,
                          Confirmation.client_id == client_id)


def selected_employee(employer_id, client_id, value):
    employee_id = positive_int(value, "employee")
    employee = db.session.scalar(select(Employee).where(Employee.id == employee_id, Employee.employer_id == employer_id,
                                                        _has_confirmation_with(client_id)))
    if employee is None:
        fail("Employee not found in this client", 404)
    return employee


# --------------------------------------------------------------------------- search
def _browser_url(employer_id, agency_id=None, client_id=None, employee_id=None):
    args = {"employer_id": employer_id}
    if agency_id is not None:
        args["agency_id"] = agency_id or 0
    if client_id is not None:
        args["client_id"] = client_id
    if employee_id is not None:
        args["employee_id"] = employee_id
    return url_for("employees.employees", **args)


def search_directory(text):
    portfolio = (Employer.is_active.is_(True) & func.upper(Employer.name).in_(PORTFOLIO_NAMES)
                 & employer_scope(current_user, Employer.id))
    agency_ok = Client.agency_id.is_(None) | Agency.is_active.is_(True)
    like = lambda column: column.contains(text, autoescape=True)
    limit = SEARCH_LIMIT + 1

    employees = db.session.execute(
        select(Employee.id, Employee.employee_code, Employee.first_name, Employee.last_name,
               Client.id.label("client_id"), Client.name.label("client_name"), Client.agency_id,
               Agency.name.label("agency_name"), Employer.id.label("employer_id"), Employer.name.label("employer_name"))
        .distinct()
        .join(Confirmation, (Confirmation.employee_id == Employee.id) & (Confirmation.employer_id == Employee.employer_id))
        .join(Client, (Client.id == Confirmation.client_id) & (Client.employer_id == Employee.employer_id))
        .join(Employer, Employer.id == Employee.employer_id)
        .outerjoin(Agency, Agency.id == Client.agency_id)
        .where(portfolio, Client.is_active.is_(True), agency_ok,
               like(Employee.employee_code) | like(Employee.first_name) | like(Employee.last_name)
               | like(func.concat_ws(" ", Employee.first_name, Employee.last_name))
               | like(func.concat_ws(" ", Employee.last_name, Employee.first_name)))
        .order_by(Employee.last_name, Employee.first_name, Employee.id, Client.name).limit(limit)).all()
    clients = db.session.execute(
        select(Client.id, Client.name, Client.agency_id, Agency.name.label("agency_name"),
               Employer.id.label("employer_id"), Employer.name.label("employer_name"))
        .join(Employer, Employer.id == Client.employer_id).outerjoin(Agency, Agency.id == Client.agency_id)
        .where(portfolio, Client.is_active.is_(True), agency_ok, like(Client.name))
        .order_by(Client.name, Client.id).limit(limit)).all()
    end_clients = db.session.execute(
        select(EndClient.name, Client.id.label("client_id"), Client.name.label("client_name"), Client.agency_id,
               Agency.name.label("agency_name"), Employer.id.label("employer_id"), Employer.name.label("employer_name"))
        .join(Client, Client.id == EndClient.client_id).join(Employer, Employer.id == Client.employer_id)
        .outerjoin(Agency, Agency.id == Client.agency_id)
        .where(portfolio, EndClient.is_active.is_(True), Client.is_active.is_(True), agency_ok,
               EndClient.is_same_as_client.is_(False), like(EndClient.name))
        .order_by(EndClient.name, EndClient.id).limit(limit)).all()
    agencies = db.session.execute(
        select(Agency.id, Agency.name, Employer.id.label("employer_id"), Employer.name.label("employer_name"))
        .join(Employer, Employer.id == Agency.employer_id)
        .where(portfolio, Agency.is_active.is_(True), like(Agency.name))
        .order_by(Agency.name, Agency.id).limit(limit)).all()
    employers = db.session.execute(
        select(Employer.id, Employer.name).where(portfolio, like(Employer.name)).order_by(Employer.name).limit(limit)).all()

    def trail(row):
        return [row.employer_name, row.agency_name or "Direct clients"]

    results = []
    for row in employees[:SEARCH_LIMIT]:
        name = " ".join(filter(None, (row.first_name, row.last_name))) or "Unnamed employee"
        results.append({"kind": "Employee", "person": True, "name": name, "detail": " · ".join(
            filter(None, (row.employee_code, " / ".join(trail(row) + [row.client_name])))),
            "url": _browser_url(row.employer_id, row.agency_id, row.client_id, row.id)})
    for row in clients[:SEARCH_LIMIT]:
        results.append({"kind": "Client", "name": row.name, "detail": " / ".join(trail(row)),
                        "url": _browser_url(row.employer_id, row.agency_id, row.id)})
    for row in end_clients[:SEARCH_LIMIT]:
        results.append({"kind": "End client", "name": row.name, "detail": " / ".join(trail(row) + [row.client_name]),
                        "url": _browser_url(row.employer_id, row.agency_id, row.client_id)})
    for row in agencies[:SEARCH_LIMIT]:
        results.append({"kind": "Agency", "name": row.name, "detail": row.employer_name,
                        "url": _browser_url(row.employer_id, row.id)})
    for row in employers[:SEARCH_LIMIT]:
        results.append({"kind": "Portfolio", "name": row.name, "detail": "", "url": _browser_url(row.id)})
    has_more = any(len(rows) > SEARCH_LIMIT for rows in (employees, clients, end_clients, agencies, employers))
    return results, has_more


# --------------------------------------------------------------------------- employee detail
def employee_detail(employer, client, employee):
    records = db.session.execute(
        select(Confirmation.id, Confirmation.reference_code, Confirmation.status, Confirmation.position,
               Confirmation.start_date, Confirmation.end_date, Confirmation.updated_at, Confirmation.approved_at,
               Confirmation.email, Confirmation.phone, Confirmation.client_id, Client.name.label("client_name"),
               EndClient.name.label("end_client_name"), AssignmentHistory.is_current,
               AssignmentHistory.start_date.label("history_start_date"),
               AssignmentHistory.end_date.label("history_end_date"))
        .join(Client, Client.id == Confirmation.client_id).join(EndClient, EndClient.id == Confirmation.end_client_id)
        .outerjoin(AssignmentHistory, AssignmentHistory.confirmation_id == Confirmation.id)
        .where(Confirmation.employee_id == employee.id, Confirmation.employer_id == employer.id)
        .order_by((Confirmation.client_id == client.id).desc(), Confirmation.updated_at.desc(),
                  Confirmation.id.desc())).all()
    attachments = db.session.execute(
        select(ConfirmationAttachment.id, ConfirmationAttachment.filename, ConfirmationAttachment.document_type,
               ConfirmationAttachment.created_at, Client.name.label("client_name"))
        .join(Confirmation, Confirmation.id == ConfirmationAttachment.confirmation_id)
        .join(Client, Client.id == Confirmation.client_id)
        .where(Confirmation.employee_id == employee.id, Confirmation.employer_id == employer.id)
        .order_by((Confirmation.client_id == client.id).desc(), ConfirmationAttachment.created_at.desc(),
                  ConfirmationAttachment.id.desc())).all()
    return {"employee": employee, "records": records, "attachments": attachments,
            "published": [record for record in records if record.status in ("approved", "transferred")],
            "latest": records[0] if records else None}


# --------------------------------------------------------------------------- page
LEVEL_TEXT = {
    "portfolios": ("Portfolios", "Select a portfolio to browse its agencies and clients."),
    "agencies": ("Agencies", "Select a folder to open the next level."),
    "clients": ("Clients", "Select a folder to open the next level."),
    "employees": ("Employees", "Select a folder to open the next level."),
    "details": ("Employee documents and history", "Documents and assignment history for this employee."),
}


def browser_page():
    args = request.args
    query = (args.get("q") or "").strip()
    if len(query) > 120:
        fail("Search text is too long", 422)
    crumbs = [("Portfolios", url_for("employees.employees"))]
    context = {"query": query, "items": [], "detail": None, "has_more": False, "results": None, "page": 0}

    if len(query) >= 2:
        context["results"], context["has_more"] = search_directory(query)
        level = "search"
    elif not args.get("employer_id"):
        level = "portfolios"
        context["items"] = [{"name": item.name, "url": _browser_url(item.id)} for item in portfolio_employers(current_user)]
    else:
        employer = selected_employer(args.get("employer_id"))
        crumbs.append((employer.name, _browser_url(employer.id)))
        context["employer"] = employer
        if args.get("agency_id") in (None, ""):
            level = "agencies"
            agencies = db.session.scalars(select(Agency).where(Agency.employer_id == employer.id, Agency.is_active.is_(True))
                                          .order_by(Agency.name, Agency.id)).all()
            context["items"] = [{"name": item.name, "url": _browser_url(employer.id, item.id)} for item in agencies]
            if db.session.scalar(select(Client.id).where(Client.employer_id == employer.id, Client.agency_id.is_(None),
                                                         Client.is_active.is_(True)).limit(1)):
                context["items"].append({"name": "Direct clients", "url": _browser_url(employer.id, 0)})
        else:
            agency = selected_agency(employer.id, args.get("agency_id"))
            agency_id = agency.id if agency else 0
            crumbs.append((agency.name if agency else "Direct clients", _browser_url(employer.id, agency_id)))
            context["agency"] = agency
            if not args.get("client_id"):
                level = "clients"
                clients = db.session.scalars(select(Client).where(Client.employer_id == employer.id, _agency_match(agency),
                                                                  Client.is_active.is_(True)).order_by(Client.name, Client.id)).all()
                context["items"] = [{"name": item.name, "url": _browser_url(employer.id, agency_id, item.id)} for item in clients]
            else:
                client = selected_client(employer.id, agency, args.get("client_id"))
                crumbs.append((client.name, _browser_url(employer.id, agency_id, client.id)))
                context["client"] = client
                if not args.get("employee_id"):
                    level = "employees"
                    page = positive_int(args.get("page", 0), "page", allow_zero=True)
                    if page > 10000:
                        fail("Invalid page", 422)
                    rows = db.session.scalars(
                        select(Employee).where(Employee.employer_id == employer.id, _has_confirmation_with(client.id))
                        .order_by(Employee.last_name, Employee.first_name, Employee.id)
                        .limit(PAGE_SIZE + 1).offset(page * PAGE_SIZE)).all()
                    context["items"] = [{"name": item.full_name or "Unnamed employee", "detail": item.employee_code,
                                         "person": True, "url": _browser_url(employer.id, agency_id, client.id, item.id)}
                                        for item in rows[:PAGE_SIZE]]
                    context["has_more"] = len(rows) > PAGE_SIZE
                    context["page"] = page
                    context["next_url"] = url_for("employees.employees", employer_id=employer.id, agency_id=agency_id,
                                                  client_id=client.id, page=page + 1)
                    context["previous_url"] = url_for("employees.employees", employer_id=employer.id, agency_id=agency_id,
                                                      client_id=client.id, page=page - 1) if page else None
                else:
                    level = "details"
                    employee = selected_employee(employer.id, client.id, args.get("employee_id"))
                    crumbs.append((employee.full_name or "Unnamed employee", None))
                    context["detail"] = employee_detail(employer, client, employee)
    title, description = LEVEL_TEXT.get(level, ("Search results", "Employees and companies across all accessible folders."))
    back_url = crumbs[-2][1] if len(crumbs) > 1 and level not in ("search", "portfolios") else None
    return render_template("employees/browser.html", level=level, crumbs=crumbs, title=title,
                           description=description, back_url=back_url, **context)


# --------------------------------------------------------------------------- downloads
def _check_employee_document(attachment_id=None, record_id=None):
    employer = selected_employer(request.args.get("employer_id"))
    employee_id = positive_int(request.args.get("employee_id"), "employee")
    base = (Confirmation.employee_id == employee_id) & (Confirmation.employer_id == employer.id) \
        & (Employee.employer_id == employer.id)
    if attachment_id is not None:
        found = db.session.scalar(select(Confirmation.id).join(ConfirmationAttachment,
                                                               ConfirmationAttachment.confirmation_id == Confirmation.id)
                                  .join(Employee, Employee.id == Confirmation.employee_id)
                                  .where(ConfirmationAttachment.id == attachment_id, base))
    else:
        found = db.session.scalar(select(Confirmation.id).join(Employee, Employee.id == Confirmation.employee_id)
                                  .where(Confirmation.id == record_id, base))
    if not found:
        fail("Document not found or access denied", 404)


def employee_file(attachment_id):
    _check_employee_document(attachment_id=attachment_id)
    return download(attachment_id)


def employee_document(record_id):
    _check_employee_document(record_id=record_id)
    record = confirmation_dict(get_confirmation(current_user, record_id))
    return document_response(record, request.args.get("format", "pdf"), request.args.get("lang", "en"))
