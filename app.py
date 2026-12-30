"""Flask web application and JSON API for concurrent ticket reservations."""

import hmac
import os
import re
import secrets
import sqlite3
import subprocess
import threading
import webbrowser
from datetime import date, datetime, timezone
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from booking_service import BookingError, book_seats, cancel_booking
from database import get_connection
from seed_data import seed_database


BASE_DIR = Path(__file__).resolve().parent
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def open_chrome(url):
    """Open the local app in Chrome, falling back to the system browser."""
    configured_path = os.environ.get("CHROME_PATH")
    chrome_candidates = [
        Path(configured_path).expanduser() if configured_path else None,
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files"))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)"))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
    ]
    for chrome_path in chrome_candidates:
        if chrome_path is not None and chrome_path.is_file():
            subprocess.Popen(
                [str(chrome_path), url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
    for browser_name in ("chrome", "google-chrome", "chromium", "chromium-browser"):
        try:
            webbrowser.get(browser_name).open_new_tab(url)
            return
        except webbrowser.Error:
            continue
    webbrowser.open_new_tab(url)


def csrf_token():
    """Create or return the synchronizer token associated with this session."""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def require_csrf():
    supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    expected = session.get("csrf_token", "")
    if not expected or not hmac.compare_digest(expected, supplied):
        return jsonify({"error": "Your session token is missing or expired. Refresh and try again."}), 400
    return None


def api_login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return jsonify({"error": "Please sign in to continue."}), 401
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return jsonify({"error": "Please sign in to continue."}), 401
        if g.user["role"] != "admin":
            return jsonify({"error": "Administrator access is required."}), 403
        return view(*args, **kwargs)

    return wrapped


def json_error(message, status_code):
    return jsonify({"error": message}), status_code


def create_app(test_config=None):
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32),
        DATABASE=os.environ.get(
            "TICKET_BOOKING_DB",
            str(BASE_DIR / "data" / "ticket_booking.db"),
        ),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower() == "true",
        MAX_CONTENT_LENGTH=1024 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    seed_database(app.config["DATABASE"])

    @app.before_request
    def load_signed_in_user():
        user_id = session.get("user_id")
        g.user = None
        if user_id is not None:
            connection = get_connection(app.config["DATABASE"])
            try:
                g.user = connection.execute(
                    "SELECT id, name, email, role FROM users WHERE id = ?",
                    (user_id,),
                ).fetchone()
            finally:
                connection.close()
            if g.user is None:
                session.clear()

    @app.context_processor
    def inject_template_helpers():
        return {"csrf_token": csrf_token, "current_user": g.user}

    @app.get("/")
    def home():
        return render_template("index.html", page_title="Find your next favourite film")

    @app.get("/login")
    def login():
        return render_template("login.html", page_title="Welcome back")

    @app.post("/login")
    def login_submit():
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        connection = get_connection(app.config["DATABASE"])
        try:
            user = connection.execute(
                "SELECT id, password_hash FROM users WHERE email = ? COLLATE NOCASE",
                (email,),
            ).fetchone()
        finally:
            connection.close()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Email or password is incorrect.", "error")
            return render_template("login.html", page_title="Welcome back"), 401
        session.clear()
        session["user_id"] = user["id"]
        csrf_token()
        flash("You are signed in.", "success")
        return redirect(url_for("movies_page"))

    @app.get("/register")
    def register():
        return render_template("register.html", page_title="Create your account")

    @app.post("/register")
    def register_submit():
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not 1 <= len(name) <= 80 or not EMAIL_PATTERN.fullmatch(email):
            flash("Enter a name (1–80 characters) and a valid email address.", "error")
            return render_template("register.html", page_title="Create your account"), 400
        if len(password) < 8 or len(password) > 128:
            flash("Your password must contain between 8 and 128 characters.", "error")
            return render_template("register.html", page_title="Create your account"), 400

        connection = get_connection(app.config["DATABASE"])
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                INSERT INTO users (name, email, password_hash, role, created_at)
                VALUES (?, ?, ?, 'customer', ?)
                """,
                (
                    name,
                    email,
                    generate_password_hash(password),
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
            connection.commit()
        except sqlite3.IntegrityError:
            connection.rollback()
            flash("An account with that email already exists.", "error")
            return render_template("register.html", page_title="Create your account"), 409
        finally:
            connection.close()
        session.clear()
        session["user_id"] = cursor.lastrowid
        csrf_token()
        flash("Your account is ready. Enjoy the show!", "success")
        return redirect(url_for("movies_page"))

    @app.post("/logout")
    def logout():
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        session.clear()
        flash("You have been signed out.", "success")
        return redirect(url_for("home"))

    @app.get("/movies")
    def movies_page():
        return render_template("movies.html", page_title="Now showing")

    @app.get("/shows/<int:show_id>/seats")
    def seats_page(show_id):
        connection = get_connection(app.config["DATABASE"])
        try:
            show = connection.execute(
                """
                SELECT s.*, m.title AS movie_title, m.poster_url
                FROM shows AS s JOIN movies AS m ON m.id = s.movie_id
                WHERE s.id = ? AND s.status = 'active'
                """,
                (show_id,),
            ).fetchone()
        finally:
            connection.close()
        if show is None:
            abort(404)
        return render_template("seats.html", page_title="Choose your seats", show=show)

    @app.get("/bookings/<reference>")
    def confirmation_page(reference):
        booking = fetch_booking(app.config["DATABASE"], reference)
        if booking is None:
            abort(404)
        if g.user is None:
            return redirect(url_for("login"))
        if g.user["role"] != "admin" and booking["user_id"] != g.user["id"]:
            abort(403)
        return render_template(
            "confirmation.html",
            page_title="Booking confirmation",
            booking=booking,
        )

    @app.get("/history")
    def history_page():
        if g.user is None:
            return redirect(url_for("login"))
        return render_template("history.html", page_title="Your bookings")

    @app.get("/admin")
    def admin_page():
        if g.user is None:
            return redirect(url_for("login"))
        if g.user["role"] != "admin":
            abort(403)
        return render_template("admin.html", page_title="Admin dashboard")

    @app.get("/api/movies")
    def list_movies():
        connection = get_connection(app.config["DATABASE"])
        try:
            rows = connection.execute(
                """
                SELECT m.*,
                    (SELECT COUNT(*) FROM shows s
                     WHERE s.movie_id = m.id AND s.status = 'active'
                       AND s.show_date >= date('now', 'localtime')) AS show_count
                FROM movies m ORDER BY m.title
                """
            ).fetchall()
            return jsonify([dict(row) for row in rows])
        finally:
            connection.close()

    @app.get("/api/shows")
    def list_shows():
        connection = get_connection(app.config["DATABASE"])
        try:
            movie_id = request.args.get("movie_id", type=int)
            query = """
                SELECT s.*, m.title AS movie_title, m.poster_url
                FROM shows AS s JOIN movies AS m ON m.id = s.movie_id
                WHERE s.status = 'active' AND s.show_date >= date('now', 'localtime')
            """
            parameters = ()
            if movie_id is not None:
                query += " AND s.movie_id = ?"
                parameters = (movie_id,)
            query += " ORDER BY s.show_date, s.show_time"
            return jsonify([dict(row) for row in connection.execute(query, parameters)])
        finally:
            connection.close()

    @app.get("/api/shows/<int:show_id>/seats")
    def show_seats(show_id):
        connection = get_connection(app.config["DATABASE"])
        try:
            show = connection.execute(
                """
                SELECT s.*, m.title AS movie_title
                FROM shows AS s JOIN movies AS m ON m.id = s.movie_id
                WHERE s.id = ? AND s.status = 'active'
                """,
                (show_id,),
            ).fetchone()
            if show is None:
                return json_error("Show not found.", 404)
            occupied = {
                row["seat_number"]
                for row in connection.execute(
                    "SELECT seat_number FROM booking_seats WHERE show_id = ? AND is_active = 1",
                    (show_id,),
                )
            }
            from booking_service import seat_label

            return jsonify(
                {
                    "show": dict(show),
                    "seats": [
                        {
                            "number": seat_label(index),
                            "state": "booked" if seat_label(index) in occupied else "available",
                        }
                        for index in range(show["total_seats"])
                    ],
                }
            )
        finally:
            connection.close()

    @app.post("/api/bookings")
    @api_login_required
    def create_booking():
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return json_error("Send booking details as JSON.", 400)
        show_id = data.get("show_id")
        if isinstance(show_id, bool) or not isinstance(show_id, int) or show_id < 1:
            return json_error("A valid show is required.", 400)
        try:
            booking = book_seats(
                app.config["DATABASE"],
                g.user["id"],
                show_id,
                data.get("seat_numbers"),
            )
            return jsonify(booking), 201
        except BookingError as error:
            return json_error(str(error), error.status_code)

    @app.get("/api/bookings")
    @api_login_required
    def list_user_bookings():
        connection = get_connection(app.config["DATABASE"])
        try:
            rows = connection.execute(
                """
                SELECT b.reference, b.total_paise, b.status, b.created_at,
                       m.title AS movie_title, s.venue, s.city, s.show_date, s.show_time,
                       GROUP_CONCAT(bs.seat_number, ', ') AS seats
                FROM bookings b
                JOIN shows s ON s.id = b.show_id
                JOIN movies m ON m.id = s.movie_id
                LEFT JOIN booking_seats bs ON bs.booking_id = b.id
                WHERE b.user_id = ?
                GROUP BY b.id
                ORDER BY b.created_at DESC, b.id DESC
                """,
                (g.user["id"],),
            ).fetchall()
            return jsonify([dict(row) for row in rows])
        finally:
            connection.close()

    @app.get("/api/bookings/<reference>")
    @api_login_required
    def get_booking(reference):
        booking = fetch_booking(app.config["DATABASE"], reference)
        if booking is None:
            return json_error("Booking not found.", 404)
        if g.user["role"] != "admin" and booking["user_id"] != g.user["id"]:
            return json_error("You are not allowed to view this booking.", 403)
        return jsonify(booking)

    @app.post("/api/bookings/<reference>/cancel")
    @api_login_required
    def cancel_user_booking(reference):
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        try:
            result = cancel_booking(
                app.config["DATABASE"],
                reference,
                g.user["id"],
                g.user["role"] == "admin",
            )
            return jsonify(result)
        except BookingError as error:
            return json_error(str(error), error.status_code)

    @app.get("/api/admin/movies")
    @admin_required
    def admin_movies():
        connection = get_connection(app.config["DATABASE"])
        try:
            return jsonify(
                [
                    dict(row)
                    for row in connection.execute("SELECT * FROM movies ORDER BY title")
                ]
            )
        finally:
            connection.close()

    @app.post("/api/admin/movies")
    @admin_required
    def create_movie():
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return json_error("Send movie details as JSON.", 400)
        title = clean_text(data.get("title"), 120)
        genre = clean_text(data.get("genre"), 40)
        language = clean_text(data.get("language"), 40)
        description = clean_text(data.get("description", ""), 500)
        poster_url = clean_text(data.get("poster_url", ""), 500)
        duration = positive_integer(data.get("duration_minutes"), 600)
        if not title or not genre or not language or duration is None:
            return json_error("Title, genre, language, and a valid duration are required.", 400)
        connection = get_connection(app.config["DATABASE"])
        try:
            cursor = connection.execute(
                """
                INSERT INTO movies
                    (title, description, genre, language, duration_minutes, poster_url, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title,
                    description,
                    genre,
                    language,
                    duration,
                    poster_url,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
            return jsonify({"id": cursor.lastrowid, "title": title}), 201
        finally:
            connection.close()

    @app.delete("/api/admin/movies/<int:movie_id>")
    @admin_required
    def delete_movie(movie_id):
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        connection = get_connection(app.config["DATABASE"])
        try:
            cursor = connection.execute("DELETE FROM movies WHERE id = ?", (movie_id,))
            if cursor.rowcount == 0:
                return json_error("Movie not found.", 404)
            return jsonify({"message": "Movie deleted."})
        except sqlite3.IntegrityError:
            return json_error("A movie with existing shows cannot be deleted.", 409)
        finally:
            connection.close()

    @app.get("/api/admin/shows")
    @admin_required
    def admin_shows():
        connection = get_connection(app.config["DATABASE"])
        try:
            return jsonify(
                [
                    dict(row)
                    for row in connection.execute(
                        """
                        SELECT s.*, m.title AS movie_title FROM shows s
                        JOIN movies m ON m.id = s.movie_id
                        ORDER BY s.show_date, s.show_time
                        """
                    )
                ]
            )
        finally:
            connection.close()

    @app.post("/api/admin/shows")
    @admin_required
    def create_show():
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return json_error("Send show details as JSON.", 400)
        movie_id = positive_integer(data.get("movie_id"), 2**31 - 1)
        total_seats = positive_integer(data.get("total_seats"), 260)
        price_rupees = positive_integer(data.get("ticket_price"), 100000)
        venue = clean_text(data.get("venue"), 120)
        city = clean_text(data.get("city"), 80)
        try:
            show_date = date.fromisoformat(str(data.get("show_date", "")))
            show_time = datetime.strptime(str(data.get("show_time", "")), "%H:%M").strftime("%H:%M")
        except ValueError:
            return json_error("Enter a valid show date and time.", 400)
        if (
            movie_id is None
            or total_seats is None
            or price_rupees is None
            or not venue
            or not city
            or price_rupees == 0
        ):
            return json_error("Complete all show details with valid positive numbers.", 400)
        connection = get_connection(app.config["DATABASE"])
        try:
            cursor = connection.execute(
                """
                INSERT INTO shows
                    (movie_id, venue, city, show_date, show_time, total_seats,
                     ticket_price_paise, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    movie_id,
                    venue,
                    city,
                    show_date.isoformat(),
                    show_time,
                    total_seats,
                    price_rupees * 100,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
            return jsonify({"id": cursor.lastrowid}), 201
        except sqlite3.IntegrityError as error:
            return json_error("The movie does not exist or this show already exists.", 409)
        finally:
            connection.close()

    @app.delete("/api/admin/shows/<int:show_id>")
    @admin_required
    def delete_show(show_id):
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        connection = get_connection(app.config["DATABASE"])
        try:
            cursor = connection.execute("DELETE FROM shows WHERE id = ?", (show_id,))
            if cursor.rowcount == 0:
                return json_error("Show not found.", 404)
            return jsonify({"message": "Show deleted."})
        except sqlite3.IntegrityError:
            return json_error("A show with booking history cannot be deleted.", 409)
        finally:
            connection.close()

    @app.get("/api/admin/bookings")
    @admin_required
    def admin_bookings():
        connection = get_connection(app.config["DATABASE"])
        try:
            rows = connection.execute(
                """
                SELECT b.reference, b.status, b.total_paise, b.created_at,
                       u.name AS customer_name, u.email, m.title AS movie_title,
                       s.venue, s.show_date, s.show_time,
                       GROUP_CONCAT(bs.seat_number, ', ') AS seats
                FROM bookings b
                JOIN users u ON u.id = b.user_id
                JOIN shows s ON s.id = b.show_id
                JOIN movies m ON m.id = s.movie_id
                LEFT JOIN booking_seats bs ON bs.booking_id = b.id
                GROUP BY b.id
                ORDER BY b.created_at DESC, b.id DESC
                """
            ).fetchall()
            return jsonify([dict(row) for row in rows])
        finally:
            connection.close()

    @app.get("/api/health")
    def health():
        return jsonify({"status": "ok"})

    return app


def clean_text(value, maximum_length):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    return value if 1 <= len(value) <= maximum_length else ""


def positive_integer(value, maximum):
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if str(value).strip() != str(number) or not 1 <= number <= maximum:
        return None
    return number


def fetch_booking(database_path, reference):
    connection = get_connection(database_path)
    try:
        row = connection.execute(
            """
            SELECT b.id, b.reference, b.user_id, b.show_id, b.total_paise,
                   b.status, b.created_at, b.cancelled_at,
                   u.name AS customer_name, m.title AS movie_title,
                   s.venue, s.city, s.show_date, s.show_time, s.ticket_price_paise
            FROM bookings b
            JOIN users u ON u.id = b.user_id
            JOIN shows s ON s.id = b.show_id
            JOIN movies m ON m.id = s.movie_id
            WHERE b.reference = ?
            """,
            (reference,),
        ).fetchone()
        if row is None:
            return None
        booking = dict(row)
        booking["seat_numbers"] = [
            seat["seat_number"]
            for seat in connection.execute(
                "SELECT seat_number FROM booking_seats WHERE booking_id = ? ORDER BY seat_number",
                (booking["id"],),
            )
        ]
        return booking
    finally:
        connection.close()


app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    if os.environ.get("AUTO_OPEN_BROWSER", "true").lower() not in {"0", "false", "no"}:
        threading.Timer(1, open_chrome, args=(f"http://127.0.0.1:{port}",)).start()
    app.run(host="127.0.0.1", port=port, debug=False)
