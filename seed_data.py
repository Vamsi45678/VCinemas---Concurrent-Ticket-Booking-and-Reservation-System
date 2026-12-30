"""Create interview-ready sample movies, shows, and a configurable admin user."""

import os
from datetime import date, datetime, timedelta, timezone

from werkzeug.security import generate_password_hash

from database import get_connection, initialize_database


def seed_database(database_path=None):
    """Insert sample data once, preserving any data already in the database."""
    initialize_database(database_path)
    connection = get_connection(database_path)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        connection.execute("BEGIN IMMEDIATE")
        movies = [
            (
                "Interstellar",
                "A team travels beyond this galaxy to ensure humanity's survival.",
                "Sci-Fi",
                "English",
                169,
                "https://image.tmdb.org/t/p/w500/gEU2QniE6E77NI6lCU6MxlNBvIx.jpg",
            ),
            (
                "Inception",
                "A skilled thief infiltrates dreams to plant an idea in someone’s subconscious",
                "Sci-Fi",
                "English",
                148,
                "https://image.tmdb.org/t/p/w500/oYuLEt3zVCKq57qu2F8dT7NIa6f.jpg",
            ),
            (
                "RRR",
                "Two legendary revolutionaries forge an unforgettable friendship.",
                "Action",
                "Telugu",
                187,
                "/static/images/rrr-poster.png",
            ),
            (
                "The Dark Knight",
                "Batman faces a criminal mastermind in Gotham City.",
                "Action",
                "English",
                152,
                "https://image.tmdb.org/t/p/w500/qJ2tW6WMUDux911r6m7haRef0WH.jpg",
            ),
        ]
        for movie in movies:
            connection.execute(
                """
                INSERT INTO movies
                    (title, description, genre, language, duration_minutes, poster_url, created_at)
                SELECT ?, ?, ?, ?, ?, ?, ?
                WHERE NOT EXISTS (SELECT 1 FROM movies WHERE title = ?)
                """,
                (*movie, now, movie[0]),
            )
        connection.execute(
            """
            UPDATE movies
            SET poster_url = ?
            WHERE title = 'RRR'
              AND poster_url <> ?
            """,
            ("/static/images/rrr-poster.png", "/static/images/rrr-poster.png"),
        )
        connection.execute(
            "UPDATE movies SET description = ? WHERE title = 'Inception'",
            (
                "A skilled thief infiltrates dreams to plant an idea in someone’s subconscious",
            ),
        )

        if connection.execute("SELECT COUNT(*) FROM shows").fetchone()[0] == 0:
            movie_ids = {
                row["title"]: row["id"]
                for row in connection.execute("SELECT id, title FROM movies")
            }
            sample_shows = [
                ("Interstellar", "Starlight Cinemas", "Hyderabad", 0, "18:30", 100, 22000),
                ("Interstellar", "Starlight Cinemas", "Hyderabad", 1, "21:15", 100, 25000),
                ("Inception", "CineSquare", "Hyderabad", 0, "19:00", 100, 20000),
                ("RRR", "CineSquare", "Hyderabad", 1, "18:00", 100, 18000),
                ("The Dark Knight", "Grand Screen", "Bengaluru", 2, "20:00", 100, 24000),
            ]
            for title, venue, city, day_offset, show_time, seats, price in sample_shows:
                connection.execute(
                    """
                    INSERT INTO shows
                        (movie_id, venue, city, show_date, show_time, total_seats,
                         ticket_price_paise, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        movie_ids[title],
                        venue,
                        city,
                        (date.today() + timedelta(days=day_offset)).isoformat(),
                        show_time,
                        seats,
                        price,
                        now,
                    ),
                )

        admin_email = os.environ.get("ADMIN_EMAIL", "admin@example.com").strip().lower()
        admin_password = os.environ.get("ADMIN_PASSWORD", "Admin123!")
        connection.execute(
            """
            INSERT INTO users (name, email, password_hash, role, created_at)
            SELECT ?, ?, ?, 'admin', ?
            WHERE NOT EXISTS (SELECT 1 FROM users WHERE email = ? COLLATE NOCASE)
            """,
            (
                "System Administrator",
                admin_email,
                generate_password_hash(admin_password),
                now,
                admin_email,
            ),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


if __name__ == "__main__":
    seed_database()
    print("Database initialized and sample data is ready.")
