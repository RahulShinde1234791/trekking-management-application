from extensions import db
from models import Booking, StaffProfile, Trek, TrekkerProfile

def parse_int(value, fallback=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback

def generate_staff_code():
    last_profile = (
        StaffProfile.query
        .order_by(StaffProfile.id.desc())
        .first()
    )

    next_number = 1 if last_profile is None else last_profile.id + 1

    return f"STF-{next_number:04d}"


def generate_trekker_code():
    last_profile = (
        TrekkerProfile.query
        .order_by(TrekkerProfile.id.desc())
        .first()
    )

    next_number = 1 if last_profile is None else last_profile.id + 1

    return f"TRK-{next_number:04d}"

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