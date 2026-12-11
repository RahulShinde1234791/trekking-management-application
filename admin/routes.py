from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload
from werkzeug.security import generate_password_hash

from auth.routes import is_valid_email, is_valid_phone, role_required
from constants import DIFFICULTIES, PAYMENT_STATUSES, TREK_STATUSES
from extensions import db
from models import Booking, StaffProfile, Trek, User, TrekkerProfile
from utils import (
    commit_user_with_unique_profile_code,
    complete_booked_participants,
    generate_staff_code,
    parse_int,
)

from . import admin_bp


@admin_bp.route("/admin/dashboard")
@role_required("admin")
def admin_dashboard():
    stats = {
        "treks": Trek.query.count(),
        "trekkers": User.query.filter_by(role="trekker").count(),
        "staff": User.query.filter_by(role="staff").count(),
        "bookings": Booking.query.count(),
    }

    recent_bookings = (
        Booking.query
        .options(joinedload(Booking.user), joinedload(Booking.trek))
        .order_by(Booking.booking_date.desc(), Booking.id.desc())
        .limit(5)
        .all()
    )

    pending_staff = (
        User.query
        .filter_by(role="staff", status="pending")
        .order_by(User.created_at.desc())
        .all()
    )

    return render_template(
        "admin/dashboard.html",
        stats=stats,
        recent_bookings=recent_bookings,
        pending_staff=pending_staff,
    )


def parse_date(value):
    if not value:
        return None

    return datetime.strptime(value, "%Y-%m-%d").date()


def get_approved_staff():
    return (
        User.query.filter_by(role="staff", status="active")
        .join(StaffProfile)
        .filter(StaffProfile.approval_status == "approved")
        .order_by(User.name.asc())
        .all()
    )


def build_trek_from_form(trek):
    try:
        duration_days = int(request.form.get("duration_days", "0"))
        available_slots = int(request.form.get("available_slots", "0"))
        price = int(request.form.get("price", "0") or 0)
        start_date = parse_date(request.form.get("start_date"))
        end_date = parse_date(request.form.get("end_date"))
    except ValueError:
        flash("Duration, slots, price, and dates must be valid.", "danger")
        return None

    name = request.form.get("name", "").strip()
    location = request.form.get("location", "").strip()
    difficulty = request.form.get("difficulty", "").strip()

    if difficulty not in DIFFICULTIES:
        flash("Invalid difficulty.", "danger")
        return None

    status = request.form.get("status", "Pending").strip()

    if status not in TREK_STATUSES or status == "Archived":
        flash("Invalid trek status.", "danger")
        return None

    assigned_staff_raw = request.form.get("assigned_staff_id", "").strip()

    if assigned_staff_raw:
        try:
            assigned_staff_id = int(assigned_staff_raw)
        except ValueError:
            flash("Invalid staff selection.", "danger")
            return None

        staff = User.query.filter_by(
            id=assigned_staff_id,
            role="staff",
            status="active"
        ).first()

        if (
            not staff
            or not staff.staff_profile
            or staff.staff_profile.approval_status != "approved"
        ):
            flash("Selected staff member is not approved.", "danger")
            return None
    else:
        assigned_staff_id = None

    if not name or not location or not difficulty:
        flash("Trek name, location, and difficulty are required.", "danger")
        return None

    if len(name) > 120 or len(location) > 120:
        flash("Trek name and location must be 120 characters or fewer.", "danger")
        return None

    if duration_days <= 0 or available_slots < 0 or price < 0:
        flash(
            "Duration must be positive, and slots and price cannot be negative.",
            "danger",
        )
        return None

    if start_date and end_date and end_date < start_date:
        flash("End date cannot be before start date.", "danger")
        return None

    trek.name = name
    trek.location = location
    trek.difficulty = difficulty
    trek.duration_days = duration_days
    trek.available_slots = available_slots
    trek.price = price
    trek.status = status
    trek.start_date = start_date
    trek.end_date = end_date
    trek.assigned_staff_id = assigned_staff_id

    return trek


