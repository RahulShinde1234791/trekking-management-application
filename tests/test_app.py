import os

import pytest

os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app import create_app
from models import StaffProfile, Trek, TrekkerProfile, User, Booking
from werkzeug.security import generate_password_hash
from extensions import db
from utils import (
    generate_staff_code,
    generate_trekker_code,
    update_booking_status,
)

@pytest.fixture
def app():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-secret-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED": False,
    })

    with app.app_context():
        db.create_all()

    yield app

    with app.app_context():
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def test_404_page(client):
    response = client.get("/this-page-does-not-exist")

    assert response.status_code == 404
    assert b"Page Not Found" in response.data

def test_403_page(client, app):
    @app.route("/test-forbidden")
    def test_forbidden():
        from flask import abort
        abort(403)

    response = client.get("/test-forbidden")

    assert response.status_code == 403
    assert b"Access Forbidden" in response.data


def test_500_page(client, app):
    @app.route("/test-server-error")
    def test_server_error():
        raise RuntimeError("Intentional test error")

    app.config["PROPAGATE_EXCEPTIONS"] = False

    response = client.get("/test-server-error")

    assert response.status_code == 500
    assert b"Something Went Wrong" in response.data

def test_user_registration_hashes_password(client, app):
    response = client.post(
        "/register/user",
        data={
            "name": "Test User",
            "email": "testuser@example.com",
            "phone": "9876543210",
            "password": "testpassword123",
        },
    )

    assert response.status_code == 302

    with app.app_context():
        user = User.query.filter_by(email="testuser@example.com").first()

        assert user is not None
        assert user.password_hash != "testpassword123"

def test_user_can_login_with_correct_password(client, app):
    with app.app_context():
        user = User(
            name="Login Test",
            email="login@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    response = client.post(
        "/login",
        data={
            "email": "login@example.com",
            "password": "password123",
        },
    )

    assert response.status_code == 302

    with client.session_transaction() as session:
        assert session["user_id"] == user_id

