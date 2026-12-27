"""Backfill the initial SEMO organization and its existing team members.

Revision ID: m2a2_001
Revises: m2a1_001
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "m2a2_001"
down_revision: Union[str, None] = "m2a1_001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORGANIZATION_NAME = "Southeast Missouri State University"
ORGANIZATION_SLUG = "semo"
ORGANIZATION_STATUS = "setup_pending"
TEAM_ID = 1
TEAM_NAME = "SEMO Track & Field"
COACH_USERNAME = "Kani"
ATHLETE_USERNAMES = ("testAth", "Jd", "Jonas")


def _load_expected_source(bind):
    expected_usernames = (COACH_USERNAME, *ATHLETE_USERNAMES)
    user_rows = bind.execute(
        sa.text(
            "SELECT id, username FROM users "
            "WHERE username IN :usernames"
        ).bindparams(sa.bindparam("usernames", expanding=True)),
        {"usernames": expected_usernames},
    ).mappings().all()
    users_by_name = {row["username"]: row["id"] for row in user_rows}
    if set(users_by_name) != set(expected_usernames) or len(user_rows) != 4:
        raise RuntimeError(
            "Cannot backfill SEMO organization: expected the four existing users "
            "Kani, testAth, Jd, and Jonas exactly once. No data was changed."
        )

    team = bind.execute(
        sa.text("SELECT id, name, coach_id, organization_id FROM teams WHERE id=:id"),
        {"id": TEAM_ID},
    ).mappings().one_or_none()
    if team is None or team["name"] != TEAM_NAME:
        raise RuntimeError(
            "Cannot backfill SEMO organization: team 1 must be named "
            "'SEMO Track & Field'. No data was changed."
        )
    if team["coach_id"] != users_by_name[COACH_USERNAME]:
        raise RuntimeError(
            "Cannot backfill SEMO organization: team 1 is not coached by the "
            "existing Kani account. No data was changed."
        )
    if team["organization_id"] is not None:
        raise RuntimeError(
            "Cannot backfill SEMO organization: team 1 is already associated "
            "with an organization. No data was changed."
        )

    athlete_ids = tuple(users_by_name[username] for username in ATHLETE_USERNAMES)
    actual_members = bind.execute(
        sa.text(
            "SELECT u.username FROM team_members AS tm "
            "JOIN users AS u ON u.id=tm.user_id WHERE tm.team_id=:team_id"
        ),
        {"team_id": TEAM_ID},
    ).scalars().all()
    if len(actual_members) != len(ATHLETE_USERNAMES) or set(actual_members) != set(
        ATHLETE_USERNAMES
    ):
        raise RuntimeError(
            "Cannot backfill SEMO organization: team 1 membership must contain "
            "exactly testAth, Jd, and Jonas. No data was changed."
        )

    existing_organization = bind.execute(
        sa.text("SELECT id FROM organizations WHERE slug=:slug"),
        {"slug": ORGANIZATION_SLUG},
    ).scalar_one_or_none()
    if existing_organization is not None:
        raise RuntimeError(
            "Cannot backfill SEMO organization: slug 'semo' already exists. "
            "No data was changed."
        )

    return users_by_name, athlete_ids


def upgrade() -> None:
    bind = op.get_bind()
    users_by_name, athlete_ids = _load_expected_source(bind)

    bind.execute(
        sa.text(
            "INSERT INTO organizations (name, slug, status, created_at, updated_at) "
            "VALUES (:name, :slug, :status, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ),
        {
            "name": ORGANIZATION_NAME,
            "slug": ORGANIZATION_SLUG,
            "status": ORGANIZATION_STATUS,
        },
    )
    organization_id = bind.execute(
        sa.text("SELECT id FROM organizations WHERE slug=:slug"),
        {"slug": ORGANIZATION_SLUG},
    ).scalar_one()

    result = bind.execute(
        sa.text(
            "UPDATE teams SET organization_id=:organization_id "
            "WHERE id=:team_id AND organization_id IS NULL"
        ),
        {"organization_id": organization_id, "team_id": TEAM_ID},
    )
    if result.rowcount != 1:
        raise RuntimeError(
            "Cannot backfill SEMO organization: team 1 changed during migration. "
            "The transaction must be rolled back."
        )

    bind.execute(
        sa.text(
            "INSERT INTO organization_memberships "
            "(user_id, organization_id, status, created_at, updated_at) "
            "VALUES (:user_id, :organization_id, 'pending', "
            "(SELECT created_at FROM organizations WHERE id=:organization_id), "
            "(SELECT updated_at FROM organizations WHERE id=:organization_id))"
        ),
        [
            {"user_id": user_id, "organization_id": organization_id}
            for user_id in (users_by_name[COACH_USERNAME], *athlete_ids)
        ],
    )


def downgrade() -> None:
    bind = op.get_bind()
    organization_rows = bind.execute(
        sa.text(
        "SELECT id, name, slug, status, created_at, updated_at "
        "FROM organizations WHERE slug=:slug"
        ),
        {"slug": ORGANIZATION_SLUG},
    ).mappings().all()
    if len(organization_rows) != 1:
        raise RuntimeError(
            "Cannot downgrade SEMO backfill: expected exactly one SEMO organization. "
            "No data was changed."
        )
    organization = organization_rows[0]
    if (
        organization["name"] != ORGANIZATION_NAME
        or organization["status"] != ORGANIZATION_STATUS
        or organization["created_at"] != organization["updated_at"]
    ):
        raise RuntimeError(
            "Cannot downgrade SEMO backfill: organization data was modified. "
            "No data was changed."
        )

    users_by_name, athlete_ids = _load_expected_source_for_downgrade(bind)
    expected_user_ids = {
        users_by_name[COACH_USERNAME], *athlete_ids
    }
    membership_rows = bind.execute(
        sa.text(
            "SELECT user_id, organization_id, status, effective_start_date, "
            "effective_end_date, created_at, updated_at "
            "FROM organization_memberships "
            "WHERE organization_id=:organization_id"
        ),
        {"organization_id": organization["id"]},
    ).mappings().all()
    if (
        len(membership_rows) != 4
        or {row["user_id"] for row in membership_rows} != expected_user_ids
        or any(row["organization_id"] != organization["id"] for row in membership_rows)
        or any(row["status"] != "pending" for row in membership_rows)
        or any(row["effective_start_date"] is not None for row in membership_rows)
        or any(row["effective_end_date"] is not None for row in membership_rows)
        or any(row["created_at"] != organization["created_at"] for row in membership_rows)
        or any(row["updated_at"] != organization["updated_at"] for row in membership_rows)
    ):
        raise RuntimeError(
            "Cannot downgrade SEMO backfill: organization memberships were "
            "added or modified. No data was changed."
        )

    assigned_teams = bind.execute(
        sa.text("SELECT id FROM teams WHERE organization_id=:organization_id"),
        {"organization_id": organization["id"]},
    ).scalars().all()
    if assigned_teams != [TEAM_ID]:
        raise RuntimeError(
            "Cannot downgrade SEMO backfill: organization team associations were "
            "added or modified. No data was changed."
        )

    bind.execute(
        sa.text("DELETE FROM organization_memberships WHERE organization_id=:id"),
        {"id": organization["id"]},
    )
    result = bind.execute(
        sa.text(
            "UPDATE teams SET organization_id=NULL "
            "WHERE id=:team_id AND organization_id=:organization_id"
        ),
        {"team_id": TEAM_ID, "organization_id": organization["id"]},
    )
    if result.rowcount != 1:
        raise RuntimeError(
            "Cannot downgrade SEMO backfill: team 1 changed during migration. "
            "The transaction must be rolled back."
        )
    bind.execute(
        sa.text("DELETE FROM organizations WHERE id=:id"),
        {"id": organization["id"]},
    )


def _load_expected_source_for_downgrade(bind):
    """Resolve accounts and confirm the source relationships still match."""
    expected_usernames = (COACH_USERNAME, *ATHLETE_USERNAMES)
    user_rows = bind.execute(
        sa.text(
            "SELECT id, username FROM users "
            "WHERE username IN :usernames"
        ).bindparams(sa.bindparam("usernames", expanding=True)),
        {"usernames": expected_usernames},
    ).mappings().all()
    users_by_name = {row["username"]: row["id"] for row in user_rows}
    if set(users_by_name) != set(expected_usernames) or len(user_rows) != 4:
        raise RuntimeError(
            "Cannot downgrade SEMO backfill: expected source accounts are missing "
            "or changed. No data was changed."
        )

    team = bind.execute(
        sa.text("SELECT id, name, coach_id FROM teams WHERE id=:id"),
        {"id": TEAM_ID},
    ).mappings().one_or_none()
    if (
        team is None
        or team["name"] != TEAM_NAME
        or team["coach_id"] != users_by_name[COACH_USERNAME]
    ):
        raise RuntimeError(
            "Cannot downgrade SEMO backfill: team 1 or its coach was modified. "
            "No data was changed."
        )
    actual_members = bind.execute(
        sa.text(
            "SELECT u.username FROM team_members AS tm "
            "JOIN users AS u ON u.id=tm.user_id WHERE tm.team_id=:team_id"
        ),
        {"team_id": TEAM_ID},
    ).scalars().all()
    if len(actual_members) != 3 or set(actual_members) != set(ATHLETE_USERNAMES):
        raise RuntimeError(
            "Cannot downgrade SEMO backfill: team 1 membership was modified. "
            "No data was changed."
        )
    return users_by_name, tuple(users_by_name[name] for name in ATHLETE_USERNAMES)
