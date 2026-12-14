import os
import qrcode
from flask import (
    Flask,
    jsonify,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    send_file,
    session,
    abort
)

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from urllib.parse import urlparse
import secrets
import smtplib
import hmac
import hashlib
from functools import wraps

from email.message import EmailMessage
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle
)

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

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
    StockTransaction,
    QRScanLog,
    User,
    UserRequest,
    StoreKeeperRequest
)


app = Flask(__name__)
@app.context_processor
def inject_current_user():
    user_id = session.get("user_id")

    current_user = (
        db.session.get(User, user_id)
        if user_id else None
    )

    return {
        "current_user": current_user
    }
app.config.from_object(Config)

if not app.config.get("SECRET_KEY"):
    raise RuntimeError(
        "SECRET_KEY is missing. Check your .env file."
    )

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax"
)

db.init_app(app)
# =========================================================
# PASSWORD RESET EMAIL CONFIGURATION
# =========================================================

def send_password_reset_email(user, reset_url):

    mail_username = app.config.get("MAIL_USERNAME")
    mail_password = app.config.get("MAIL_PASSWORD")

    if not mail_username or not mail_password:
        raise RuntimeError(
            "Gmail email configuration is missing."
        )

    message = EmailMessage()

    message["Subject"] = "Laboratory Inventory - Password Reset"
    message["From"] = mail_username
    message["To"] = user.email

    message.set_content(
        f"""
Hello {user.username},

We received a request to reset your Laboratory Inventory account password.

Use the link below to create a new password:

{reset_url}

This link expires in 30 minutes.

If you did not request a password reset, you can ignore this email.

For your security, do not share this link with anyone.

Laboratory Inventory Management System
"""
    )

    with smtplib.SMTP(
        app.config["MAIL_SERVER"],
        app.config["MAIL_PORT"],
        timeout=20
    ) as server:

        if app.config["MAIL_USE_TLS"]:
            server.starttls()

        server.login(
            mail_username,
            mail_password
        )

        server.send_message(message)
@app.context_processor
def inject_logged_in_user():
    user_id = session.get("user_id")

    current_user = None

    if user_id:
        current_user = db.session.get(User, user_id)

    return {"current_user": current_user}
# =========================================================
# AUTHENTICATION AND SESSION MANAGEMENT
# =========================================================

def generate_csrf_token():
    token = session.get("_csrf_token")

    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token

    return token


app.jinja_env.globals["csrf_token"] = generate_csrf_token


@app.before_request
def authentication_required():

    endpoint = request.endpoint

    # Allow login, initial admin setup and static files.
    if endpoint in {"static", "welcome", "login", "setup_admin", "register",
    "forgot_password",
    "reset_password"}:
        if (
            request.method == "POST"
            and endpoint in {"login", "setup_admin",  "register",
            "forgot_password",
            "reset_password"}
        ):
            submitted_token = request.form.get("csrf_token", "")
            stored_token = session.get("_csrf_token", "")

            if (
                not submitted_token
                or not stored_token
                or not secrets.compare_digest(
                    submitted_token,
                    stored_token
                )
            ):
                abort(400)

        return None

    # Protect logout against cross-site form submissions.
    if endpoint == "logout" and request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        stored_token = session.get("_csrf_token", "")

        if (
            not submitted_token
            or not stored_token
            or not secrets.compare_digest(
                submitted_token,
                stored_token
            )
        ):
            abort(400)

    # Require an initial administrator account.
    if User.query.first() is None:
        return redirect(url_for("setup_admin"))

    # Require login for all other application routes.
    user_id = session.get("user_id")

    if not user_id:
        return redirect(
            url_for("login", next=request.url)
        )

    current_user = db.session.get(User, user_id)

    if current_user is None:
        session.clear()

        return redirect(url_for("login"))

    return None

# ============================================================
# STORE KEEPER ACCESS RESTRICTIONS
# ============================================================


@app.before_request
def store_keeper_access_control():

    user_id = session.get("user_id")

    if not user_id:
        return None

    current_user = db.session.get(User, user_id)

    if current_user is None:
        return None

    user_role = (current_user.role or "").strip().lower()

    # Preserve all existing Admin and User access.
    if user_role in ["admin", "user"]:
        return None

    # Store Keeper: view-only access to these modules.
    store_keeper_allowed_routes = {
    "static",

    # Public welcome page and dashboard.
    "welcome",
    "home",

    # Equipment: view only.
    "equipment_list",
    "equipment_details",

    # Components: view only.
    "component_list",
    "component_details",

    # Laboratories: view only.
    "laboratory_list",
    "laboratory_details",

    # QR scanning.
    "qr_scanner",
    "verify_equipment_qr",
    "qr_scan_history",

    # Borrowing.
    "borrowing_list",
    "add_borrowing",
        # User and Store Keeper request workflow
    "new_item_request",
    "my_item_requests",
    "manage_item_requests",
    "send_request_to_admin",
    "storekeeper_final_decision",
    "storekeeper_admin_status",
    "record_storekeeper_receipt",
    "fulfill_user_request",

    # Logout.
    "logout"
}

    if request.endpoint not in store_keeper_allowed_routes:
        abort(403)

    return None


# =========================================================
# ROLE-BASED ACCESS CONTROL
# =========================================================

def role_required(*allowed_roles):

    def decorator(view_function):

        @wraps(view_function)
        def wrapped_view(*args, **kwargs):

            user_id = session.get("user_id")

            current_user = (
                db.session.get(User, user_id)
                if user_id
                else None
            )

            if current_user is None:
                session.clear()
                return redirect(url_for("login"))

            user_role = (
                current_user.role or ""
            ).strip().lower()

            permitted_roles = {
                role.strip().lower()
                for role in allowed_roles
            }

            if user_role not in permitted_roles:
                abort(403)

            return view_function(*args, **kwargs)

        return wrapped_view

    return decorator

# =========================================================
# USER AND STORE KEEPER REQUEST WORKFLOW - STAGE 1
# =========================================================

@app.route("/requests/new", methods=["GET", "POST"])
@role_required("User")
def new_item_request():

    current_user = db.session.get(User, session.get("user_id"))

    equipment_items = Equipment.query.order_by(Equipment.name).all()
    component_items = Component.query.order_by(Component.name).all()

    if request.method == "POST":

        validate_user_csrf()

        item_type = request.form.get("item_type", "").strip().title()
        item_id_text = request.form.get("item_id", "").strip()
        quantity_text = request.form.get("quantity", "").strip()
        purpose = request.form.get("purpose", "").strip()

        if item_type not in ["Equipment", "Component"]:
            flash("Please select Equipment or Component.", "error")
            return redirect(url_for("new_item_request"))

        try:
            item_id = int(item_id_text)
            quantity = int(quantity_text)

            if item_id < 1 or quantity < 1:
                raise ValueError

        except (ValueError, TypeError):
            flash("Select a valid item and enter a quantity greater than zero.", "error")
            return redirect(url_for("new_item_request"))

        if item_type == "Equipment":
            selected_item = db.session.get(Equipment, item_id)
        else:
            selected_item = db.session.get(Component, item_id)

        if selected_item is None:
            flash("The selected item was not found.", "error")
            return redirect(url_for("new_item_request"))

        try:
            new_request = UserRequest(
                user_id=current_user.id,
                item_type=item_type,
                item_id=item_id,
                quantity=quantity,
                purpose=purpose or None,
                status="Pending Store Keeper"
            )

            db.session.add(new_request)
            db.session.commit()

            flash("Your request was submitted successfully. Please wait for the Store Keeper.", "success")
            return redirect(url_for("my_item_requests"))

        except Exception:
            db.session.rollback()
            app.logger.exception("Error submitting User item request")
            flash("An error occurred while submitting your request.", "error")

    return render_template(
        "item_request_form.html",
        equipment_items=equipment_items,
        component_items=component_items
    )


@app.route("/my-requests", methods=["GET"])
@role_required("User")
def my_item_requests():

    current_user = db.session.get(User, session.get("user_id"))

    user_requests = (
        UserRequest.query
        .filter_by(user_id=current_user.id)
        .order_by(UserRequest.created_at.desc())
        .all()
    )

    equipment_lookup = {
        item.id: item for item in Equipment.query.all()
    }

    component_lookup = {
        item.id: item for item in Component.query.all()
    }

    return render_template(
        "my_item_requests.html",
        user_requests=user_requests,
        equipment_lookup=equipment_lookup,
        component_lookup=component_lookup
    )


@app.route("/requests/manage", methods=["GET"])
@role_required("Store Keeper")
def manage_item_requests():

    user_requests = (
        UserRequest.query
        .order_by(UserRequest.created_at.desc())
        .all()
    )

    users_lookup = {
        user.id: user for user in User.query.all()
    }

    equipment_lookup = {
        item.id: item for item in Equipment.query.all()
    }

    component_lookup = {
        item.id: item for item in Component.query.all()
    }

    return render_template(
        "manage_item_requests.html",
        user_requests=user_requests,
        users_lookup=users_lookup,
        equipment_lookup=equipment_lookup,
        component_lookup=component_lookup
    )


@app.route(
    "/requests/send-to-admin/<int:user_request_id>",
    methods=["POST"]
)
@role_required("Store Keeper")
def send_request_to_admin(user_request_id):

    validate_user_csrf()

    current_user = db.session.get(User, session.get("user_id"))

    user_request = (
        UserRequest.query
        .filter_by(id=user_request_id)
        .with_for_update()
        .first()
    )

    if user_request is None:
        flash("User request not found.", "error")
        return redirect(url_for("manage_item_requests"))

    if user_request.status != "Pending Store Keeper":
        flash("This request has already been reviewed or forwarded.", "error")
        return redirect(url_for("manage_item_requests"))

    if user_request.store_request is not None:
        flash("An Admin request already exists for this User request.", "error")
        return redirect(url_for("manage_item_requests"))

    try:
        admin_request = StoreKeeperRequest(
            user_request_id=user_request.id,
            requested_by=current_user.id,
            item_type=user_request.item_type,
            item_id=user_request.item_id,
            requested_quantity=user_request.quantity,
            approved_quantity=0,
            status="Pending Admin"
        )

        user_request.storekeeper_id = current_user.id
        user_request.reviewed_at = datetime.now()
        user_request.status = "Pending Admin"

        db.session.add(admin_request)
        db.session.commit()

        flash("Your request has been forwarded to Admin for approval.", "success")

    except Exception:
        db.session.rollback()
        app.logger.exception("Error forwarding Store Keeper request to Admin")
        flash("An error occurred while forwarding the request.", "error")

    return redirect(url_for("manage_item_requests"))

# =========================================================
# STORE KEEPER: VIEW ADMIN APPROVAL STATUS
# =========================================================