def test_user_cannot_login_with_wrong_password(client, app):
    with app.app_context():
        user = User(
            name="Login Test",
            email="wrong-password@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        db.session.add(user)
        db.session.commit()

    response = client.post(
        "/login",
        data={
            "email": "wrong-password@example.com",
            "password": "wrongpassword",
        },
    )

    assert response.status_code == 200

    with client.session_transaction() as session:
        assert "user_id" not in session

def test_blacklisted_user_cannot_login(client, app):
    with app.app_context():
        user = User(
            name="Blacklisted User",
            email="blacklisted@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="blacklisted",
        )
        db.session.add(user)
        db.session.commit()

    response = client.post(
        "/login",
        data={
            "email": "blacklisted@example.com",
            "password": "password123",
        },
    )

    assert response.status_code == 200

    with client.session_transaction() as session:
        assert "user_id" not in session


def test_deactivated_user_cannot_login(client, app):
    with app.app_context():
        user = User(
            name="Deactivated User",
            email="deactivated@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="deactivated",
        )
        db.session.add(user)
        db.session.commit()

    response = client.post(
        "/login",
        data={
            "email": "deactivated@example.com",
            "password": "password123",
        },
    )

    assert response.status_code == 200

    with client.session_transaction() as session:
        assert "user_id" not in session

def test_admin_can_deactivate_trekker(client, app):
    # Create separate test accounts in the in-memory database.
    with app.app_context():
        admin = User(
            name="Test Admin",
            email="testadmin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        trekker = User(
            name="Test Trekker",
            email="testtrekker@example.com",
            password_hash=generate_password_hash("trekkerpassword"),
            role="trekker",
            status="active",
        )

        db.session.add_all([admin, trekker])
        db.session.commit()

        admin_id = admin.id
        trekker_id = trekker.id

    # Simulate an authenticated admin session.
    with client.session_transaction() as session:
        session["user_id"] = admin_id

    # Request deactivation through the actual admin route.
    response = client.post(
        f"/admin/users/{trekker_id}/deactivate",
        follow_redirects=False,
    )

    assert response.status_code == 302

    # Confirm that the trekker was deactivated.
    with app.app_context():
        trekker = db.session.get(User, trekker_id)

        assert trekker is not None
        assert trekker.status == "deactivated"


def test_admin_cannot_reactivate_deactivated_trekker(client, app):
    with app.app_context():
        admin = User(
            name="Test Admin",
            email="reactivation-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        trekker = User(
            name="Deactivated Trekker",
            email="permanent-test@example.com",
            password_hash=generate_password_hash("trekkerpassword"),
            role="trekker",
            status="deactivated",
        )

        db.session.add_all([admin, trekker])
        db.session.commit()

        admin_id = admin.id
        trekker_id = trekker.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    response = client.post(
        f"/admin/users/{trekker_id}/activate",
        follow_redirects=False,
    )

    assert response.status_code == 302

    with app.app_context():
        trekker = db.session.get(User, trekker_id)

        assert trekker is not None
        assert trekker.status == "deactivated"


def test_deactivating_trekker_preserves_booking_history(client, app):
    with app.app_context():
        admin = User(
            name="Test Admin",
            email="history-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )

        trekker = User(
            name="History Test Trekker",
            email="history-trekker@example.com",
            password_hash=generate_password_hash("trekkerpassword"),
            role="trekker",
            status="active",
        )

        trek = Trek(
            name="History Test Trek",
            location="Test Location",
            difficulty="Easy",
            duration_days=2,
            available_slots=5,
            status="Open",
        )

        db.session.add_all([admin, trekker, trek])
        db.session.flush()

        booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Booked",
            payment_status="Paid",
        )
        db.session.add(booking)
        db.session.commit()

        admin_id = admin.id
        trekker_id = trekker.id
        booking_id = booking.id

    # Authenticate as the temporary admin.
    with client.session_transaction() as session:
        session["user_id"] = admin_id

    # Deactivate the trekker.
    response = client.post(
        f"/admin/users/{trekker_id}/deactivate",
        follow_redirects=False,
    )

    assert response.status_code == 302

    # Verify that the account and booking still exist.
    with app.app_context():
        trekker = db.session.get(User, trekker_id)
        booking = db.session.get(Booking, booking_id)

        assert trekker is not None
        assert trekker.status == "deactivated"

        assert booking is not None
        assert booking.user_id == trekker_id
        assert booking.status == "Booked"
        assert booking.payment_status == "Paid"


def test_admin_cannot_blacklist_deactivated_staff(client, app):
    with app.app_context():
        admin = User(
            name="Test Admin",
            email="staff-guard-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )

        staff = User(
            name="Deactivated Staff",
            email="deactivated-staff@example.com",
            password_hash=generate_password_hash("staffpassword"),
            role="staff",
            status="deactivated",
        )

        db.session.add_all([admin, staff])
        db.session.commit()

        admin_id = admin.id
        staff_id = staff.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    response = client.post(
        f"/admin/staff/{staff_id}/blacklist",
        follow_redirects=False,
    )

    assert response.status_code == 302

    with app.app_context():
        staff = db.session.get(User, staff_id)

        assert staff is not None
        assert staff.status == "deactivated"

def test_completed_booking_does_not_prevent_new_booking(app):
    with app.app_context():
        trekker = User(
            name="Rebooking Test",
            email="rebooking@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )

        trek = Trek(
            name="Rebooking Test Trek",
            location="Test Location",
            difficulty="Easy",
            duration_days=2,
            available_slots=5,
            status="Open",
        )

        db.session.add_all([trekker, trek])
        db.session.flush()

        completed_booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Completed",
            payment_status="Paid",
        )

        db.session.add(completed_booking)
        db.session.commit()

        new_booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Booked",
            payment_status="Pending",
        )

        db.session.add(new_booking)
        db.session.commit()

        bookings = Booking.query.filter_by(
            user_id=trekker.id,
            trek_id=trek.id,
        ).all()

        assert len(bookings) == 2
        assert {booking.status for booking in bookings} == {
            "Completed",
            "Booked",
        }

def test_duplicate_active_booking_is_rejected(app):
    with app.app_context():
        trekker = User(
            name="Duplicate Test",
            email="duplicate@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )

        trek = Trek(
            name="Duplicate Test Trek",
            location="Test Location",
            difficulty="Easy",
            duration_days=2,
            available_slots=5,
            status="Open",
        )

        db.session.add_all([trekker, trek])
        db.session.flush()

        first_booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Booked",
            payment_status="Pending",
        )

        db.session.add(first_booking)
        db.session.commit()

        duplicate_booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Booked",
            payment_status="Pending",
        )

        db.session.add(duplicate_booking)

        with pytest.raises(Exception):
            db.session.commit()

        db.session.rollback()

        bookings = Booking.query.filter_by(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Booked",
        ).all()

        assert len(bookings) == 1

def test_completed_booking_status_cannot_be_changed(app):
    with app.app_context():
        trekker = User(
            name="Completed Test",
            email="completed@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )

        trek = Trek(
            name="Completed Test Trek",
            location="Test Location",
            difficulty="Easy",
            duration_days=2,
            available_slots=5,
            status="Open",
        )

        db.session.add_all([trekker, trek])
        db.session.flush()

        booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Completed",
            payment_status="Paid",
        )

        db.session.add(booking)
        db.session.commit()

        message, category = update_booking_status(booking, "Cancelled")

        assert message == "Completed bookings cannot be changed."
        assert category == "danger"
        assert booking.status == "Completed"

def test_booking_status_transitions_update_slots_correctly(app):
    with app.app_context():
        trekker = User(
            name="Slot Test",
            email="slots@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )

        trek = Trek(
            name="Slot Test Trek",
            location="Test Location",
            difficulty="Easy",
            duration_days=2,
            available_slots=4,
            status="Open",
        )

        db.session.add_all([trekker, trek])
        db.session.flush()

        booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Booked",
            payment_status="Pending",
        )

        db.session.add(booking)
        db.session.commit()

        message, category = update_booking_status(booking, "Cancelled")
        assert category == "success"
        assert booking.status == "Cancelled"
        assert trek.available_slots == 5

        message, category = update_booking_status(booking, "Booked")
        assert category == "success"
        assert booking.status == "Booked"
        assert trek.available_slots == 4

        message, category = update_booking_status(booking, "Completed")
        assert category == "success"
        assert booking.status == "Completed"
        assert trek.available_slots == 4


