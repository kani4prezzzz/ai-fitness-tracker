# AI Fitness Tracker

A full-stack fitness tracking application built to help athletes record workouts, monitor training progress, and receive AI-powered workout recommendations. The application also allows coaches to create teams, assign workouts, and monitor athlete completion.

## Features

- **Workout Management:** Add, edit, and delete personal workout entries.
- **Workout History:** View past workouts, exercises, and training dates.
- **Progress Analytics:** Track workout counts, sets, reps, and training volume.
- **Progress Charts:** Visualize performance by exercise over time.
- **Workout Calendar:** View personal and coach-assigned workouts by date.
- **Weekly Workout Goals:** Set a goal of 1–7 workout days per week and track progress. Multiple exercises logged on the same day count as one workout day.
- **Team Management:** Coaches can create teams, invite athletes, and view team members.
- **Coach-Assigned Workouts:** Coaches can assign workouts to an entire team or one athlete, with target sets, reps, weights, dates, and notes.
- **Athlete Workout Tracking:** Athletes can view assigned workouts, record completed workouts, and submit actual performance.
- **AI Workout Recommendations:** Get workout insights and training suggestions.

## Technologies Used

- **Backend:** Python, FastAPI
- **Database:** PostgreSQL, SQLAlchemy
- **Frontend:** HTML, CSS, JavaScript
- **Data Visualization:** Chart.js
- **AI Integration:** OpenAI API
- **Testing:** Pytest
- **Version Control:** Git and GitHub

## What I Learned

- Building API endpoints with FastAPI.
- Connecting a Python application to PostgreSQL.
- Implementing create, read, update, and delete (CRUD) operations.
- Designing and working with relational database models.
- Implementing authentication and role-based permissions.
- Building interactive dashboards and charts with JavaScript.
- Developing coach and athlete workflows.
- Integrating AI-powered recommendations.
- Writing automated tests for API functionality.
- Managing project files and version control with Git and GitHub.

## Running the Project Locally

### Prerequisites

- Python 3.13 or a compatible Python version
- PostgreSQL
- An OpenAI API key for live AI-powered features

### Setup

1. Clone the repository:

   ```bash
   git clone https://github.com/kani4prezzzz/ai-fitness-tracker.git
   cd ai-fitness-tracker
   ```

2. Create and activate a virtual environment:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

3. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4. Create your environment configuration:

   ```bash
   cp .env.example .env
   ```

   Open `.env` and replace the placeholder values with your own configuration, including your `OPENAI_API_KEY` and a long, randomly generated `SECRET_KEY`.

   Never commit your actual `.env` file or share your secrets.

   Configure `APP_ORIGIN` to the exact origin used to open the frontend, including scheme, hostname, and port. The local default is `http://127.0.0.1:8000`. Use `APP_ENV=development` and `COOKIE_SECURE=false` for the local HTTP server. For production, set `APP_ENV=production`, use an HTTPS `APP_ORIGIN`, and set `COOKIE_SECURE=true`. The server refuses to start in production if `COOKIE_SECURE` is missing, false, or not exactly `true`.

5. Create a PostgreSQL database and set `DATABASE_URL` in `.env` to its connection URL.

### Database migrations

The project uses Alembic for schema changes. Application startup does not create or alter tables. For a new, empty PostgreSQL database, run the complete migration chain before starting FastAPI.

For an existing database, the first revision validates the six-table legacy schema before proceeding. It refuses partial or unexpected schemas. The next revisions verify or add the individual-assignment column and completion uniqueness constraint, then reconcile the verified ORM differences: widening `users.password_hash` from 225 to 255 characters and adding the missing `workouts.user_id` foreign key after an orphan check. Duplicate completion rows or workout orphans stop migration without deleting or reassigning data.

Alembic requires `ALEMBIC_TARGET_DATABASE` to equal the database name in `DATABASE_URL`; this is a deliberate target check. Keep credentials in `.env`, a service definition, or another protected environment mechanism, never in a command argument. After reviewing the target and backup, set the target name and run the upgrade:

   ```bash
   export ALEMBIC_TARGET_DATABASE=fitness_tracker
   alembic upgrade head
   ```

Do not use `alembic stamp`: the baseline performs schema validation and the existing legacy migration results are checked by their revisions.

The SQL files `migrations/001_add_assigned_athlete_id.sql` and `migrations/002_prevent_duplicate_completions.sql` are retained as the original migration record. Apply future changes through Alembic so migration history and schema checks stay together.

6. Run the schema migrations against the explicitly selected database:

   ```bash
   alembic upgrade head
   ```

7. Start the application:

   ```bash
   uvicorn main:app --reload
   ```

8. Open the dashboard in your browser:

   http://127.0.0.1:8000/frontend/index.html

   API documentation is available at:

   http://127.0.0.1:8000/docs

## Running Tests

Run the SQLite-backed automated test suite with:

```bash
python -m pytest -v
```

The project has **40 automated tests**: 38 SQLite-backed tests covering authentication, CSRF protection, production configuration, team workflows, individual athlete assignments, input validation, and fresh legacy-baseline creation, plus 2 opt-in PostgreSQL migration rehearsal tests.

The PostgreSQL migration tests are deliberately restricted to `fitness_tracker_restore_test`. They read the URL from `.env`, replace only its database name with the restore-test database, verify all 26 legacy rows and values, run Alembic twice, and check the resulting schema against the ORM. Run them only when the verified restore-test database is available and designated for rehearsal:

```bash
RUN_POSTGRES_MIGRATION_TESTS=1 .venv/bin/python -m pytest -q tests/test_migrations_postgres.py
```

## Security

- Keep API keys and secret values in your local `.env` file.
- Never commit real credentials to GitHub.
- Use `.env.example` as a template with placeholder values only.
- Login stores the signed JWT in an `HttpOnly` cookie with a 60-minute lifetime. Frontend JavaScript does not receive or store the JWT. The cookie uses `SameSite=Lax`; `COOKIE_SECURE` controls whether it requires HTTPS.
- Cookie-authenticated state-changing requests must include the signed double-submit CSRF token in the `X-CSRF-Token` header. The token signature is bound to the JWT's unique `jti` claim. The backend also checks that the request `Origin` matches `APP_ORIGIN`. Account registration remains unauthenticated but must come from the configured origin.
- Production must set `APP_ENV=production`, `COOKIE_SECURE=true`, and an HTTPS `APP_ORIGIN`. Startup fails if production has a missing, false, or invalid `COOKIE_SECURE` value. Local HTTP development uses `APP_ENV=development` and `COOKIE_SECURE=false`.
- Logout calls `POST /logout`, validates the CSRF token, expires the authentication and CSRF cookies, clears client-side dashboard state, and returns the browser to the login screen.

### Required environment variables

- `SECRET_KEY`: a long, randomly generated signing secret for JWT and CSRF token signatures.
- `DATABASE_URL`: SQLAlchemy PostgreSQL connection URL.
- `APP_ORIGIN`: exact browser origin allowed for state-changing requests (local default: `http://127.0.0.1:8000`).
- `APP_ENV`: `development`, `test`, or `production` (defaults to `development` for local compatibility).
- `COOKIE_SECURE`: exactly `false` for local HTTP development; production must set exactly `true`.
- `OPENAI_API_KEY`: needed for live OpenAI functionality.

## Author

Kani Smith

## Dashboard Preview

![AI Fitness Tracker Dashboard](./fitness-dashboard.png)
