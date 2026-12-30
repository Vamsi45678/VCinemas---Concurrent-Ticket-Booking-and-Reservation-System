"""Transactional operations for reserving and cancelling individual seats."""

import secrets
import sqlite3
from datetime import datetime, timezone

from database import get_connection


class BookingError(Exception):
    """An expected booking failure with an HTTP-friendly status code."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


def seat_label(index):
    """Convert a zero-based seat index into a row/seat label (A1, A2, ...)."""
    return f"{chr(ord('A') + index // 10)}{index % 10 + 1}"


def book_seats(database_path, user_id, show_id, seat_numbers):
    """Atomically reserve a set of seats, or leave no booking if any are taken."""
    if not isinstance(seat_numbers, list) or not 1 <= len(seat_numbers) <= 10:
        raise BookingError("Choose between 1 and 10 seats.")
    if any(not isinstance(seat, str) for seat in seat_numbers):
        raise BookingError("Seat numbers must be text values.")
    if len(set(seat_numbers)) != len(seat_numbers):
        raise BookingError("A seat cannot be selected more than once.")

    connection = get_connection(database_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        show = connection.execute(
            """
            SELECT s.*, m.title AS movie_title
            FROM shows AS s
            JOIN movies AS m ON m.id = s.movie_id
            WHERE s.id = ? AND s.status = 'active'
            """,
            (show_id,),
        ).fetchone()
        if show is None:
            raise BookingError("That show is unavailable.", 404)

        valid_seats = {seat_label(index) for index in range(show["total_seats"])}
        if any(seat not in valid_seats for seat in seat_numbers):
            raise BookingError("One or more selected seats do not exist.")

        placeholders = ",".join("?" for _ in seat_numbers)
        taken = connection.execute(
            f"""
            SELECT seat_number FROM booking_seats
            WHERE show_id = ? AND is_active = 1
                AND seat_number IN ({placeholders})
            """,
            (show_id, *seat_numbers),
        ).fetchall()
        if taken:
            occupied = ", ".join(sorted(row["seat_number"] for row in taken))
            raise BookingError(f"These seats are no longer available: {occupied}.", 409)

        reference = f"CTS-{secrets.token_hex(6).upper()}"
        total_paise = show["ticket_price_paise"] * len(seat_numbers)
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cursor = connection.execute(
            """
            INSERT INTO bookings
                (reference, user_id, show_id, total_paise, status, created_at)
            VALUES (?, ?, ?, ?, 'confirmed', ?)
            """,
            (reference, user_id, show_id, total_paise, created_at),
        )
        booking_id = cursor.lastrowid
        connection.executemany(
            """
            INSERT INTO booking_seats (booking_id, show_id, seat_number, is_active)
            VALUES (?, ?, ?, 1)
            """,
            [(booking_id, show_id, seat) for seat in seat_numbers],
        )
        connection.commit()
        return {
            "reference": reference,
            "show_id": show_id,
            "movie_title": show["movie_title"],
            "seat_numbers": sorted(seat_numbers),
            "ticket_price_paise": show["ticket_price_paise"],
            "total_paise": total_paise,
            "status": "confirmed",
        }
    except sqlite3.OperationalError as error:
        connection.rollback()
        if "locked" in str(error).lower() or "busy" in str(error).lower():
            raise BookingError("The booking service is busy. Please try again.", 503) from error
        raise
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def cancel_booking(database_path, reference, user_id=None, is_admin=False):
    """Cancel a booking and release all of its active seats in one transaction."""
    connection = get_connection(database_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        booking = connection.execute(
            "SELECT * FROM bookings WHERE reference = ?",
            (reference,),
        ).fetchone()
        if booking is None:
            raise BookingError("Booking not found.", 404)
        if not is_admin and booking["user_id"] != user_id:
            raise BookingError("You are not allowed to cancel this booking.", 403)
        if booking["status"] == "cancelled":
            raise BookingError("This booking has already been cancelled.", 409)

        cancelled_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        connection.execute(
            "UPDATE bookings SET status = 'cancelled', cancelled_at = ? WHERE id = ?",
            (cancelled_at, booking["id"]),
        )
        connection.execute(
            "UPDATE booking_seats SET is_active = 0 WHERE booking_id = ?",
            (booking["id"],),
        )
        connection.commit()
        return {"reference": reference, "status": "cancelled"}
    except sqlite3.OperationalError as error:
        connection.rollback()
        if "locked" in str(error).lower() or "busy" in str(error).lower():
            raise BookingError("The booking service is busy. Please try again.", 503) from error
        raise
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
