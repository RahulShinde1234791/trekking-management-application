# Trekking Management Application

A Flask-based web application for managing trekking activities involving Admins, Trek Staff, and Trekkers. This is a MAD1 project for managing trekking activities using Python.

The system will support trek creation, staff approval, bookings, role-based dashboards, and trekking history tracking.

## Tech Stack

- Flask
- Jinja2
- HTML
- CSS
- Bootstrap
- SQLite

## Project Status

Milestone 0: GitHub repository setup and initial project files.

Milestone 1: Database models and schema setup complete.

Milestone 2: Authentication and role-based access complete.

Milestone 3: Admin dashboard and management complete.

Milestone 4: Trek staff dashboard and trek management complete.

Milestone 5: User dashboard and trek booking system complete.

Milestone 6: Trek booking history and trek status tracking complete.

## Database Setup

Copy `.env.example` to `.env`, then set `SECRET_KEY`, `ADMIN_EMAIL`, and
`ADMIN_PASSWORD` before initializing the application. The configured secret key
and admin password must not use known defaults.

Run this command to create the SQLite database and pre-create the admin user:

```bash
python init_db.py
```

Start the local server:

```bash
python app.py
```

Run the test suite:

```bash
pytest -v
```

## Configuration

- `SECRET_KEY` (required): Strong random Flask session key.
- `ADMIN_EMAIL` / `ADMIN_PASSWORD` (required for `init_db.py`): Initial admin account credentials.
- `FLASK_DEBUG`: Set `true` for local auto-reload (`false` by default).
- `SESSION_COOKIE_SECURE`: Set `true` when serving over HTTPS (`false` by default).
- `SEND_FILE_MAX_AGE_DEFAULT`: Cache duration in seconds for `/static/` assets (`3600` by default).

## Current Features

- Trekker registration and login
- Trek staff registration with admin approval before login
- Predefined admin login
- Account password change (`/account/password`), CSRF-protected `POST /logout`, and login rate limiting
- Role-specific dashboards for Admin, Trek Staff, and Trekker
- Admin counts for treks, users, staff, and bookings
- Admin trek create, edit, archive/restore (blocked while active bookings exist), assign staff, search, and pagination
- Admin staff approve, add, edit, blacklist, activate, permanently deactivate, search, and pagination
- Admin user blacklist, activate, permanently deactivate, search, and pagination
- Admin booking and trekking history view with search and pagination
- Staff profile update
- Staff assigned-trek dashboard with active/completed trekker counts
- Staff assigned-trek slot and status updates with lifecycle guards
- Staff participant list and participant booking status updates
- User profile update
- User trek search and filters by difficulty/location
- User trek booking with duplicate, full, and closed-trek prevention
- User booking cancellation (for Open/Closed treks) and paginated trekking history
- Slot restoration when bookings are cancelled
- Booking completion when assigned staff or admin marks a trek completed