def test_cancelled_booking_cannot_be_restored_when_active_booking_exists(app):
    with app.app_context():
        trekker = User(
            name="Duplicate Restoration",
            email="duplicate-restoration@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )

        trek = Trek(
            name="Duplicate Restoration Trek",
            location="Test Location",
            difficulty="Easy",
            duration_days=2,
            available_slots=4,
            status="Open",
        )

        db.session.add_all([trekker, trek])
        db.session.flush()

        active_booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Booked",
            payment_status="Pending",
        )
        cancelled_booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Cancelled",
            payment_status="Pending",
        )

        db.session.add_all([active_booking, cancelled_booking])
        db.session.commit()

        original_slots = trek.available_slots
        message, category = update_booking_status(
            cancelled_booking,
            "Booked",
        )

        assert message == "This trek already has an active booking."
        assert category == "danger"
        assert cancelled_booking.status == "Cancelled"
        assert trek.available_slots == original_slots


def test_cancelled_booking_allows_new_booking_through_route(client, app):
    with app.app_context():
        trekker = User(
            name="Route Rebooking Test",
            email="route-rebooking@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )

        trek = Trek(
            name="Route Rebooking Trek",
            location="Test Location",
            difficulty="Easy",
            duration_days=2,
            available_slots=4,
            status="Open",
        )

        db.session.add_all([trekker, trek])
        db.session.flush()

        previous_booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Cancelled",
            payment_status="Pending",
        )

        db.session.add(previous_booking)
        db.session.commit()

        trekker_id = trekker.id
        trek_id = trek.id

    with client.session_transaction() as session:
        session["user_id"] = trekker_id

    response = client.post(
        f"/user/treks/{trek_id}/book",
        follow_redirects=False,
    )

    assert response.status_code == 302

    with app.app_context():
        bookings = Booking.query.filter_by(
            user_id=trekker_id,
            trek_id=trek_id,
        ).all()

        trek = db.session.get(Trek, trek_id)

        assert len(bookings) == 2
        assert {booking.status for booking in bookings} == {
            "Cancelled",
            "Booked",
        }
        assert trek.available_slots == 3


def test_full_trek_route_does_not_create_booking_or_decrement_slots(client, app):
    with app.app_context():
        trekker = User(
            name="Full Trek User",
            email="full-trek-user@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        trek = Trek(
            name="Full Trek",
            location="Test Location",
            difficulty="Easy",
            duration_days=2,
            available_slots=0,
            status="Open",
        )
        db.session.add_all([trekker, trek])
        db.session.commit()
        trekker_id = trekker.id
        trek_id = trek.id

    with client.session_transaction() as session:
        session["user_id"] = trekker_id

    response = client.post(
        f"/user/treks/{trek_id}/book",
        follow_redirects=False,
    )

    assert response.status_code == 302

    with app.app_context():
        assert Booking.query.filter_by(
            user_id=trekker_id,
            trek_id=trek_id,
        ).count() == 0
        assert db.session.get(Trek, trek_id).available_slots == 0


def test_admin_cannot_create_staff_with_invalid_email_or_short_password(client, app):
    with app.app_context():
        admin = User(
            name="Validation Admin",
            email="validation-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    invalid_email_response = client.post(
        "/admin/staff/create",
        data={
            "name": "Invalid Email Staff",
            "email": "not-an-email",
            "phone": "",
            "contact_details": "",
            "experience_years": "2",
            "password": "validpassword",
        },
        follow_redirects=False,
    )

    short_password_response = client.post(
        "/admin/staff/create",
        data={
            "name": "Short Password Staff",
            "email": "short-password@example.com",
            "phone": "",
            "contact_details": "",
            "experience_years": "2",
            "password": "short",
        },
        follow_redirects=False,
    )

    assert invalid_email_response.status_code == 200
    assert short_password_response.status_code == 200

    with app.app_context():
        assert User.query.filter_by(
            email="not-an-email",
        ).first() is None
        assert User.query.filter_by(
            email="short-password@example.com",
        ).first() is None


