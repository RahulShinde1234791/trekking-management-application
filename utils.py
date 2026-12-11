import secrets

from sqlalchemy.exc import IntegrityError

from extensions import db
from models import Booking, StaffProfile, Trek, TrekkerProfile, User

def parse_int(value, fallback=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback

def _next_profile_code(model, code_column, prefix):
    max_id = db.session.query(db.func.max(model.id)).scalar() or 0
    candidate_num = max_id + 1
    while (
        db.session.query(model.id)
        .filter(code_column == f"{prefix}-{candidate_num:04d}")
        .first()
        is not None
    ):
        candidate_num += 1
    return f"{prefix}-{candidate_num:04d}"


def generate_staff_code():
    return _next_profile_code(StaffProfile, StaffProfile.staff_code, "STF")


def generate_trekker_code():
    return _next_profile_code(TrekkerProfile, TrekkerProfile.trekker_code, "TRK")


def commit_user_with_unique_profile_code(
    user,
    profile,
    code_attr,
    code_generator,
    prefix,
    max_retries=5,
):
    """Persist user + profile, retrying profile code generation on code collisions."""
    for _ in range(max_retries):
        setattr(profile, code_attr, code_generator())
        try:
            db.session.add(user)
            db.session.commit()
            return
        except IntegrityError:
            db.session.rollback()
            if User.query.filter_by(email=user.email).first():
                raise

    setattr(profile, code_attr, f"{prefix}-{secrets.token_hex(4).upper()}")
    db.session.add(user)
    db.session.commit()

def update_booking_status(booking, new_status):
    old_status = booking.status

    valid_statuses = {"Booked", "Cancelled", "Completed"}

    if new_status not in valid_statuses:
        return "Invalid booking status.", "danger"

    if old_status == new_status:
        return "Booking status unchanged.", "info"

    # Completed is a terminal state.
    if old_status == "Completed":
        return (
            "Completed bookings cannot be changed.",
            "danger",
        )

    # Cancelled -> Booked
    if old_status == "Cancelled" and new_status == "Booked":
        if booking.trek.status != "Open":
            return (
                "Cancelled bookings can be restored only when the trek is Open.",
                "danger",
            )

        active_booking = Booking.query.filter(
            Booking.id != booking.id,
            Booking.user_id == booking.user_id,
            Booking.trek_id == booking.trek_id,
            Booking.status == "Booked",
        ).first()

        if active_booking:
            return (
                "This trek already has an active booking.",
                "danger",
            )

        if booking.trek.available_slots <= 0:
            return (
                "Cannot restore booking because the trek is full.",
                "danger",
            )

        restored = db.session.execute(
            db.update(Trek)
            .where(Trek.id == booking.trek_id)
            .where(Trek.status == "Open")
            .where(Trek.available_slots > 0)
            .values(available_slots=Trek.available_slots - 1)
        ).rowcount

        if restored != 1:
            return (
                "Cannot restore booking because the trek is full.",
                "danger",
            )

        if booking.payment_status == "Refunded":
            booking.payment_status = "Pending"

    # Booked -> Cancelled
    if old_status == "Booked" and new_status == "Cancelled":
        if booking.trek.status in {"Completed", "Archived"}:
            return (
                "Bookings cannot be cancelled for completed or archived treks.",
                "danger",
            )

        db.session.execute(
            db.update(Trek)
            .where(Trek.id == booking.trek_id)
            .values(available_slots=Trek.available_slots + 1)
        )
        if booking.payment_status == "Paid":
            booking.payment_status = "Refunded"
            booking.status = new_status
            return "Booking cancelled and payment refunded.", "success"

    # Cancelled -> Completed is not allowed.
    if old_status == "Cancelled" and new_status == "Completed":
        return (
            "Cancelled bookings cannot be marked as completed.",
            "danger",
        )

    booking.status = new_status
    return "Booking status updated.", "success"


def complete_booked_participants(trek):
    """Mark all active Booked participants on a completed trek as Completed."""
    for booking in trek.bookings:
        if booking.status == "Booked":
            booking.status = "Completed"