@app.route("/storekeeper/admin-approval-status", methods=["GET"])
@role_required("Store Keeper")
def storekeeper_admin_status():

    current_user = db.session.get(
        User,
        session.get("user_id")
    )

    if current_user is None:
        session.clear()
        return redirect(url_for("login"))

    # Show only requests forwarded by this Store Keeper.
    admin_requests = (
        StoreKeeperRequest.query
        .filter_by(requested_by=current_user.id)
        .order_by(StoreKeeperRequest.created_at.desc())
        .all()
    )

    users_lookup = {
        user.id: user
        for user in User.query.all()
    }

    equipment_lookup = {
        item.id: item
        for item in Equipment.query.all()
    }

    component_lookup = {
        item.id: item
        for item in Component.query.all()
    }

    return render_template(
        "storekeeper_admin_status.html",
        admin_requests=admin_requests,
        users_lookup=users_lookup,
        equipment_lookup=equipment_lookup,
        component_lookup=component_lookup
    )


# =========================================================
# ADMIN: REVIEW STORE KEEPER REQUESTS
# =========================================================

@app.route("/admin/storekeeper-requests", methods=["GET"])
@role_required("Admin")
def admin_storekeeper_requests():

    admin_requests = (
        StoreKeeperRequest.query
        .order_by(StoreKeeperRequest.created_at.desc())
        .all()
    )

    users_lookup = {
        user.id: user for user in User.query.all()
    }

    equipment_lookup = {
        item.id: item for item in Equipment.query.all()
    }

    component_lookup = {
        item.id: item for item in Component.query.all()
    }

    return render_template(
        "admin_storekeeper_requests.html",
        admin_requests=admin_requests,
        users_lookup=users_lookup,
        equipment_lookup=equipment_lookup,
        component_lookup=component_lookup
    )
    # =========================================================
# STORE KEEPER: RECORD PHYSICAL RECEIPT
# =========================================================

@app.route(
    "/requests/receive/<int:store_request_id>",
    methods=["POST"]
)
@role_required("Store Keeper")
def record_storekeeper_receipt(store_request_id):

    validate_user_csrf()

    current_user = db.session.get(
        User,
        session.get("user_id")
    )

    if current_user is None:
        session.clear()
        return redirect(url_for("login"))

    try:
        store_request = (
            StoreKeeperRequest.query
            .filter_by(id=store_request_id)
            .with_for_update()
            .first()
        )

        if store_request is None:
            flash("Store Keeper request not found.", "error")
            return redirect(url_for("manage_item_requests"))

        if store_request.requested_by != current_user.id:
            abort(403)

        if store_request.status not in (
            "Approved",
            "Partially Received"
        ):
            flash(
                "This request is not approved for receiving, "
                "or it has already been completed.",
                "error"
            )
            return redirect(url_for("manage_item_requests"))

        user_request = (
            UserRequest.query
            .filter_by(id=store_request.user_request_id)
            .with_for_update()
            .first()
        )

        if user_request is None:
            flash("The linked user request was not found.", "error")
            return redirect(url_for("manage_item_requests"))

        try:
            receipt_quantity = int(
                request.form.get("received_quantity", "").strip()
            )
        except (TypeError, ValueError):
            flash("Enter a valid received quantity.", "error")
            return redirect(url_for("manage_item_requests"))

        if receipt_quantity <= 0:
            flash("Received quantity must be greater than zero.", "error")
            return redirect(url_for("manage_item_requests"))

        approved_quantity = store_request.approved_quantity or 0
        already_received = store_request.received_quantity or 0

        if approved_quantity <= 0:
            flash("This request has no valid approved quantity.", "error")
            return redirect(url_for("manage_item_requests"))

        if already_received + receipt_quantity > approved_quantity:
            remaining = approved_quantity - already_received
            flash(
                f"You can record at most {remaining} more item(s).",
                "error"
            )
            return redirect(url_for("manage_item_requests"))

        # Lock the actual inventory item.
        if store_request.item_type == "Component":
            item = (
                Component.query
                .filter_by(id=store_request.item_id)
                .with_for_update()
                .first()
            )

        elif store_request.item_type == "Equipment":
            item = (
                Equipment.query
                .filter_by(id=store_request.item_id)
                .with_for_update()
                .first()
            )

        else:
            flash("Unknown item type in this request.", "error")
            return redirect(url_for("manage_item_requests"))

        if item is None:
            flash("The requested inventory item was not found.", "error")
            return redirect(url_for("manage_item_requests"))

        # Increase stock only after physical receipt.
        item.quantity += receipt_quantity

        if store_request.item_type == "Equipment":
            item.available_quantity += receipt_quantity

            if item.available_quantity > 0:
                item.status = "Available"

        store_request.received_quantity = (
            already_received + receipt_quantity
        )

        if store_request.received_quantity == approved_quantity:
            store_request.status = "Received"
            store_request.received_at = datetime.now()
            user_request.status = "Received"
            message = (
                "Full approved quantity received. "
                "The request can now be fulfilled."
            )
        else:
            store_request.status = "Partially Received"
            user_request.status = "Partially Received"
            remaining = (
                approved_quantity - store_request.received_quantity
            )
            message = (
                f"Partial receipt recorded. {remaining} item(s) "
                "remain to be received."
            )

        transaction = StockTransaction(
            item_type=store_request.item_type,
            item_id=item.id,
            transaction_type="Stock In",
            quantity=receipt_quantity,
            notes=(
                f"Physical receipt for Store Keeper request "
                f"#{store_request.id}, User request "
                f"#{user_request.id}."
            )
        )

        db.session.add(transaction)
        db.session.commit()

        flash(message, "success")

    except Exception:
        db.session.rollback()
        app.logger.exception("Error recording physical item receipt")
        flash(
            "An error occurred while recording the receipt. "
            "No changes were saved.",
            "error"
        )

    return redirect(url_for("manage_item_requests"))


# =========================================================
# STORE KEEPER: FULFILL USER REQUEST
# =========================================================

@app.route(
    "/requests/fulfill/<int:store_request_id>",
    methods=["POST"]
)
@role_required("Store Keeper")
def fulfill_user_request(store_request_id):

    validate_user_csrf()

    current_user = db.session.get(
        User,
        session.get("user_id")
    )

    if current_user is None:
        session.clear()
        return redirect(url_for("login"))

    try:
        store_request = (
            StoreKeeperRequest.query
            .filter_by(id=store_request_id)
            .with_for_update()
            .first()
        )

        if store_request is None:
            flash("Store Keeper request not found.", "error")
            return redirect(url_for("manage_item_requests"))

        if store_request.requested_by != current_user.id:
            abort(403)

        if store_request.status != "Received":
            flash(
                "The full approved quantity must be received "
                "before this request can be fulfilled.",
                "error"
            )
            return redirect(url_for("manage_item_requests"))

        user_request = (
            UserRequest.query
            .filter_by(id=store_request.user_request_id)
            .with_for_update()
            .first()
        )

        if user_request is None:
            flash("The linked user request was not found.", "error")
            return redirect(url_for("manage_item_requests"))

        if user_request.status == "Fulfilled":
            flash("This user request has already been fulfilled.", "error")
            return redirect(url_for("manage_item_requests"))

        issue_quantity = store_request.approved_quantity or 0
        received_quantity = store_request.received_quantity or 0

        if issue_quantity <= 0 or received_quantity < issue_quantity:
            flash(
                "The received quantity does not cover the approved quantity.",
                "error"
            )
            return redirect(url_for("manage_item_requests"))

        # Lock the inventory item before reducing its quantity.
        if store_request.item_type == "Component":
            item = (
                Component.query
                .filter_by(id=store_request.item_id)
                .with_for_update()
                .first()
            )

            if item is None:
                flash("Component not found.", "error")
                return redirect(url_for("manage_item_requests"))

            if item.quantity < issue_quantity:
                flash("Insufficient component stock to fulfill this request.", "error")
                return redirect(url_for("manage_item_requests"))

            item.quantity -= issue_quantity

        elif store_request.item_type == "Equipment":
            item = (
                Equipment.query
                .filter_by(id=store_request.item_id)
                .with_for_update()
                .first()
            )

            if item is None:
                flash("Equipment not found.", "error")
                return redirect(url_for("manage_item_requests"))

            if (
                item.quantity < issue_quantity
                or item.available_quantity < issue_quantity
            ):
                flash("Insufficient available equipment to fulfill this request.", "error")
                return redirect(url_for("manage_item_requests"))

            # This is a permanent issue, not a borrowing.
            item.quantity -= issue_quantity
            item.available_quantity -= issue_quantity

            if item.quantity == 0:
                item.status = "Unavailable"
            elif item.available_quantity == 0:
                item.status = "Borrowed"
            else:
                item.status = "Available"

        else:
            flash("Unknown item type in this request.", "error")
            return redirect(url_for("manage_item_requests"))

        transaction = StockTransaction(
            item_type=store_request.item_type,
            item_id=item.id,
            transaction_type="Stock Out",
            quantity=issue_quantity,
            notes=(
                f"User request fulfilled. Store Keeper request "
                f"#{store_request.id}, User request "
                f"#{user_request.id}."
            )
        )

        db.session.add(transaction)

        store_request.status = "Fulfilled"
        user_request.status = "Fulfilled"
        user_request.reviewed_at = datetime.now()

        db.session.commit()

        flash(
            f"User request fulfilled successfully. "
            f"{issue_quantity} item(s) issued.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Error fulfilling user request")
        flash(
            "An error occurred while fulfilling the request. "
            "No changes were saved.",
            "error"
        )

    return redirect(url_for("manage_item_requests"))


# =========================================================
# ADMIN: APPROVE OR REJECT A STORE KEEPER REQUEST
# =========================================================

