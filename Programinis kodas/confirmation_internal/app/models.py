from datetime import date, datetime, time
from decimal import Decimal
from flask_login import UserMixin
from sqlalchemy import (JSON, FetchedValue, text, BigInteger, Boolean, Computed, Date, DateTime, Enum, ForeignKey,
                        ForeignKeyConstraint, Index, Integer, Numeric, String, Text, Time,
                        UniqueConstraint, func)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import CHAR, TIMESTAMP

from .extensions import db

BigId = BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql").with_variant(Integer, "sqlite")
UInt = Integer().with_variant(mysql.INTEGER(unsigned=True), "mysql")
UTinyInt = Integer().with_variant(mysql.TINYINT(unsigned=True), "mysql")
Amount = Numeric(12, 3)
Sha256 = CHAR(64)
AsciiHash = CHAR(64).with_variant(mysql.CHAR(64, charset="ascii", collation="ascii_bin"), "mysql")


def updated_at_column(column_type=None):
    return mapped_column(column_type or DateTime, nullable=False,
                         server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
                         server_onupdate=FetchedValue(), onupdate=func.now())


def YesNo():
    return Enum("yes", "no", name="yes_no", native_enum=True, create_constraint=False)


def _pk():
    return mapped_column(BigId, primary_key=True, autoincrement=True)

# --------------------------------------------------------------------------- organizations
class Employer(db.Model):
    __tablename__ = "employers"

    id: Mapped[int] = _pk()
    name: Mapped[str] = mapped_column(String(180), nullable=False, unique=True)
    address: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str | None] = mapped_column(String(30))
    country: Mapped[str] = mapped_column(String(100), nullable=False, default="Lithuania", server_default="Lithuania")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")