def test_create_app_rejects_missing_or_example_secret_key(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        create_app()

    monkeypatch.setenv("SECRET_KEY", "replace-with-a-long-random-secret")
    with pytest.raises(RuntimeError):
        create_app()


def test_trekker_cannot_cancel_ongoing_or_completed_booking_via_route(client, app):
    with app.app_context():
        trekker = User(
            name="Cancel Guard Trekker",
            email="cancel-guard@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        ongoing_trek = Trek(
            name="Ongoing Trek",
            location="Himalayas",
            difficulty="Moderate",
            duration_days=4,
            available_slots=3,
            status="Ongoing",
        )
        db.session.add_all([trekker, ongoing_trek])
        db.session.flush()

        booking = Booking(
            user_id=trekker.id,
            trek_id=ongoing_trek.id,
            status="Booked",
            payment_status="Paid",
        )
        db.session.add(booking)
        db.session.commit()
        trekker_id = trekker.id
        trek_id = ongoing_trek.id
        booking_id = booking.id

    with client.session_transaction() as session:
        session["user_id"] = trekker_id

    response = client.post(
        f"/user/bookings/{booking_id}/cancel",
        follow_redirects=False,
    )
    assert response.status_code == 302

    with app.app_context():
        booking = db.session.get(Booking, booking_id)
        trek = db.session.get(Trek, trek_id)
        assert booking.status == "Booked"
        assert trek.available_slots == 3


def test_admin_create_staff_saves_bio(client, app):
    with app.app_context():
        admin = User(
            name="Bio Admin",
            email="bio-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    response = client.post(
        "/admin/staff/create",
        data={
            "name": "Guide With Bio",
            "email": "guide-bio@example.com",
            "phone": "9876543210",
            "contact_details": "Radio Ch 4",
            "experience_years": "5",
            "bio": "Certified high-altitude mountain guide.",
            "password": "validpassword",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302

    with app.app_context():
        staff = User.query.filter_by(email="guide-bio@example.com").first()
        assert staff is not None
        assert staff.staff_profile is not None
        assert staff.staff_profile.bio == "Certified high-altitude mountain guide."


def test_admin_completing_trek_completes_booked_participants(client, app):
    with app.app_context():
        admin = User(
            name="Complete Admin",
            email="complete-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        trekker1 = User(
            name="Booked Trekker",
            email="booked-trekker@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        trekker2 = User(
            name="Cancelled Trekker",
            email="cancelled-trekker@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        trek = Trek(
            name="Summit Trek",
            location="Ladakh",
            difficulty="Hard",
            duration_days=6,
            available_slots=2,
            status="Ongoing",
        )
        db.session.add_all([admin, trekker1, trekker2, trek])
        db.session.flush()

        b1 = Booking(user_id=trekker1.id, trek_id=trek.id, status="Booked")
        b2 = Booking(user_id=trekker2.id, trek_id=trek.id, status="Cancelled")
        db.session.add_all([b1, b2])
        db.session.commit()

        admin_id = admin.id
        trek_id = trek.id
        b1_id = b1.id
        b2_id = b2.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    response = client.post(
        f"/admin/treks/{trek_id}/edit",
        data={
            "name": "Summit Trek",
            "location": "Ladakh",
            "difficulty": "Hard",
            "duration_days": "6",
            "available_slots": "2",
            "status": "Completed",
            "start_date": "",
            "end_date": "",
            "assigned_staff_id": "",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302

    with app.app_context():
        assert db.session.get(Booking, b1_id).status == "Completed"
        assert db.session.get(Booking, b2_id).status == "Cancelled"


def test_admin_blacklist_staff_unassigns_treks(client, app):
    with app.app_context():
        admin = User(
            name="Blacklist Admin",
            email="blacklist-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        staff = User(
            name="Assigned Staff",
            email="assigned-staff@example.com",
            password_hash=generate_password_hash("staffpassword"),
            role="staff",
            status="active",
        )
        staff.staff_profile = StaffProfile(
            staff_code="STF-9001",
            approval_status="approved",
        )
        db.session.add_all([admin, staff])
        db.session.flush()

        trek = Trek(
            name="Assigned Trek",
            location="Sikkim",
            difficulty="Easy",
            duration_days=3,
            available_slots=5,
            status="Open",
            assigned_staff_id=staff.id,
        )
        db.session.add(trek)
        db.session.commit()
        admin_id = admin.id
        staff_id = staff.id
        trek_id = trek.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    response = client.post(
        f"/admin/staff/{staff_id}/blacklist",
        follow_redirects=False,
    )
    assert response.status_code == 302

    with app.app_context():
        assert db.session.get(User, staff_id).status == "blacklisted"
        assert db.session.get(Trek, trek_id).assigned_staff_id is None


def test_staff_profile_invalid_experience_does_not_mutate_db(client, app):
    with app.app_context():
        staff = User(
            name="Original Guide",
            email="profile-guide@example.com",
            password_hash=generate_password_hash("staffpassword"),
            role="staff",
            status="active",
        )
        staff.staff_profile = StaffProfile(
            staff_code="STF-9002",
            approval_status="approved",
            experience_years=3,
            bio="Original bio",
        )
        db.session.add(staff)
        db.session.commit()
        staff_id = staff.id

    with client.session_transaction() as session:
        session["user_id"] = staff_id

    response = client.post(
        "/staff/profile",
        data={
            "name": "Changed Name",
            "phone": "9876543210",
            "experience_years": "not-a-number",
            "contact_details": "New contact",
            "bio": "Changed bio",
        },
        follow_redirects=False,
    )
    assert response.status_code == 200

    with app.app_context():
        staff = db.session.get(User, staff_id)
        assert staff.name == "Original Guide"
        assert staff.staff_profile.experience_years == 3
        assert staff.staff_profile.bio == "Original bio"


def test_pending_trekker_cannot_login(client, app):
    with app.app_context():
        user = User(
            name="Pending Trekker",
            email="pending-trekker@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="pending",
        )
        db.session.add(user)
        db.session.commit()

    response = client.post(
        "/login",
        data={
            "email": "pending-trekker@example.com",
            "password": "password123",
        },
    )
    assert response.status_code == 200
    with client.session_transaction() as session:
        assert "user_id" not in session


def test_staff_cannot_access_unassigned_trek(client, app):
    with app.app_context():
        staff1 = User(
            name="Staff One",
            email="staff1@example.com",
            password_hash=generate_password_hash("staffpassword"),
            role="staff",
            status="active",
        )
        staff1.staff_profile = StaffProfile(
            staff_code="STF-9003",
            approval_status="approved",
        )
        staff2 = User(
            name="Staff Two",
            email="staff2@example.com",
            password_hash=generate_password_hash("staffpassword"),
            role="staff",
            status="active",
        )
        staff2.staff_profile = StaffProfile(
            staff_code="STF-9004",
            approval_status="approved",
        )
        db.session.add_all([staff1, staff2])
        db.session.flush()

        trek = Trek(
            name="Private Trek",
            location="Manali",
            difficulty="Easy",
            duration_days=2,
            available_slots=4,
            status="Open",
            assigned_staff_id=staff2.id,
        )
        db.session.add(trek)
        db.session.commit()
        staff1_id = staff1.id
        trek_id = trek.id

    with client.session_transaction() as session:
        session["user_id"] = staff1_id

    get_res = client.get(f"/staff/treks/{trek_id}")
    post_res = client.post(
        f"/staff/treks/{trek_id}/update",
        data={"available_slots": "10", "status": "Closed"},
    )
    assert get_res.status_code == 404
    assert post_res.status_code == 404


def test_logout_requires_post_and_clears_session(client, app):
    with app.app_context():
        user = User(
            name="Logout User",
            email="logout-user@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    with client.session_transaction() as session:
        session["user_id"] = user_id

    get_res = client.get("/logout")
    assert get_res.status_code == 405
    with client.session_transaction() as session:
        assert session["user_id"] == user_id

    post_res = client.post("/logout", follow_redirects=False)
    assert post_res.status_code == 302
    with client.session_transaction() as session:
        assert "user_id" not in session


def test_login_rate_limits_repeated_failures(client, app):
    with app.app_context():
        user = User(
            name="Rate Limit User",
            email="ratelimit@example.com",
            password_hash=generate_password_hash("correctpassword"),
            role="trekker",
            status="active",
        )
        db.session.add(user)
        db.session.commit()

    for _ in range(5):
        res = client.post(
            "/login",
            data={"email": "ratelimit@example.com", "password": "wrongpassword"},
        )
        assert res.status_code == 200

    blocked = client.post(
        "/login",
        data={"email": "ratelimit@example.com", "password": "correctpassword"},
    )
    assert blocked.status_code == 429
    with client.session_transaction() as session:
        assert "user_id" not in session


def test_login_success_clears_prior_failed_attempt_counter(client, app):
    with app.app_context():
        user = User(
            name="Reset Limit User",
            email="resetlimit@example.com",
            password_hash=generate_password_hash("correctpassword"),
            role="trekker",
            status="active",
        )
        db.session.add(user)
        db.session.commit()

    for _ in range(4):
        client.post(
            "/login",
            data={"email": "resetlimit@example.com", "password": "wrongpassword"},
        )

    ok_res = client.post(
        "/login",
        data={"email": "resetlimit@example.com", "password": "correctpassword"},
    )
    assert ok_res.status_code == 302

    client.post("/logout")

    # Should have a fresh 5-attempt allowance after successful login.
    for _ in range(4):
        res = client.post(
            "/login",
            data={"email": "resetlimit@example.com", "password": "wrongpassword"},
        )
        assert res.status_code == 200


def test_change_password_validates_and_updates_password(client, app):
    with app.app_context():
        user = User(
            name="Password User",
            email="pwchange@example.com",
            password_hash=generate_password_hash("oldpassword123"),
            role="trekker",
            status="active",
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    with client.session_transaction() as session:
        session["user_id"] = user_id

    bad_current = client.post(
        "/account/password",
        data={
            "current_password": "wrongpassword",
            "new_password": "newpassword123",
            "confirm_password": "newpassword123",
        },
    )
    assert bad_current.status_code == 200

    mismatch = client.post(
        "/account/password",
        data={
            "current_password": "oldpassword123",
            "new_password": "newpassword123",
            "confirm_password": "differentpassword",
        },
    )
    assert mismatch.status_code == 200

    success = client.post(
        "/account/password",
        data={
            "current_password": "oldpassword123",
            "new_password": "newpassword123",
            "confirm_password": "newpassword123",
        },
        follow_redirects=False,
    )
    assert success.status_code == 302

    client.post("/logout")

    old_login = client.post(
        "/login",
        data={"email": "pwchange@example.com", "password": "oldpassword123"},
    )
    assert old_login.status_code == 200

    new_login = client.post(
        "/login",
        data={"email": "pwchange@example.com", "password": "newpassword123"},
    )
    assert new_login.status_code == 302


def test_bootstrap_cdn_links_include_sri(client):
    res = client.get("/login")
    assert res.status_code == 200
    assert b'integrity="sha384-QWTKZyjpPEjISv5WaRU9OFeRpok6YctnYmDr5pNlyT2bRjXh0JMhjY6hW+ALEwIH"' in res.data
    assert b'integrity="sha384-YvpcrYf0tY3lHB60NNkmXc5s9fDVZLESaAA55NDzOxhy9GkcIdslK1eN7N6jIeHz"' in res.data
    assert b'crossorigin="anonymous"' in res.data


def test_static_assets_include_cache_max_age(client):
    res = client.get("/static/images/mountain_scenery.webp")
    assert res.status_code == 200
    assert "max-age=3600" in res.headers.get("Cache-Control", "")


def test_csrf_enforced_when_enabled():
    csrf_app = create_app({
        "TESTING": True,
        "SECRET_KEY": "csrf-test-secret",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED": True,
    })
    with csrf_app.app_context():
        db.create_all()
        user = User(
            name="CSRF Trekker",
            email="csrf-trekker@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        db.session.add(user)
        db.session.commit()

    csrf_client = csrf_app.test_client()
    missing_token = csrf_client.post(
        "/login",
        data={"email": "csrf-trekker@example.com", "password": "password123"},
    )
    assert missing_token.status_code == 400

    login_page = csrf_client.get("/login")
    html = login_page.get_data(as_text=True)
    marker = 'name="csrf_token" value="'
    start = html.index(marker) + len(marker)
    token = html[start:html.index('"', start)]

    valid_res = csrf_client.post(
        "/login",
        data={
            "csrf_token": token,
            "email": "csrf-trekker@example.com",
            "password": "password123",
        },
        follow_redirects=False,
    )
    assert valid_res.status_code == 302


def test_admin_archive_blocked_when_active_booking_exists_and_allowed_otherwise(client, app):
    with app.app_context():
        admin = User(
            name="Archive Admin",
            email="archive-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        trekker = User(
            name="Archive Trekker",
            email="archive-trekker@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        trek = Trek(
            name="Archivable Trek",
            location="Spiti",
            difficulty="Moderate",
            duration_days=5,
            available_slots=4,
            status="Open",
        )
        db.session.add_all([admin, trekker, trek])
        db.session.flush()

        booking = Booking(user_id=trekker.id, trek_id=trek.id, status="Booked")
        db.session.add(booking)
        db.session.commit()
        admin_id = admin.id
        trek_id = trek.id
        booking_id = booking.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    blocked = client.post(f"/admin/treks/{trek_id}/delete", follow_redirects=False)
    assert blocked.status_code == 302
    with app.app_context():
        assert db.session.get(Trek, trek_id).status == "Open"

        db.session.get(Booking, booking_id).status = "Cancelled"
        db.session.commit()

    archived = client.post(f"/admin/treks/{trek_id}/delete", follow_redirects=False)
    assert archived.status_code == 302
    with app.app_context():
        assert db.session.get(Trek, trek_id).status == "Archived"

    restored = client.post(f"/admin/treks/{trek_id}/restore", follow_redirects=False)
    assert restored.status_code == 302
    with app.app_context():
        assert db.session.get(Trek, trek_id).status == "Closed"


def test_staff_cannot_open_pending_or_reopen_completed_trek(client, app):
    with app.app_context():
        staff = User(
            name="Guard Staff",
            email="guard-staff@example.com",
            password_hash=generate_password_hash("staffpassword"),
            role="staff",
            status="active",
        )
        staff.staff_profile = StaffProfile(
            staff_code="STF-9100",
            approval_status="approved",
        )
        db.session.add(staff)
        db.session.flush()

        pending_trek = Trek(
            name="Pending Trek",
            location="Leh",
            difficulty="Hard",
            duration_days=4,
            available_slots=5,
            status="Pending",
            assigned_staff_id=staff.id,
        )
        completed_trek = Trek(
            name="Done Trek",
            location="Leh",
            difficulty="Easy",
            duration_days=2,
            available_slots=5,
            status="Completed",
            assigned_staff_id=staff.id,
        )
        db.session.add_all([pending_trek, completed_trek])
        db.session.commit()
        staff_id = staff.id
        pending_id = pending_trek.id
        completed_id = completed_trek.id

    with client.session_transaction() as session:
        session["user_id"] = staff_id

    client.post(
        f"/staff/treks/{pending_id}/update",
        data={"available_slots": "5", "status": "Open"},
    )
    client.post(
        f"/staff/treks/{completed_id}/update",
        data={"available_slots": "5", "status": "Open"},
    )

    with app.app_context():
        assert db.session.get(Trek, pending_id).status == "Pending"
        assert db.session.get(Trek, completed_id).status == "Completed"


def test_staff_dashboard_excludes_cancelled_from_registered_count(client, app):
    with app.app_context():
        staff = User(
            name="Count Staff",
            email="count-staff@example.com",
            password_hash=generate_password_hash("staffpassword"),
            role="staff",
            status="active",
        )
        staff.staff_profile = StaffProfile(
            staff_code="STF-9101",
            approval_status="approved",
        )
        t1 = User(
            name="T1",
            email="t1@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        t2 = User(
            name="T2",
            email="t2@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        db.session.add_all([staff, t1, t2])
        db.session.flush()

        trek = Trek(
            name="Headcount Trek",
            location="Coorg",
            difficulty="Easy",
            duration_days=2,
            available_slots=5,
            status="Open",
            assigned_staff_id=staff.id,
        )
        db.session.add(trek)
        db.session.flush()

        db.session.add_all([
            Booking(user_id=t1.id, trek_id=trek.id, status="Booked"),
            Booking(user_id=t2.id, trek_id=trek.id, status="Cancelled"),
        ])
        db.session.commit()
        staff_id = staff.id

    with client.session_transaction() as session:
        session["user_id"] = staff_id

    res = client.get("/staff/dashboard")
    assert res.status_code == 200
    assert b"<td>1</td>" in res.data


def test_generate_profile_codes_skip_existing_collisions(app):
    with app.app_context():
        u1 = User(
            name="S1",
            email="s1@example.com",
            password_hash=generate_password_hash("password123"),
            role="staff",
            status="active",
        )
        u1.staff_profile = StaffProfile(staff_code="STF-0002", approval_status="approved")
        u2 = User(
            name="U2",
            email="u2@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        u2.trekker_profile = TrekkerProfile(trekker_code="TRK-0002")
        db.session.add_all([u1, u2])
        db.session.commit()

        assert generate_staff_code() == "STF-0003"
        assert generate_trekker_code() == "TRK-0003"


def test_user_treks_filters_and_pagination(client, app):
    with app.app_context():
        trekker = User(
            name="Filter User",
            email="filter-user@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        trek1 = Trek(
            name="Valley Walk",
            location="Kashmir",
            difficulty="Easy",
            duration_days=3,
            available_slots=5,
            status="Open",
        )
        trek2 = Trek(
            name="Ridge Climb",
            location="Sikkim",
            difficulty="Hard",
            duration_days=6,
            available_slots=5,
            status="Open",
        )
        db.session.add_all([trekker, trek1, trek2])
        db.session.flush()

        # Create 22 treks / bookings for history pagination check
        for idx in range(22):
            extra_trek = Trek(
                name=f"Paged Trek {idx}",
                location="Alps",
                difficulty="Easy",
                duration_days=1,
                available_slots=5,
                status="Completed",
            )
            db.session.add(extra_trek)
            db.session.flush()
            db.session.add(
                Booking(user_id=trekker.id, trek_id=extra_trek.id, status="Completed")
            )
        db.session.commit()
        trekker_id = trekker.id

    with client.session_transaction() as session:
        session["user_id"] = trekker_id

    filtered = client.get("/user/treks?difficulty=Easy&location=Kashmir")
    assert filtered.status_code == 200
    assert b"Valley Walk" in filtered.data
    assert b"Ridge Climb" not in filtered.data

    page1 = client.get("/user/history?page=1")
    page2 = client.get("/user/history?page=2")
    assert page1.status_code == 200
    assert page2.status_code == 200
    assert b"Page 1 of 2" in page1.data
    assert b"Page 2 of 2" in page2.data


def test_admin_cannot_set_archived_status_via_trek_form(client, app):
    with app.app_context():
        admin = User(
            name="Form Guard Admin",
            email="form-guard-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    res = client.post(
        "/admin/treks/create",
        data={
            "name": "Sneaky Archived Trek",
            "location": "Nepal",
            "difficulty": "Easy",
            "duration_days": "3",
            "available_slots": "5",
            "status": "Archived",
            "start_date": "",
            "end_date": "",
            "assigned_staff_id": "",
        },
        follow_redirects=False,
    )
    assert res.status_code == 200
    with app.app_context():
        assert Trek.query.filter_by(name="Sneaky Archived Trek").first() is None


def test_user_dashboard_shows_already_booked_indicator(client, app):
    with app.app_context():
        trekker = User(
            name="Dash User",
            email="dash-user@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        trek = Trek(
            name="Dash Trek",
            location="Manali",
            difficulty="Easy",
            duration_days=2,
            available_slots=5,
            status="Open",
        )
        db.session.add_all([trekker, trek])
        db.session.flush()
        db.session.add(Booking(user_id=trekker.id, trek_id=trek.id, status="Booked"))
        db.session.commit()
        trekker_id = trekker.id

    with client.session_transaction() as session:
        session["user_id"] = trekker_id

    res = client.get("/user/dashboard")
    assert res.status_code == 200
    assert b"Already booked" in res.data


def test_paid_trek_booking_checkout_and_ownership(client, app):
    with app.app_context():
        admin = User(
            name="Price Admin",
            email="price-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        trekker = User(
            name="Paying Trekker",
            email="paying-trekker@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        other_trekker = User(
            name="Other Trekker",
            email="other-trekker@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        db.session.add_all([admin, trekker, other_trekker])
        db.session.commit()
        admin_id = admin.id
        trekker_id = trekker.id
        other_id = other_trekker.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    create_res = client.post(
        "/admin/treks/create",
        data={
            "name": "Priced Trek",
            "location": "Uttarakhand",
            "difficulty": "Moderate",
            "duration_days": "4",
            "available_slots": "5",
            "price": "2500",
            "status": "Open",
            "start_date": "",
            "end_date": "",
            "assigned_staff_id": "",
        },
        follow_redirects=False,
    )
    assert create_res.status_code == 302

    with app.app_context():
        trek = Trek.query.filter_by(name="Priced Trek").first()
        assert trek is not None
        assert trek.price == 2500
        trek_id = trek.id

    with client.session_transaction() as session:
        session["user_id"] = trekker_id

    book_res = client.post(f"/user/treks/{trek_id}/book", follow_redirects=False)
    assert book_res.status_code == 302
    assert "/user/bookings/" in book_res.headers["Location"]
    assert book_res.headers["Location"].endswith("/pay")

    with app.app_context():
        booking = Booking.query.filter_by(user_id=trekker_id, trek_id=trek_id).first()
        assert booking.payment_status == "Pending"
        booking_id = booking.id

    # Another user cannot pay for someone else's booking.
    with client.session_transaction() as session:
        session["user_id"] = other_id
    assert client.get(f"/user/bookings/{booking_id}/pay").status_code == 404

    with client.session_transaction() as session:
        session["user_id"] = trekker_id

    fail_res = client.post(
        f"/user/bookings/{booking_id}/pay",
        data={"action": "fail"},
        follow_redirects=False,
    )
    assert fail_res.status_code == 302
    with app.app_context():
        assert db.session.get(Booking, booking_id).payment_status == "Failed"

    pay_res = client.post(
        f"/user/bookings/{booking_id}/pay",
        data={"action": "success"},
        follow_redirects=False,
    )
    assert pay_res.status_code == 302
    with app.app_context():
        assert db.session.get(Booking, booking_id).payment_status == "Paid"


def test_cancelling_paid_booking_auto_refunds_payment(client, app):
    with app.app_context():
        trekker = User(
            name="Refund Trekker",
            email="refund-trekker@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        trek = Trek(
            name="Refund Trek",
            location="Himachal",
            difficulty="Easy",
            duration_days=3,
            available_slots=4,
            price=1800,
            status="Open",
        )
        db.session.add_all([trekker, trek])
        db.session.flush()
        booking = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Booked",
            payment_status="Paid",
        )
        db.session.add(booking)
        db.session.commit()
        trekker_id = trekker.id
        trek_id = trek.id
        booking_id = booking.id

    with client.session_transaction() as session:
        session["user_id"] = trekker_id

    res = client.post(f"/user/bookings/{booking_id}/cancel", follow_redirects=False)
    assert res.status_code == 302

    with app.app_context():
        booking = db.session.get(Booking, booking_id)
        trek = db.session.get(Trek, trek_id)
        assert booking.status == "Cancelled"
        assert booking.payment_status == "Refunded"
        assert trek.available_slots == 5


def test_admin_update_booking_payment_status_and_cancelled_guard(client, app):
    with app.app_context():
        admin = User(
            name="Pay Admin",
            email="pay-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        trekker = User(
            name="Pay User",
            email="pay-user@example.com",
            password_hash=generate_password_hash("password123"),
            role="trekker",
            status="active",
        )
        trek = Trek(
            name="Admin Pay Trek",
            location="Goa",
            difficulty="Easy",
            duration_days=2,
            available_slots=5,
            price=1000,
            status="Open",
        )
        db.session.add_all([admin, trekker, trek])
        db.session.flush()
        b_active = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Booked",
            payment_status="Pending",
        )
        b_cancelled = Booking(
            user_id=trekker.id,
            trek_id=trek.id,
            status="Cancelled",
            payment_status="Pending",
        )
        db.session.add_all([b_active, b_cancelled])
        db.session.commit()
        admin_id = admin.id
        b_active_id = b_active.id
        b_cancelled_id = b_cancelled.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    client.post(
        f"/admin/bookings/{b_active_id}/payment",
        data={"payment_status": "Paid"},
    )
    client.post(
        f"/admin/bookings/{b_cancelled_id}/payment",
        data={"payment_status": "Paid"},
    )

    with app.app_context():
        assert db.session.get(Booking, b_active_id).payment_status == "Paid"
        assert db.session.get(Booking, b_cancelled_id).payment_status == "Pending"


def test_admin_can_reset_staff_password_or_leave_unchanged(client, app):
    with app.app_context():
        admin = User(
            name="Staff Pw Admin",
            email="staff-pw-admin@example.com",
            password_hash=generate_password_hash("adminpassword"),
            role="admin",
            status="active",
        )
        staff = User(
            name="Staff Target",
            email="staff-target@example.com",
            password_hash=generate_password_hash("initialpass123"),
            role="staff",
            status="active",
        )
        staff.staff_profile = StaffProfile(
            staff_code="STF-9200",
            approval_status="approved",
        )
        db.session.add_all([admin, staff])
        db.session.commit()
        admin_id = admin.id
        staff_id = staff.id

    with client.session_transaction() as session:
        session["user_id"] = admin_id

    # Leaving password blank keeps the existing password working.
    keep_res = client.post(
        f"/admin/staff/{staff_id}/edit",
        data={
            "name": "Staff Target",
            "email": "staff-target@example.com",
            "phone": "",
            "contact_details": "",
            "experience_years": "2",
            "bio": "",
            "password": "",
        },
        follow_redirects=False,
    )
    assert keep_res.status_code == 302

    # Short password is rejected.
    short_res = client.post(
        f"/admin/staff/{staff_id}/edit",
        data={
            "name": "Staff Target",
            "email": "staff-target@example.com",
            "phone": "",
            "contact_details": "",
            "experience_years": "2",
            "bio": "",
            "password": "short",
        },
        follow_redirects=False,
    )
    assert short_res.status_code == 200

    # Valid new password replaces the old one.
    reset_res = client.post(
        f"/admin/staff/{staff_id}/edit",
        data={
            "name": "Staff Target",
            "email": "staff-target@example.com",
            "phone": "",
            "contact_details": "",
            "experience_years": "2",
            "bio": "",
            "password": "resetpassword123",
        },
        follow_redirects=False,
    )
    assert reset_res.status_code == 302

    client.post("/logout")

    old_login = client.post(
        "/login",
        data={"email": "staff-target@example.com", "password": "initialpass123"},
    )
    assert old_login.status_code == 200

    new_login = client.post(
        "/login",
        data={"email": "staff-target@example.com", "password": "resetpassword123"},
    )
    assert new_login.status_code == 302