@app.route(
    "/admin/storekeeper-requests/<int:store_request_id>/review",
    methods=["POST"]
)
@role_required("Admin")
def review_storekeeper_request(store_request_id):

    validate_user_csrf()

    current_admin = db.session.get(
        User,
        session.get("user_id")
    )

    store_request = (
        StoreKeeperRequest.query
        .filter_by(id=store_request_id)
        .with_for_update()
        .first()
    )

    if store_request is None:
        flash("Store Keeper request not found.", "error")
        return redirect(url_for("admin_storekeeper_requests"))

    if store_request.status != "Pending Admin":
        flash(
            "This request has already been reviewed.",
            "error"
        )
        return redirect(url_for("admin_storekeeper_requests"))

    user_request = db.session.get(
        UserRequest,
        store_request.user_request_id
    )

    if user_request is None:
        flash(
            "The original User request could not be found.",
            "error"
        )
        return redirect(url_for("admin_storekeeper_requests"))

    decision = request.form.get("decision", "").strip().lower()
    admin_notes = request.form.get("admin_notes", "").strip()

    try:

        if decision == "approve":

            try:
                approved_quantity = int(
                    request.form.get("approved_quantity", "")
                )
            except (ValueError, TypeError):
                flash(
                    "Enter a valid approved quantity.",
                    "error"
                )
                return redirect(
                    url_for("admin_storekeeper_requests")
                )

            if approved_quantity < 1:
                flash(
                    "Approved quantity must be greater than zero.",
                    "error"
                )
                return redirect(
                    url_for("admin_storekeeper_requests")
                )

            if approved_quantity > store_request.requested_quantity:
                flash(
                    "You cannot approve more than the requested quantity.",
                    "error"
                )
                return redirect(
                    url_for("admin_storekeeper_requests")
                )

            store_request.approved_quantity = approved_quantity
            store_request.status = "Pending Store Keeper Final Approval"
            store_request.admin_notes = admin_notes or None

            # The User must still wait for physical receipt
            # and fulfillment by the Store Keeper.
            user_request.status = "Pending Store Keeper Final Approval"

            flash(
                 "Admin approved the request. It has been sent to the Store Keeper for final approval.",
                  "success"
            )

        elif decision == "reject":

            if not admin_notes:
                flash(
                    "Please enter a reason for rejecting this request.",
                    "error"
                )
                return redirect(
                    url_for("admin_storekeeper_requests")
                )

            store_request.approved_quantity = 0
            store_request.status = "Rejected"
            store_request.admin_notes = admin_notes

            user_request.status = "Rejected"
            user_request.rejection_reason = admin_notes
            user_request.reviewed_at = datetime.now()

            flash(
                "The Store Keeper request has been rejected.",
                "success"
            )

        else:
            flash("Invalid review decision.", "error")
            return redirect(
                url_for("admin_storekeeper_requests")
            )

        store_request.admin_id = current_admin.id
        store_request.reviewed_at = datetime.now()

        db.session.commit()

    except Exception:
        db.session.rollback()
        app.logger.exception(
            "Error reviewing Store Keeper request"
        )
        flash(
            "An error occurred while reviewing the request.",
            "error"
        )

    return redirect(url_for("admin_storekeeper_requests"))
# =========================================================
# STORE KEEPER: FINAL APPROVAL AFTER ADMIN APPROVAL
# =========================================================

@app.route(
    "/requests/storekeeper-final-decision/<int:store_request_id>",
    methods=["POST"]
)
@role_required("Store Keeper")
def storekeeper_final_decision(store_request_id):

    validate_user_csrf()

    current_user = db.session.get(
        User,
        session.get("user_id")
    )

    if current_user is None:
        session.clear()
        return redirect(url_for("login"))

    try:

        store_request = (
            StoreKeeperRequest.query
            .filter_by(id=store_request_id)
            .with_for_update()
            .first()
        )

        if store_request is None:
            flash("Request not found.", "error")
            return redirect(url_for("storekeeper_admin_status"))

        # Only the Store Keeper who forwarded this request
        # can make the final decision.
        if store_request.requested_by != current_user.id:
            abort(403)

        # Admin must approve before the Store Keeper
        # can make the final decision.
        if store_request.status != "Pending Store Keeper Final Approval":
            flash(
                "This request is not waiting for your final approval.",
                "error"
            )
            return redirect(url_for("storekeeper_admin_status"))

        user_request = (
            UserRequest.query
            .filter_by(id=store_request.user_request_id)
            .with_for_update()
            .first()
        )

        if user_request is None:
            flash("Original User request not found.", "error")
            return redirect(url_for("storekeeper_admin_status"))

        decision = request.form.get(
            "decision", ""
        ).strip().lower()

        rejection_reason = request.form.get(
            "storekeeper_notes", ""
        ).strip()

        if decision == "approve":

            if (
                store_request.approved_quantity is None
                or store_request.approved_quantity < 1
            ):
                flash(
                    "The Admin-approved quantity is invalid.",
                    "error"
                )
                return redirect(url_for("storekeeper_admin_status"))

            store_request.status = "Approved"
            user_request.status = "Approved"

            user_request.storekeeper_id = current_user.id
            user_request.reviewed_at = datetime.now()

            flash(
                "You approved the request. You can now record the physical receipt.",
                "success"
            )

        elif decision == "reject":

            if not rejection_reason:
                flash(
                    "Please enter a reason for rejecting this request.",
                    "error"
                )
                return redirect(url_for("storekeeper_admin_status"))

            store_request.status = "Rejected by Store Keeper"

            user_request.status = "Rejected by Store Keeper"
            user_request.rejection_reason = rejection_reason
            user_request.storekeeper_id = current_user.id
            user_request.reviewed_at = datetime.now()

            flash(
                "You rejected the request after Admin approval.",
                "success"
            )

        else:
            flash(
                "Invalid final decision.",
                "error"
            )
            return redirect(url_for("storekeeper_admin_status"))

        db.session.commit()

    except Exception:
        db.session.rollback()

        app.logger.exception(
            "Error processing Store Keeper final decision"
        )

        flash(
            "An error occurred while processing the final decision.",
            "error"
        )

    return redirect(url_for("storekeeper_admin_status"))




# =========================================================
# FIRST ADMINISTRATOR ACCOUNT
# =========================================================

@app.route("/setup-admin", methods=["GET", "POST"])
def setup_admin():

    if User.query.first() is not None:
        return redirect(url_for("login"))

    if request.method == "POST":

        username = request.form.get(
            "username", ""
        ).strip()

        password = request.form.get(
            "password", ""
        )

        confirm_password = request.form.get(
            "confirm_password", ""
        )

        if not username or not password:
            flash(
                "Username and password are required.",
                "error"
            )

        elif len(password) < 10:
            flash(
                "Password must contain at least 10 characters.",
                "error"
            )

        elif password != confirm_password:
            flash(
                "Passwords do not match.",
                "error"
            )

        else:
            try:
                admin = User(
                    username=username,
                    password_hash=generate_password_hash(password),
                    role="Admin"
                )

                db.session.add(admin)
                db.session.commit()

                session.clear()
                session["user_id"] = admin.id

                flash(
                    "Administrator account created successfully.",
                    "success"
                )

                return redirect(url_for("home"))

            except Exception:
                db.session.rollback()

                app.logger.exception(
                    "Administrator account creation failed"
                )

                flash(
                    "Could not create administrator account.",
                    "error"
                )

    return render_template("setup_admin.html")


# =========================================================
# LOGIN
# =========================================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if User.query.first() is None:
        return redirect(url_for("setup_admin"))

    if request.method == "POST":

        username = request.form.get(
            "username", ""
        ).strip()

        password = request.form.get(
            "password", ""
        )

        user = User.query.filter_by(
            username=username
        ).first()

        if (
            user
            and check_password_hash(
                user.password_hash,
                password
            )
        ):

            session.clear()
            session["user_id"] = user.id

            next_url = request.args.get("next", "")

            if (
                next_url.startswith("/")
                and not next_url.startswith("//")
                and not urlparse(next_url).netloc
            ):
                return redirect(next_url)

            flash(
                "Login successful.",
                "success"
            )

            return redirect(url_for("home"))

        flash(
            "Invalid username or password.",
            "error"
        )

    return render_template("login.html")

# =========================================================
# PUBLIC USER REGISTRATION
# =========================================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if User.query.first() is None:
        return redirect(url_for("setup_admin"))

    if request.method == "POST":

        username = request.form.get(
            "username", ""
        ).strip()

        email = request.form.get(
            "email", ""
        ).strip().lower()

        password = request.form.get(
            "password", ""
        )

        confirm_password = request.form.get(
            "confirm_password", ""
        )

        if not username or not email or not password:
            flash(
                "All fields are required.",
                "error"
            )

        elif len(username) < 3:
            flash(
                "Username must contain at least 3 characters.",
                "error"
            )

        elif "@" not in email or "." not in email.split("@")[-1]:
            flash(
                "Please enter a valid email address.",
                "error"
            )

        elif len(password) < 10:
            flash(
                "Password must contain at least 10 characters.",
                "error"
            )

        elif password != confirm_password:
            flash(
                "Passwords do not match.",
                "error"
            )

        elif User.query.filter_by(username=username).first():
            flash(
                "This username is already registered.",
                "error"
            )

        elif User.query.filter_by(email=email).first():
            flash(
                "This email address is already registered.",
                "error"
            )

        else:
            try:
                new_user = User(
                    username=username,
                    email=email,
                    password_hash=generate_password_hash(password),
                    role="Standard User"
                )

                db.session.add(new_user)
                db.session.commit()

                flash(
                    "Your account has been created successfully. Please log in.",
                    "success"
                )

                return redirect(url_for("login"))

            except Exception:
                db.session.rollback()

                app.logger.exception(
                    "User registration failed"
                )

                flash(
                    "Registration failed. Please try again.",
                    "error"
                )

    return render_template("register.html")

# =========================================================
# FORGOT PASSWORD
# =========================================================

@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():

    if request.method == "POST":

        email = request.form.get(
            "email", ""
        ).strip().lower()

        if email:
            user = User.query.filter(
                db.func.lower(User.email) == email
            ).first()

            if user and user.email:

                try:
                    serializer = URLSafeTimedSerializer(
                        app.config["SECRET_KEY"]
                    )

                    token = serializer.dumps(
                        {
                            "user_id": user.id,
                            "password_hash": user.password_hash
                        },
                        salt="password-reset"
                    )

                    reset_url = url_for(
                        "reset_password",
                        token=token,
                        _external=True
                    )

                    send_password_reset_email(
                        user,
                        reset_url
                    )

                except Exception:
                    app.logger.exception(
                        "Password reset email could not be sent."
                    )

        flash(
            "If an account exists with that email address, "
            "a password reset link will be sent.",
            "success"
        )

        return redirect(url_for("forgot_password"))

    return render_template("forgot_password.html")


# =========================================================
# RESET PASSWORD
# =========================================================

@app.route(
    "/reset-password/<token>",
    methods=["GET", "POST"]
)
def reset_password(token):

    serializer = URLSafeTimedSerializer(
        app.config["SECRET_KEY"]
    )

    try:
        data = serializer.loads(
            token,
            salt="password-reset",
            max_age=app.config["PASSWORD_RESET_TIMEOUT"]
        )

    except (BadSignature, SignatureExpired):
        flash(
            "This password reset link is invalid or has expired. "
            "Please request a new one.",
            "error"
        )

        return redirect(url_for("forgot_password"))

    user = db.session.get(
        User,
        data.get("user_id")
    )

    if (
        user is None
        or not hmac.compare_digest(
            str(data.get("password_hash", "")),
            user.password_hash
        )
    ):
        flash(
            "This password reset link is invalid or has already been used.",
            "error"
        )

        return redirect(url_for("forgot_password"))

    if request.method == "POST":

        password = request.form.get(
            "password", ""
        )

        confirm_password = request.form.get(
            "confirm_password", ""
        )

        if len(password) < 10:
            flash(
                "Password must contain at least 10 characters.",
                "error"
            )

        elif password != confirm_password:
            flash(
                "Passwords do not match.",
                "error"
            )

        else:
            try:
                user.password_hash = generate_password_hash(
                    password
                )

                db.session.commit()

                flash(
                    "Your password has been changed successfully. "
                    "Please log in.",
                    "success"
                )

                return redirect(url_for("login"))

            except Exception:
                db.session.rollback()

                app.logger.exception(
                    "Password reset failed."
                )

                flash(
                    "Could not change your password. Please try again.",
                    "error"
                )

    return render_template("reset_password.html")