class Agency(db.Model):
    __tablename__ = "agencies"
    __table_args__ = (
        UniqueConstraint("id", "employer_id", name="uq_agencies_id_employer"),
        Index("idx_agencies_employer", "employer_id"),
    )

    id: Mapped[int] = _pk()
    employer_id: Mapped[int] = mapped_column(BigId, ForeignKey("employers.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")

    employer: Mapped[Employer] = relationship()


class Client(db.Model):
    __tablename__ = "clients"
    __table_args__ = (
        ForeignKeyConstraint(["agency_id", "employer_id"], ["agencies.id", "agencies.employer_id"],
                             name="fk_clients_agency_employer"),
        Index("idx_clients_agency", "agency_id"),
        Index("idx_clients_employer", "employer_id"),
    )

    id: Mapped[int] = _pk()
    employer_id: Mapped[int] = mapped_column(BigId, ForeignKey("employers.id"), nullable=False)
    agency_id: Mapped[int | None] = mapped_column(BigId)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")

    employer: Mapped[Employer] = relationship(foreign_keys=[employer_id])
    agency: Mapped["Agency | None"] = relationship(primaryjoin="Client.agency_id == Agency.id",
                                                   foreign_keys=[agency_id], viewonly=True)
    end_clients: Mapped[list["EndClient"]] = relationship(back_populates="client")


class EndClient(db.Model):
    __tablename__ = "end_clients"
    __table_args__ = (Index("idx_end_clients_client", "client_id"),)

    id: Mapped[int] = _pk()
    client_id: Mapped[int] = mapped_column(BigId, ForeignKey("clients.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    kvk: Mapped[str | None] = mapped_column(String(50))
    btw: Mapped[str | None] = mapped_column(String(50))
    is_same_as_client: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")

    client: Mapped[Client] = relationship(back_populates="end_clients")


class Employee(db.Model):
    __tablename__ = "employees"

    id: Mapped[int] = _pk()
    employee_code: Mapped[str] = mapped_column(String(55), nullable=False, unique=True)
    employer_id: Mapped[int] = mapped_column(BigId, ForeignKey("employers.id"), nullable=False)
    first_name: Mapped[str] = mapped_column(String(120), nullable=False)
    last_name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = updated_at_column()

    employer: Mapped[Employer] = relationship()

    @property
    def full_name(self):
        return f"{self.first_name or ''} {self.last_name or ''}".strip()


# --------------------------------------------------------------------------- users & access
INTERNAL_ROLES = ("admin", "personalas", "kam")
EXTERNAL_ROLES = ("agentura", "klientas", "darbuotojas")


class User(UserMixin, db.Model):
    __tablename__ = "users"
    __table_args__ = (Index("idx_user_role", "role"),)

    id: Mapped[int] = _pk()
    full_name: Mapped[str] = mapped_column(String(180), nullable=False)
    email: Mapped[str] = mapped_column(String(190), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    session_version: Mapped[int] = mapped_column(UInt, nullable=False, default=0, server_default="0")
    role: Mapped[str] = mapped_column(
        Enum("personalas", "kam", "agentura", "klientas", "darbuotojas", "admin", name="user_role",
             create_constraint=False), nullable=False)
    gate: Mapped[str | None] = mapped_column(String(8), Computed(
        "CASE WHEN role IN ('admin','personalas','kam') THEN 'internal' ELSE 'external' END", persisted=True))
    employee_id: Mapped[int | None] = mapped_column(BigId, ForeignKey("employees.id"))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    failed_login_attempts: Mapped[int] = mapped_column(UTinyInt, nullable=False, default=0, server_default="0")
    locked_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[int | None] = mapped_column(BigId, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    employee: Mapped["Employee | None"] = relationship()
    scopes: Mapped[list["UserScope"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    section_permissions: Mapped[list["UserSectionPermission"]] = relationship(
        back_populates="user", cascade="all, delete-orphan")

    def get_id(self):
        return f"{self.id}:{self.session_version}"

    @property
    def is_active(self):
        return bool(self.active) and not bool(self.is_locked)

    @property
    def is_internal(self):
        return self.role in INTERNAL_ROLES


class UserSectionPermission(db.Model):
    __tablename__ = "user_section_permissions"

    user_id: Mapped[int] = mapped_column(BigId, ForeignKey("users.id", ondelete="CASCADE",
                                                           name="fk_section_permissions_user"), primary_key=True)
    section: Mapped[str] = mapped_column(String(32), primary_key=True)
    allow_view: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    allow_create: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    allow_edit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    allow_delete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")

    user: Mapped[User] = relationship(back_populates="section_permissions")


class UserScope(db.Model):
    __tablename__ = "user_scopes"
    __table_args__ = (Index("idx_scope_user", "user_id"),)

    id: Mapped[int] = _pk()
    user_id: Mapped[int] = mapped_column(BigId, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    employer_id: Mapped[int | None] = mapped_column(BigId, ForeignKey("employers.id"))
    agency_id: Mapped[int | None] = mapped_column(BigId, ForeignKey("agencies.id"))
    client_id: Mapped[int | None] = mapped_column(BigId, ForeignKey("clients.id"))

    user: Mapped[User] = relationship(back_populates="scopes")
    employer: Mapped["Employer | None"] = relationship()
    agency: Mapped["Agency | None"] = relationship()
    client: Mapped["Client | None"] = relationship()


# --------------------------------------------------------------------------- confirmations
CONFIRMATION_STATUSES = ("draft", "pending", "changes_required", "approved", "transferred")


class Confirmation(db.Model):
    __tablename__ = "confirmations"
    __table_args__ = (
        Index("idx_confirmation_status", "status"),
        Index("idx_confirmation_employee", "employee_id"),
        Index("idx_confirmation_scope", "agency_id", "client_id"),
        Index("idx_confirmation_updated", "updated_at"),
    )

    # record context
    id: Mapped[int] = _pk()
    reference_code: Mapped[str | None] = mapped_column(String(40), unique=True)
    previous_id: Mapped[int | None] = mapped_column(BigId, ForeignKey("confirmations.id"))
    employee_id: Mapped[int] = mapped_column(BigId, ForeignKey("employees.id"), nullable=False)
    employer_id: Mapped[int] = mapped_column(BigId, ForeignKey("employers.id"), nullable=False)
    agency_id: Mapped[int | None] = mapped_column(BigId, ForeignKey("agencies.id"))
    client_id: Mapped[int] = mapped_column(BigId, ForeignKey("clients.id"), nullable=False)
    end_client_id: Mapped[int] = mapped_column(BigId, ForeignKey("end_clients.id"), nullable=False)
    created_by: Mapped[int] = mapped_column(BigId, ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(Enum(*CONFIRMATION_STATUSES, name="confirmation_status",
                                             create_constraint=False),
                                        nullable=False, default="draft", server_default="draft")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    approved_by: Mapped[int | None] = mapped_column(BigId, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = updated_at_column()
    end_client_kvk: Mapped[str | None] = mapped_column(String(50))
    end_client_btw: Mapped[str | None] = mapped_column(String(50))

    # employee
    first_name: Mapped[str | None] = mapped_column(String(255))
    last_name: Mapped[str | None] = mapped_column(String(255))
    birth_date: Mapped[date | None] = mapped_column(Date)
    birth_place: Mapped[str | None] = mapped_column(String(255))
    residential_street: Mapped[str | None] = mapped_column(String(255))
    residential_city: Mapped[str | None] = mapped_column(String(255))
    residential_postal_code: Mapped[str | None] = mapped_column(String(255))
    residential_country: Mapped[str | None] = mapped_column(String(255))
    nl_housing_street: Mapped[str | None] = mapped_column(String(255))
    nl_housing_city: Mapped[str | None] = mapped_column(String(255))
    nl_housing_postal_code: Mapped[str | None] = mapped_column(String(255))
    nl_registered: Mapped[str | None] = mapped_column(YesNo())
    bsn: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(255))
    iban: Mapped[str | None] = mapped_column(String(255))
    bank_name: Mapped[str | None] = mapped_column(String(255))
    bank_swift: Mapped[str | None] = mapped_column(String(255))
    doc_id_copy: Mapped[str | None] = mapped_column(YesNo(), default="yes", server_default="yes")
    doc_medical: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    doc_lb: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    doc_vca: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    required_documents_notes: Mapped[str | None] = mapped_column(String(255))

    # assignment
    work_address: Mapped[str | None] = mapped_column(String(255))
    work_city: Mapped[str | None] = mapped_column(String(255))
    work_postal_code: Mapped[str | None] = mapped_column(String(255))
    work_country: Mapped[str | None] = mapped_column(String(255))
    client_contact_name: Mapped[str | None] = mapped_column(String(255))
    client_contact_email: Mapped[str | None] = mapped_column(String(255))
    client_contact_phone: Mapped[str | None] = mapped_column(String(255))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    date_of_issue: Mapped[date | None] = mapped_column(Date)
    workday_from: Mapped[str | None] = mapped_column(String(30))
    workday_to: Mapped[str | None] = mapped_column(String(30))
    worktime_start: Mapped[time | None] = mapped_column(Time)
    worktime_end: Mapped[time | None] = mapped_column(Time)
    hours_week: Mapped[Decimal | None] = mapped_column(Amount)
    cla: Mapped[str | None] = mapped_column(String(255))
    position: Mapped[str | None] = mapped_column(String(255))
    position_original: Mapped[str | None] = mapped_column(String(255))
    salary_group: Mapped[str | None] = mapped_column(String(255))
    assignment_experience: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    experience_months_12: Mapped[Decimal | None] = mapped_column(Amount)
    remuneration_basis: Mapped[str | None] = mapped_column(String(255))

    # pay
    gross_hourly_salary: Mapped[Decimal | None] = mapped_column(Amount)
    net_hourly_salary: Mapped[Decimal | None] = mapped_column(Amount)
    time_reduction: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    time_reduction_percent: Mapped[Decimal | None] = mapped_column(Amount)
    payment_period: Mapped[str | None] = mapped_column(String(30))
    overtime_allowance: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    irregular_allowance: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    shift_allowance: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    bad_conditions_allowance: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    one_off_payment: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    year_end_bonus: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    travel_costs: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    travel_cost_amount: Mapped[Decimal | None] = mapped_column(Amount)
    travel_cost_unit: Mapped[str | None] = mapped_column(String(30))
    travel_time: Mapped[str | None] = mapped_column(YesNo(), default="no", server_default="no")
    travel_time_amount: Mapped[Decimal | None] = mapped_column(Amount)
    travel_time_unit: Mapped[str | None] = mapped_column(String(30))
    other_fee_1: Mapped[str | None] = mapped_column(String(255))
    other_fee_1_amount: Mapped[Decimal | None] = mapped_column(Amount)
    other_fee_2: Mapped[str | None] = mapped_column(String(255))
    other_fee_2_amount: Mapped[Decimal | None] = mapped_column(Amount)
    holiday_days: Mapped[Decimal | None] = mapped_column(Amount, default=Decimal("25"), server_default="25")
    holiday_allowance_percent: Mapped[Decimal | None] = mapped_column(Amount, default=Decimal("8.33"), server_default="8.33")
    public_holiday_terms: Mapped[str | None] = mapped_column(Text)
    safety_information: Mapped[str | None] = mapped_column(Text)
    agency_notes: Mapped[str | None] = mapped_column(Text)

    employee: Mapped[Employee] = relationship()
    employer: Mapped[Employer] = relationship()
    agency: Mapped["Agency | None"] = relationship()
    client: Mapped[Client] = relationship()
    end_client: Mapped[EndClient] = relationship()
    previous: Mapped["Confirmation | None"] = relationship(remote_side=[id])
    creator: Mapped[User] = relationship(foreign_keys=[created_by])
    approver: Mapped["User | None"] = relationship(foreign_keys=[approved_by])
    attachments: Mapped[list["ConfirmationAttachment"]] = relationship(
        back_populates="confirmation", order_by="ConfirmationAttachment.id")
    corrections: Mapped[list["CorrectionRequest"]] = relationship(
        back_populates="confirmation", order_by="CorrectionRequest.id")

    def as_dict(self):
        return {column.key: getattr(self, column.key) for column in self.__mapper__.column_attrs}

class CorrectionRequest(db.Model):
    __tablename__ = "correction_requests"
    __table_args__ = (Index("idx_correction_confirmation", "confirmation_id"),)

    id: Mapped[int] = _pk()
    confirmation_id: Mapped[int] = mapped_column(BigId, ForeignKey("confirmations.id"), nullable=False)
    field_name: Mapped[str] = mapped_column(String(90), nullable=False)
    reviewer_id: Mapped[int] = mapped_column(BigId, ForeignKey("users.id"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)

    confirmation: Mapped[Confirmation] = relationship(back_populates="corrections")
    reviewer: Mapped[User] = relationship()

class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("idx_audit_confirmation", "confirmation_id"),
        Index("idx_audit_time", "created_at"),
    )

    id: Mapped[int] = _pk()
    confirmation_id: Mapped[int | None] = mapped_column(BigId, ForeignKey("confirmations.id"))
    actor_user_id: Mapped[int | None] = mapped_column(BigId, ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(80), nullable=False)

    meta: Mapped[dict | None] = mapped_column("metadata", JSON)
    ip_address: Mapped[str | None] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    actor: Mapped["User | None"] = relationship()
    confirmation: Mapped["Confirmation | None"] = relationship()

class Document(db.Model):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("confirmation_id", "version_number", "document_type",
                                       name="unique_document_version"),)

    id: Mapped[int] = _pk()
    confirmation_id: Mapped[int] = mapped_column(BigId, ForeignKey("confirmations.id"), nullable=False)
    version_number: Mapped[int] = mapped_column(UInt, nullable=False, default=1, server_default="1")
    document_type: Mapped[str] = mapped_column(Enum("html", "pdf", name="document_type", create_constraint=False),
                                               nullable=False)
    protected_path: Mapped[str] = mapped_column(String(255), nullable=False)
    sha256: Mapped[str] = mapped_column(Sha256, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    confirmation: Mapped[Confirmation] = relationship()

class ConfirmationAttachment(db.Model):
    __tablename__ = "confirmation_attachments"
    __table_args__ = (
        UniqueConstraint("confirmation_id", "stored_name", name="uq_confirmation_attachment_stored_name"),
        Index("idx_confirmation_attachments_confirmation", "confirmation_id"),
    )

    id: Mapped[int] = _pk()
    confirmation_id: Mapped[int] = mapped_column(BigId, ForeignKey("confirmations.id", ondelete="CASCADE"),
                                                 nullable=False)
    filename: Mapped[str] = mapped_column(String(180), nullable=False)
    document_type: Mapped[str] = mapped_column(
        Enum("supporting", "employee_id", name="attachment_type", create_constraint=False),
        nullable=False, default="supporting", server_default="supporting")
    stored_name: Mapped[str] = mapped_column(String(80), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(UInt, nullable=False)
    uploaded_by: Mapped[int] = mapped_column(BigId, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    confirmation: Mapped[Confirmation] = relationship(back_populates="attachments")
    uploader: Mapped[User] = relationship()

class AssignmentHistory(db.Model):
    __tablename__ = "assignment_history"
    __table_args__ = (Index("idx_history_employee", "employee_id"),)

    id: Mapped[int] = _pk()
    employee_id: Mapped[int] = mapped_column(BigId, ForeignKey("employees.id"), nullable=False)
    confirmation_id: Mapped[int] = mapped_column(BigId, ForeignKey("confirmations.id"), nullable=False, unique=True)
    client_id: Mapped[int] = mapped_column(BigId, ForeignKey("clients.id"), nullable=False)
    end_client_id: Mapped[int] = mapped_column(BigId, ForeignKey("end_clients.id"), nullable=False)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    activated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    employee: Mapped[Employee] = relationship()
    confirmation: Mapped[Confirmation] = relationship()
    client: Mapped[Client] = relationship()
    end_client: Mapped[EndClient] = relationship()

class IntegrationOutbox(db.Model):
    __tablename__ = "integration_outbox"
    __table_args__ = (Index("idx_outbox_state", "state", "destination"),)

    id: Mapped[int] = _pk()
    confirmation_id: Mapped[int] = mapped_column(BigId, ForeignKey("confirmations.id"), nullable=False)
    destination: Mapped[str] = mapped_column(Enum("headcount", "file_server", name="outbox_destination",
                                                  create_constraint=False), nullable=False)
    state: Mapped[str] = mapped_column(Enum("pending", "complete", "failed", name="outbox_state",
                                            create_constraint=False),
                                       nullable=False, default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(UInt, nullable=False, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = updated_at_column()


# --------------------------------------------------------------------------- settings
PROFESSION_TRANSLATIONS = ("bulgarian", "german", "spanish", "croatian", "hungarian", "latvian",
                           "polish", "portuguese", "romanian", "slovak")

class Profession(db.Model):
    __tablename__ = "professions"
    id: Mapped[int] = _pk()
    english_name: Mapped[str] = mapped_column(String(180), nullable=False, unique=True)
    bulgarian: Mapped[str | None] = mapped_column(String(180))
    german: Mapped[str | None] = mapped_column(String(180))
    spanish: Mapped[str | None] = mapped_column(String(180))
    croatian: Mapped[str | None] = mapped_column(String(180))
    hungarian: Mapped[str | None] = mapped_column(String(180))
    latvian: Mapped[str | None] = mapped_column(String(180))
    polish: Mapped[str | None] = mapped_column(String(180))
    portuguese: Mapped[str | None] = mapped_column(String(180))
    romanian: Mapped[str | None] = mapped_column(String(180))
    slovak: Mapped[str | None] = mapped_column(String(180))
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = updated_at_column(TIMESTAMP)

class Cla(db.Model):
    __tablename__ = "clas"

    id: Mapped[int] = _pk()
    name: Mapped[str] = mapped_column(String(180), nullable=False, unique=True)
    cla_number: Mapped[str | None] = mapped_column(String(80))
    gross_min: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    gross_max: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    net_min: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    net_max: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    version: Mapped[int] = mapped_column(UInt, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = updated_at_column()

    rules: Mapped[list["ClaRule"]] = relationship(back_populates="cla", cascade="all, delete-orphan",
                                                  order_by="(ClaRule.position, ClaRule.id)")

class ClaRule(db.Model):
    __tablename__ = "cla_rules"
    __table_args__ = (Index("idx_cla_rules_order", "cla_id", "position", "id"),)

    id: Mapped[int] = _pk()
    cla_id: Mapped[int] = mapped_column(BigId, ForeignKey("clas.id", ondelete="CASCADE", name="fk_cla_rules_cla"),
                                        nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    percentage: Mapped[Decimal] = mapped_column(Numeric(8, 3), nullable=False)
    position: Mapped[int] = mapped_column(UInt, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = updated_at_column()

    cla: Mapped[Cla] = relationship(back_populates="rules")

# --------------------------------------------------------------------------- password reset
class PasswordResetToken(db.Model):
    __tablename__ = "password_reset_tokens"
    __table_args__ = (
        Index("idx_password_reset_user", "user_id"),
        Index("idx_password_reset_expiry", "expires_at"),
    )

    id: Mapped[int] = _pk()
    user_id: Mapped[int] = mapped_column(BigId, ForeignKey("users.id", ondelete="CASCADE",
                                                           name="fk_password_reset_user"), nullable=False)
    portal: Mapped[str] = mapped_column(Enum("internal", "external", name="reset_portal", create_constraint=False),
                                        nullable=False)
    token_hash: Mapped[str] = mapped_column(AsciiHash, nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    user: Mapped[User] = relationship()

class PasswordResetRateLimit(db.Model):
    __tablename__ = "password_reset_rate_limits"
    __table_args__ = (Index("idx_password_reset_rate_time", "updated_at"),)
    scope_key: Mapped[str] = mapped_column(AsciiHash, primary_key=True)
    attempt_count: Mapped[int] = mapped_column(UInt, nullable=False, default=0, server_default="0")
    window_started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()
