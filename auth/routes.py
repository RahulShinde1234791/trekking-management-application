from functools import wraps
import re
import threading
import time

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db
from models import StaffProfile, User, TrekkerProfile
from utils import (
    commit_user_with_unique_profile_code,
    generate_staff_code,
    generate_trekker_code,
)


auth_bp = Blueprint("auth", __name__)
_LOGIN_LIMIT_LOCK = threading.Lock()


def _get_login_attempts_state():
    return current_app.extensions.setdefault(
        "login_attempts",
        {"by_account": {}, "by_ip": {}},
    )


def _prune_recent(buckets, key, cutoff):
    timestamps = [ts for ts in buckets.get(key, ()) if ts > cutoff]
    if timestamps:
        buckets[key] = timestamps
    else:
        buckets.pop(key, None)
    return timestamps


def _is_login_rate_limited(client_ip, email):
    if not current_app.config.get("LOGIN_RATE_LIMIT_ENABLED", True):
        return False

    window = current_app.config.get("LOGIN_WINDOW_SECONDS", 300)
    max_account = current_app.config.get("LOGIN_MAX_ATTEMPTS", 5)
    max_ip = current_app.config.get("LOGIN_IP_MAX_ATTEMPTS", 15)
    cutoff = time.monotonic() - window
    account_key = (client_ip, email)

    with _LOGIN_LIMIT_LOCK:
        state = _get_login_attempts_state()
        account_hits = _prune_recent(state["by_account"], account_key, cutoff)
        ip_hits = _prune_recent(state["by_ip"], client_ip, cutoff)
        return len(account_hits) >= max_account or len(ip_hits) >= max_ip


def _record_failed_login(client_ip, email):
    if not current_app.config.get("LOGIN_RATE_LIMIT_ENABLED", True):
        return

    now = time.monotonic()
    window = current_app.config.get("LOGIN_WINDOW_SECONDS", 300)
    cutoff = now - window
    account_key = (client_ip, email)

    with _LOGIN_LIMIT_LOCK:
        state = _get_login_attempts_state()
        account_hits = _prune_recent(state["by_account"], account_key, cutoff)
        account_hits.append(now)
        state["by_account"][account_key] = account_hits

        ip_hits = _prune_recent(state["by_ip"], client_ip, cutoff)
        ip_hits.append(now)
        state["by_ip"][client_ip] = ip_hits


def _clear_failed_login(client_ip, email):
    account_key = (client_ip, email)
    with _LOGIN_LIMIT_LOCK:
        state = _get_login_attempts_state()
        state["by_account"].pop(account_key, None)


def get_current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    return db.session.get(User, user_id)


def login_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        user = get_current_user()

        if not user:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("auth.login"))

        if user.status == "blacklisted":
            session.clear()
            flash("This account is blacklisted.", "danger")
            return redirect(url_for("auth.login"))

        if user.status == "deactivated":
            session.clear()
            flash(
                "This account has been deactivated and can no longer be used.",
                "danger",
            )
            return redirect(url_for("auth.login"))

        if user.status == "pending":
            session.clear()
            flash("This account is pending approval.", "warning")
            return redirect(url_for("auth.login"))

        return view_func(*args, **kwargs)

    return wrapper


def role_required(*roles):
    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def wrapper(*args, **kwargs):
            user = get_current_user()

            if user.role not in roles:
                flash("You do not have permission to access that page.", "danger")
                return redirect_to_dashboard(user)

            if user.role == "staff":
                profile = user.staff_profile
                if (
                    user.status != "active"
                    or not profile
                    or profile.approval_status != "approved"
                ):
                    session.clear()
                    flash("Staff access requires admin approval.", "warning")
                    return redirect(url_for("auth.login"))

            return view_func(*args, **kwargs)

        return wrapper

    return decorator


def redirect_to_dashboard(user):
    if user.role == "admin":
        return redirect(url_for("admin.admin_dashboard"))
    if user.role == "staff":
        return redirect(url_for("staff.staff_dashboard"))
    return redirect(url_for("user.user_dashboard"))

