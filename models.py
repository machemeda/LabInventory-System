
from database import db
from datetime import datetime, date


# ==========================================================
# LABORATORY MODEL
# ==========================================================

class Laboratory(db.Model):
    __tablename__ = "laboratories"

    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(
        db.String(150),
        unique=True,
        nullable=False
    )

    description = db.Column(db.Text)

    equipment = db.relationship(
        "Equipment",
        backref="laboratory",
        lazy=True
    )

    components = db.relationship(
        "Component",
        backref="laboratory",
        lazy=True
    )


# ==========================================================
# SUPPLIER MODEL
# ==========================================================

class Supplier(db.Model):
    __tablename__ = "suppliers"

    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(
        db.String(150),
        nullable=False
    )

    phone = db.Column(db.String(30))
    email = db.Column(db.String(120))
    address = db.Column(db.Text)

    equipment = db.relationship(
        "Equipment",
        backref="supplier",
        lazy=True
    )


# ==========================================================
# USER MODEL
# ==========================================================

class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)

    username = db.Column(
        db.String(80),
        unique=True,
        nullable=False
    )

    email = db.Column(
        db.String(150),
        unique=True,
        nullable=True
    )

    password_hash = db.Column(
        db.String(255),
        nullable=False
    )

    role = db.Column(
        db.String(30),
        nullable=False,
        default="Standard User"
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    borrowings = db.relationship(
        "Borrowing",
        backref="user",
        lazy=True
    )


# ==========================================================
# EQUIPMENT MODEL
# ==========================================================

class Equipment(db.Model):
    __tablename__ = "equipment"

    id = db.Column(db.Integer, primary_key=True)

    equipment_code = db.Column(
        db.String(50),
        unique=True,
        nullable=False
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    category = db.Column(db.String(100))
    brand = db.Column(db.String(100))
    model = db.Column(db.String(100))
    serial_number = db.Column(db.String(100))

    quantity = db.Column(
        db.Integer,
        default=1,
        nullable=False
    )

    available_quantity = db.Column(
        db.Integer,
        default=1,
        nullable=False
    )

    # Number of damaged units
    damaged_quantity = db.Column(
        db.Integer,
        default=0,
        nullable=False
    )

    condition = db.Column(
        db.String(50),
        default="Good"
    )

    status = db.Column(
        db.String(50),
        default="Available"
    )

    qr_code = db.Column(db.String(255))

    laboratory_id = db.Column(
        db.Integer,
        db.ForeignKey("laboratories.id")
    )

    supplier_id = db.Column(
        db.Integer,
        db.ForeignKey("suppliers.id")
    )

    borrowings = db.relationship(
        "Borrowing",
        backref="equipment",
        lazy=True
    )

    maintenance_records = db.relationship(
        "Maintenance",
        backref="equipment",
        lazy=True
    )


# ==========================================================
# COMPONENT MODEL
# ==========================================================

class Component(db.Model):
    __tablename__ = "components"

    id = db.Column(db.Integer, primary_key=True)

    component_code = db.Column(
        db.String(50),
        unique=True,
        nullable=False
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    category = db.Column(db.String(100))
    value = db.Column(db.String(100))

    quantity = db.Column(
        db.Integer,
        default=0,
        nullable=False
    )

    minimum_stock = db.Column(
        db.Integer,
        default=5,
        nullable=False
    )

    laboratory_id = db.Column(
        db.Integer,
        db.ForeignKey("laboratories.id")
    )


# ==========================================================
# STOCK TRANSACTION MODEL
# ==========================================================

class StockTransaction(db.Model):
    __tablename__ = "stock_transactions"

    id = db.Column(db.Integer, primary_key=True)

    item_type = db.Column(
        db.String(30),
        nullable=False
    )

    item_id = db.Column(
        db.Integer,
        nullable=False
    )

    transaction_type = db.Column(
        db.String(30),
        nullable=False
    )

    quantity = db.Column(
        db.Integer,
        nullable=False
    )

    notes = db.Column(db.Text)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )


# ==========================================================
# BORROWING MODEL
# ==========================================================

class Borrowing(db.Model):
    __tablename__ = "borrowings"

    id = db.Column(db.Integer, primary_key=True)

    equipment_id = db.Column(
        db.Integer,
        db.ForeignKey("equipment.id"),
        nullable=False
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    borrower_name = db.Column(
        db.String(150),
        nullable=False
    )

    quantity = db.Column(
        db.Integer,
        default=1
    )

    issue_date = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    expected_return = db.Column(db.DateTime)
    actual_return = db.Column(db.DateTime)

    status = db.Column(
        db.String(30),
        default="Borrowed"
    )


# ==========================================================
# MAINTENANCE MODEL
# ==========================================================

class Maintenance(db.Model):
    __tablename__ = "maintenance"

    id = db.Column(db.Integer, primary_key=True)

    equipment_id = db.Column(
        db.Integer,
        db.ForeignKey("equipment.id"),
        nullable=False
    )

    maintenance_type = db.Column(db.String(100))
    description = db.Column(db.Text)

    maintenance_date = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    cost = db.Column(
        db.Float,
        default=0
    )

    status = db.Column(
        db.String(50),
        default="Pending"
    )


# ==========================================================
# QR CODE SCANNING HISTORY / AUDIT LOG
# ==========================================================

class QRScanLog(db.Model):
    __tablename__ = "qr_scan_logs"

    id = db.Column(db.Integer, primary_key=True)

    equipment_id = db.Column(
        db.Integer,
        db.ForeignKey("equipment.id"),
        nullable=True
    )

    equipment_code = db.Column(db.String(50))
    equipment_name = db.Column(db.String(150))

    scanned_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    verification_result = db.Column(
        db.String(30),
        nullable=False
    )

    scan_method = db.Column(
        db.String(30),
        nullable=False
    )

    message = db.Column(db.Text)

    equipment = db.relationship(
        "Equipment",
        backref=db.backref(
            "qr_scan_logs",
            lazy=True
        )
    )


# ==========================================================
# USER REQUEST MODEL
# Users request equipment and components from the Store Keeper
# ==========================================================

class UserRequest(db.Model):
    __tablename__ = "user_requests"

    id = db.Column(db.Integer, primary_key=True)

    # User who submitted the request
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    # Equipment or component
    item_type = db.Column(
        db.String(30),
        nullable=False
    )

    # ID of the equipment or component
    item_id = db.Column(
        db.Integer,
        nullable=False
    )

    quantity = db.Column(
        db.Integer,
        nullable=False
    )

    purpose = db.Column(db.Text)

    # Date the user expects to return the requested item
    expected_return = db.Column(
        db.Date,
        nullable=True
    )

    # Request workflow status
    # Pending Admin
    # Pending Store Keeper Final Approval
    # Approved
    # Rejected
    # Partially Received
    # Received
    # Fulfilled
    status = db.Column(
        db.String(50),
        default="Pending Admin",
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    # Store Keeper who reviewed the User request
    storekeeper_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    reviewed_at = db.Column(db.DateTime)

    rejection_reason = db.Column(db.Text)

    # Connected Store Keeper request sent to Admin
    store_request = db.relationship(
        "StoreKeeperRequest",
        back_populates="user_request",
        uselist=False,
        lazy=True
    )


# ==========================================================
# STORE KEEPER REQUEST MODEL
# Store Keeper requests equipment/components from Admin
# ==========================================================

class StoreKeeperRequest(db.Model):
    __tablename__ = "storekeeper_requests"

    id = db.Column(db.Integer, primary_key=True)

    received_quantity = db.Column(
        db.Integer,
        default=0,
        nullable=False
    )

    # Original User request
    user_request_id = db.Column(
        db.Integer,
        db.ForeignKey("user_requests.id"),
        nullable=False,
        unique=True
    )

    # Optional: Store Keeper who originally submitted the request.
    # New requests are submitted directly by Users.
    requested_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    # Equipment or component
    item_type = db.Column(
        db.String(30),
        nullable=False
    )

    item_id = db.Column(
        db.Integer,
        nullable=False
    )

    requested_quantity = db.Column(
        db.Integer,
        nullable=False
    )

    # Date the user expects to return the requested item
    expected_return = db.Column(
        db.Date,
        nullable=True
    )

    approved_quantity = db.Column(
        db.Integer,
        default=0,
        nullable=False
    )

    # Request workflow status
    # Pending Admin
    # Approved
    # Rejected
    # Received
    status = db.Column(
        db.String(50),
        default="Pending Admin",
        nullable=False
    )

    admin_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    admin_notes = db.Column(db.Text)

    # Admin's first decision: Approved or Rejected
    admin_decision = db.Column(
        db.String(20),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    reviewed_at = db.Column(db.DateTime)

    received_at = db.Column(db.DateTime)

    # Connection to original User request
    user_request = db.relationship(
        "UserRequest",
        back_populates="store_request"
    )
