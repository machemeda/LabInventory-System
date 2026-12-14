
from flask import (
    Flask,
    jsonify,
    render_template,
    request,
    redirect,
    url_for,
    flash
)

from sqlalchemy import func, or_, text
from datetime import datetime

from config import Config
from database import db

from models import (
    Laboratory,
    Equipment,
    Component,
    Borrowing,
    Maintenance,
    Supplier,
    StockTransaction
)


app = Flask(__name__)
app.config.from_object(Config)

db.init_app(app)


# =========================================================
# 1. DASHBOARD
# =========================================================

@app.route("/")
def home():

    total_equipment = (
        db.session.query(
            func.coalesce(func.sum(Equipment.quantity), 0)
        ).scalar()
    )

    available_equipment = (
        db.session.query(
            func.coalesce(func.sum(Equipment.available_quantity), 0)
        ).scalar()
    )

    borrowed_equipment = (
        db.session.query(
            func.coalesce(func.sum(Borrowing.quantity), 0)
        )
        .filter(Borrowing.status == "Borrowed")
        .scalar()
    )

    damaged_equipment = (
        db.session.query(
            func.coalesce(func.sum(Equipment.quantity), 0)
        )
        .filter(
            or_(
                func.lower(Equipment.condition) == "damaged",
                func.lower(Equipment.status) == "damaged"
            )
        )
        .scalar()
    )

    total_components = (
        db.session.query(
            func.coalesce(func.sum(Component.quantity), 0)
        ).scalar()
    )

    low_stock_components = (
        Component.query
        .filter(Component.quantity <= Component.minimum_stock)
        .count()
    )

    total_laboratories = Laboratory.query.count()

    laboratories = (
        Laboratory.query
        .order_by(Laboratory.name)
        .all()
    )

    recent_equipment = (
        Equipment.query
        .order_by(Equipment.id.desc())
        .limit(5)
        .all()
    )

    return render_template(
        "dashboard.html",
        total_equipment=total_equipment,
        available_equipment=available_equipment,
        borrowed_equipment=borrowed_equipment,
        damaged_equipment=damaged_equipment,
        total_components=total_components,
        low_stock_components=low_stock_components,
        total_laboratories=total_laboratories,
        laboratories=laboratories,
        recent_equipment=recent_equipment
    )


# =========================================================
# 2. DATABASE CONNECTION STATUS
# =========================================================

@app.route("/database-status")
def database_status():

    try:
        db.session.execute(text("SELECT 1"))

        return jsonify({
            "status": "success",
            "message": "MariaDB connected successfully"
        })

    except Exception as error:
        db.session.rollback()
        app.logger.exception("Database connection error")

        return jsonify({
            "status": "error",
            "message": str(error)
        }), 500


# =========================================================
# 3. EQUIPMENT LIST, SEARCH AND FILTERS
# =========================================================

@app.route("/equipment", methods=["GET"])
def equipment_list():

    search_query = request.args.get("search", "").strip()
    selected_category = request.args.get("category", "").strip()
    selected_condition = request.args.get("condition", "").strip()

    # Support both parameter names used by existing templates.
    selected_laboratory = request.args.get(
        "laboratory_id",
        request.args.get("laboratory", "")
    ).strip()

    query = Equipment.query

    if search_query:
        search_pattern = f"%{search_query}%"

        query = query.filter(
            or_(
                Equipment.equipment_code.ilike(search_pattern),
                Equipment.name.ilike(search_pattern)
            )
        )

    if selected_category:
        query = query.filter(
            Equipment.category == selected_category
        )

    if selected_condition:
        query = query.filter(
            Equipment.condition == selected_condition
        )

    if selected_laboratory:
        try:
            laboratory_id = int(selected_laboratory)

            query = query.filter(
                Equipment.laboratory_id == laboratory_id
            )

        except ValueError:
            selected_laboratory = ""

    equipment_items = (
        query
        .order_by(Equipment.id.desc())
        .all()
    )

    categories = (
        db.session.query(Equipment.category)
        .filter(
            Equipment.category.isnot(None),
            Equipment.category != ""
        )
        .distinct()
        .order_by(Equipment.category)
        .all()
    )

    categories = [row[0] for row in categories]

    conditions = (
        db.session.query(Equipment.condition)
        .filter(
            Equipment.condition.isnot(None),
            Equipment.condition != ""
        )
        .distinct()
        .order_by(Equipment.condition)
        .all()
    )

    conditions = [row[0] for row in conditions]

    laboratories = (
        Laboratory.query
        .order_by(Laboratory.name)
        .all()
    )

    # Create a supplier ID-to-name lookup for the equipment table.
    suppliers = Supplier.query.all()

    supplier_names = {
        supplier.id: supplier.name
        for supplier in suppliers
    }

    return render_template(
        "equipment.html",
        equipment_items=equipment_items,
        categories=categories,
        conditions=conditions,
        laboratories=laboratories,
        supplier_names=supplier_names,
        search_query=search_query,
        selected_category=selected_category,
        selected_condition=selected_condition,
        selected_laboratory=selected_laboratory
    )


# =========================================================
# 4. VIEW EQUIPMENT DETAILS
# =========================================================

@app.route("/equipment/details/<int:equipment_id>")
def equipment_details(equipment_id):

    equipment = db.session.get(Equipment, equipment_id)

    if equipment is None:
        flash("Equipment record not found.", "error")
        return redirect(url_for("equipment_list"))

    supplier = None

    if equipment.supplier_id:
        supplier = db.session.get(
            Supplier,
            equipment.supplier_id
        )

    return render_template(
        "equipment_details.html",
        equipment=equipment,
        supplier=supplier
    )


# =========================================================
# 5. REGISTER NEW EQUIPMENT
# =========================================================

