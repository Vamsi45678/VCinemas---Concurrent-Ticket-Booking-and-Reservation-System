# Concurrent Ticket Booking and Reservation System

A complete, beginner-friendly movie ticket reservation project built with Flask, SQLite, and browser-native HTML, CSS, and JavaScript. It demonstrates secure accounts, live seat maps, atomic booking and cancellation, an admin dashboard, and a repeatable 100-user concurrency test.

## Project overview and objectives

The system lets customers discover sample movies, choose a show and individual seats, confirm a uniquely referenced booking, cancel it, and review their booking history. Administrators can add or remove movies and shows and review or cancel reservations.

The central engineering objective is to make a seat reservation all-or-nothing: simultaneous customers must never claim the same active seat, and a failed multi-seat request must not leave a partial booking behind.

## Features and technology

- User registration and login with Werkzeug's scrypt password hashing; signed Flask sessions and CSRF protection on state-changing requests.
- Sample films and upcoming showtimes are seeded automatically on first startup, including the provided bundled RRR poster that works offline.
- Responsive movie catalogue, showtime picker, and accessible seat map with separate available, selected, and booked states.
- Cinematic midnight and charcoal interface with crimson booking actions, white/gray text, gold accents, subtle animations, keyboard focus styles, and reduced-motion support.
- VCinemas branding across the customer-facing pages.
- Per-seat reservation, server-calculated ticket totals, unique booking references, confirmation, cancellation, and customer booking history.
- Admin dashboard for movie/show creation and deletion, reservation review, and administrator cancellation.
- SQLite transactions, foreign keys, a partial unique index for active seats, and a concurrency test using `concurrent.futures`.
- One runtime dependency: Flask. SQLite, threading, and `unittest` are included with Python.

## System architecture

```text
Browser (Jinja HTML + CSS + JavaScript)
           │ same-origin pages, JSON API, signed session cookie
           ▼
Flask routes (app.py)
   ├── authentication, CSRF checks, input validation, role checks
   ├── booking_service.py (atomic reservation and cancellation)
   └── database.py (SQLite connections, foreign keys, busy timeout)
           │ parameterized SQL / BEGIN IMMEDIATE
           ▼
SQLite database (data/ticket_booking.db)
```

`app.py` creates and seeds the database when the application starts. `booking_service.py` owns the multi-statement reservation transactions; templates and static assets present the customer and admin experiences.

## Database schema and ER diagram

- **users**: account name, unique case-insensitive email, password hash, role.
- **movies**: title, description, genre, language, duration, optional poster URL.
- **shows**: movie, venue, city, date/time, seat capacity, price in integer paise, active/cancelled status.
- **bookings**: unique public reference, customer, show, total price in paise, status, timestamps.
- **booking_seats**: seat assignment per booking; inactive rows remain as booking history after cancellation.

```text
users 1 ───── * bookings * ───── 1 shows * ───── 1 movies
                         │
                         1
                         │
                         *
                    booking_seats

Active-seat uniqueness: (show_id, seat_number) WHERE is_active = 1
```

Prices are stored as integer paise to avoid floating-point rounding. A cancelled reservation keeps its booking and seat-history rows but marks the seat assignments inactive, which permits those seats to be booked again.

## Project structure

```text
.
├── app.py                  # Flask pages, JSON API, authentication and admin routes
├── booking_service.py      # Atomic booking and cancellation logic
├── database.py             # SQLite connections and schema initialization
├── schema.sql              # Tables, relationships, constraints and indexes
├── seed_data.py            # Repeatable sample movie/show/admin setup
├── requirements.txt        # Flask only
├── README.md
├── backend/app.py          # Compatibility entry point for the prior run command
├── templates/              # Home, auth, movies, seats, confirmation, history, admin
├── static/css/style.css    # Responsive interface
├── static/js/app.js        # Seat map, showtime picker and admin interactions
├── tests/
│   ├── test_booking.py
│   └── test_concurrency.py
└── data/                   # Created automatically; local database is git-ignored
```

## Installation and execution (Windows / VS Code)

