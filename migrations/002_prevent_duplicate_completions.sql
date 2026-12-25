\set ON_ERROR_STOP on

BEGIN;

LOCK TABLE workout_completions IN SHARE ROW EXCLUSIVE MODE;

DO $$
DECLARE
    duplicate_summary TEXT;
BEGIN
    SELECT string_agg(
        format(
            '(team_workout_id=%s, user_id=%s, count=%s)',
            duplicate_rows.team_workout_id,
            duplicate_rows.user_id,
            duplicate_rows.record_count
        ),
        '; '
    )
    INTO duplicate_summary
    FROM (
        SELECT team_workout_id, user_id, COUNT(*) AS record_count
        FROM workout_completions
        GROUP BY team_workout_id, user_id
        HAVING COUNT(*) > 1
    ) AS duplicate_rows;

    IF duplicate_summary IS NOT NULL THEN
        RAISE EXCEPTION
            'Cannot prevent duplicate workout completions; existing duplicate pairs: %',
            duplicate_summary;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'uq_workout_completions_team_workout_user'
          AND conrelid = 'workout_completions'::regclass
    ) THEN
        ALTER TABLE workout_completions
            ADD CONSTRAINT uq_workout_completions_team_workout_user
            UNIQUE (team_workout_id, user_id);
    END IF;
END;
$$;

COMMIT;