# =========================================================
# LOGOUT
# =========================================================


@app.route("/logout", methods=["POST"])
def logout():

    session.clear()

    flash(
        "You have logged out successfully.",
        "success"
    )

    return redirect(url_for("login"))

# =========================================================
# USER MANAGEMENT
# =========================================================

def require_admin():

    user_id = session.get("user_id")
    current_user = db.session.get(User, user_id)

    if current_user is None:
        abort(403)

    if current_user.role.lower() != "admin":
        abort(403)

    return current_user


def validate_user_csrf():

    submitted_token = request.form.get("csrf_token", "")
    stored_token = session.get("_csrf_token", "")

    if (
        not submitted_token
        or not stored_token
        or not secrets.compare_digest(
            submitted_token,
            stored_token
        )
    ):
        abort(400)


# ---------------------------------------------------------
# 1. VIEW ALL USERS
# ---------------------------------------------------------

@app.route("/users")
@role_required("Admin")
def user_list():

    require_admin()

    users = User.query.order_by(User.id.desc()).all()

    return render_template(
        "users.html",
        users=users
    )



# ---------------------------------------------------------
# 2. ADD NEW USER
# ---------------------------------------------------------

@app.route("/users/add", methods=["GET", "POST"])
def user_add():

    require_admin()

    if request.method == "POST":

        validate_user_csrf()

        username = request.form.get(
            "username", ""
        ).strip()

        password = request.form.get(
            "password", ""
        )

        confirm_password = request.form.get(
            "confirm_password", ""
        )

        # Default role for a newly created account
        role = request.form.get(
            "role", "User"
        ).strip()

        # Validate required fields
        if not username or not password:
            flash(
                "All required fields must be completed.",
                "error"
            )

        # Validate password length
        elif len(password) < 10:
            flash(
                "Password must contain at least 10 characters.",
                "error"
            )

        # Confirm passwords
        elif password != confirm_password:
            flash(
                "Passwords do not match.",
                "error"
            )

        # Validate account role
        elif role not in ["Admin", "User", "Store Keeper"]:
            flash(
                "Invalid user role.",
                "error"
            )

        # Check duplicate username
        elif User.query.filter_by(username=username).first():
            flash(
                "This username already exists.",
                "error"
            )

        else:

            try:
                new_user = User(
                    username=username,
                    password_hash=generate_password_hash(password),
                    role=role
                )

                db.session.add(new_user)
                db.session.commit()

                flash(
                    "New user registered successfully.",
                    "success"
                )

                return redirect(url_for("user_list"))

            except Exception:
                db.session.rollback()

                app.logger.exception(
                    "User creation failed"
                )

                flash(
                    "Could not register the user.",
                    "error"
                )

    return render_template(
        "user_form.html",
        page_title="Add New User",
        user=None
    )


# ---------------------------------------------------------
# 3. EDIT USER
# ---------------------------------------------------------

@app.route("/users/edit/<int:user_id>", methods=["GET", "POST"])
def user_edit(user_id):

    require_admin()

    user = db.session.get(User, user_id)

    if user is None:
        abort(404)

    if request.method == "POST":

        validate_user_csrf()

        username = request.form.get(
            "username", ""
        ).strip()

        role = request.form.get(
            "role", ""
        ).strip()

        password = request.form.get(
            "password", ""
        )

        confirm_password = request.form.get(
            "confirm_password", ""
        )

        # Check whether another user already has this username
        existing_username = User.query.filter(
            User.username == username,
            User.id != user.id
        ).first()

        # Validate username
        if not username:
            flash(
                "Username is required.",
                "error"
            )

        elif existing_username:
            flash(
                "This username is already in use.",
                "error"
            )

        # Validate role
        elif role not in ["Admin", "User", "Store Keeper"]:
            flash(
                "Invalid user role.",
                "error"
            )

        # Validate new password
        elif password and len(password) < 10:
            flash(
                "New password must contain at least 10 characters.",
                "error"
            )

        elif password and password != confirm_password:
            flash(
                "Passwords do not match.",
                "error"
            )

        # Protect the last administrator account
        elif (
            user.role == "Admin"
            and role != "Admin"
            and User.query.filter_by(role="Admin").count() <= 1
        ):
            flash(
                "You cannot remove the last Administrator.",
                "error"
            )

        else:

            try:
                user.username = username
                user.role = role

                # Update password only when a new password is provided
                if password:
                    user.password_hash = generate_password_hash(password)

                db.session.commit()

                flash(
                    "User information updated successfully.",
                    "success"
                )

                return redirect(url_for("user_list"))

            except Exception:
                db.session.rollback()

                app.logger.exception(
                    "User update failed"
                )

                flash(
                    "Could not update the user.",
                    "error"
                )

    return render_template(
        "user_form.html",
        page_title="Edit User",
        user=user
    )


# ---------------------------------------------------------
# 4. DELETE USER
# ---------------------------------------------------------

@app.route("/users/delete/<int:user_id>", methods=["POST"])
def user_delete(user_id):

    require_admin()

    validate_user_csrf()

    user = db.session.get(User, user_id)

    if user is None:
        abort(404)

    current_user_id = session.get("user_id")

    # Prevent administrators from deleting their own account
    if user.id == current_user_id:

        flash(
            "You cannot delete your own account.",
            "error"
        )

        return redirect(url_for("user_list"))

    # Protect the last administrator account
    if (
        user.role == "Admin"
        and User.query.filter_by(role="Admin").count() <= 1
    ):

        flash(
            "You cannot delete the last Administrator.",
            "error"
        )

        return redirect(url_for("user_list"))

    try:

        db.session.delete(user)
        db.session.commit()

        flash(
            "User deleted successfully.",
            "success"
        )

    except Exception:

        db.session.rollback()

        app.logger.exception(
            "User deletion failed"
        )

        flash(
            "Could not delete this user.",
            "error"
        )

    return redirect(url_for("user_list"))


# ==========================================================
# USER MANAGEMENT
# ==========================================================

# ---------------------------------------------------------
# GET CURRENT LOGGED-IN USER
# ---------------------------------------------------------

def get_current_user():

    user_id = session.get("user_id")

    if not user_id:
        return None

    return db.session.get(User, user_id)


# ---------------------------------------------------------
# ADMINISTRATOR ACCESS CONTROL
# ---------------------------------------------------------

def require_admin():

    current_user = get_current_user()

    if current_user is None:
        abort(401)

    if current_user.role != "Admin":
        abort(403)

    return current_user


# ---------------------------------------------------------
# MAKE CURRENT USER AVAILABLE IN ALL TEMPLATES
# ---------------------------------------------------------

@app.context_processor
def inject_user_information():

    return {
        "current_user": get_current_user()
    }





# =========================================================
# QR CODE GENERATION HELPER
# =========================================================

def generate_equipment_qr(equipment):
    """
    Generate a QR code that opens the equipment details page.
    """

    # Create the QR code directory if it does not exist.
    qr_folder = os.path.join(
        app.root_path,
        "static",
        "qr_codes"
    )

    os.makedirs(qr_folder, exist_ok=True)

    # Generate the equipment details URL.
    equipment_url = url_for(
        "equipment_details",
        equipment_id=equipment.id,
        _external=True
    )

    # Create the QR code.
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=4
    )

    qr.add_data(equipment_url)
    qr.make(fit=True)

    qr_image = qr.make_image(
        fill_color="black",
        back_color="white"
    )

    # Save the QR image.
    filename = f"equipment_{equipment.id}.png"

    file_path = os.path.join(
        qr_folder,
        filename
    )

    qr_image.save(file_path)

    # Store the image filename in the database field.
    equipment.qr_code = filename

    return filename


# =========================================================
# 1. DASHBOARD
# =========================================================
# =====================================================
# PUBLIC WELCOME PAGE
# =====================================================
# =====================================================
# 1. PUBLIC WELCOME PAGE
# =====================================================
@app.route("/")
def welcome():

    if session.get("user_id"):
        return redirect(url_for("home"))

    return render_template("welcome.html")
# =====================================================
# 2. DASHBOARD
# =====================================================
@app.route("/dashboard")
def home():

    if not session.get("user_id"):
        return redirect(url_for("login"))

    # PUT ALL YOUR EXISTING DASHBOARD CALCULATIONS HERE

    # Keep your existing final render_template(
    #     "dashboard.html",
    #     ...
    # )

    # =====================================================
    # 1. TOTAL EQUIPMENT QUANTITY
    # =====================================================
    total_equipment = (
        db.session.query(
            func.coalesce(func.sum(Equipment.quantity), 0)
        ).scalar()
    )

    # =====================================================
    # 2. AVAILABLE EQUIPMENT QUANTITY
    # =====================================================
    available_equipment = (
        db.session.query(
            func.coalesce(func.sum(Equipment.available_quantity), 0)
        ).scalar()
    )

    # =====================================================
    # 3. BORROWED EQUIPMENT QUANTITY
    # =====================================================
    borrowed_equipment = (
        db.session.query(
            func.coalesce(func.sum(Borrowing.quantity), 0)
        )
        .filter(
            func.lower(Borrowing.status) == "borrowed"
        )
        .scalar()
    )

    # =====================================================
    # 4. DAMAGED EQUIPMENT QUANTITY
    # =====================================================
    damaged_equipment = (
    db.session.query(
        func.coalesce(
            func.sum(Equipment.damaged_quantity), 0
        )
    ).scalar()
)

    # =====================================================
    # 5. TOTAL COMPONENT QUANTITY
    # =====================================================
    total_components = (
        db.session.query(
            func.coalesce(func.sum(Component.quantity), 0)
        ).scalar()
    )

    # =====================================================
    # 6. LOW STOCK COMPONENTS
    # =====================================================
    low_stock_components = (
        Component.query
        .filter(
            Component.minimum_stock.isnot(None),
            Component.quantity <= Component.minimum_stock
        )
        .count()
    )

    # =====================================================
    # 7. TOTAL LABORATORIES
    # =====================================================
    total_laboratories = Laboratory.query.count()

    # =====================================================
    # 8. LABORATORY LIST
    # =====================================================
    laboratories = (
        Laboratory.query
        .order_by(Laboratory.name.asc())
        .all()
    )

    # =====================================================
    # 9. RECENTLY REGISTERED EQUIPMENT
    # =====================================================
    recent_equipment = (
        Equipment.query
        .order_by(Equipment.id.desc())
        .limit(5)
        .all()
    )

    # =====================================================
    # 10. DASHBOARD
    # =====================================================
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
# COMPONENT LIST, SEARCH AND FILTERS
# =========================================================

