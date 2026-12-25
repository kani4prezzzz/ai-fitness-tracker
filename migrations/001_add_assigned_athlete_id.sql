BEGIN;

ALTER TABLE team_workouts
    ADD COLUMN IF NOT EXISTS assigned_athlete_id INTEGER NULL
    REFERENCES users (id);

CREATE INDEX IF NOT EXISTS ix_team_workouts_assigned_athlete_id
    ON team_workouts (assigned_athlete_id);

COMMIT;
