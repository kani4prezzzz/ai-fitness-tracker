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

5. Create a PostgreSQL database named `fitness_tracker` and configure the database connection in `database.py` if your local PostgreSQL setup differs.

### Updating an existing database

The project does not currently use Alembic or another migration framework. Apply the PostgreSQL migrations in order to an existing database before starting the updated application:

```bash
psql "$PGDATABASE_URL" -f migrations/001_add_assigned_athlete_id.sql
psql "$PGDATABASE_URL" -f migrations/002_prevent_duplicate_completions.sql
```

Set `PGDATABASE_URL` to a PostgreSQL URL accepted by `psql` (for example, `postgresql://user:password@localhost/fitness_tracker`). Migration 001 adds a nullable foreign key and index; existing workout rows remain team-wide because their new target is `NULL`. Migration 002 checks for existing duplicate `(team_workout_id, user_id)` completions before adding the unique constraint. If duplicates exist, it reports the pairs and stops without deleting records; resolve those records manually, then rerun the migration. Fresh databases created from the SQLAlchemy models include both schema changes.

6. Start the application:

   ```bash
   uvicorn main:app --reload
   ```

7. Open the dashboard in your browser:

   http://127.0.0.1:8000/frontend/index.html

   API documentation is available at:

   http://127.0.0.1:8000/docs

## Running Tests

Run the automated test suite with:

```bash
python -m pytest -v
```

The project currently has **37 automated tests** covering authentication, CSRF protection, production configuration, team workflows, individual athlete assignments, and input validation.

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