@app.route("/components", methods=["GET"])
def component_list():

    search_query = request.args.get("search", "").strip()
    selected_category = request.args.get("category", "").strip()
    selected_laboratory = request.args.get(
        "laboratory", ""
    ).strip()
    low_stock_only = request.args.get(
        "low_stock", ""
    ).strip()

    # Start with all components
    query = Component.query

    # Search by component code or name
    if search_query:
        search_pattern = f"%{search_query}%"

        query = query.filter(
            or_(
                Component.component_code.ilike(search_pattern),
                Component.name.ilike(search_pattern)
            )
        )

    # Filter by category
    if selected_category:
        query = query.filter(
            Component.category == selected_category
        )

    # Filter by laboratory
    if selected_laboratory:
        try:
            laboratory_id = int(selected_laboratory)

            query = query.filter(
                Component.laboratory_id == laboratory_id
            )

        except ValueError:
            selected_laboratory = ""

    # Filter low-stock components
    if low_stock_only == "yes":
        query = query.filter(
            Component.quantity <= Component.minimum_stock
        )

    # Retrieve filtered components
    components = (
        query
        .order_by(Component.id.desc())
        .all()
    )

    # Retrieve available categories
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

    # Retrieve laboratories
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
    

@app.route("/api/equipment/<int:equipment_id>/verification")
def verify_equipment_qr(equipment_id):

    # Get the scanning method from the scanner page
    scan_method = request.args.get(
        "scan_method",
        "Webcam"
    ).strip().title()

    # Accept only supported scanning methods
    if scan_method not in ["Webcam", "Image Upload"]:
        scan_method = "Webcam"

    try:
        equipment = db.session.get(Equipment, equipment_id)

        # Record unsuccessful verification
        if equipment is None:

            scan_log = QRScanLog(
                equipment_id=None,
                equipment_code=None,
                equipment_name=None,
                verification_result="Failed",
                scan_method=scan_method,
                message="Equipment record not found."
            )

            db.session.add(scan_log)
            db.session.commit()

            return jsonify({
                "success": False,
                "message": "Equipment record not found."
            }), 404

        # Record successful verification
        scan_log = QRScanLog(
            equipment_id=equipment.id,
            equipment_code=equipment.equipment_code,
            equipment_name=equipment.name,
            verification_result="Verified",
            scan_method=scan_method,
            message="Equipment verified successfully."
        )

        db.session.add(scan_log)
        db.session.commit()

        return jsonify({
            "success": True,
            "message": "Equipment verified successfully.",
            "equipment": {
                "id": equipment.id,
                "equipment_code": equipment.equipment_code,
                "name": equipment.name,
                "category": equipment.category or "Not specified",
                "brand": equipment.brand or "Not specified",
                "model": equipment.model or "Not specified",
                "serial_number": equipment.serial_number or "Not specified",
                "quantity": equipment.quantity,
                "available_quantity": equipment.available_quantity,
                "borrowed_quantity": (
                    equipment.quantity - equipment.available_quantity
                ),
                "condition": equipment.condition or "Not specified",
                "status": equipment.status or "Not specified",
                "laboratory": (
                    equipment.laboratory.name
                    if equipment.laboratory
                    else "Not assigned"
                )
            }
        }), 200

    except Exception as e:
        db.session.rollback()

        app.logger.exception(
            "QR equipment verification failed: %s",
            e
        )

        return jsonify({
            "success": False,
            "message": "An error occurred during equipment verification."
        }), 500




# =========================================================
# 5. REGISTER NEW EQUIPMENT
# =========================================================



