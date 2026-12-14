from database import db
from datetime import datetime


class Laboratory(db.Model):
    __tablename__ = "laboratories"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), unique=True, nullable=False)
    description = db.Column(db.Text)

    equipment = db.relationship("Equipment", backref="laboratory")
    components = db.relationship("Component", backref="laboratory")


class Supplier(db.Model):
    __tablename__ = "suppliers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(30))
    email = db.Column(db.String(120))
    address = db.Column(db.Text)


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(30), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Equipment(db.Model):
    __tablename__ = "equipment"

    id = db.Column(db.Integer, primary_key=True)
    equipment_code = db.Column(db.String(50), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(100))
    brand = db.Column(db.String(100))
    model = db.Column(db.String(100))
    serial_number = db.Column(db.String(100))
    quantity = db.Column(db.Integer, default=1)
    available_quantity = db.Column(db.Integer, default=1)
    condition = db.Column(db.String(50), default="Good")
    status = db.Column(db.String(50), default="Available")
    qr_code = db.Column(db.String(255))

    laboratory_id = db.Column(db.Integer, db.ForeignKey("laboratories.id"))
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"))


class Component(db.Model):
    __tablename__ = "components"

    id = db.Column(db.Integer, primary_key=True)
    component_code = db.Column(db.String(50), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(100))
    value = db.Column(db.String(100))
    quantity = db.Column(db.Integer, default=0)
    minimum_stock = db.Column(db.Integer, default=5)

    laboratory_id = db.Column(db.Integer, db.ForeignKey("laboratories.id"))


class StockTransaction(db.Model):
    __tablename__ = "stock_transactions"

    id = db.Column(db.Integer, primary_key=True)
    item_type = db.Column(db.String(30), nullable=False)
    item_id = db.Column(db.Integer, nullable=False)
    transaction_type = db.Column(db.String(30), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Borrowing(db.Model):
    __tablename__ = "borrowings"

    id = db.Column(db.Integer, primary_key=True)
    equipment_id = db.Column(db.Integer, db.ForeignKey("equipment.id"), nullable=False)
    borrower_name = db.Column(db.String(150), nullable=False)
    quantity = db.Column(db.Integer, default=1)
    issue_date = db.Column(db.DateTime, default=datetime.utcnow)
    expected_return = db.Column(db.DateTime)
    actual_return = db.Column(db.DateTime)
    status = db.Column(db.String(30), default="Borrowed")


class Maintenance(db.Model):
    __tablename__ = "maintenance"

    id = db.Column(db.Integer, primary_key=True)
    equipment_id = db.Column(db.Integer, db.ForeignKey("equipment.id"), nullable=False)
    maintenance_type = db.Column(db.String(100))
    description = db.Column(db.Text)
    maintenance_date = db.Column(db.DateTime, default=datetime.utcnow)
    cost = db.Column(db.Float, default=0)
    status = db.Column(db.String(50), default="Pending")