@admin_bp.route("/admin/treks")
@role_required("admin")
def admin_treks():
    query = request.args.get("q", "").strip()
    page = max(1, parse_int(request.args.get("page"), fallback=1))

    treks_query = Trek.query.options(joinedload(Trek.assigned_staff))

    if query:
        treks_query = treks_query.filter(
            db.or_(
                Trek.name.ilike(f"%{query}%"),
                Trek.location.ilike(f"%{query}%"),
                Trek.id == parse_int(query, fallback=-1),
            )
        )

    pagination = (
        treks_query
        .order_by(Trek.start_date.asc().nullslast(), Trek.name.asc())
        .paginate(page=page, per_page=20, error_out=False)
    )

    staff_members = get_approved_staff()

    return render_template(
        "admin/treks.html",
        treks=pagination.items,
        pagination=pagination,
        staff_members=staff_members,
        query=query,
    )


@admin_bp.route("/admin/treks/create", methods=["GET", "POST"])
@role_required("admin")
def create_trek():
    staff_members = get_approved_staff()

    if request.method == "POST":
        trek = build_trek_from_form(Trek())

        if trek is None:
            return render_template(
                "admin/trek_form.html",
                trek=None,
                staff_members=staff_members,
            )

        db.session.add(trek)
        db.session.commit()

        flash("Trek created successfully.", "success")
        return redirect(url_for("admin.admin_treks"))

    return render_template(
        "admin/trek_form.html",
        trek=None,
        staff_members=staff_members,
    )