@app.route("/equipment/add", methods=["GET", "POST"])
@role_required("Admin", "Staff")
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

        # ==================================================
        # 1. GET FORM DATA
        # ==================================================

        equipment_code = request.form.get(
            "equipment_code", ""
        ).strip()

        name = request.form.get(
            "name", ""
        ).strip()

        category = request.form.get(
            "category", ""
        ).strip()

        brand = request.form.get(
            "brand", ""
        ).strip()

        model = request.form.get(
            "model", ""
        ).strip()

        serial_number = request.form.get(
            "serial_number", ""
        ).strip()

        quantity_text = request.form.get(
            "quantity", "1"
        ).strip()

        damaged_quantity_text = request.form.get(
            "damaged_quantity", "0"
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

        # ==================================================
        # 2. VALIDATE REQUIRED FIELDS
        # ==================================================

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

        # ==================================================
        # 3. CHECK DUPLICATE EQUIPMENT CODE
        # ==================================================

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

        # ==================================================
        # 4. VALIDATE QUANTITIES AND LABORATORY
        # ==================================================

        try:

            quantity = int(quantity_text)

            damaged_quantity = int(
                damaged_quantity_text
            )

            laboratory_id = int(
                laboratory_id_text
            )

            if quantity < 1:
                raise ValueError

            if damaged_quantity < 0:
                raise ValueError

            if damaged_quantity > quantity:
                flash(
                    "Damaged quantity cannot exceed total quantity.",
                    "error"
                )

                return render_template(
                    "equipment_form.html",
                    laboratories=laboratories,
                    suppliers=suppliers
                )

        except (ValueError, TypeError):

            flash(
                "Enter valid equipment quantities and select a laboratory.",
                "error"
            )

            return render_template(
                "equipment_form.html",
                laboratories=laboratories,
                suppliers=suppliers
            )

        # ==================================================
        # 5. CALCULATE AVAILABLE QUANTITY
        # ==================================================

        available_quantity = (
            quantity - damaged_quantity
        )

        # ==================================================
        # 6. VALIDATE CONDITION
        # ==================================================

        allowed_conditions = [
            "Good",
            "Damaged",
            "Under Maintenance"
        ]

        if condition not in allowed_conditions:

            flash(
                "Please select a valid equipment condition.",
                "error"
            )

            return render_template(
                "equipment_form.html",
                laboratories=laboratories,
                suppliers=suppliers
            )

        # ==================================================
        # 7. VALIDATE LABORATORY
        # ==================================================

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

        # ==================================================
        # 8. VALIDATE OPTIONAL SUPPLIER
        # ==================================================

        supplier_id = None

        if supplier_id_text:

            try:

                supplier_id = int(
                    supplier_id_text
                )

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

        # ==================================================
        # 9. DETERMINE EQUIPMENT STATUS
        # ==================================================

        if available_quantity == 0:

            equipment_status = "Damaged"

        elif available_quantity < quantity:

            equipment_status = "Available"

        else:

            equipment_status = "Available"

        # ==================================================
        # 10. CREATE EQUIPMENT RECORD
        # ==================================================

        new_equipment = Equipment(

            equipment_code=equipment_code,

            name=name,

            category=category or None,

            brand=brand or None,

            model=model or None,

            serial_number=serial_number or None,

            quantity=quantity,

            available_quantity=available_quantity,

            damaged_quantity=damaged_quantity,

            condition=condition,

            status=equipment_status,

            laboratory_id=laboratory_id,

            supplier_id=supplier_id

        )

        # ==================================================
        # 11. SAVE EQUIPMENT AND GENERATE QR CODE
        # ==================================================

        try:

            db.session.add(new_equipment)

            # Generate equipment ID
            db.session.flush()

            # Generate QR Code automatically
            qr_filename = generate_equipment_qr(
                new_equipment
            )

            # Save equipment and QR Code information
            db.session.commit()

            app.logger.info(
                "Equipment %s registered with QR Code %s",
                equipment_code,
                qr_filename
            )

            flash(
                "Equipment registered successfully. QR Code generated automatically.",
                "success"
            )

            return redirect(
                url_for("equipment_list")
            )

        except Exception:

            db.session.rollback()

            app.logger.exception(
                "Error registering equipment or generating QR Code"
            )

            flash(
                "An error occurred while registering equipment or generating its QR Code.",
                "error"
            )

    # ==================================================
    # 12. DISPLAY EQUIPMENT REGISTRATION FORM
    # ==================================================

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
@role_required("Admin", "Staff")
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
@role_required("Admin", "Staff")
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

@app.route("/components/details/<int:component_id>")
def component_details(component_id):
    item = Component.query.get_or_404(component_id)

    return render_template(
        "component_details.html",
        item=item
    )



@app.route("/components/add", methods=["GET", "POST"])
@role_required("Admin", "Staff")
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
@role_required("Admin", "Staff")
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
@role_required("Admin", "Staff")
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
@role_required("Admin", "Staff")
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

    current_user = db.session.get(
        User,
        session.get("user_id")
    )

    if current_user is None:
        session.clear()
        return redirect(url_for("login"))

    user_role = (current_user.role or "").strip().lower()

    # -----------------------------------------------------
    # ROLE-BASED ACCESS CONTROL
    # -----------------------------------------------------

    # User can only view their own borrowing records.
    if user_role == "user":

        base_query = Borrowing.query.filter_by(
            user_id=current_user.id
        )

    # Admin and Store Keeper can view all borrowing records.
    elif user_role in ["admin", "store keeper"]:

        base_query = Borrowing.query

    else:
        abort(403)

    # -----------------------------------------------------
    # SEARCH
    # -----------------------------------------------------

    search_query = request.args.get(
        "search", ""
    ).strip()

    selected_status = request.args.get(
        "status", ""
    ).strip()

    query = base_query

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

    # -----------------------------------------------------
    # STATUS FILTER
    # -----------------------------------------------------

    if selected_status in [
    "Borrowed",
    "Returned",
    "Pending",
    "Rejected"
]:

        query = query.filter(
            Borrowing.status == selected_status
        )

    # -----------------------------------------------------
    # GET BORROWING RECORDS
    # -----------------------------------------------------

    borrowings = (
        query
        .order_by(Borrowing.issue_date.desc())
        .all()
    )

    # -----------------------------------------------------
    # EQUIPMENT LOOKUP
    # -----------------------------------------------------

    equipment_lookup = {
        item.id: item
        for item in Equipment.query.all()
    }

    # -----------------------------------------------------
    # BORROWING STATISTICS
    # -----------------------------------------------------

    total_borrowed = base_query.filter_by(
        status="Borrowed"
    ).count()

    total_returned = base_query.filter_by(
        status="Returned"
    ).count()

    total_pending = base_query.filter_by(
        status="Pending"
    ).count()

    # -----------------------------------------------------
    # DISPLAY BORROWING MANAGEMENT PAGE
    # -----------------------------------------------------

    return render_template(
        "borrowings.html",
        borrowings=borrowings,
        equipment_lookup=equipment_lookup,
        total_borrowed=total_borrowed,
        total_returned=total_returned,
        total_pending=total_pending,
        search_query=search_query,
        selected_status=selected_status,
        current_time=datetime.now(),
        user_role=user_role
    )


# =========================================================
# 16. ISSUE EQUIPMENT / SUBMIT BORROWING REQUEST
# =========================================================



@app.route("/borrowings/add", methods=["GET", "POST"])
def add_borrowing():

    current_user = db.session.get(
        User,
        session.get("user_id")
    )

    if current_user is None:
        session.clear()
        return redirect(url_for("login"))

    user_role = (current_user.role or "").strip().lower()

    # Only normal Users can submit borrowing requests.
    if user_role != "user":
        abort(403)

    equipment_items = (
        Equipment.query
        .filter(Equipment.available_quantity > 0)
        .order_by(Equipment.name)
        .all()
    )

    if request.method == "POST":

        validate_user_csrf()

        equipment_id_text = request.form.get(
            "equipment_id", ""
        ).strip()

        quantity_text = request.form.get(
            "quantity", ""
        ).strip()

        expected_return_text = request.form.get(
            "expected_return", ""
        ).strip()

        # Validate equipment ID and quantity.
        try:
            equipment_id = int(equipment_id_text)
            quantity = int(quantity_text)

            if equipment_id < 1 or quantity < 1:
                raise ValueError

        except (ValueError, TypeError):
            flash(
                "Please select valid equipment and enter a quantity greater than zero.",
                "error"
            )
            return redirect(url_for("add_borrowing"))

        # Validate expected return date.
        try:
            expected_return = datetime.strptime(
                expected_return_text,
                "%Y-%m-%d"
            )

            if expected_return.date() <= datetime.now().date():
                flash(
                    "Expected return date must be a future date.",
                    "error"
                )
                return redirect(url_for("add_borrowing"))

        except (ValueError, TypeError):
            flash(
                "Please enter a valid expected return date.",
                "error"
            )
            return redirect(url_for("add_borrowing"))

        # Find the selected equipment.
        selected_equipment = db.session.get(
            Equipment,
            equipment_id
        )

        if selected_equipment is None:
            flash(
                "The selected equipment was not found.",
                "error"
            )
            return redirect(url_for("add_borrowing"))

        if selected_equipment.available_quantity < quantity:
            flash(
                "The requested quantity is greater than the available equipment quantity.",
                "error"
            )
            return redirect(url_for("add_borrowing"))

        # Create a real Borrowing record.
        try:
            new_borrowing = Borrowing(
                equipment_id=selected_equipment.id,
                user_id=current_user.id,
                borrower_name=current_user.username,
                quantity=quantity,
                expected_return=expected_return,
                status="Pending"
            )

            db.session.add(new_borrowing)
            db.session.commit()

            flash(
                "Your equipment borrowing request was submitted successfully. Please wait for Admin or Store Keeper approval.",
                "success"
            )

            return redirect(url_for("borrowing_list"))

        except Exception:
            db.session.rollback()

            app.logger.exception(
                "ERROR SAVING BORROWING REQUEST"
            )

            flash(
                "The borrowing request could not be saved. Please try again.",
                "error"
            )

    return render_template(
        "borrowing_form.html",
        equipment_items=equipment_items,
        user_role=user_role,
        current_user=current_user,
        now_date=datetime.now().strftime("%Y-%m-%d")
    )



# =========================================================
# 17. APPROVE BORROWING REQUEST
# =========================================================

@app.route(
    "/borrowings/approve/<int:borrowing_id>",
    methods=["POST"]
)
@role_required("Admin", "Store Keeper")
def approve_borrowing(borrowing_id):

    # -----------------------------------------------------
    # FIND PENDING BORROWING REQUEST
    # -----------------------------------------------------

    borrowing = (
        Borrowing.query
        .filter_by(id=borrowing_id)
        .with_for_update()
        .first()
    )

    if borrowing is None:

        flash(
            "Borrowing request not found.",
            "error"
        )

        return redirect(
            url_for("borrowing_list")
        )

    # -----------------------------------------------------
    # CHECK REQUEST STATUS
    # -----------------------------------------------------

    if borrowing.status != "Pending":

        flash(
            "Only pending borrowing requests can be approved.",
            "error"
        )

        return redirect(
            url_for("borrowing_list")
        )

    # -----------------------------------------------------
    # FIND ASSOCIATED EQUIPMENT
    # -----------------------------------------------------

    equipment = (
        Equipment.query
        .filter_by(id=borrowing.equipment_id)
        .with_for_update()
        .first()
    )

    if equipment is None:

        flash(
            "Associated equipment was not found.",
            "error"
        )

        return redirect(
            url_for("borrowing_list")
        )

    # -----------------------------------------------------
    # APPROVE REQUEST
    # -----------------------------------------------------

    try:

        # Check equipment condition.
        if (
            (equipment.condition or "").lower() == "damaged"
            or (equipment.status or "").lower() == "damaged"
        ):

            flash(
                "Damaged equipment cannot be issued.",
                "error"
            )

            return redirect(
                url_for("borrowing_list")
            )

        # Check available stock again before approval.
        if borrowing.quantity > (equipment.available_quantity or 0):

            flash(
                f"Insufficient stock. Only "
                f"{equipment.available_quantity} units are available.",
                "error"
            )

            return redirect(
                url_for("borrowing_list")
            )

        # Reduce available stock after approval.
        equipment.available_quantity -= borrowing.quantity

        if equipment.available_quantity == 0:

            equipment.status = "Borrowed"

        else:

            equipment.status = "Available"

        # Update borrowing status.
        borrowing.status = "Borrowed"

        db.session.commit()

        flash(
            "Borrowing request approved successfully. Equipment issued.",
            "success"
        )

    
    except Exception as e:

            db.session.rollback()

            app.logger.exception(
                "Error submitting User item request"
            )

            flash(
                f"Request could not be saved: {str(e)}",
                "error"
            )

    return redirect(
        url_for("borrowing_list")
    )


# =========================================================
# REJECT BORROWING REQUEST
# =========================================================

@app.route(
    "/borrowings/reject/<int:borrowing_id>",
    methods=["POST"]
)
@role_required("Admin", "Staff")
def reject_borrowing(borrowing_id):

    borrowing = (
        Borrowing.query
        .filter_by(id=borrowing_id)
        .with_for_update()
        .first()
    )

    if borrowing is None:
        flash("Borrowing request not found.", "error")
        return redirect(url_for("borrowing_list"))

    if borrowing.status != "Pending":
        flash(
            "Only pending borrowing requests can be rejected.",
            "error"
        )
        return redirect(url_for("borrowing_list"))

    try:
        borrowing.status = "Rejected"

        db.session.commit()

        flash(
            "Borrowing request rejected successfully.",
            "success"
        )

    except Exception:
        db.session.rollback()
        app.logger.exception("Error rejecting borrowing request")

        flash(
            "An error occurred while rejecting the request.",
            "error"
        )

    return redirect(url_for("borrowing_list"))



# =========================================================
# 17. RETURN BORROWED EQUIPMENT
# =========================================================

@app.route(
    "/borrowings/return/<int:borrowing_id>",
    methods=["POST"]
)
@role_required("Admin", "Staff")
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
@role_required("Admin", "Staff")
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
@role_required("Admin", "Staff")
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

# =========================================================
# REPORTS MANAGEMENT
# =========================================================

@app.route("/reports")
def reports():

    # -----------------------------------------
    # GENERAL SYSTEM STATISTICS
    # -----------------------------------------

    total_equipment = Equipment.query.count()

    total_components = Component.query.count()

    total_laboratories = Laboratory.query.count()

    total_suppliers = Supplier.query.count()

    total_borrowings = Borrowing.query.count()

    total_maintenance = Maintenance.query.count()

    total_stock_transactions = StockTransaction.query.count()


    # -----------------------------------------
    # EQUIPMENT STATISTICS
    # -----------------------------------------

    total_equipment_quantity = (
        db.session.query(
            func.coalesce(func.sum(Equipment.quantity), 0)
        ).scalar()
    )

    available_equipment_quantity = (
        db.session.query(
            func.coalesce(
                func.sum(Equipment.available_quantity), 0
            )
        ).scalar()
    )


    # -----------------------------------------
    # COMPONENT STATISTICS
    # -----------------------------------------

    total_component_quantity = (
        db.session.query(
            func.coalesce(func.sum(Component.quantity), 0)
        ).scalar()
    )

    low_stock_components = Component.query.filter(
        Component.quantity <= Component.minimum_stock
    ).count()


    # -----------------------------------------
    # MAINTENANCE STATISTICS
    # -----------------------------------------

    total_maintenance_cost = (
        db.session.query(
            func.coalesce(func.sum(Maintenance.cost), 0)
        ).scalar()
    )


    # -----------------------------------------
    # DISPLAY REPORTS PAGE
    # -----------------------------------------

    return render_template(
        "reports.html",

        total_equipment=total_equipment,
        total_components=total_components,
        total_laboratories=total_laboratories,
        total_suppliers=total_suppliers,
        total_borrowings=total_borrowings,
        total_maintenance=total_maintenance,
        total_stock_transactions=total_stock_transactions,

        total_equipment_quantity=total_equipment_quantity,
        available_equipment_quantity=available_equipment_quantity,

        total_component_quantity=total_component_quantity,
        low_stock_components=low_stock_components,

        total_maintenance_cost=total_maintenance_cost
    )
    # =========================================================
# DETAILED EQUIPMENT ANALYTICS
# =========================================================

@app.route("/reports/equipment")
def equipment_report():

    # -------------------------------------------------
    # 1. GENERAL EQUIPMENT STATISTICS
    # -------------------------------------------------

    total_records = Equipment.query.count()

    total_quantity = (
        db.session.query(
            func.coalesce(func.sum(Equipment.quantity), 0)
        ).scalar()
    )

    available_quantity = (
        db.session.query(
            func.coalesce(func.sum(Equipment.available_quantity), 0)
        ).scalar()
    )

    borrowed_quantity = max(
        total_quantity - available_quantity,
        0
    )

    damaged_equipment = Equipment.query.filter(
        or_(
            func.lower(Equipment.condition) == "damaged",
            func.lower(Equipment.status) == "damaged"
        )
    ).count()

    # -------------------------------------------------
    # 2. EQUIPMENT GROUPED BY CATEGORY
    # -------------------------------------------------

    category_report = (
        db.session.query(
            Equipment.category,
            func.count(Equipment.id).label("total_records"),
            func.coalesce(
                func.sum(Equipment.quantity), 0
            ).label("total_quantity"),
            func.coalesce(
                func.sum(Equipment.available_quantity), 0
            ).label("available_quantity")
        )
        .group_by(Equipment.category)
        .order_by(Equipment.category)
        .all()
    )

    # -------------------------------------------------
    # 3. EQUIPMENT GROUPED BY CONDITION
    # -------------------------------------------------

    condition_report = (
        db.session.query(
            Equipment.condition,
            func.count(Equipment.id).label("total_records"),
            func.coalesce(
                func.sum(Equipment.quantity), 0
            ).label("total_quantity")
        )
        .group_by(Equipment.condition)
        .order_by(Equipment.condition)
        .all()
    )

    # -------------------------------------------------
    # 4. EQUIPMENT GROUPED BY LABORATORY
    # -------------------------------------------------

    laboratory_report = (
        db.session.query(
            Laboratory.name.label("laboratory_name"),
            func.count(Equipment.id).label("total_records"),
            func.coalesce(
                func.sum(Equipment.quantity), 0
            ).label("total_quantity"),
            func.coalesce(
                func.sum(Equipment.available_quantity), 0
            ).label("available_quantity")
        )
        .outerjoin(
            Equipment,
            Equipment.laboratory_id == Laboratory.id
        )
        .group_by(Laboratory.id, Laboratory.name)
        .order_by(Laboratory.name)
        .all()
    )

    # -------------------------------------------------
    # 5. COMPLETE EQUIPMENT INVENTORY
    # -------------------------------------------------

    equipment_items = (
        Equipment.query
        .order_by(Equipment.name.asc())
        .all()
    )

    # -------------------------------------------------
    # 6. DISPLAY EQUIPMENT REPORT
    # -------------------------------------------------

    return render_template(
        "equipment_report.html",

        total_records=total_records,
        total_quantity=total_quantity,
        available_quantity=available_quantity,
        borrowed_quantity=borrowed_quantity,
        damaged_equipment=damaged_equipment,

        category_report=category_report,
        condition_report=condition_report,
        laboratory_report=laboratory_report,

        equipment_items=equipment_items
    )
    
# =========================================================
# DETAILED COMPONENT AND STOCK ANALYTICS
# =========================================================

@app.route("/reports/components")
def component_report():

    # -------------------------------------------------
    # 1. GENERAL COMPONENT STATISTICS
    # -------------------------------------------------

    total_records = Component.query.count()

    total_quantity = (
        db.session.query(
            func.coalesce(func.sum(Component.quantity), 0)
        ).scalar()
    )

    low_stock_count = Component.query.filter(
        Component.quantity <= Component.minimum_stock
    ).count()

    out_of_stock_count = Component.query.filter(
        Component.quantity <= 0
    ).count()

    sufficient_stock_count = Component.query.filter(
        Component.quantity > Component.minimum_stock
    ).count()

    # -------------------------------------------------
    # 2. COMPONENTS GROUPED BY CATEGORY
    # -------------------------------------------------

    category_report = (
        db.session.query(
            Component.category,
            func.count(Component.id).label("total_records"),
            func.coalesce(
                func.sum(Component.quantity), 0
            ).label("total_quantity")
        )
        .group_by(Component.category)
        .order_by(Component.category)
        .all()
    )

    # -------------------------------------------------
    # 3. COMPONENTS GROUPED BY LABORATORY
    # -------------------------------------------------

    laboratory_report = (
        db.session.query(
            Laboratory.name.label("laboratory_name"),
            func.count(Component.id).label("total_records"),
            func.coalesce(
                func.sum(Component.quantity), 0
            ).label("total_quantity")
        )
        .outerjoin(
            Component,
            Component.laboratory_id == Laboratory.id
        )
        .group_by(
            Laboratory.id,
            Laboratory.name
        )
        .order_by(Laboratory.name)
        .all()
    )

    # -------------------------------------------------
    # 4. LOW-STOCK COMPONENT DETAILS
    # -------------------------------------------------

    low_stock_components = (
        Component.query
        .filter(
            Component.quantity <= Component.minimum_stock
        )
        .order_by(Component.quantity.asc())
        .all()
    )

    # -------------------------------------------------
    # 5. COMPLETE COMPONENT INVENTORY
    # -------------------------------------------------

    component_items = (
        Component.query
        .order_by(Component.name.asc())
        .all()
    )

    # -------------------------------------------------
    # 6. STOCK TRANSACTION STATISTICS
    # -------------------------------------------------

    total_transactions = StockTransaction.query.filter_by(
        item_type="Component"
    ).count()

    stock_in_count = StockTransaction.query.filter_by(
        item_type="Component",
        transaction_type="Stock In"
    ).count()

    stock_out_count = StockTransaction.query.filter_by(
        item_type="Component",
        transaction_type="Stock Out"
    ).count()

    adjustment_count = StockTransaction.query.filter_by(
        item_type="Component",
        transaction_type="Adjustment"
    ).count()

    # Total stock received
    total_stock_in = (
        db.session.query(
            func.coalesce(
                func.sum(StockTransaction.quantity), 0
            )
        )
        .filter(
            StockTransaction.item_type == "Component",
            StockTransaction.transaction_type == "Stock In"
        )
        .scalar()
    )

    # Total stock issued
    total_stock_out = (
        db.session.query(
            func.coalesce(
                func.sum(StockTransaction.quantity), 0
            )
        )
        .filter(
            StockTransaction.item_type == "Component",
            StockTransaction.transaction_type == "Stock Out"
        )
        .scalar()
    )

    # -------------------------------------------------
    # 7. RECENT STOCK TRANSACTIONS
    # -------------------------------------------------

    transactions = (
        StockTransaction.query
        .filter_by(item_type="Component")
        .order_by(StockTransaction.id.desc())
        .limit(50)
        .all()
    )

    # Match transaction item IDs to component records.
    component_lookup = {
        component.id: component
        for component in Component.query.all()
    }

    # -------------------------------------------------
    # 8. DISPLAY COMPONENT ANALYTICS
    # -------------------------------------------------

    return render_template(
        "component_report.html",

        total_records=total_records,
        total_quantity=total_quantity,

        low_stock_count=low_stock_count,
        out_of_stock_count=out_of_stock_count,
        sufficient_stock_count=sufficient_stock_count,

        category_report=category_report,
        laboratory_report=laboratory_report,

        low_stock_components=low_stock_components,
        component_items=component_items,

        total_transactions=total_transactions,
        stock_in_count=stock_in_count,
        stock_out_count=stock_out_count,
        adjustment_count=adjustment_count,

        total_stock_in=total_stock_in,
        total_stock_out=total_stock_out,

        transactions=transactions,
        component_lookup=component_lookup
    )
    
# ============================================================
# DOWNLOADABLE PDF AND EXCEL REPORTS
# ============================================================

def get_report_data():
    """Collect current inventory data from the database."""

    equipment_list = Equipment.query.order_by(Equipment.id).all()
    component_list = Component.query.order_by(Component.id).all()
    transaction_list = StockTransaction.query.order_by(
        StockTransaction.id.desc()
    ).all()

    laboratories = {
        lab.id: lab.name
        for lab in Laboratory.query.all()
    }

    suppliers = {
        supplier.id: supplier.name
        for supplier in Supplier.query.all()
    }

    equipment_by_id = {
        item.id: item.name
        for item in equipment_list
    }

    components_by_id = {
        item.id: item.name
        for item in component_list
    }

    total_equipment_quantity = sum(
        item.quantity or 0 for item in equipment_list
    )

    available_equipment_quantity = sum(
        item.available_quantity or 0 for item in equipment_list
    )

    total_component_quantity = sum(
        item.quantity or 0 for item in component_list
    )

    low_stock_components = [
        item for item in component_list
        if (item.quantity or 0) <= (item.minimum_stock or 0)
    ]

    total_maintenance_cost = sum(
        item.cost or 0 for item in Maintenance.query.all()
    )

    summary = [
        ("Equipment Records", len(equipment_list)),
        ("Total Equipment Quantity", total_equipment_quantity),
        ("Available Equipment Quantity", available_equipment_quantity),
        ("Component Records", len(component_list)),
        ("Total Component Quantity", total_component_quantity),
        ("Low Stock Components", len(low_stock_components)),
        ("Laboratories", Laboratory.query.count()),
        ("Suppliers", Supplier.query.count()),
        ("Borrowing Records", Borrowing.query.count()),
        ("Maintenance Records", Maintenance.query.count()),
        ("Total Stock Transactions", len(transaction_list)),
        ("Total Maintenance Cost", round(total_maintenance_cost, 2)),
    ]

    return {
        "equipment": equipment_list,
        "components": component_list,
        "transactions": transaction_list,
        "laboratories": laboratories,
        "suppliers": suppliers,
        "equipment_by_id": equipment_by_id,
        "components_by_id": components_by_id,
        "summary": summary,
    }


def format_report_date(value):
    """Convert dates into readable strings."""

    if value is None:
        return ""

    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d %H:%M")

    return str(value)


def style_excel_sheet(ws):
    """Apply consistent formatting to an Excel worksheet."""

    header_fill = PatternFill(
        fill_type="solid",
        fgColor="1F4E78"
    )

    header_font = Font(
        bold=True,
        color="FFFFFF"
    )

    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center"
        )

    ws.freeze_panes = "A2"

    if ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = ws.dimensions

    for column_cells in ws.columns:
        max_length = 0
        column_letter = get_column_letter(column_cells[0].column)

        for cell in column_cells:
            cell_length = len(str(cell.value or ""))
            max_length = max(max_length, cell_length)

        ws.column_dimensions[column_letter].width = min(
            max(max_length + 3, 12),
            40
        )


