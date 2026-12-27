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

Alembic requires `ALEMBIC_TARGET_DATABASE` to equal the database name in the selected Alembic URL; this is a deliberate target check. `ALEMBIC_DATABASE_URL` may be set to a separate migration/schema-owner connection. If it is unset, Alembic retains the local-development fallback to `DATABASE_URL`. Keep credentials in `.env`, a service definition, or another protected environment mechanism, never in a command argument. After reviewing the target and backup, set the target name and run the upgrade:

   ```bash
   export ALEMBIC_TARGET_DATABASE=fitness_tracker
   alembic upgrade head
   ```

Do not use `alembic stamp`: the baseline performs schema validation and the existing legacy migration results are checked by their revisions.

The additive Phase 2B.1 migration adds UTC membership authorization boundaries and the organization role, team staff assignment, and authorization audit schemas. It converts existing membership date boundaries to UTC midnight for start dates and the final microsecond of the UTC end date; legacy date columns and statuses are retained. It creates no role grants or staff assignments. Apply it only through the reviewed Alembic chain.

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

The project has **91 automated tests**: 89 SQLite-backed tests covering authentication, CSRF protection, production configuration, organization authorization schema and migration behavior, team workflows, individual athlete assignments, input validation, and fresh legacy-baseline creation, plus 2 opt-in PostgreSQL migration rehearsal tests.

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
- `ALEMBIC_DATABASE_URL`: optional Alembic-only PostgreSQL URL using the separate migration/schema-owner role. In production, point it at the same database as `DATABASE_URL` but use distinct credentials and privileges.
- `APP_ORIGIN`: exact browser origin allowed for state-changing requests (local default: `http://127.0.0.1:8000`).
- `APP_ENV`: `development`, `test`, or `production` (defaults to `development` for local compatibility).
- `COOKIE_SECURE`: exactly `false` for local HTTP development; production must set exactly `true`.
- `OPENAI_API_KEY`: needed for live OpenAI functionality.

### PostgreSQL role separation and audit protection

Production deployment should use a dedicated schema-owner/migration role for Alembic and a separate restricted runtime role for FastAPI. Role creation and provisioning belong to deployment administration, outside Alembic migrations. Keep production credentials out of the repository and provide them only through protected deployment configuration. The runtime role must not own `authorization_audit_events`, must not be a superuser, and must not be a member of a privileged schema-owner role. The migration creates a PostgreSQL trigger that rejects row updates and deletes, a trigger that rejects truncation, and revokes those mutation privileges from `PUBLIC`.

After migration, the runtime role should have only `SELECT` and `INSERT` on `authorization_audit_events` and the necessary `USAGE`/`SELECT` privileges on the table's generated ID sequence. Explicitly revoke `UPDATE`, `DELETE`, and `TRUNCATE` from the runtime role as well. A direct revoke is insufficient if the runtime role inherits those privileges through another role. Check direct and inherited role memberships and grants, then verify effective table and sequence privileges. Confirm the runtime role is not the table owner, is not a superuser, and cannot use or inherit the schema-owner role. For example, after replacing the role name and confirming the sequence name with `pg_get_serial_sequence('authorization_audit_events', 'id')`, inspect membership and effective privileges with queries such as:

```sql
SELECT member_role.rolname AS member, granted_role.rolname AS granted_role,
       pg_has_role('fitness_runtime', granted_role.oid, 'USAGE') AS inherited
FROM pg_auth_members AS memberships
JOIN pg_roles AS member_role ON member_role.oid = memberships.member
JOIN pg_roles AS granted_role ON granted_role.oid = memberships.roleid
WHERE member_role.rolname = 'fitness_runtime';

SELECT r.rolsuper, pg_get_userbyid(c.relowner) AS table_owner,
       has_table_privilege('fitness_runtime', c.oid, 'SELECT') AS can_select,
       has_table_privilege('fitness_runtime', c.oid, 'INSERT') AS can_insert,
       has_table_privilege('fitness_runtime', c.oid, 'UPDATE') AS can_update,
       has_table_privilege('fitness_runtime', c.oid, 'DELETE') AS can_delete,
       has_table_privilege('fitness_runtime', c.oid, 'TRUNCATE') AS can_truncate
FROM pg_class AS c
CROSS JOIN pg_roles AS r
WHERE c.oid = 'authorization_audit_events'::regclass
  AND r.rolname = 'fitness_runtime';

SELECT has_sequence_privilege('fitness_runtime',
       pg_get_serial_sequence('authorization_audit_events', 'id'), 'USAGE') AS can_use_id_sequence,
       has_sequence_privilege('fitness_runtime',
       pg_get_serial_sequence('authorization_audit_events', 'id'), 'SELECT') AS can_read_id_sequence,
       has_sequence_privilege('fitness_runtime',
       pg_get_serial_sequence('authorization_audit_events', 'id'), 'UPDATE') AS can_update_id_sequence;

REVOKE UPDATE, DELETE, TRUNCATE ON TABLE authorization_audit_events FROM fitness_runtime;
GRANT SELECT, INSERT ON TABLE authorization_audit_events TO fitness_runtime;
GRANT USAGE, SELECT ON SEQUENCE authorization_audit_events_id_seq TO fitness_runtime;
```

This example shows checks and grants; it does not by itself prove the runtime role is restricted. Repeat the effective-privilege review after provisioning, including inherited grants and sequence privileges. Run grants as the schema owner or database administrator; do not put role creation, provisioning, or credentials in application migrations. The trigger is defense in depth. PostgreSQL superusers or the table owner can still disable or drop triggers, so keep those credentials out of the application process.

## Author

Kani Smith

## Dashboard Preview

![AI Fitness Tracker Dashboard](./fitness-dashboard.png)