From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python seed_data.py
python app.py
```

Open **http://127.0.0.1:5000**. The Flask app also initializes and seeds the database automatically, so running `python seed_data.py` is optional.
When launched with `python app.py`, it automatically opens the app in Google Chrome when installed (otherwise it uses the system browser). Set `AUTO_OPEN_BROWSER=false` to disable this, or `CHROME_PATH` to specify a non-standard Chrome executable.

The local demo administrator is `admin@example.com` / `Admin123!`. For a fresh database, set a private password before the first application start:

```powershell
$env:ADMIN_EMAIL = "admin@example.com"
$env:ADMIN_PASSWORD = "choose-a-private-password"
$env:FLASK_SECRET_KEY = "set-a-long-random-secret"
python app.py
```

The demo credentials are for local evaluation only. Seeded existing users are not overwritten when the application restarts. Set `TICKET_BOOKING_DB` to use a different SQLite file. Set `COOKIE_SECURE=true` when serving over HTTPS.

Run all tests (including the 100-thread race test):

```powershell
python -m unittest discover -s tests -v
```

If the PowerShell activation policy blocks virtual-environment activation, use `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`, then run commands with `.\.venv\Scripts\python.exe`.

## Concurrency control and consistency

1. Each booking uses its own SQLite connection and starts with `BEGIN IMMEDIATE`. SQLite obtains the write reservation before checking seat availability, so competing writers cannot both pass the check against stale state.
2. The service validates every requested seat, checks all requested seats in one query, and inserts the booking and all its seats inside that same transaction.
3. The partial unique index `unique_active_show_seat` independently prevents two active reservations for the same `(show_id, seat_number)`, even if a future code path omits the service-level check.
4. A failed insert or validation raises an error and rolls back the whole transaction. SQLite has foreign-key enforcement and a 30-second busy timeout; lock/busy errors are returned as a clear retryable HTTP 503 response.
5. Cancellation takes the same `BEGIN IMMEDIATE` lock, marks the booking cancelled, and deactivates all its seat rows before committing. Both updates succeed together or neither does.

The concurrency test provisions 100 different users, submits 100 attempts for the same show and seat with a 100-worker `ThreadPoolExecutor`, and asserts one successful booking, 99 seat-unavailable responses, one active seat reservation, and one booking row.

## Pages and API endpoints

Customer pages: `/`, `/movies`, `/login`, `/register`, `/shows/<show_id>/seats`, `/bookings/<reference>`, and `/history`. `/admin` is restricted to administrator accounts.

All write API calls require the signed-in user's session and an `X-CSRF-Token` header. The token is provided in the page's `csrf-token` meta tag. Booking and cancellation actions are restricted to the booking owner or an administrator.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Health check |
| GET | `/api/movies` | List sample and administered movies |
| GET | `/api/shows?movie_id=<id>` | List upcoming shows, optionally by movie |
| GET | `/api/shows/<id>/seats` | Get show details and live seat states |
| POST | `/api/bookings` | Reserve 1–10 selected seat numbers |
| GET | `/api/bookings` | Signed-in customer's booking history |
| GET | `/api/bookings/<reference>` | Read an owned booking or admin-visible booking |
| POST | `/api/bookings/<reference>/cancel` | Atomically cancel and release seats |
| GET / POST | `/login`, `/register` | Sign in or create a customer account |
| POST | `/logout` | Sign out |
| GET | `/api/admin/movies` | List movies for administrators |
| POST / DELETE | `/api/admin/movies[/<id>]` | Add a movie or delete an unused movie |
| GET | `/api/admin/shows` | List shows for administrators |
| POST / DELETE | `/api/admin/shows[/<id>]` | Add a show or delete a show without booking history |
| GET | `/api/admin/bookings` | Review all customer reservations |

Example booking body:

```json
{"show_id": 1, "seat_numbers": ["A1", "A2"]}
```

## Testing results

Run the command above from the repository root. The suite covers server-side pricing, all-or-nothing seat allocation, cancellation and rebooking, booking ownership, input validation, password hashing, CSRF enforcement, and the 100-user same-seat concurrency case.

| Test | Expected result |
| --- | --- |
| `python -m unittest discover -s tests -v` | 9 tests passed (booking, authentication, admin, and concurrency) |
| `test_one_hundred_users_cannot_double_book_the_same_seat` | 1 booking succeeds; the other 99 receive HTTP-equivalent 409 conflicts; exactly 1 active reservation remains |

## Technical interview questions and answers

1. **Why use `BEGIN IMMEDIATE` instead of a deferred transaction?**

   A deferred transaction waits until its first write to acquire the write lock. Two requests could both read a seat as available first. `BEGIN IMMEDIATE` serializes the write transaction before the availability read, preventing that check-then-write race.
2. **Why keep a unique index if the service checks for occupied seats?**

   The index is a database-level invariant. It protects correctness if another route, script, or future service change bypasses the current pre-check.
3. **How can a cancelled seat be booked again without losing history?**

   The original booking and its seat rows remain. Cancellation sets `is_active = 0`; the partial unique index applies only to active rows, so a new booking can reserve that seat.
4. **What happens if a customer asks for two seats and one is already taken?**

   Availability is checked for the full requested set before inserts. If validation or any insert fails, the transaction rolls back, so no partial booking persists.
5. **Why store ticket prices as integer paise?**

   Integer arithmetic avoids floating-point rounding errors in totals. The rupee amount is displayed by dividing the stored paise by 100.
6. **How are users, booking references, and write requests protected?**

   Passwords are scrypt-hashed, sessions are signed and HTTP-only, booking references use random bytes, SQL is parameterized, writes require CSRF tokens, and booking read/cancel actions enforce ownership.
7. **What would need to change for a large multi-server production system?**

   SQLite serializes writes and is suitable for this small educational app. A production system with higher write throughput could move to a server database with row-level locking while keeping the same transaction and uniqueness invariants.

## Resume-ready project bullets

- Built a full-stack Flask and SQLite movie reservation application with secure account registration, password hashing, role-based admin tools, booking history, and a responsive interactive seat-selection UI.
- Prevented double bookings using `BEGIN IMMEDIATE`, atomic multi-seat transactions, rollback on failure, and a partial unique index; validated correctness with 100 simultaneous requests contending for one seat.
- Implemented transactional cancellations, seat re-release, unique booking references, server-calculated integer-paise pricing, input validation, CSRF protection, and a repeatable `unittest` suite.