@auth_bp.route("/register/user", methods=["GET", "POST"])
def register_user():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")

        if not name or not email or not password:
            flash("Name, email, and password are required.", "danger")
            return render_template("auth/register_user.html")

        if len(name) > 100:
            flash("Name is too long.", "danger")
            return render_template("auth/register_user.html")

        if len(email) > 120 or not is_valid_email(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("auth/register_user.html")

        if len(password) < 8:
            flash("Password must be at least 8 characters.", "danger")
            return render_template("auth/register_user.html")

        if not is_valid_phone(phone):
            flash("Please enter a valid phone number.", "danger")
            return render_template("auth/register_user.html")

        if User.query.filter_by(email=email).first():
            flash("An account with this email already exists.", "danger")
            return render_template("auth/register_user.html")

        user = User(
            name=name,
            email=email,
            phone=phone,
            password_hash=generate_password_hash(password),
            role="trekker",
            status="active",
        )
        profile = TrekkerProfile()
        user.trekker_profile = profile

        try:
            commit_user_with_unique_profile_code(
                user,
                profile,
                "trekker_code",
                generate_trekker_code,
                "TRK",
            )
        except IntegrityError:
            flash("An account with this email already exists.", "danger")
            return render_template("auth/register_user.html")

        flash("Registration successful. Please log in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register_user.html")

@auth_bp.route("/register/staff", methods=["GET", "POST"])
def register_staff():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        contact_details = request.form.get("contact_details", "").strip()
        experience_years = request.form.get("experience_years", "0").strip()
        bio = request.form.get("bio", "").strip()
        password = request.form.get("password", "")

        if not name or not email or not password:
            flash("Name, email, and password are required.", "danger")
            return render_template("auth/register_staff.html")

        if len(name) > 100:
            flash("Name is too long.", "danger")
            return render_template("auth/register_staff.html")

        if len(email) > 120 or not is_valid_email(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("auth/register_staff.html")

        if len(contact_details) > 150:
            flash("Contact details must be 150 characters or fewer.", "danger")
            return render_template("auth/register_staff.html")

        if len(password) < 8:
            flash("Password must be at least 8 characters.", "danger")
            return render_template("auth/register_staff.html")

        if not is_valid_phone(phone):
            flash("Please enter a valid phone number.", "danger")
            return render_template("auth/register_staff.html")

        if User.query.filter_by(email=email).first():
            flash("An account with this email already exists.", "danger")
            return render_template("auth/register_staff.html")

        try:
            experience_value = max(0, int(experience_years or 0))
        except ValueError:
            flash("Experience must be a number.", "danger")
            return render_template("auth/register_staff.html")

        staff = User(
            name=name,
            email=email,
            phone=phone,
            password_hash=generate_password_hash(password),
            role="staff",
            status="pending",
        )
        profile = StaffProfile(
            contact_details=contact_details,
            experience_years=experience_value,
            approval_status="pending",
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
            return render_template("auth/register_staff.html")

        flash("Staff registration submitted. Admin approval is required before login.", "info")
        return redirect(url_for("auth.login"))

    return render_template("auth/register_staff.html")

@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        client_ip = request.remote_addr or "unknown"

        if _is_login_rate_limited(client_ip, email):
            flash(
                "Too many login attempts. Please wait a few minutes and try again.",
                "danger",
            )
            return render_template("auth/login.html"), 429

        user = User.query.filter_by(email=email).first()

        if not user or not check_password_hash(user.password_hash, password):
            _record_failed_login(client_ip, email)
            flash("Invalid email or password.", "danger")
            return render_template("auth/login.html")

        if user.status == "blacklisted":
            flash(
                "This account is blacklisted. Please contact the administrator.",
                "danger",
            )
            return render_template("auth/login.html")

        if user.status == "deactivated":
            flash(
                "This account has been deactivated and can no longer be used.",
                "danger",
            )
            return render_template("auth/login.html")

        if user.role == "staff":
            profile = user.staff_profile
            if user.status != "active" or not profile or profile.approval_status != "approved":
                flash("Your staff account is waiting for admin approval.", "warning")
                return render_template("auth/login.html")
        elif user.status == "pending":
            flash("Your account is pending activation.", "warning")
            return render_template("auth/login.html")

        _clear_failed_login(client_ip, email)
        session.clear()
        session["user_id"] = user.id
        flash(f"Welcome, {user.name}.", "success")
        return redirect_to_dashboard(user)

    return render_template("auth/login.html")


@auth_bp.route("/account/password", methods=["GET", "POST"])
@role_required("admin", "staff", "trekker")
def change_password():
    user = get_current_user()

    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not current_password or not new_password or not confirm_password:
            flash("All password fields are required.", "danger")
            return render_template("auth/change_password.html")

        if not check_password_hash(user.password_hash, current_password):
            flash("Current password is incorrect.", "danger")
            return render_template("auth/change_password.html")

        if len(new_password) < 8:
            flash("New password must be at least 8 characters.", "danger")
            return render_template("auth/change_password.html")

        if new_password == current_password:
            flash("New password must be different from your current password.", "danger")
            return render_template("auth/change_password.html")

        if new_password != confirm_password:
            flash("New password and confirmation do not match.", "danger")
            return render_template("auth/change_password.html")

        user.password_hash = generate_password_hash(new_password)
        db.session.commit()

        session.clear()
        session["user_id"] = user.id
        flash("Password updated successfully.", "success")
        return redirect_to_dashboard(user)

    return render_template("auth/change_password.html")


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))

def is_valid_email(email):
    return re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) is not None


def is_valid_phone(phone):
    return not phone or re.fullmatch(r"[0-9+\-\s()]{7,20}", phone) is not None