def create_excel_report(data):
    """Create an Excel workbook containing inventory reports."""

    workbook = Workbook()

    # ---------------- SUMMARY SHEET ----------------

    summary_sheet = workbook.active
    summary_sheet.title = "Summary"

    summary_sheet.append(["LABORATORY INVENTORY REPORT"])
    summary_sheet.append(["Generated On", datetime.now().strftime("%Y-%m-%d %H:%M")])
    summary_sheet.append([])
    summary_sheet.append(["Report Item", "Value"])

    for item, value in data["summary"]:
        summary_sheet.append([item, value])

    # Style the summary sheet.
    summary_sheet["A1"].font = Font(
        bold=True,
        size=16,
        color="1F4E78"
    )

    summary_sheet["A4"].font = Font(bold=True, color="FFFFFF")
    summary_sheet["B4"].font = Font(bold=True, color="FFFFFF")

    summary_sheet["A4"].fill = PatternFill(
        fill_type="solid",
        fgColor="1F4E78"
    )

    summary_sheet["B4"].fill = PatternFill(
        fill_type="solid",
        fgColor="1F4E78"
    )

    summary_sheet.column_dimensions["A"].width = 35
    summary_sheet.column_dimensions["B"].width = 25

    # ---------------- EQUIPMENT SHEET ----------------

    equipment_sheet = workbook.create_sheet("Equipment")

    equipment_sheet.append([
        "ID",
        "Equipment Code",
        "Name",
        "Category",
        "Brand",
        "Model",
        "Serial Number",
        "Quantity",
        "Available Quantity",
        "Condition",
        "Status",
        "Laboratory",
        "Supplier"
    ])

    for item in data["equipment"]:
        equipment_sheet.append([
            item.id,
            item.equipment_code,
            item.name,
            item.category,
            item.brand,
            item.model,
            item.serial_number,
            item.quantity,
            item.available_quantity,
            item.condition,
            item.status,
            data["laboratories"].get(item.laboratory_id, ""),
            data["suppliers"].get(item.supplier_id, "")
        ])

    # ---------------- COMPONENTS SHEET ----------------

    component_sheet = workbook.create_sheet("Components")

    component_sheet.append([
        "ID",
        "Component Code",
        "Name",
        "Category",
        "Value",
        "Quantity",
        "Minimum Stock",
        "Laboratory"
    ])

    for item in data["components"]:
        component_sheet.append([
            item.id,
            item.component_code,
            item.name,
            item.category,
            item.value,
            item.quantity,
            item.minimum_stock,
            data["laboratories"].get(item.laboratory_id, "")
        ])

    # ---------------- STOCK TRANSACTIONS SHEET ----------------

    transaction_sheet = workbook.create_sheet("Stock Transactions")

    transaction_sheet.append([
        "Transaction ID",
        "Item Type",
        "Item Name",
        "Item ID",
        "Transaction Type",
        "Quantity",
        "Notes",
        "Date"
    ])

    for item in data["transactions"]:

        if item.item_type == "Component":
            item_name = data["components_by_id"].get(
                item.item_id,
                "Unknown Component"
            )

        elif item.item_type == "Equipment":
            item_name = data["equipment_by_id"].get(
                item.item_id,
                "Unknown Equipment"
            )

        else:
            item_name = "Unknown Item"

        transaction_sheet.append([
            item.id,
            item.item_type,
            item_name,
            item.item_id,
            item.transaction_type,
            item.quantity,
            item.notes,
            format_report_date(item.created_at)
        ])

    # Apply formatting to data sheets.
    for sheet in [
        equipment_sheet,
        component_sheet,
        transaction_sheet
    ]:
        style_excel_sheet(sheet)

    # Save workbook into memory.
    output = BytesIO()
    workbook.save(output)
    output.seek(0)

    return output