@admin_bp.route("/admin/treks/<int:trek_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_trek(trek_id):
    trek = Trek.query.filter_by(id=trek_id).first_or_404()

    if trek.status == "Archived":
        flash("Archived treks cannot be edited.", "warning")
        return redirect(url_for("admin.admin_treks"))

    staff_members = get_approved_staff()

    if request.method == "POST":
        updated_trek = build_trek_from_form(trek)

        if updated_trek is None:
            return render_template(
                "admin/trek_form.html",
                trek=trek,
                staff_members=staff_members,
            )

        if updated_trek.status == "Completed":
            complete_booked_participants(updated_trek)

        db.session.commit()
        flash("Trek updated successfully.", "success")
        return redirect(url_for("admin.admin_treks"))

    return render_template(
        "admin/trek_form.html",
        trek=trek,
        staff_members=staff_members,
    )

@admin_bp.route("/admin/treks/<int:trek_id>/delete", methods=["POST"])
@role_required("admin")
def delete_trek(trek_id):
    trek = Trek.query.filter_by(id=trek_id).first_or_404()

    active_booking = Booking.query.filter_by(
        trek_id=trek.id,
        status="Booked",
    ).first()
    if active_booking:
        flash(
            "Cannot archive a trek with active bookings. Cancel or complete them first.",
            "warning",
        )
        return redirect(url_for("admin.admin_treks"))

    trek.status = "Archived"
    trek.assigned_staff_id = None

    db.session.commit()

    flash("Trek archived successfully.", "info")
    return redirect(url_for("admin.admin_treks"))

@admin_bp.route("/admin/treks/<int:trek_id>/restore", methods=["POST"])
@role_required("admin")
def restore_trek(trek_id):
    trek = Trek.query.filter_by(id=trek_id).first_or_404()

    if trek.status != "Archived":
        flash("Only archived treks can be restored.", "warning")
        return redirect(url_for("admin.admin_treks"))

    trek.status = "Closed"

    db.session.commit()

    flash("Trek restored successfully.", "success")
    return redirect(url_for("admin.admin_treks"))

@admin_bp.route("/admin/treks/<int:trek_id>/assign", methods=["POST"])
@role_required("admin")
def assign_staff(trek_id):
    trek = Trek.query.filter_by(id=trek_id).first_or_404()

    if trek.status == "Archived":
        flash("Archived treks cannot be modified.", "warning")
        return redirect(url_for("admin.admin_treks"))

    staff_id = parse_int(
        request.form.get("assigned_staff_id"),
        fallback=None,
    )

    if staff_id is None:
        trek.assigned_staff_id = None
    else:
        staff = (
            User.query
            .filter_by(
                id=staff_id,
                role="staff",
                status="active",
            )
            .join(StaffProfile)
            .filter(StaffProfile.approval_status == "approved")
            .first()
        )

        if not staff:
            flash("Please select an approved staff member.", "danger")
            return redirect(url_for("admin.admin_treks"))

        trek.assigned_staff_id = staff.id

    db.session.commit()

    flash("Staff assignment updated.", "success")
    return redirect(url_for("admin.admin_treks"))

@admin_bp.route("/admin/staff")
@role_required("admin")
def admin_staff():
    query = request.args.get("q", "").strip()
    page = max(1, parse_int(request.args.get("page"), fallback=1))

    staff_query = (
        User.query
        .options(
            joinedload(User.staff_profile),
            selectinload(User.assigned_treks),
        )
        .join(StaffProfile)
        .filter(User.role == "staff")
    )

    if query:
        staff_query = staff_query.filter(
            db.or_(
                User.name.ilike(f"%{query}%"),
                User.email.ilike(f"%{query}%"),
                StaffProfile.staff_code.ilike(f"%{query}%"),
                User.id == parse_int(query, fallback=-1),
            )
        )

    pagination = (
        staff_query
        .order_by(User.created_at.desc())
        .paginate(page=page, per_page=20, error_out=False)
    )

    return render_template(
        "admin/staff.html",
        staff_members=pagination.items,
        pagination=pagination,
        query=query,
    )

@admin_bp.route("/admin/staff/create", methods=["GET", "POST"])
@role_required("admin")
def create_staff():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        contact_details = request.form.get("contact_details", "").strip()
        experience_years = request.form.get("experience_years", "0").strip()
        bio = request.form.get("bio", "").strip()
        new_password = request.form.get("password", "")
        password = request.form.get("password", "")

        if not name or not email or not password:
            flash("Name, email, and password are required.", "danger")
            return render_template("admin/staff_form.html")

        if len(name) > 100:
            flash("Name is too long.", "danger")
            return render_template("admin/staff_form.html")

        if len(email) > 120 or not is_valid_email(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("admin/staff_form.html")

        if len(contact_details) > 150:
            flash("Contact details must be 150 characters or fewer.", "danger")
            return render_template("admin/staff_form.html")

        if len(password) < 8:
            flash("Password must be at least 8 characters.", "danger")
            return render_template("admin/staff_form.html")

        if not is_valid_phone(phone):
            flash("Please enter a valid phone number.", "danger")
            return render_template("admin/staff_form.html")

        if User.query.filter_by(email=email).first():
            flash("An account with this email already exists.", "danger")
            return render_template("admin/staff_form.html")

        try:
            experience_value = max(0, int(experience_years or 0))
        except ValueError:
            flash("Experience must be a number.", "danger")
            return render_template("admin/staff_form.html")

        staff = User(
            name=name,
            email=email,
            phone=phone,
            password_hash=generate_password_hash(password),
            role="staff",
            status="active",
        )

        profile = StaffProfile(
            contact_details=contact_details,
            experience_years=experience_value,
            approval_status="approved",
            bio=bio,
        )
        staff.staff_profile = profile

        try:
            commit_user_with_unique_profile_code(
                staff,
                profile,
                "staff_code",
                generate_staff_code,
                "STF",
            )
        except IntegrityError:
            flash("An account with this email already exists.", "danger")
            return render_template("admin/staff_form.html")

        flash("Staff member added and approved.", "success")
        return redirect(url_for("admin.admin_staff"))

    return render_template("admin/staff_form.html")

@admin_bp.route("/admin/staff/<int:user_id>/approve", methods=["POST"])
@role_required("admin")
def approve_staff(user_id):
    staff = User.query.filter_by(id=user_id, role="staff").first_or_404()

    if staff.status == "deactivated":
        flash(
            "Deactivated staff accounts cannot be reactivated.",
            "warning",
        )
        return redirect(url_for("admin.admin_staff"))

    staff.status = "active"

    if staff.staff_profile:
        staff.staff_profile.approval_status = "approved"

    db.session.commit()

    flash("Staff member approved.", "success")
    return redirect(url_for("admin.admin_staff"))

@admin_bp.route("/admin/staff/<int:user_id>/blacklist", methods=["POST"])
@role_required("admin")
def blacklist_staff(user_id):
    staff = User.query.filter_by(
        id=user_id,
        role="staff",
    ).first_or_404()

    if staff.status == "deactivated":
        flash(
            "Deactivated staff accounts cannot be changed.",
            "warning",
        )
        return redirect(url_for("admin.admin_staff"))

    staff.status = "blacklisted"

    if staff.staff_profile:
        staff.staff_profile.approval_status = "rejected"

    for trek in staff.assigned_treks:
        trek.assigned_staff_id = None

    db.session.commit()

    flash("Staff member blacklisted.", "warning")
    return redirect(url_for("admin.admin_staff"))


@admin_bp.route("/admin/staff/<int:user_id>/activate", methods=["POST"])
@role_required("admin")
def activate_staff(user_id):
    staff = User.query.filter_by(id=user_id, role="staff").first_or_404()

    if staff.status == "deactivated":
        flash(
            "Deactivated staff accounts cannot be reactivated.",
            "warning",
        )
        return redirect(url_for("admin.admin_staff"))

    staff.status = "active"

    if staff.staff_profile:
        staff.staff_profile.approval_status = "approved"

    db.session.commit()

    flash("Staff member activated.", "success")
    return redirect(url_for("admin.admin_staff"))


@admin_bp.route("/admin/staff/<int:user_id>/deactivate", methods=["POST"])
@role_required("admin")
def deactivate_staff(user_id):
    staff = User.query.filter_by(
        id=user_id,
        role="staff",
    ).first_or_404()

    if staff.status == "deactivated":
        flash("This staff account is already deactivated.", "info")
        return redirect(url_for("admin.admin_staff"))

    staff.status = "deactivated"

    for trek in staff.assigned_treks:
        trek.assigned_staff_id = None

    db.session.commit()

    flash("Staff account deactivated successfully.", "success")
    return redirect(url_for("admin.admin_staff"))

@admin_bp.route("/admin/users")
@role_required("admin")
def admin_users():
    query = request.args.get("q", "").strip()
    page = max(1, parse_int(request.args.get("page"), fallback=1))

    users_query = (
        User.query
        .options(
            joinedload(User.trekker_profile),
            selectinload(User.bookings),
        )
        .join(TrekkerProfile)
        .filter(User.role == "trekker")
    )

    if query:
        users_query = users_query.filter(
            db.or_(
                User.name.ilike(f"%{query}%"),
                User.email.ilike(f"%{query}%"),
                TrekkerProfile.trekker_code.ilike(f"%{query}%"),
                User.id == parse_int(query, fallback=-1),
            )
        )

    pagination = (
        users_query
        .order_by(User.created_at.desc())
        .paginate(page=page, per_page=20, error_out=False)
    )

    return render_template(
        "admin/users.html",
        users=pagination.items,
        pagination=pagination,
        query=query,
    )

@admin_bp.route("/admin/users/<int:user_id>/blacklist", methods=["POST"])
@role_required("admin")
def blacklist_user(user_id):
    user = User.query.filter_by(
        id=user_id,
        role="trekker",
    ).first_or_404()

    if user.status == "deactivated":
        flash(
            "Deactivated accounts cannot be blacklisted.",
            "warning",
        )
        return redirect(url_for("admin.admin_users"))

    user.status = "blacklisted"
    db.session.commit()

    flash("User blacklisted.", "warning")
    return redirect(url_for("admin.admin_users"))

@admin_bp.route("/admin/users/<int:user_id>/activate", methods=["POST"])
@role_required("admin")
def activate_user(user_id):
    user = User.query.filter_by(
        id=user_id,
        role="trekker",
    ).first_or_404()

    if user.status == "deactivated":
        flash(
            "Deactivated accounts cannot be reactivated.",
            "warning",
        )
        return redirect(url_for("admin.admin_users"))

    user.status = "active"
    db.session.commit()

    flash("User activated.", "success")
    return redirect(url_for("admin.admin_users"))

@admin_bp.route("/admin/users/<int:user_id>/deactivate", methods=["POST"])
@role_required("admin")
def deactivate_user(user_id):
    user = User.query.filter_by(
        id=user_id,
        role="trekker",
    ).first_or_404()

    if user.status == "deactivated":
        flash("This account is already deactivated.", "info")
        return redirect(url_for("admin.admin_users"))

    user.status = "deactivated"
    db.session.commit()

    flash("Trekker account deactivated successfully.", "success")
    return redirect(url_for("admin.admin_users"))

@admin_bp.route("/admin/staff/<int:user_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_staff(user_id):
    staff = User.query.filter_by(id=user_id, role="staff").first_or_404()

    if not staff.staff_profile:
        flash("Staff profile not found.", "danger")
        return redirect(url_for("admin.admin_staff"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        contact_details = request.form.get("contact_details", "").strip()
        experience_years = request.form.get("experience_years", "0").strip()
        bio = request.form.get("bio", "").strip()
        new_password = request.form.get("password", "")

        if not name or not email:
            flash("Name and email are required.", "danger")
            return render_template("admin/staff_form.html", staff=staff, edit_mode=True)

        if len(name) > 100:
            flash("Name is too long.", "danger")
            return render_template("admin/staff_form.html", staff=staff, edit_mode=True)

        if len(email) > 120 or not is_valid_email(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("admin/staff_form.html", staff=staff, edit_mode=True)

        if len(contact_details) > 150:
            flash("Contact details must be 150 characters or fewer.", "danger")
            return render_template("admin/staff_form.html", staff=staff, edit_mode=True)

        if not is_valid_phone(phone):
            flash("Please enter a valid phone number.", "danger")
            return render_template("admin/staff_form.html", staff=staff, edit_mode=True)

        existing_user = User.query.filter(
            User.email == email,
            User.id != staff.id,
        ).first()

        if existing_user:
            flash("An account with this email already exists.", "danger")
            return render_template("admin/staff_form.html", staff=staff, edit_mode=True)

        try:
            experience_value = max(0, int(experience_years or 0))
        except ValueError:
            flash("Experience must be a number.", "danger")
            return render_template("admin/staff_form.html", staff=staff, edit_mode=True)

        if new_password and len(new_password) < 8:
            flash("Password must be at least 8 characters.", "danger")
            return render_template("admin/staff_form.html", staff=staff, edit_mode=True)

        staff.name = name
        staff.email = email
        staff.phone = phone
        if new_password:
            staff.password_hash = generate_password_hash(new_password)
        staff.staff_profile.contact_details = contact_details
        staff.staff_profile.experience_years = experience_value
        staff.staff_profile.bio = bio

        db.session.commit()

        flash("Staff member updated successfully.", "success")
        return redirect(url_for("admin.admin_staff"))

    return render_template(
        "admin/staff_form.html",
        staff=staff,
        edit_mode=True,
    )

@admin_bp.route("/admin/bookings")
@role_required("admin")
def admin_bookings():
    query = request.args.get("q", "").strip()
    page = max(1, parse_int(request.args.get("page"), fallback=1))

    bookings_query = (
        Booking.query
        .options(joinedload(Booking.user), joinedload(Booking.trek))
        .join(User, Booking.user_id == User.id)
        .join(Trek, Booking.trek_id == Trek.id)
    )

    if query:
        bookings_query = bookings_query.filter(
            db.or_(
                User.name.ilike(f"%{query}%"),
                Trek.name.ilike(f"%{query}%"),
                Booking.id == parse_int(query, fallback=-1),
            )
        )

    pagination = (
        bookings_query
        .order_by(Booking.booking_date.desc(), Booking.id.desc())
        .paginate(page=page, per_page=20, error_out=False)
    )

    return render_template(
        "admin/bookings.html",
        bookings=pagination.items,
        pagination=pagination,
        query=query,
    )


@admin_bp.route("/admin/bookings/<int:booking_id>/payment", methods=["POST"])
@role_required("admin")
def update_booking_payment(booking_id):
    booking = Booking.query.filter_by(id=booking_id).first_or_404()
    payment_status = request.form.get("payment_status", "").strip()

    if payment_status not in PAYMENT_STATUSES:
        flash("Invalid payment status.", "danger")
        return redirect(url_for("admin.admin_bookings"))

    if booking.status == "Cancelled" and payment_status == "Paid":
        flash("Cancelled bookings cannot be marked as Paid.", "danger")
        return redirect(url_for("admin.admin_bookings"))

    booking.payment_status = payment_status
    db.session.commit()

    flash("Payment status updated.", "success")
    return redirect(url_for("admin.admin_bookings"))