@app.route("/equipment/add", methods=["GET", "POST"])
def add_equipment():

    laboratories = (
        Laboratory.query
        .order_by(Laboratory.name)
        .all()
    )

    suppliers = (
        Supplier.query
        .order_by(Supplier.name)
        .all()
    )

    if request.method == "POST":

        equipment_code = request.form.get(
            "equipment_code", ""
        ).strip()

        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        brand = request.form.get("brand", "").strip()
        model = request.form.get("model", "").strip()
        serial_number = request.form.get("serial_number", "").strip()

        quantity_text = request.form.get(
            "quantity", "1"
        ).strip()

        condition = request.form.get(
            "condition", "Good"
        ).strip()

        laboratory_id_text = request.form.get(
            "laboratory_id", ""
        ).strip()

        supplier_id_text = request.form.get(
            "supplier_id", ""
        ).strip()

        if not equipment_code or not name:
            flash(
                "Equipment code and name are required.",
                "error"
            )

            return render_template(
                "equipment_form.html",
                laboratories=laboratories,
                suppliers=suppliers
            )

        existing_equipment = Equipment.query.filter_by(
            equipment_code=equipment_code
        ).first()

        if existing_equipment:
            flash(
                "This equipment code already exists.",
                "error"
            )

            return render_template(
                "equipment_form.html",
                laboratories=laboratories,
                suppliers=suppliers
            )

        try:
            quantity = int(quantity_text)
            laboratory_id = int(laboratory_id_text)

            if quantity < 1:
                raise ValueError

        except (ValueError, TypeError):
            flash(
                "Enter a valid quantity and select a laboratory.",
                "error"
            )

            return render_template(
                "equipment_form.html",
                laboratories=laboratories,
                suppliers=suppliers
            )

        laboratory = db.session.get(
            Laboratory,
            laboratory_id
        )

        if laboratory is None:
            flash(
                "Please select a valid laboratory.",
                "error"
            )

            return render_template(
                "equipment_form.html",
                laboratories=laboratories,
                suppliers=suppliers
            )

        # Supplier assignment is optional.
        supplier_id = None

        if supplier_id_text:

            try:
                supplier_id = int(supplier_id_text)

            except ValueError:
                flash(
                    "Please select a valid supplier.",
                    "error"
                )

                return render_template(
                    "equipment_form.html",
                    laboratories=laboratories,
                    suppliers=suppliers
                )

            selected_supplier = db.session.get(
                Supplier,
                supplier_id
            )

            if selected_supplier is None:
                flash(
                    "The selected supplier does not exist.",
                    "error"
                )

                return render_template(
                    "equipment_form.html",
                    laboratories=laboratories,
                    suppliers=suppliers
                )

        new_equipment = Equipment(
            equipment_code=equipment_code,
            name=name,
            category=category or None,
            brand=brand or None,
            model=model or None,
            serial_number=serial_number or None,
            quantity=quantity,
            available_quantity=quantity,
            condition=condition,
            status="Available",
            laboratory_id=laboratory_id,
            supplier_id=supplier_id
        )

        try:
            db.session.add(new_equipment)
            db.session.commit()

            flash(
                "Equipment registered successfully.",
                "success"
            )

            return redirect(url_for("equipment_list"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error registering equipment")

            flash(
                "An error occurred while registering equipment.",
                "error"
            )

    return render_template(
        "equipment_form.html",
        laboratories=laboratories,
        suppliers=suppliers
    )


# =========================================================
# 6. EDIT EQUIPMENT
# =========================================================

@app.route(
    "/equipment/edit/<int:equipment_id>",
    methods=["GET", "POST"]
)
def edit_equipment(equipment_id):

    equipment = db.session.get(
        Equipment,
        equipment_id
    )

    if equipment is None:
        flash("Equipment record not found.", "error")
        return redirect(url_for("equipment_list"))

    laboratories = (
        Laboratory.query
        .order_by(Laboratory.name)
        .all()
    )

    suppliers = (
        Supplier.query
        .order_by(Supplier.name)
        .all()
    )

    if request.method == "POST":

        equipment_code = request.form.get(
            "equipment_code", ""
        ).strip()

        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        brand = request.form.get("brand", "").strip()
        model = request.form.get("model", "").strip()
        serial_number = request.form.get("serial_number", "").strip()

        condition = request.form.get(
            "condition", "Good"
        ).strip()

        laboratory_id_text = request.form.get(
            "laboratory_id", ""
        ).strip()

        quantity_text = request.form.get(
            "quantity", ""
        ).strip()

        supplier_id_text = request.form.get(
            "supplier_id", ""
        ).strip()

        if not equipment_code or not name:
            flash(
                "Equipment code and name are required.",
                "error"
            )

            return redirect(
                url_for(
                    "edit_equipment",
                    equipment_id=equipment.id
                )
            )

        duplicate = Equipment.query.filter(
            Equipment.equipment_code == equipment_code,
            Equipment.id != equipment.id
        ).first()

        if duplicate:
            flash(
                "That equipment code is already used.",
                "error"
            )

            return redirect(
                url_for(
                    "edit_equipment",
                    equipment_id=equipment.id
                )
            )

        try:
            new_quantity = int(quantity_text)
            laboratory_id = int(laboratory_id_text)

            if new_quantity < 1:
                raise ValueError

        except (ValueError, TypeError):
            flash(
                "Enter a valid quantity and select a laboratory.",
                "error"
            )

            return redirect(
                url_for(
                    "edit_equipment",
                    equipment_id=equipment.id
                )
            )

        laboratory = db.session.get(
            Laboratory,
            laboratory_id
        )

        if laboratory is None:
            flash(
                "Please select a valid laboratory.",
                "error"
            )

            return redirect(
                url_for(
                    "edit_equipment",
                    equipment_id=equipment.id
                )
            )

        # Supplier assignment is optional.
        supplier_id = None

        if supplier_id_text:

            try:
                supplier_id = int(supplier_id_text)

            except ValueError:
                flash(
                    "Please select a valid supplier.",
                    "error"
                )

                return redirect(
                    url_for(
                        "edit_equipment",
                        equipment_id=equipment.id
                    )
                )

            selected_supplier = db.session.get(
                Supplier,
                supplier_id
            )

            if selected_supplier is None:
                flash(
                    "The selected supplier does not exist.",
                    "error"
                )

                return redirect(
                    url_for(
                        "edit_equipment",
                        equipment_id=equipment.id
                    )
                )

        borrowed_quantity = (
            db.session.query(
                func.coalesce(
                    func.sum(Borrowing.quantity),
                    0
                )
            )
            .filter(
                Borrowing.equipment_id == equipment.id,
                Borrowing.status == "Borrowed"
            )
            .scalar()
        )

        if new_quantity < borrowed_quantity:
            flash(
                f"You cannot set quantity below {borrowed_quantity}, "
                "because those units are currently borrowed.",
                "error"
            )

            return redirect(
                url_for(
                    "edit_equipment",
                    equipment_id=equipment.id
                )
            )

        equipment.equipment_code = equipment_code
        equipment.name = name
        equipment.category = category or None
        equipment.brand = brand or None
        equipment.model = model or None
        equipment.serial_number = serial_number or None

        equipment.quantity = new_quantity
        equipment.available_quantity = (
            new_quantity - borrowed_quantity
        )

        equipment.condition = condition
        equipment.laboratory_id = laboratory_id
        equipment.supplier_id = supplier_id

        if condition.lower() == "damaged":
            equipment.status = "Damaged"

        elif equipment.available_quantity > 0:
            equipment.status = "Available"

        else:
            equipment.status = "Borrowed"

        try:
            db.session.commit()

            flash(
                "Equipment updated successfully.",
                "success"
            )

            return redirect(url_for("equipment_list"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error updating equipment")

            flash(
                "An error occurred while updating equipment.",
                "error"
            )

    return render_template(
        "equipment_edit.html",
        equipment=equipment,
        laboratories=laboratories,
        suppliers=suppliers
    )


# =========================================================
# 7. DELETE EQUIPMENT
# =========================================================

@app.route(
    "/equipment/delete/<int:equipment_id>",
    methods=["POST"]
)
def delete_equipment(equipment_id):

    equipment = db.session.get(
        Equipment,
        equipment_id
    )

    if equipment is None:
        flash(
            "Equipment record not found.",
            "error"
        )

        return redirect(url_for("equipment_list"))

    borrowing_history = Borrowing.query.filter_by(
        equipment_id=equipment_id
    ).first()

    maintenance_history = Maintenance.query.filter_by(
        equipment_id=equipment_id
    ).first()

    if borrowing_history or maintenance_history:
        flash(
            "Cannot delete this equipment because it has "
            "borrowing or maintenance history.",
            "error"
        )

        return redirect(url_for("equipment_list"))

    try:
        db.session.delete(equipment)
        db.session.commit()

        flash(
            "Equipment deleted successfully.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Error deleting equipment")

        flash(
            "An error occurred while deleting equipment.",
            "error"
        )

    return redirect(url_for("equipment_list"))


# =========================================================
# 8. COMPONENTS LIST, SEARCH AND FILTERS
# =========================================================

@app.route("/components", methods=["GET"])
def component_list():

    search_query = request.args.get("search", "").strip()
    selected_category = request.args.get("category", "").strip()
    selected_laboratory = request.args.get("laboratory", "").strip()
    low_stock_only = request.args.get("low_stock", "").strip()

    query = Component.query

    if search_query:
        search_pattern = f"%{search_query}%"

        query = query.filter(
            or_(
                Component.component_code.ilike(search_pattern),
                Component.name.ilike(search_pattern)
            )
        )

    if selected_category:
        query = query.filter(
            Component.category == selected_category
        )

    if selected_laboratory:
        try:
            laboratory_id = int(selected_laboratory)

            query = query.filter(
                Component.laboratory_id == laboratory_id
            )

        except ValueError:
            selected_laboratory = ""

    if low_stock_only == "yes":
        query = query.filter(
            Component.quantity <= Component.minimum_stock
        )

    components = query.order_by(Component.name).all()

    categories = (
        db.session.query(Component.category)
        .filter(
            Component.category.isnot(None),
            Component.category != ""
        )
        .distinct()
        .order_by(Component.category)
        .all()
    )

    categories = [row[0] for row in categories]

    laboratories = (
        Laboratory.query
        .order_by(Laboratory.name)
        .all()
    )

    return render_template(
        "components.html",
        components=components,
        categories=categories,
        laboratories=laboratories,
        search_query=search_query,
        selected_category=selected_category,
        selected_laboratory=selected_laboratory,
        low_stock_only=low_stock_only
    )


# =========================================================
# 9. ADD NEW COMPONENT
# =========================================================

@app.route("/components/add", methods=["GET", "POST"])
def add_component():

    laboratories = (
        Laboratory.query
        .order_by(Laboratory.name)
        .all()
    )

    if request.method == "POST":

        component_code = request.form.get(
            "component_code", ""
        ).strip()

        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        value = request.form.get("value", "").strip()

        try:
            quantity = int(request.form.get("quantity", 0))
            minimum_stock = int(
                request.form.get("minimum_stock", 5)
            )

            laboratory_id_text = request.form.get(
                "laboratory_id", ""
            ).strip()

            laboratory_id = (
                int(laboratory_id_text)
                if laboratory_id_text
                else None
            )

        except ValueError:
            flash(
                "Please enter valid numeric values.",
                "error"
            )

            return render_template(
                "component_form.html",
                laboratories=laboratories
            )

        if not component_code or not name:
            flash(
                "Component code and name are required.",
                "error"
            )

        elif quantity < 0 or minimum_stock < 0:
            flash(
                "Quantity and minimum stock cannot be negative.",
                "error"
            )

        elif Component.query.filter_by(
            component_code=component_code
        ).first():
            flash(
                "This component code already exists.",
                "error"
            )

        elif laboratory_id and not db.session.get(
            Laboratory,
            laboratory_id
        ):
            flash(
                "Please select a valid laboratory.",
                "error"
            )

        else:
            try:
                component = Component(
                    component_code=component_code,
                    name=name,
                    category=category or None,
                    value=value or None,
                    quantity=quantity,
                    minimum_stock=minimum_stock,
                    laboratory_id=laboratory_id
                )

                db.session.add(component)
                db.session.commit()

                flash(
                    "Component registered successfully!",
                    "success"
                )

                return redirect(url_for("component_list"))

            except Exception:
                db.session.rollback()
                app.logger.exception(
                    "Error registering component"
                )

                flash(
                    "An error occurred while registering the component.",
                    "error"
                )

    return render_template(
        "component_form.html",
        laboratories=laboratories
    )


# =========================================================
# 10. EDIT COMPONENT
# =========================================================

@app.route(
    "/components/edit/<int:component_id>",
    methods=["GET", "POST"]
)
def edit_component(component_id):

    component = db.session.get(
        Component,
        component_id
    )

    if component is None:
        flash("Component record not found.", "error")
        return redirect(url_for("component_list"))

    laboratories = (
        Laboratory.query
        .order_by(Laboratory.name)
        .all()
    )

    if request.method == "POST":

        component_code = request.form.get(
            "component_code", ""
        ).strip()

        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        value = request.form.get("value", "").strip()

        try:
            quantity = int(request.form.get("quantity", 0))
            minimum_stock = int(
                request.form.get("minimum_stock", 5)
            )

            laboratory_id_text = request.form.get(
                "laboratory_id", ""
            ).strip()

            laboratory_id = (
                int(laboratory_id_text)
                if laboratory_id_text
                else None
            )

        except ValueError:
            flash(
                "Please enter valid numeric values.",
                "error"
            )

            return render_template(
                "component_edit.html",
                component=component,
                laboratories=laboratories
            )

        duplicate = Component.query.filter(
            Component.component_code == component_code,
            Component.id != component_id
        ).first()

        if not component_code or not name:
            flash(
                "Component code and name are required.",
                "error"
            )

        elif quantity < 0 or minimum_stock < 0:
            flash(
                "Quantity and minimum stock cannot be negative.",
                "error"
            )

        elif duplicate:
            flash(
                "Another component already uses this code.",
                "error"
            )

        elif laboratory_id and not db.session.get(
            Laboratory,
            laboratory_id
        ):
            flash(
                "Please select a valid laboratory.",
                "error"
            )

        else:
            try:
                component.component_code = component_code
                component.name = name
                component.category = category or None
                component.value = value or None
                component.quantity = quantity
                component.minimum_stock = minimum_stock
                component.laboratory_id = laboratory_id

                db.session.commit()

                flash(
                    "Component updated successfully!",
                    "success"
                )

                return redirect(url_for("component_list"))

            except Exception:
                db.session.rollback()
                app.logger.exception(
                    "Error updating component"
                )

                flash(
                    "An error occurred while updating the component.",
                    "error"
                )

    return render_template(
        "component_edit.html",
        component=component,
        laboratories=laboratories
    )


# =========================================================
# 11. DELETE COMPONENT
# =========================================================

@app.route(
    "/components/delete/<int:component_id>",
    methods=["POST"]
)
def delete_component(component_id):

    component = db.session.get(
        Component,
        component_id
    )

    if component is None:
        flash(
            "Component record not found.",
            "error"
        )

        return redirect(url_for("component_list"))

    transaction_history = StockTransaction.query.filter_by(
        item_type="Component",
        item_id=component_id
    ).first()

    if transaction_history:
        flash(
            "Cannot delete this component because it has "
            "stock transaction history.",
            "error"
        )

        return redirect(url_for("component_list"))

    try:
        db.session.delete(component)
        db.session.commit()

        flash(
            "Component deleted successfully.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Error deleting component")

        flash(
            "An error occurred while deleting the component.",
            "error"
        )

    return redirect(url_for("component_list"))


# =========================================================
# 12. STOCK MANAGEMENT DASHBOARD
# =========================================================

@app.route("/stock", methods=["GET"])
def stock_management():

    search_query = request.args.get("search", "").strip()
    low_stock_only = request.args.get("low_stock", "").strip()

    query = Component.query

    if search_query:
        search_pattern = f"%{search_query}%"

        query = query.filter(
            or_(
                Component.component_code.ilike(search_pattern),
                Component.name.ilike(search_pattern)
            )
        )

    if low_stock_only == "yes":
        query = query.filter(
            Component.quantity <= Component.minimum_stock
        )

    components = query.order_by(Component.name).all()

    total_components = Component.query.count()

    low_stock_count = Component.query.filter(
        Component.quantity <= Component.minimum_stock
    ).count()

    recent_transactions = (
        StockTransaction.query
        .order_by(StockTransaction.id.desc())
        .limit(20)
        .all()
    )

    component_lookup = {
        component.id: component
        for component in Component.query.all()
    }

    return render_template(
        "stock.html",
        components=components,
        total_components=total_components,
        low_stock_count=low_stock_count,
        recent_transactions=recent_transactions,
        component_lookup=component_lookup,
        search_query=search_query,
        low_stock_only=low_stock_only
    )


# =========================================================
# 13. STOCK TRANSACTION
# =========================================================

@app.route(
    "/stock/transaction/<int:component_id>",
    methods=["GET", "POST"]
)
def stock_transaction(component_id):

    component = db.session.get(
        Component,
        component_id
    )

    if component is None:
        flash("Component record not found.", "error")
        return redirect(url_for("stock_management"))

    if request.method == "POST":

        transaction_type = request.form.get(
            "transaction_type", ""
        ).strip()

        notes = request.form.get("notes", "").strip()

        try:
            entered_quantity = int(
                request.form.get("quantity", "")
            )

            if entered_quantity < 0:
                raise ValueError

        except (ValueError, TypeError):
            flash(
                "Please enter a valid non-negative quantity.",
                "error"
            )

            return render_template(
                "stock_transaction.html",
                component=component
            )

        allowed_types = [
            "Stock In",
            "Stock Out",
            "Adjustment"
        ]

        if transaction_type not in allowed_types:
            flash(
                "Please select a valid transaction type.",
                "error"
            )

            return render_template(
                "stock_transaction.html",
                component=component
            )

        old_quantity = component.quantity or 0

        if transaction_type == "Stock In":

            if entered_quantity <= 0:
                flash(
                    "Stock In quantity must be greater than zero.",
                    "error"
                )

                return render_template(
                    "stock_transaction.html",
                    component=component
                )

            component.quantity = old_quantity + entered_quantity
            recorded_quantity = entered_quantity

        elif transaction_type == "Stock Out":

            if entered_quantity <= 0:
                flash(
                    "Stock Out quantity must be greater than zero.",
                    "error"
                )

                return render_template(
                    "stock_transaction.html",
                    component=component
                )

            if entered_quantity > old_quantity:
                flash(
                    f"Insufficient stock. Only {old_quantity} units are available.",
                    "error"
                )

                return render_template(
                    "stock_transaction.html",
                    component=component
                )

            component.quantity = old_quantity - entered_quantity
            recorded_quantity = entered_quantity

        else:
            component.quantity = entered_quantity
            recorded_quantity = entered_quantity - old_quantity

        transaction = StockTransaction(
            item_type="Component",
            item_id=component.id,
            transaction_type=transaction_type,
            quantity=recorded_quantity,
            notes=notes or None
        )

        try:
            db.session.add(transaction)
            db.session.commit()

            flash(
                f"{transaction_type} recorded successfully. "
                f"New stock quantity: {component.quantity}.",
                "success"
            )

            return redirect(url_for("stock_management"))

        except Exception:
            db.session.rollback()
            app.logger.exception(
                "Error recording stock transaction"
            )

            flash(
                "An error occurred while recording the stock transaction.",
                "error"
            )

    return render_template(
        "stock_transaction.html",
        component=component
    )


# =========================================================
# 14. STOCK TRANSACTION HISTORY
# =========================================================

@app.route("/stock/history", methods=["GET"])
def stock_history():

    transactions = (
        StockTransaction.query
        .order_by(StockTransaction.id.desc())
        .all()
    )

    component_lookup = {
        component.id: component
        for component in Component.query.all()
    }

    return render_template(
        "stock_history.html",
        transactions=transactions,
        component_lookup=component_lookup
    )


# =========================================================
# 15. BORROWING MANAGEMENT - LIST AND SEARCH
# =========================================================

@app.route("/borrowings", methods=["GET"])
def borrowing_list():

    search_query = request.args.get("search", "").strip()
    selected_status = request.args.get("status", "").strip()

    query = Borrowing.query

    if search_query:

        matching_equipment_ids = [
            item.id
            for item in Equipment.query.filter(
                or_(
                    Equipment.name.ilike(f"%{search_query}%"),
                    Equipment.equipment_code.ilike(f"%{search_query}%")
                )
            ).all()
        ]

        query = query.filter(
            or_(
                Borrowing.borrower_name.ilike(f"%{search_query}%"),
                Borrowing.equipment_id.in_(matching_equipment_ids)
            )
        )

    if selected_status in ["Borrowed", "Returned"]:
        query = query.filter(
            Borrowing.status == selected_status
        )

    borrowings = (
        query
        .order_by(Borrowing.issue_date.desc())
        .all()
    )

    equipment_lookup = {
        item.id: item
        for item in Equipment.query.all()
    }

    total_borrowed = Borrowing.query.filter_by(
        status="Borrowed"
    ).count()

    total_returned = Borrowing.query.filter_by(
        status="Returned"
    ).count()

    return render_template(
        "borrowings.html",
        borrowings=borrowings,
        equipment_lookup=equipment_lookup,
        total_borrowed=total_borrowed,
        total_returned=total_returned,
        search_query=search_query,
        selected_status=selected_status,
        current_time=datetime.now()
    )


# =========================================================
# 16. ISSUE EQUIPMENT
# =========================================================

@app.route("/borrowings/add", methods=["GET", "POST"])
def add_borrowing():

    equipment_items = (
        Equipment.query
        .filter(
            Equipment.available_quantity > 0,
            func.lower(Equipment.condition) != "damaged",
            func.lower(Equipment.status) != "damaged"
        )
        .order_by(Equipment.name)
        .all()
    )

    if request.method == "POST":

        borrower_name = request.form.get(
            "borrower_name", ""
        ).strip()

        equipment_id_text = request.form.get(
            "equipment_id", ""
        ).strip()

        quantity_text = request.form.get(
            "quantity", ""
        ).strip()

        expected_return_text = request.form.get(
            "expected_return", ""
        ).strip()

        if not borrower_name:
            flash(
                "Borrower name is required.",
                "error"
            )

            return render_template(
                "borrowing_form.html",
                equipment_items=equipment_items
            )

        try:
            equipment_id = int(equipment_id_text)
            quantity = int(quantity_text)

            if quantity < 1:
                raise ValueError

        except (ValueError, TypeError):
            flash(
                "Select valid equipment and enter a quantity greater than zero.",
                "error"
            )

            return render_template(
                "borrowing_form.html",
                equipment_items=equipment_items
            )

        expected_return = None

        if expected_return_text:
            try:
                expected_return = datetime.strptime(
                    expected_return_text,
                    "%Y-%m-%d"
                )

            except ValueError:
                flash(
                    "Please enter a valid expected return date.",
                    "error"
                )

                return render_template(
                    "borrowing_form.html",
                    equipment_items=equipment_items
                )

            if expected_return.date() < datetime.now().date():
                flash(
                    "Expected return date cannot be in the past.",
                    "error"
                )

                return render_template(
                    "borrowing_form.html",
                    equipment_items=equipment_items
                )

        equipment = (
            Equipment.query
            .filter_by(id=equipment_id)
            .with_for_update()
            .first()
        )

        if equipment is None:
            flash(
                "Selected equipment was not found.",
                "error"
            )

            return redirect(url_for("add_borrowing"))

        if (
            (equipment.condition or "").lower() == "damaged"
            or (equipment.status or "").lower() == "damaged"
        ):
            flash(
                "Damaged equipment cannot be borrowed.",
                "error"
            )

            return redirect(url_for("add_borrowing"))

        if quantity > (equipment.available_quantity or 0):
            flash(
                f"Only {equipment.available_quantity} units are available.",
                "error"
            )

            return redirect(url_for("add_borrowing"))

        try:
            borrowing = Borrowing(
                equipment_id=equipment.id,
                borrower_name=borrower_name,
                quantity=quantity,
                issue_date=datetime.now(),
                expected_return=expected_return,
                status="Borrowed"
            )

            equipment.available_quantity -= quantity

            if equipment.available_quantity == 0:
                equipment.status = "Borrowed"
            else:
                equipment.status = "Available"

            db.session.add(borrowing)
            db.session.commit()

            flash(
                "Equipment issued successfully!",
                "success"
            )

            return redirect(url_for("borrowing_list"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error issuing equipment")

            flash(
                "An error occurred while issuing equipment.",
                "error"
            )

    return render_template(
        "borrowing_form.html",
        equipment_items=equipment_items
    )


# =========================================================
# 17. RETURN BORROWED EQUIPMENT
# =========================================================

@app.route(
    "/borrowings/return/<int:borrowing_id>",
    methods=["POST"]
)
def return_borrowing(borrowing_id):

    borrowing = (
        Borrowing.query
        .filter_by(id=borrowing_id)
        .with_for_update()
        .first()
    )

    if borrowing is None:
        flash(
            "Borrowing record not found.",
            "error"
        )

        return redirect(url_for("borrowing_list"))

    if borrowing.status != "Borrowed":
        flash(
            "This equipment has already been returned.",
            "error"
        )

        return redirect(url_for("borrowing_list"))

    equipment = (
        Equipment.query
        .filter_by(id=borrowing.equipment_id)
        .with_for_update()
        .first()
    )

    if equipment is None:
        flash(
            "The associated equipment record was not found.",
            "error"
        )

        return redirect(url_for("borrowing_list"))

    try:
        equipment.available_quantity = (
            (equipment.available_quantity or 0)
            + borrowing.quantity
        )

        if equipment.available_quantity > equipment.quantity:
            raise ValueError(
                "Returned quantity exceeds total equipment quantity."
            )

        borrowing.actual_return = datetime.now()
        borrowing.status = "Returned"

        if (equipment.condition or "").lower() == "damaged":
            equipment.status = "Damaged"

        elif equipment.available_quantity > 0:
            equipment.status = "Available"

        else:
            equipment.status = "Borrowed"

        db.session.commit()

        flash(
            "Equipment returned successfully!",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Error returning equipment")

        flash(
            "An error occurred while returning equipment.",
            "error"
        )

    return redirect(url_for("borrowing_list"))


# =========================================================
# 18. MAINTENANCE MANAGEMENT - LIST, SEARCH AND FILTER
# =========================================================

@app.route("/maintenance", methods=["GET"])
def maintenance_list():

    search = request.args.get("search", "").strip()
    selected_status = request.args.get("status", "").strip()

    query = db.session.query(
        Maintenance,
        Equipment
    ).join(
        Equipment,
        Maintenance.equipment_id == Equipment.id
    )

    if search:
        search_pattern = f"%{search}%"

        query = query.filter(
            or_(
                Equipment.name.ilike(search_pattern),
                Equipment.equipment_code.ilike(search_pattern),
                Maintenance.description.ilike(search_pattern),
                Maintenance.maintenance_type.ilike(search_pattern)
            )
        )

    allowed_statuses = [
        "Pending",
        "In Progress",
        "Completed"
    ]

    if selected_status in allowed_statuses:
        query = query.filter(
            Maintenance.status == selected_status
        )
    else:
        selected_status = ""

    records = (
        query
        .order_by(Maintenance.maintenance_date.desc())
        .all()
    )

    total_records = Maintenance.query.count()

    pending_count = Maintenance.query.filter_by(
        status="Pending"
    ).count()

    in_progress_count = Maintenance.query.filter_by(
        status="In Progress"
    ).count()

    completed_count = Maintenance.query.filter_by(
        status="Completed"
    ).count()

    return render_template(
        "maintenance.html",
        records=records,
        search=search,
        selected_status=selected_status,
        total_records=total_records,
        pending_count=pending_count,
        in_progress_count=in_progress_count,
        completed_count=completed_count
    )


# =========================================================
# 19. ADD MAINTENANCE RECORD
# =========================================================

@app.route("/maintenance/add", methods=["GET", "POST"])
def add_maintenance():

    equipment_list = (
        Equipment.query
        .order_by(Equipment.name)
        .all()
    )

    if request.method == "POST":

        equipment_id_text = request.form.get(
            "equipment_id", ""
        ).strip()

        maintenance_type = request.form.get(
            "maintenance_type", ""
        ).strip()

        description = request.form.get(
            "description", ""
        ).strip()

        maintenance_date_text = request.form.get(
            "maintenance_date", ""
        ).strip()

        cost_text = request.form.get(
            "cost", "0"
        ).strip()

        status = request.form.get(
            "status", "Pending"
        ).strip()

        try:
            equipment_id = int(equipment_id_text)

        except (ValueError, TypeError):
            flash(
                "Please select valid equipment.",
                "error"
            )

            return render_template(
                "maintenance_form.html",
                maintenance=None,
                equipment_list=equipment_list
            )

        equipment = db.session.get(
            Equipment,
            equipment_id
        )

        if equipment is None:
            flash(
                "Selected equipment was not found.",
                "error"
            )

            return render_template(
                "maintenance_form.html",
                maintenance=None,
                equipment_list=equipment_list
            )

        if not maintenance_type:
            flash(
                "Maintenance type is required.",
                "error"
            )

            return render_template(
                "maintenance_form.html",
                maintenance=None,
                equipment_list=equipment_list
            )

        try:
            parsed_date = (
                datetime.strptime(
                    maintenance_date_text,
                    "%Y-%m-%d"
                )
                if maintenance_date_text
                else datetime.now()
            )

        except ValueError:
            flash(
                "Please enter a valid maintenance date.",
                "error"
            )

            return render_template(
                "maintenance_form.html",
                maintenance=None,
                equipment_list=equipment_list
            )

        try:
            cost = float(cost_text)

            if cost < 0:
                raise ValueError

        except (ValueError, TypeError):
            flash(
                "Please enter a valid non-negative maintenance cost.",
                "error"
            )

            return render_template(
                "maintenance_form.html",
                maintenance=None,
                equipment_list=equipment_list
            )

        allowed_statuses = [
            "Pending",
            "In Progress",
            "Completed"
        ]

        if status not in allowed_statuses:
            flash(
                "Please select a valid maintenance status.",
                "error"
            )

            return render_template(
                "maintenance_form.html",
                maintenance=None,
                equipment_list=equipment_list
            )

        new_maintenance = Maintenance(
            equipment_id=equipment.id,
            maintenance_type=maintenance_type,
            description=description or None,
            maintenance_date=parsed_date,
            cost=cost,
            status=status
        )

        try:
            db.session.add(new_maintenance)
            db.session.commit()

            flash(
                "Maintenance record registered successfully.",
                "success"
            )

            return redirect(url_for("maintenance_list"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error registering maintenance")

            flash(
                "An error occurred while registering maintenance.",
                "error"
            )

    return render_template(
        "maintenance_form.html",
        maintenance=None,
        equipment_list=equipment_list
    )


# =========================================================
# 20. EDIT MAINTENANCE RECORD
# =========================================================

@app.route(
    "/maintenance/edit/<int:maintenance_id>",
    methods=["GET", "POST"]
)
def edit_maintenance(maintenance_id):

    maintenance = db.session.get(
        Maintenance,
        maintenance_id
    )

    if maintenance is None:
        flash(
            "Maintenance record not found.",
            "error"
        )

        return redirect(url_for("maintenance_list"))

    equipment_list = (
        Equipment.query
        .order_by(Equipment.name)
        .all()
    )

    if request.method == "POST":

        equipment_id_text = request.form.get(
            "equipment_id", ""
        ).strip()

        maintenance_type = request.form.get(
            "maintenance_type", ""
        ).strip()

        description = request.form.get(
            "description", ""
        ).strip()

        maintenance_date_text = request.form.get(
            "maintenance_date", ""
        ).strip()

        cost_text = request.form.get(
            "cost", "0"
        ).strip()

        status = request.form.get(
            "status", "Pending"
        ).strip()

        try:
            equipment_id = int(equipment_id_text)

        except (ValueError, TypeError):
            flash(
                "Please select valid equipment.",
                "error"
            )

            return render_template(
                "maintenance_edit.html",
                maintenance=maintenance,
                equipment_list=equipment_list
            )

        equipment = db.session.get(
            Equipment,
            equipment_id
        )

        if equipment is None or not maintenance_type:
            flash(
                "Please select valid equipment and maintenance type.",
                "error"
            )

            return render_template(
                "maintenance_edit.html",
                maintenance=maintenance,
                equipment_list=equipment_list
            )

        try:
            parsed_date = (
                datetime.strptime(
                    maintenance_date_text,
                    "%Y-%m-%d"
                )
                if maintenance_date_text
                else maintenance.maintenance_date
            )

        except ValueError:
            flash(
                "Please enter a valid maintenance date.",
                "error"
            )

            return render_template(
                "maintenance_edit.html",
                maintenance=maintenance,
                equipment_list=equipment_list
            )

        try:
            cost = float(cost_text)

            if cost < 0:
                raise ValueError

        except (ValueError, TypeError):
            flash(
                "Please enter a valid non-negative maintenance cost.",
                "error"
            )

            return render_template(
                "maintenance_edit.html",
                maintenance=maintenance,
                equipment_list=equipment_list
            )

        allowed_statuses = [
            "Pending",
            "In Progress",
            "Completed"
        ]

        if status not in allowed_statuses:
            flash(
                "Please select a valid maintenance status.",
                "error"
            )

            return render_template(
                "maintenance_edit.html",
                maintenance=maintenance,
                equipment_list=equipment_list
            )

        maintenance.equipment_id = equipment.id
        maintenance.maintenance_type = maintenance_type
        maintenance.description = description or None
        maintenance.maintenance_date = parsed_date
        maintenance.cost = cost
        maintenance.status = status

        try:
            db.session.commit()

            flash(
                "Maintenance record updated successfully.",
                "success"
            )

            return redirect(url_for("maintenance_list"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error updating maintenance")

            flash(
                "An error occurred while updating maintenance.",
                "error"
            )

    return render_template(
        "maintenance_edit.html",
        maintenance=maintenance,
        equipment_list=equipment_list
    )


# =========================================================
# 21. DELETE MAINTENANCE RECORD
# =========================================================

@app.route(
    "/maintenance/delete/<int:maintenance_id>",
    methods=["POST"]
)
def delete_maintenance(maintenance_id):

    maintenance = db.session.get(
        Maintenance,
        maintenance_id
    )

    if maintenance is None:
        flash(
            "Maintenance record not found.",
            "error"
        )

        return redirect(url_for("maintenance_list"))

    try:
        db.session.delete(maintenance)
        db.session.commit()

        flash(
            "Maintenance record deleted successfully.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Error deleting maintenance")

        flash(
            "An error occurred while deleting maintenance.",
            "error"
        )

    return redirect(url_for("maintenance_list"))


# =========================================================
# 22. LABORATORIES MANAGEMENT - LIST AND SEARCH
# =========================================================

@app.route("/laboratories", methods=["GET"])
def laboratory_list():

    search_query = request.args.get(
        "search", ""
    ).strip()

    query = Laboratory.query

    if search_query:
        query = query.filter(
            Laboratory.name.ilike(f"%{search_query}%")
        )

    laboratories = (
        query
        .order_by(Laboratory.name.asc())
        .all()
    )

    total_laboratories = Laboratory.query.count()
    total_equipment = Equipment.query.count()
    total_components = Component.query.count()

    return render_template(
        "laboratories.html",
        laboratories=laboratories,
        total_laboratories=total_laboratories,
        total_equipment=total_equipment,
        total_components=total_components,
        search_query=search_query
    )


# =========================================================
# 23. ADD NEW LABORATORY
# =========================================================

@app.route(
    "/laboratories/add",
    methods=["GET", "POST"]
)
def add_laboratory():

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        description = request.form.get(
            "description", ""
        ).strip()

        if not name:
            flash(
                "Laboratory name is required.",
                "error"
            )

            return render_template("laboratory_form.html")

        existing_laboratory = Laboratory.query.filter(
            func.lower(Laboratory.name) == name.lower()
        ).first()

        if existing_laboratory:
            flash(
                "A laboratory with this name already exists.",
                "error"
            )

            return render_template("laboratory_form.html")

        try:
            laboratory = Laboratory(
                name=name,
                description=description or None
            )

            db.session.add(laboratory)
            db.session.commit()

            flash(
                "Laboratory registered successfully.",
                "success"
            )

            return redirect(url_for("laboratory_list"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error adding laboratory")

            flash(
                "Unable to register laboratory. Please try again.",
                "error"
            )

    return render_template("laboratory_form.html")


# =========================================================
# 24. EDIT LABORATORY
# =========================================================

@app.route(
    "/laboratories/edit/<int:laboratory_id>",
    methods=["GET", "POST"]
)
def edit_laboratory(laboratory_id):

    laboratory = db.session.get(
        Laboratory,
        laboratory_id
    )

    if laboratory is None:
        flash(
            "Laboratory not found.",
            "error"
        )

        return redirect(url_for("laboratory_list"))

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        description = request.form.get(
            "description", ""
        ).strip()

        if not name:
            flash(
                "Laboratory name is required.",
                "error"
            )

            return render_template(
                "laboratory_edit.html",
                laboratory=laboratory
            )

        existing_laboratory = Laboratory.query.filter(
            func.lower(Laboratory.name) == name.lower(),
            Laboratory.id != laboratory.id
        ).first()

        if existing_laboratory:
            flash(
                "Another laboratory already uses this name.",
                "error"
            )

            return render_template(
                "laboratory_edit.html",
                laboratory=laboratory
            )

        try:
            laboratory.name = name
            laboratory.description = description or None

            db.session.commit()

            flash(
                "Laboratory updated successfully.",
                "success"
            )

            return redirect(url_for("laboratory_list"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error updating laboratory")

            flash(
                "Unable to update laboratory. Please try again.",
                "error"
            )

    return render_template(
        "laboratory_edit.html",
        laboratory=laboratory
    )


# =========================================================
# 25. VIEW LABORATORY DETAILS
# =========================================================

@app.route("/laboratories/details/<int:laboratory_id>")
def laboratory_details(laboratory_id):

    laboratory = db.session.get(
        Laboratory,
        laboratory_id
    )

    if laboratory is None:
        flash(
            "Laboratory not found.",
            "error"
        )

        return redirect(url_for("laboratory_list"))

    equipment_items = (
        Equipment.query
        .filter_by(laboratory_id=laboratory.id)
        .order_by(Equipment.name.asc())
        .all()
    )

    component_items = (
        Component.query
        .filter_by(laboratory_id=laboratory.id)
        .order_by(Component.name.asc())
        .all()
    )

    total_equipment_quantity = sum(
        item.quantity or 0
        for item in equipment_items
    )

    total_component_quantity = sum(
        item.quantity or 0
        for item in component_items
    )

    return render_template(
        "laboratory_details.html",
        laboratory=laboratory,
        equipment_items=equipment_items,
        component_items=component_items,
        total_equipment_quantity=total_equipment_quantity,
        total_component_quantity=total_component_quantity
    )


# =========================================================
# 26. DELETE LABORATORY
# =========================================================

@app.route(
    "/laboratories/delete/<int:laboratory_id>",
    methods=["POST"]
)
def delete_laboratory(laboratory_id):

    laboratory = db.session.get(
        Laboratory,
        laboratory_id
    )

    if laboratory is None:
        flash(
            "Laboratory not found.",
            "error"
        )

        return redirect(url_for("laboratory_list"))

    if laboratory.equipment or laboratory.components:
        flash(
            "This laboratory cannot be deleted because equipment or "
            "components are assigned to it. Reassign them first.",
            "error"
        )

        return redirect(url_for("laboratory_list"))

    try:
        db.session.delete(laboratory)
        db.session.commit()

        flash(
            "Laboratory deleted successfully.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Error deleting laboratory")

        flash(
            "Unable to delete laboratory. Please try again.",
            "error"
        )

    return redirect(url_for("laboratory_list"))


# =========================================================
# 27. SUPPLIERS MANAGEMENT - LIST AND SEARCH
# =========================================================

@app.route("/suppliers")
def supplier_list():

    search_query = request.args.get(
        "search", ""
    ).strip()

    query = Supplier.query

    if search_query:
        search_pattern = f"%{search_query}%"

        query = query.filter(
            or_(
                Supplier.name.ilike(search_pattern),
                Supplier.phone.ilike(search_pattern),
                Supplier.email.ilike(search_pattern)
            )
        )

    suppliers = (
        query
        .order_by(Supplier.name.asc())
        .all()
    )

    # Calculate assigned equipment count for every supplier.
    for supplier in suppliers:
        supplier.equipment_count = Equipment.query.filter_by(
            supplier_id=supplier.id
        ).count()

    total_suppliers = Supplier.query.count()

    total_equipment = Equipment.query.filter(
        Equipment.supplier_id.isnot(None)
    ).count()

    return render_template(
        "suppliers.html",
        suppliers=suppliers,
        total_suppliers=total_suppliers,
        total_equipment=total_equipment,
        search_query=search_query
    )
    
# =========================================================
# VIEW SUPPLIER DETAILS
# =========================================================

@app.route("/suppliers/details/<int:supplier_id>")
def supplier_details(supplier_id):

    # Find supplier by ID
    supplier = db.session.get(
        Supplier,
        supplier_id
    )

    # Check whether supplier exists
    if supplier is None:

        flash(
            "Supplier not found.",
            "danger"
        )

        return redirect(
            url_for("supplier_list")
        )

    # Retrieve equipment assigned to this supplier
    equipment_items = (
        Equipment.query
        .filter_by(supplier_id=supplier.id)
        .order_by(Equipment.name.asc())
        .all()
    )

    # Calculate supplier equipment statistics
    total_equipment_count = len(equipment_items)

    total_equipment_quantity = sum(
        item.quantity or 0
        for item in equipment_items
    )

    total_available_quantity = sum(
        item.available_quantity or 0
        for item in equipment_items
    )

    # Display supplier details page
    return render_template(
        "supplier_details.html",
        supplier=supplier,
        equipment_items=equipment_items,
        total_equipment_count=total_equipment_count,
        total_equipment_quantity=total_equipment_quantity,
        total_available_quantity=total_available_quantity
    )



# =========================================================
# 28. ADD SUPPLIER
# =========================================================

@app.route("/suppliers/add", methods=["GET", "POST"])
def add_supplier():

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip()
        address = request.form.get("address", "").strip()

        if not name:
            flash(
                "Supplier name is required.",
                "danger"
            )

            return render_template("supplier_form.html")

        existing_supplier = Supplier.query.filter(
            func.lower(Supplier.name) == name.lower()
        ).first()

        if existing_supplier:
            flash(
                "A supplier with this name already exists.",
                "danger"
            )

            return render_template("supplier_form.html")

        try:
            supplier = Supplier(
                name=name,
                phone=phone or None,
                email=email or None,
                address=address or None
            )

            db.session.add(supplier)
            db.session.commit()

            flash(
                "Supplier added successfully.",
                "success"
            )

            return redirect(url_for("supplier_list"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error adding supplier")

            flash(
                "An error occurred while adding the supplier.",
                "danger"
            )

    return render_template("supplier_form.html")


# =========================================================
# 29. EDIT SUPPLIER
# =========================================================

@app.route(
    "/suppliers/edit/<int:supplier_id>",
    methods=["GET", "POST"]
)
def edit_supplier(supplier_id):

    supplier = db.session.get(
        Supplier,
        supplier_id
    )

    if supplier is None:
        flash(
            "Supplier not found.",
            "danger"
        )

        return redirect(url_for("supplier_list"))

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip()
        address = request.form.get("address", "").strip()

        if not name:
            flash(
                "Supplier name is required.",
                "danger"
            )

            return render_template(
                "supplier_edit.html",
                supplier=supplier
            )

        existing_supplier = Supplier.query.filter(
            func.lower(Supplier.name) == name.lower(),
            Supplier.id != supplier_id
        ).first()

        if existing_supplier:
            flash(
                "Another supplier already uses this name.",
                "danger"
            )

            return render_template(
                "supplier_edit.html",
                supplier=supplier
            )

        try:
            supplier.name = name
            supplier.phone = phone or None
            supplier.email = email or None
            supplier.address = address or None

            db.session.commit()

            flash(
                "Supplier updated successfully.",
                "success"
            )

            return redirect(url_for("supplier_list"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error updating supplier")

            flash(
                "An error occurred while updating the supplier.",
                "danger"
            )

    return render_template(
        "supplier_edit.html",
        supplier=supplier
    )


# =========================================================
# 30. DELETE SUPPLIER
# =========================================================

@app.route(
    "/suppliers/delete/<int:supplier_id>",
    methods=["POST"]
)
def delete_supplier(supplier_id):

    supplier = db.session.get(
        Supplier,
        supplier_id
    )

    if supplier is None:
        flash(
            "Supplier not found.",
            "danger"
        )

        return redirect(url_for("supplier_list"))

    assigned_equipment = Equipment.query.filter_by(
        supplier_id=supplier_id
    ).count()

    if assigned_equipment > 0:
        flash(
            "Cannot delete this supplier because equipment is assigned to it.",
            "danger"
        )

        return redirect(url_for("supplier_list"))

    try:
        db.session.delete(supplier)
        db.session.commit()

        flash(
            "Supplier deleted successfully.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Error deleting supplier")

        flash(
            "An error occurred while deleting the supplier.",
            "danger"
        )

    return redirect(url_for("supplier_list"))


# =========================================================
# 31. RUN APPLICATION
# =========================================================

if __name__ == "__main__":

    with app.app_context():
        db.create_all()

    app.run(debug=True)
