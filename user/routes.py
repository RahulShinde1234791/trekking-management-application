from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from auth.routes import get_current_user, is_valid_phone, role_required
from extensions import db
from models import Booking, Trek
from utils import parse_int, update_booking_status

from . import user_bp

@user_bp.route("/user/dashboard")
@role_required("trekker")
def user_dashboard():
    user = get_current_user()

    open_treks = (
        Trek.query
        .filter_by(status="Open")
        .order_by(Trek.start_date.asc().nullslast(), Trek.name.asc())
        .limit(5)
        .all()
    )

    bookings = (
        Booking.query
        .options(joinedload(Booking.trek))
        .filter_by(user_id=user.id)
        .order_by(Booking.booking_date.desc(), Booking.id.desc())
        .all()
    )

    booked_trek_ids = {
        booking.trek_id
        for booking in bookings
        if booking.status == "Booked"
    }

    return render_template(
        "user/dashboard.html",
        open_treks=open_treks,
        bookings=bookings,
        booked_trek_ids=booked_trek_ids,
    )


@user_bp.route("/user/profile", methods=["GET", "POST"])
@role_required("trekker")
def user_profile():
    user = get_current_user()

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()

        if not name:
            flash("Name is required.", "danger")
            return render_template("user/profile.html", user=user)

        if len(name) > 100:
            flash("Name is too long.", "danger")
            return render_template("user/profile.html", user=user)

        if not is_valid_phone(phone):
            flash("Please enter a valid phone number.", "danger")
            return render_template("user/profile.html", user=user)

        user.name = name
        user.phone = phone
        db.session.commit()

        flash("Profile updated successfully.", "success")
        return redirect(url_for("user.user_profile"))

    return render_template("user/profile.html", user=user)


@user_bp.route("/user/treks")
@role_required("trekker")
def user_treks():
    difficulty = request.args.get("difficulty", "").strip()
    location = request.args.get("location", "").strip()

    treks_query = Trek.query.filter_by(status="Open")

    if difficulty:
        treks_query = treks_query.filter(Trek.difficulty == difficulty)

    if location:
        treks_query = treks_query.filter(
            Trek.location.ilike(f"%{location}%")
        )

    treks = (
        treks_query
        .order_by(Trek.start_date.asc().nullslast(), Trek.name.asc())
        .all()
    )

    user_bookings = {
        booking.trek_id: booking
        for booking in Booking.query.filter_by(
            user_id=get_current_user().id
        ).all()
        if booking.status == "Booked"
    }

    return render_template(
        "user/treks.html",
        treks=treks,
        difficulty=difficulty,
        location=location,
        user_bookings=user_bookings,
    )


@user_bp.route("/user/treks/<int:trek_id>/book", methods=["POST"])
@role_required("trekker")
def book_trek(trek_id):
    user = get_current_user()
    trek = (
        Trek.query
        .with_for_update()
        .filter_by(id=trek_id)
        .first_or_404()
    )

    existing_booking = Booking.query.filter(
        Booking.user_id == user.id,
        Booking.trek_id == trek.id,
        Booking.status == "Booked",
    ).first()

    if existing_booking:
        flash("You already have a booking record for this trek.", "warning")
        return redirect(url_for("user.user_treks"))

    if trek.status != "Open":
        flash("This trek is not open for booking.", "danger")
        return redirect(url_for("user.user_treks"))

    if trek.available_slots <= 0:
        flash("This trek is full.", "danger")
        return redirect(url_for("user.user_treks"))

    booking = Booking(
        user_id=user.id,
        trek_id=trek.id,
        status="Booked",
        payment_status="Pending",
    )

    db.session.add(booking)
    slot_update = db.session.execute(
        db.update(Trek)
        .where(Trek.id == trek.id)
        .where(Trek.status == "Open")
        .where(Trek.available_slots > 0)
        .values(available_slots=Trek.available_slots - 1)
    )
    if slot_update.rowcount != 1:
        db.session.rollback()
        flash("This trek is no longer open or is full.", "danger")
        return redirect(url_for("user.user_treks"))

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("You already have an active booking for this trek.", "warning")
        return redirect(url_for("user.user_treks"))

    flash("Trek booked successfully.", "success")
    if trek.price > 0:
        return redirect(url_for("user.pay_booking", booking_id=booking.id))
    return redirect(url_for("user.user_history"))


@user_bp.route("/user/bookings/<int:booking_id>/pay", methods=["GET", "POST"])
@role_required("trekker")
def pay_booking(booking_id):
    booking = (
        Booking.query
        .options(joinedload(Booking.trek))
        .filter_by(
            id=booking_id,
            user_id=get_current_user().id,
        )
        .first_or_404()
    )

    if booking.status != "Booked":
        flash("Only active bookings can be paid.", "warning")
        return redirect(url_for("user.user_history"))

    if booking.trek.status in {"Completed", "Archived"}:
        flash("Payments cannot be made for completed or archived treks.", "warning")
        return redirect(url_for("user.user_history"))

    if booking.payment_status == "Paid":
        flash("This booking is already paid.", "info")
        return redirect(url_for("user.user_history"))

    if booking.payment_status == "Refunded":
        flash("Refunded bookings cannot be paid.", "warning")
        return redirect(url_for("user.user_history"))

    if request.method == "POST":
        action = request.form.get("action", "success").strip()
        if action == "fail":
            booking.payment_status = "Failed"
            db.session.commit()
            flash("Payment failed. You can retry from your trekking history.", "danger")
            return redirect(url_for("user.user_history"))

        booking.payment_status = "Paid"
        db.session.commit()
        flash("Payment completed successfully.", "success")
        return redirect(url_for("user.user_history"))

    return render_template("user/payment.html", booking=booking)


@user_bp.route("/user/history")
@role_required("trekker")
def user_history():
    page = max(1, parse_int(request.args.get("page"), fallback=1))
    pagination = (
        Booking.query
        .options(joinedload(Booking.trek))
        .filter_by(user_id=get_current_user().id)
        .order_by(Booking.booking_date.desc(), Booking.id.desc())
        .paginate(page=page, per_page=20, error_out=False)
    )

    return render_template(
        "user/history.html",
        bookings=pagination.items,
        pagination=pagination,
    )


@user_bp.route(
    "/user/bookings/<int:booking_id>/cancel",
    methods=["POST"],
)
@role_required("trekker")
def cancel_booking(booking_id):
    booking = Booking.query.filter_by(
        id=booking_id,
        user_id=get_current_user().id,
    ).first_or_404()

    if booking.status != "Booked":
        flash("Only booked treks can be cancelled.", "warning")
        return redirect(url_for("user.user_history"))

    if booking.trek.status not in {"Open", "Closed"}:
        flash(
            "Bookings can only be cancelled while the trek is Open or Closed.",
            "warning",
        )
        return redirect(url_for("user.user_history"))

    message, category = update_booking_status(booking, "Cancelled")
    db.session.commit()

    flash(message, category)
    return redirect(url_for("user.user_history"))