def create_pdf_table(rows, column_widths=None):
    """Create a formatted PDF table."""

    styles = getSampleStyleSheet()

    cell_style = ParagraphStyle(
        "ReportCell",
        parent=styles["BodyText"],
        fontSize=7,
        leading=9
    )

    header_style = ParagraphStyle(
        "ReportHeader",
        parent=styles["BodyText"],
        fontSize=7,
        leading=9,
        textColor=colors.white
    )

    formatted_rows = []

    for row_index, row in enumerate(rows):
        formatted_row = []

        for value in row:
            safe_value = str(value if value is not None else "")

            if row_index == 0:
                formatted_row.append(
                    Paragraph(
                        "<b>" + safe_value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") + "</b>",
                        header_style
                    )
                )
            else:
                formatted_row.append(
                    Paragraph(
                        safe_value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
                        cell_style
                    )
                )

        formatted_rows.append(formatted_row)

    table = Table(
        formatted_rows,
        colWidths=column_widths,
        repeatRows=1
    )

    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [
            colors.white,
            colors.HexColor("#F2F6FA")
        ]),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))

    return table


def create_pdf_report(data):
    """Generate the overall laboratory inventory PDF report."""

    output = BytesIO()

    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        rightMargin=25,
        leftMargin=25,
        topMargin=30,
        bottomMargin=30
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Title"],
        fontSize=18,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#1F4E78")
    )

    section_style = styles["Heading2"]

    story = []

    # ---------------- TITLE ----------------

    story.append(
        Paragraph(
            "LABORATORY INVENTORY MANAGEMENT SYSTEM",
            title_style
        )
    )

    story.append(
        Paragraph(
            "Overall Inventory Report",
            styles["Heading2"]
        )
    )

    story.append(
        Paragraph(
            "Generated on: " + datetime.now().strftime("%Y-%m-%d %H:%M"),
            styles["Normal"]
        )
    )

    story.append(Spacer(1, 15))

    # ---------------- SUMMARY ----------------

    story.append(
        Paragraph("System Summary", section_style)
    )

    summary_rows = [
        ["Report Item", "Value"]
    ]

    for item, value in data["summary"]:
        summary_rows.append([item, value])

    story.append(
        create_pdf_table(
            summary_rows,
            column_widths=[250, 150]
        )
    )

    story.append(Spacer(1, 20))

    # ---------------- EQUIPMENT ----------------

    story.append(
        Paragraph("Equipment Inventory", section_style)
    )

    equipment_rows = [[
        "Code",
        "Name",
        "Category",
        "Brand",
        "Quantity",
        "Available",
        "Condition",
        "Laboratory"
    ]]

    for item in data["equipment"]:
        equipment_rows.append([
            item.equipment_code,
            item.name,
            item.category or "",
            item.brand or "",
            item.quantity,
            item.available_quantity,
            item.condition or "",
            data["laboratories"].get(item.laboratory_id, "")
        ])

    if len(equipment_rows) == 1:
        equipment_rows.append(["No equipment records found.", "", "", "", "", "", "", ""])

    story.append(
        create_pdf_table(
            equipment_rows,
            column_widths=[75, 115, 80, 80, 55, 55, 75, 110]
        )
    )

    story.append(Spacer(1, 20))

    # ---------------- COMPONENTS ----------------

    story.append(
        Paragraph("Component Inventory", section_style)
    )

    component_rows = [[
        "Code",
        "Name",
        "Category",
        "Value",
        "Quantity",
        "Minimum Stock",
        "Laboratory"
    ]]

    for item in data["components"]:
        component_rows.append([
            item.component_code,
            item.name,
            item.category or "",
            item.value or "",
            item.quantity,
            item.minimum_stock,
            data["laboratories"].get(item.laboratory_id, "")
        ])

    if len(component_rows) == 1:
        component_rows.append(["No component records found.", "", "", "", "", "", ""])

    story.append(
        create_pdf_table(
            component_rows,
            column_widths=[80, 120, 85, 75, 65, 80, 120]
        )
    )

    story.append(Spacer(1, 20))

    # ---------------- STOCK TRANSACTIONS ----------------

    story.append(
        Paragraph("Stock Transaction History", section_style)
    )

    transaction_rows = [[
        "ID",
        "Item Type",
        "Item Name",
        "Transaction Type",
        "Quantity",
        "Notes",
        "Date"
    ]]

    for item in data["transactions"]:
        if item.item_type == "Component":
            item_name = data["components_by_id"].get(
                item.item_id,
                "Unknown Component"
            )
        elif item.item_type == "Equipment":
            item_name = data["equipment_by_id"].get(
                item.item_id,
                "Unknown Equipment"
            )
        else:
            item_name = "Unknown Item"

        transaction_rows.append([
            item.id,
            item.item_type,
            item_name,
            item.transaction_type,
            item.quantity,
            item.notes or "",
            format_report_date(item.created_at)
        ])

    if len(transaction_rows) == 1:
        transaction_rows.append(["No stock transactions found.", "", "", "", "", "", ""])

    story.append(
        create_pdf_table(
            transaction_rows,
            column_widths=[35, 65, 110, 85, 55, 180, 110]
        )
    )

    document.build(story)

    output.seek(0)

    return output


# ============================================================
# PDF DOWNLOAD ROUTE
# ============================================================

@app.route("/reports/download/pdf")
def download_reports_pdf():

    data = get_report_data()
    pdf_file = create_pdf_report(data)

    filename = (
        "laboratory_inventory_report_"
        + datetime.now().strftime("%Y%m%d_%H%M%S")
        + ".pdf"
    )

    return send_file(
        pdf_file,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename
    )


# ============================================================
# EXCEL DOWNLOAD ROUTE
# ============================================================

@app.route("/reports/download/excel")
def download_reports_excel():

    data = get_report_data()
    excel_file = create_excel_report(data)

    filename = (
        "laboratory_inventory_report_"
        + datetime.now().strftime("%Y%m%d_%H%M%S")
        + ".xlsx"
    )

    return send_file(
        excel_file,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename
    )
    # =========================================================
# QR CODE MANAGEMENT
# =========================================================

@app.route("/qr-codes")
def qr_management():

    equipment_items = (
        Equipment.query
        .order_by(Equipment.name.asc())
        .all()
    )

    return render_template(
        "qr_management.html",
        equipment_items=equipment_items
    )
    # =========================================================
# QR CODE SCANNER
# =========================================================

@app.route("/qr-scanner")
def qr_scanner():
    return render_template("qr_scanner.html")
    # =========================================================
# GENERATE MISSING EQUIPMENT QR CODES
# =========================================================

@app.route("/qr-codes/generate-missing", methods=["POST"])
def generate_missing_qr_codes():

    equipment_items = Equipment.query.all()

    generated_count = 0

    try:
        for equipment in equipment_items:

            qr_folder = os.path.join(
                app.root_path,
                "static",
                "qr_codes"
            )

            qr_filename = equipment.qr_code

            qr_file_exists = (
                qr_filename
                and os.path.isfile(
                    os.path.join(qr_folder, qr_filename)
                )
            )

            # Generate a QR code if it is missing
            # or its image file does not exist.
            if not qr_file_exists:

                generate_equipment_qr(equipment)
                generated_count += 1

        db.session.commit()

        if generated_count > 0:
            flash(
                f"{generated_count} QR code(s) generated successfully.",
                "success"
            )
        else:
            flash(
                "All equipment already has valid QR codes.",
                "info"
            )

    except Exception:
        db.session.rollback()

        app.logger.exception(
            "Error generating missing equipment QR codes"
        )

        flash(
            "An error occurred while generating QR codes.",
            "error"
        )

    return redirect(url_for("qr_management"))
# =========================================================
# QR SCANNING HISTORY
# =========================================================

@app.route("/qr-scan-history")
def qr_scan_history():

    search = request.args.get("search", "").strip()
    result_filter = request.args.get("result", "").strip()
    method_filter = request.args.get("method", "").strip()

    # Start with all QR scan records
    logs_query = QRScanLog.query

    # Search by equipment code, equipment name, or message
    if search:
        search_term = f"%{search}%"

        logs_query = logs_query.filter(
            or_(
                QRScanLog.equipment_code.ilike(search_term),
                QRScanLog.equipment_name.ilike(search_term),
                QRScanLog.message.ilike(search_term)
            )
        )

    # Filter by verification result
    if result_filter in ["Verified", "Failed"]:
        logs_query = logs_query.filter(
            QRScanLog.verification_result == result_filter
        )

    # Filter by scanning method
    if method_filter in ["Webcam", "Image Upload"]:
        logs_query = logs_query.filter(
            QRScanLog.scan_method == method_filter
        )

    # Display newest scans first
    scan_logs = logs_query.order_by(
        QRScanLog.scanned_at.desc()
    ).all()

    # Overall statistics
    total_scans = QRScanLog.query.count()

    successful_scans = QRScanLog.query.filter_by(
        verification_result="Verified"
    ).count()

    failed_scans = QRScanLog.query.filter_by(
        verification_result="Failed"
    ).count()

    webcam_scans = QRScanLog.query.filter_by(
        scan_method="Webcam"
    ).count()

    image_upload_scans = QRScanLog.query.filter_by(
        scan_method="Image Upload"
    ).count()

    return render_template(
        "qr_scan_history.html",
        scan_logs=scan_logs,
        total_scans=total_scans,
        successful_scans=successful_scans,
        failed_scans=failed_scans,
        webcam_scans=webcam_scans,
        image_upload_scans=image_upload_scans,
        search=search,
        result_filter=result_filter,
        method_filter=method_filter
    )



if __name__ == "__main__":
    

    with app.app_context():
        db.create_all()

    app.run(
    host="0.0.0.0",
    port=5000,
    debug=True
)
    
