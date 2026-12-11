import os

from dotenv import load_dotenv
from flask import Flask, redirect, render_template
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import inspect, text

from auth.routes import auth_bp, get_current_user, redirect_to_dashboard
from admin import admin_bp
from staff import staff_bp
from user.routes import user_bp
from extensions import db

csrf = CSRFProtect()

load_dotenv()

def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)

    if test_config is None:
        secret_key = os.getenv("SECRET_KEY")
        insecure_keys = {
            "",
            "change-me",
            "trekking-dev-secret-change-me",
            "replace-with-a-long-random-secret",
        }
        if not secret_key or secret_key in insecure_keys:
            raise RuntimeError(
                "SECRET_KEY must be set to a strong, environment-specific value "
                "in .env (see .env.example)."
            )

        app.config["SECRET_KEY"] = secret_key
        app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///trekking.db"
        app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        app.config["SESSION_COOKIE_HTTPONLY"] = True
        app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
        app.config["SESSION_COOKIE_SECURE"] = (
            os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"
        )
    else:
        app.config.update(test_config)

    if app.config.get("SEND_FILE_MAX_AGE_DEFAULT") is None:
        app.config["SEND_FILE_MAX_AGE_DEFAULT"] = int(
            os.getenv("SEND_FILE_MAX_AGE_DEFAULT", "3600")
        )

    csrf.init_app(app)
    db.init_app(app)
    with app.app_context():
        _ensure_sqlite_columns()
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(staff_bp)
    app.register_blueprint(user_bp)

    @app.context_processor
    def inject_current_user():
        return {"current_user": get_current_user()}

    @app.route("/")
    def home():
        if get_current_user():
            return redirect_to_dashboard(get_current_user())
        return render_template("home.html")

    @app.errorhandler(404)
    def page_not_found(error):
        return render_template("errors/404.html"), 404


    @app.errorhandler(403)
    def access_forbidden(error):
        return render_template("errors/403.html"), 403


    @app.errorhandler(500)
    def internal_server_error(error):
        return render_template("errors/500.html"), 500

    return app


def _ensure_sqlite_columns():
    """Backfill newly added columns on existing local SQLite databases."""
    if db.engine.dialect.name != "sqlite":
        return
    inspector = inspect(db.engine)
    if inspector.has_table("treks"):
        columns = {col["name"] for col in inspector.get_columns("treks")}
        if "price" not in columns:
            db.session.execute(
                text("ALTER TABLE treks ADD COLUMN price INTEGER NOT NULL DEFAULT 0")
            )
            db.session.commit()


app = create_app()


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
