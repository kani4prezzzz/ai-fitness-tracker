
from fastapi.testclient import TestClient
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from datetime import datetime, timedelta, timezone
from jose import jwt
import pytest

import models
from database import Base
from main import (
    APP_ORIGIN,
    ALGORITHM,
    AUTH_COOKIE_NAME,
    COOKIE_SECURE,
    CSRF_COOKIE_NAME,
    SECRET_KEY,
    app,
    complete_team_workout,
    get_db,
    resolve_app_origin,
    resolve_cookie_secure,
    WorkoutCompletionCreate,
)


# Create an isolated, temporary test database.
engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)

TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


def override_get_db():
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app, headers={"Origin": APP_ORIGIN})


def session_headers(login_response):
    auth_cookie = login_response.cookies.get(AUTH_COOKIE_NAME)
    csrf_cookie = login_response.cookies.get(CSRF_COOKIE_NAME)
    return {
        "Origin": APP_ORIGIN,
        "Cookie": f"{AUTH_COOKIE_NAME}={auth_cookie}; {CSRF_COOKIE_NAME}={csrf_cookie}",
        "X-CSRF-Token": csrf_cookie,
    }


def setup_function():
    client.cookies.clear()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_module():
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def test_register_user():
    response = client.post(
        "/users",
        json={"username": "testuser", "password": "StrongPass123"},
    )

    assert response.status_code == 200
    assert response.json()["username"] == "testuser"


def test_duplicate_username_is_rejected():
    client.post(
        "/users",
        json={"username": "testuser", "password": "StrongPass123"},
    )

    response = client.post(
        "/users",
        json={"username": "testuser", "password": "AnotherPass123"},
    )

    assert response.status_code == 409


def test_login_with_wrong_password_is_rejected():
    client.post(
        "/users",
        json={"username": "testuser", "password": "StrongPass123"},
    )

    response = client.post(
        "/login",
        data={"username": "testuser", "password": "WrongPass123"},
    )

    assert response.status_code == 401


def test_login_with_correct_password_succeeds():
    client.post(
        "/users",
        json={"username": "testuser", "password": "StrongPass123"},
    )

    response = client.post(
        "/login",
        data={"username": "testuser", "password": "StrongPass123"},
    )

    assert response.status_code == 200
    assert "access_token" not in response.json()
    assert response.cookies.get(AUTH_COOKIE_NAME)


def test_cookie_secure_configuration_fails_safely():
    assert resolve_cookie_secure("development", None) is False
    assert resolve_cookie_secure("development", "false") is False
    assert resolve_cookie_secure("production", "true") is True

    with pytest.raises(RuntimeError):
        resolve_cookie_secure("development", "yes")
    with pytest.raises(RuntimeError):
        resolve_cookie_secure("production", None)
    with pytest.raises(RuntimeError):
        resolve_cookie_secure("production", "false")


def test_app_origin_configuration_fails_safely_in_production():
    assert resolve_app_origin("development", None) == "http://127.0.0.1:8000"
    assert resolve_app_origin("production", "https://fitness.example.com") == (
        "https://fitness.example.com"
    )

    for invalid_origin in (
        None,
        "",
        "http://fitness.example.com",
        "https://localhost:8000",
        "https://127.0.0.1",
        "https://[::1]",
    ):
        with pytest.raises(RuntimeError):
            resolve_app_origin("production", invalid_origin)


def test_login_cookie_settings_and_valid_cookie_authentication():
    client.post(
        "/users",
        json={"username": "cookieuser", "password": "StrongPass123"},
    )

    response = client.post(
        "/login",
        data={"username": "cookieuser", "password": "StrongPass123"},
    )

    auth_cookie = next(
        value for value in response.headers.get_list("set-cookie")
        if value.startswith(f"{AUTH_COOKIE_NAME}=")
    )
    auth_cookie_lower = auth_cookie.lower()

    assert "httponly" in auth_cookie_lower
    assert "samesite=lax" in auth_cookie_lower
    assert "path=/" in auth_cookie_lower
    assert "max-age=3600" in auth_cookie_lower
    assert ("secure" in auth_cookie_lower) is COOKIE_SECURE
    assert response.cookies.get(CSRF_COOKIE_NAME)
    assert "access_token" not in response.json()

    user_response = client.get("/users/me")
    assert user_response.status_code == 200
    assert user_response.json()["username"] == "cookieuser"


def test_missing_invalid_and_expired_auth_cookies_are_rejected():
    missing_cookie = client.get("/users/me")
    assert missing_cookie.status_code == 401

    client.cookies.set(AUTH_COOKIE_NAME, "not-a-valid-jwt")
    invalid_cookie = client.get("/users/me")
    assert invalid_cookie.status_code == 401

    expired_token = jwt.encode(
        {
            "sub": "1",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    client.cookies.set(AUTH_COOKIE_NAME, expired_token)
    expired_cookie = client.get("/users/me")
    assert expired_cookie.status_code == 401


def test_bearer_authentication_is_not_accepted():
    valid_token = jwt.encode(
        {
            "sub": "1",
            "jti": "valid-session-id",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    response = client.get(
        "/users/me",
        headers={"Authorization": f"Bearer {valid_token}"},
    )
    assert response.status_code == 401


def test_cookie_authenticated_mutations_require_valid_csrf_token():
    client.post(
        "/users",
        json={"username": "csrfuser", "password": "StrongPass123"},
    )
    login_response = client.post(
        "/login",
        data={"username": "csrfuser", "password": "StrongPass123"},
    )
    headers = session_headers(login_response)

    missing_header = dict(headers)
    missing_header.pop("X-CSRF-Token")
    missing_response = client.put(
        "/goals/weekly",
        json={"weekly_goal": 5},
        headers=missing_header,
    )
    assert missing_response.status_code == 403

    invalid_header = dict(headers)
    invalid_header["X-CSRF-Token"] = "incorrect-token"
    invalid_response = client.put(
        "/goals/weekly",
        json={"weekly_goal": 5},
        headers=invalid_header,
    )
    assert invalid_response.status_code == 403

    valid_response = client.put(
        "/goals/weekly",
        json={"weekly_goal": 5},
        headers=headers,
    )
    assert valid_response.status_code == 200


def test_matching_but_unsigned_csrf_cookie_and_header_are_rejected():
    client.post(
        "/users",
        json={"username": "csrf-tamper", "password": "StrongPass123"},
    )
    login_response = client.post(
        "/login",
        data={"username": "csrf-tamper", "password": "StrongPass123"},
    )

    invalid_token = "attacker-controlled-token"
    headers = {
        "Origin": APP_ORIGIN,
        "Cookie": (
            f"{AUTH_COOKIE_NAME}={login_response.cookies.get(AUTH_COOKIE_NAME)}; "
            f"{CSRF_COOKIE_NAME}={invalid_token}"
        ),
        "X-CSRF-Token": invalid_token,
    }
    response = client.put(
        "/goals/weekly",
        json={"weekly_goal": 5},
        headers=headers,
    )

    assert response.status_code == 403


def test_csrf_token_from_another_session_is_rejected():
    for username in ("csrf-alice", "csrf-bob"):
        client.post(
            "/users",
            json={"username": username, "password": "StrongPass123"},
        )

    alice_login = client.post(
        "/login",
        data={"username": "csrf-alice", "password": "StrongPass123"},
    )
    bob_login = client.post(
        "/login",
        data={"username": "csrf-bob", "password": "StrongPass123"},
    )

    alice_csrf = alice_login.cookies.get(CSRF_COOKIE_NAME)
    headers = {
        "Origin": APP_ORIGIN,
        "Cookie": (
            f"{AUTH_COOKIE_NAME}={bob_login.cookies.get(AUTH_COOKIE_NAME)}; "
            f"{CSRF_COOKIE_NAME}={alice_csrf}"
        ),
        "X-CSRF-Token": alice_csrf,
    }
    response = client.put(
        "/goals/weekly",
        json={"weekly_goal": 5},
        headers=headers,
    )

    assert response.status_code == 403


def test_mutating_request_rejects_untrusted_origin():
    response = client.post(
        "/users",
        json={"username": "originuser", "password": "StrongPass123"},
        headers={"Origin": "https://attacker.example"},
    )
    assert response.status_code == 403


def test_login_rejects_login_csrf_from_untrusted_origin():
    client.post(
        "/users",
        json={"username": "loginorigin", "password": "StrongPass123"},
    )
    response = client.post(
        "/login",
        data={"username": "loginorigin", "password": "StrongPass123"},
        headers={"Origin": "https://attacker.example"},
    )
    assert response.status_code == 403


def test_logout_expires_authentication_cookie():
    client.post(
        "/users",
        json={"username": "logoutuser", "password": "StrongPass123"},
    )
    login_response = client.post(
        "/login",
        data={"username": "logoutuser", "password": "StrongPass123"},
    )

    response = client.post("/logout", headers=session_headers(login_response))

    assert response.status_code == 200
    deleted_auth_cookie = next(
        value for value in response.headers.get_list("set-cookie")
        if value.startswith(f"{AUTH_COOKIE_NAME}=")
    )
    assert "max-age=0" in deleted_auth_cookie.lower()
    assert client.get("/users/me").status_code == 401


def test_users_cannot_access_each_others_workouts():
    # Register two separate users.
    client.post(
        "/users",
        json={"username": "alice", "password": "StrongPass123"},
    )
    client.post(
        "/users",
        json={"username": "bob", "password": "StrongPass123"},
    )

    # Log in as Alice and Bob.
    alice_login = client.post(
        "/login",
        data={"username": "alice", "password": "StrongPass123"},
    )
    bob_login = client.post(
        "/login",
        data={"username": "bob", "password": "StrongPass123"},
    )

    alice_headers = session_headers(alice_login)
    bob_headers = session_headers(bob_login)

    # Alice creates a workout.
    workout_response = client.post(
        "/workouts",
        json={
            "exercise": "Sprint",
            "sets": 4,
            "reps": 6,
            "weight": 100,
        },
        headers=alice_headers,
    )
    assert workout_response.status_code == 200
    workout_id = workout_response.json()["id"]

    # Bob cannot read Alice's workout.
    read_response = client.get(
        f"/workouts/{workout_id}",
        headers=bob_headers,
    )
    assert read_response.status_code == 404

    # Bob cannot edit Alice's workout.
    edit_response = client.put(
        f"/workouts/{workout_id}",
        json={
            "exercise": "Changed Exercise",
            "sets": 3,
            "reps": 5,
            "weight": 50,
        },
        headers=bob_headers,
    )
    assert edit_response.status_code == 404

    # Bob cannot delete Alice's workout.
    delete_response = client.delete(
        f"/workouts/{workout_id}",
        headers=bob_headers,
    )
    assert delete_response.status_code == 404

    # Confirm Alice's original workout still exists.
    owner_response = client.get(
        f"/workouts/{workout_id}",
        headers=alice_headers,
    )
    assert owner_response.status_code == 200
    assert owner_response.json()["exercise"] == "Sprint"

def test_workout_history_only_shows_current_users_workouts():
    # Register two separate users.
    client.post(
        "/users",
        json={"username": "alice", "password": "StrongPass123"},
    )
    client.post(
        "/users",
        json={"username": "bob", "password": "StrongPass123"},
    )

    # Log in as Alice and Bob.
    alice_login = client.post(
        "/login",
        data={"username": "alice", "password": "StrongPass123"},
    )
    bob_login = client.post(
        "/login",
        data={"username": "bob", "password": "StrongPass123"},
    )

    alice_headers = session_headers(alice_login)
    bob_headers = session_headers(bob_login)

    # Each user creates a workout.
    client.post(
        "/workouts",
        json={
            "exercise": "Alice Sprint",
            "sets": 4,
            "reps": 6,
            "weight": 100,
        },
        headers=alice_headers,
    )

    client.post(
        "/workouts",
        json={
            "exercise": "Bob Squat",
            "sets": 3,
            "reps": 8,
            "weight": 150,
        },
        headers=bob_headers,
    )

    # Retrieve each user's workout history.
    alice_history = client.get(
        "/workouts/history",
        headers=alice_headers,
    )
    bob_history = client.get(
        "/workouts/history",
        headers=bob_headers,
    )

    # Verify each user sees only their own workout.
    assert alice_history.status_code == 200
    assert [w["exercise"] for w in alice_history.json()] == ["Alice Sprint"]

    assert bob_history.status_code == 200
    assert [w["exercise"] for w in bob_history.json()] == ["Bob Squat"]

def test_weekly_analytics_only_counts_current_users_workouts():
    # Register two separate users.
    client.post(
        "/users",
        json={"username": "alice", "password": "StrongPass123"},
    )
    client.post(
        "/users",
        json={"username": "bob", "password": "StrongPass123"},
    )

    # Log in as Alice and Bob.
    alice_login = client.post(
        "/login",
        data={"username": "alice", "password": "StrongPass123"},
    )
    bob_login = client.post(
        "/login",
        data={"username": "bob", "password": "StrongPass123"},
    )

    alice_headers = session_headers(alice_login)
    bob_headers = session_headers(bob_login)

    # Each user creates a workout.
    client.post(
        "/workouts",
        json={
            "exercise": "Alice Sprint",
            "sets": 4,
            "reps": 6,
            "weight": 100,
        },
        headers=alice_headers,
    )

    client.post(
        "/workouts",
        json={
            "exercise": "Bob Squat",
            "sets": 3,
            "reps": 8,
            "weight": 150,
        },
        headers=bob_headers,
    )

    # Request weekly analytics for each user.
    alice_response = client.get(
        "/workout/analytics/weekly",
        headers=alice_headers,
    )
    bob_response = client.get(
        "/workout/analytics/weekly",
        headers=bob_headers,
    )

    # Confirm Alice's statistics include only her workout.
    assert alice_response.status_code == 200
    assert alice_response.json()["workout_count"] == 1
    assert alice_response.json()["total_sets"] == 4
    assert alice_response.json()["total_reps"] == 6
    assert alice_response.json()["total_volume"] == 2400
    assert alice_response.json()["most_trained_exercise"] == "Alice Sprint"

    # Confirm Bob's statistics include only his workout.
    assert bob_response.status_code == 200
    assert bob_response.json()["workout_count"] == 1
    assert bob_response.json()["total_sets"] == 3
    assert bob_response.json()["total_reps"] == 8
    assert bob_response.json()["total_volume"] == 3600
    assert bob_response.json()["most_trained_exercise"] == "Bob Squat"

def test_user_can_update_weekly_goal():
    # Register a user.
    client.post(
        "/users",
        json={
            "username": "goaluser",
            "password": "StrongPass123",
        },
    )

    # Log in.
    login_response = client.post(
        "/login",
        data={
            "username": "goaluser",
            "password": "StrongPass123",
        },
    )

    headers = session_headers(login_response)

    # Update the weekly goal to 5 days.
    response = client.put(
        "/goals/weekly",
        json={"weekly_goal": 5},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["weekly_goal"] == 5

def test_weekly_goal_rejects_invalid_value():
    # Register a user.
    client.post(
        "/users",
        json={
            "username": "invalidgoal",
            "password": "StrongPass123",
        },
    )

    # Log in.
    login_response = client.post(
        "/login",
        data={
            "username": "invalidgoal",
            "password": "StrongPass123",
        },
    )

    headers = session_headers(login_response)

    # Try to set a goal above the maximum of 7 days.
    response = client.put(
        "/goals/weekly",
        json={"weekly_goal": 8},
        headers=headers,
    )

    assert response.status_code == 422

def test_weekly_goal_counts_unique_workout_days():
    # Register a user.
    client.post(
        "/users",
        json={
            "username": "daycounter",
            "password": "StrongPass123",
        },
    )

    # Log in.
    login_response = client.post(
        "/login",
        data={
            "username": "daycounter",
            "password": "StrongPass123",
        },
    )

    headers = session_headers(login_response)

    # Calculate Monday and Tuesday of the current week.
    today = datetime.now(timezone.utc).date()
    monday = today - timedelta(days=today.weekday())
    tuesday = monday + timedelta(days=1)

    # Log two exercises on Monday.
    for exercise in ["Squat", "Bench Press"]:
        client.post(
            "/workouts",
            json={
                "exercise": exercise,
                "sets": 3,
                "reps": 10,
                "weight": 100,
                "workout_date": monday.isoformat(),
            },
            headers=headers,
        )

    # Log one exercise on Tuesday.
    client.post(
        "/workouts",
        json={
            "exercise": "Deadlift",
            "sets": 3,
            "reps": 5,
            "weight": 150,
            "workout_date": tuesday.isoformat(),
        },
        headers=headers,
    )

    # Check weekly progress.
    response = client.get(
        "/goals/weekly",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["completed_days"] == 2

def test_weekly_goal_progress_is_user_specific():
    # Register two users.
    for username in ["alice", "bob"]:
        client.post(
            "/users",
            json={
                "username": username,
                "password": "StrongPass123",
            },
        )

    # Log in as Alice.
    alice_login = client.post(
        "/login",
        data={
            "username": "alice",
            "password": "StrongPass123",
        },
    )
    alice_headers = session_headers(alice_login)

    # Alice logs a workout.
    client.post(
        "/workouts",
        json={
            "exercise": "Squat",
            "sets": 3,
            "reps": 10,
            "weight": 100,
        },
        headers=alice_headers,
    )

    # Log in as Bob.
    bob_login = client.post(
        "/login",
        data={
            "username": "bob",
            "password": "StrongPass123",
        },
    )
    bob_headers = session_headers(bob_login)

    # Check each user's weekly progress.
    alice_progress = client.get(
        "/goals/weekly",
        headers=alice_headers,
    )
    bob_progress = client.get(
        "/goals/weekly",
        headers=bob_headers,
    )

    assert alice_progress.status_code == 200
    assert bob_progress.status_code == 200
    assert alice_progress.json()["completed_days"] == 1
    assert bob_progress.json()["completed_days"] == 0

def test_non_member_cannot_view_team_workouts():
    # Register a coach and an athlete.
    client.post(
        "/users",
        json={"username": "coach", "password": "StrongPass123"},
    )

    client.post(
        "/users",
        json={"username": "athlete", "password": "StrongPass123"},
    )

    # Change the coach's role from athlete to coach.
    db = TestingSessionLocal()
    coach = db.query(models.User).filter(
        models.User.username == "coach"
    ).first()

    coach.role = "coach"
    db.commit()
    db.close()

    # Log in as the coach and athlete.
    coach_login = client.post(
        "/login",
        data={"username": "coach", "password": "StrongPass123"},
    )

    athlete_login = client.post(
        "/login",
        data={"username": "athlete", "password": "StrongPass123"},
    )

    coach_headers = session_headers(coach_login)
    athlete_headers = session_headers(athlete_login)

    # Coach creates a team.
    team_response = client.post(
        "/teams",
        json={"name": "SEMO Track & Field"},
        headers=coach_headers,
    )

    assert team_response.status_code == 200
    team_id = team_response.json()["id"]

    # Coach assigns a workout to the team.
    workout_response = client.post(
        f"/teams/{team_id}/workouts",
        json={
            "exercise": "Squat",
            "sets": 4,
            "reps": 8,
            "target_weight": 185,
            "scheduled_date": "2026-11-22",
            "notes": "Focus on form",
        },
        headers=coach_headers,
    )

    assert workout_response.status_code == 200

    # Athlete tries to view workouts without joining the team.
    response = client.get(
        f"/teams/{team_id}/workouts",
        headers=athlete_headers,
    )

    # Access should be denied.
    assert response.status_code == 403

def test_team_member_can_view_team_workouts():
    # Register a coach and an athlete.
    client.post(
        "/users",
        json={"username": "coach2", "password": "StrongPass123"},
    )

    client.post(
        "/users",
        json={"username": "athlete2", "password": "StrongPass123"},
    )

    # Change the coach's role to coach.
    db = TestingSessionLocal()
    coach = db.query(models.User).filter(
        models.User.username == "coach2"
    ).first()

    coach.role = "coach"
    db.commit()
    db.close()

    # Log in as the coach and athlete.
    coach_login = client.post(
        "/login",
        data={"username": "coach2", "password": "StrongPass123"},
    )

    athlete_login = client.post(
        "/login",
        data={"username": "athlete2", "password": "StrongPass123"},
    )

    coach_headers = session_headers(coach_login)
    athlete_headers = session_headers(athlete_login)

    # Coach creates a team.
    team_response = client.post(
        "/teams",
        json={"name": "SEMO Track & Field"},
        headers=coach_headers,
    )

    assert team_response.status_code == 200
    team_id = team_response.json()["id"]
    invite_code = team_response.json()["invite_code"]

    # Athlete joins the team using the invite code.
    join_response = client.post(
        "/teams/join",
        json={"invite_code": invite_code},
        headers=athlete_headers,
    )

    assert join_response.status_code == 200

    # Coach assigns a workout to the team.
    workout_response = client.post(
        f"/teams/{team_id}/workouts",
        json={
            "exercise": "Bench Press",
            "sets": 3,
            "reps": 10,
            "target_weight": 135,
            "scheduled_date": "2026-11-22",
            "notes": "Control the movement",
        },
        headers=coach_headers,
    )

    assert workout_response.status_code == 200

    # Athlete views the team's assigned workouts.
    response = client.get(
        f"/teams/{team_id}/workouts",
        headers=athlete_headers,
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["exercise"] == "Bench Press"

def test_athlete_cannot_assign_team_workouts():
    # Register a coach and an athlete.
    client.post(
        "/users",
        json={"username": "coach3", "password": "StrongPass123"},
    )

    client.post(
        "/users",
        json={"username": "athlete3", "password": "StrongPass123"},
    )

    # Change the coach's role to coach.
    db = TestingSessionLocal()
    coach = db.query(models.User).filter(
        models.User.username == "coach3"
    ).first()

    coach.role = "coach"
    db.commit()
    db.close()

    # Log in as the coach and athlete.
    coach_login = client.post(
        "/login",
        data={"username": "coach3", "password": "StrongPass123"},
    )

    athlete_login = client.post(
        "/login",
        data={"username": "athlete3", "password": "StrongPass123"},
    )

    coach_headers = session_headers(coach_login)
    athlete_headers = session_headers(athlete_login)

    # Coach creates a team.
    team_response = client.post(
        "/teams",
        json={"name": "SEMO Track & Field"},
        headers=coach_headers,
    )

    assert team_response.status_code == 200
    team_id = team_response.json()["id"]

    # Athlete tries to assign a workout.
    response = client.post(
        f"/teams/{team_id}/workouts",
        json={
            "exercise": "Squat",
            "sets": 4,
            "reps": 8,
            "target_weight": 185,
            "scheduled_date": "2026-11-22",
            "notes": "Test workout",
        },
        headers=athlete_headers,
    )

    assert response.status_code == 403


def create_assignment_test_team(suffix):
    usernames = [f"coach_{suffix}", f"athlete_a_{suffix}", f"athlete_b_{suffix}"]
    for username in usernames:
        response = client.post(
            "/users",
            json={"username": username, "password": "StrongPass123"},
        )
        assert response.status_code == 200

    db = TestingSessionLocal()
    coach = db.query(models.User).filter(
        models.User.username == usernames[0]
    ).first()
    coach.role = "coach"
    db.commit()
    db.close()

    coach_login = client.post(
        "/login",
        data={"username": usernames[0], "password": "StrongPass123"},
    )
    athlete_a_login = client.post(
        "/login",
        data={"username": usernames[1], "password": "StrongPass123"},
    )
    athlete_b_login = client.post(
        "/login",
        data={"username": usernames[2], "password": "StrongPass123"},
    )
    coach_headers = session_headers(coach_login)
    athlete_a_headers = session_headers(athlete_a_login)
    athlete_b_headers = session_headers(athlete_b_login)

    team_response = client.post(
        "/teams",
        json={"name": f"Assignment team {suffix}"},
        headers=coach_headers,
    )
    team = team_response.json()

    for athlete_headers in (athlete_a_headers, athlete_b_headers):
        response = client.post(
            "/teams/join",
            json={"invite_code": team["invite_code"]},
            headers=athlete_headers,
        )
        assert response.status_code == 200

    members = client.get("/teams", headers=coach_headers).json()[0]["members"]
    athlete_a_id = next(
        member["id"] for member in members
        if member["username"] == usernames[1]
    )
    outsider_response = client.post(
        "/users",
        json={"username": f"outsider_{suffix}", "password": "StrongPass123"},
    )
    assert outsider_response.status_code == 200
    db = TestingSessionLocal()
    outsider_id = db.query(models.User.id).filter(
        models.User.username == f"outsider_{suffix}"
    ).scalar()
    db.close()

    return team["id"], athlete_a_id, outsider_id, coach_headers, athlete_a_headers, athlete_b_headers


def test_individual_assignment_visibility_and_coach_view():
    team_id, athlete_a_id, _, coach_headers, athlete_a_headers, athlete_b_headers = (
        create_assignment_test_team("visibility")
    )
    workout_data = {
        "exercise": "Squat",
        "sets": 3,
        "reps": 8,
        "target_weight": 100,
        "scheduled_date": "2026-11-22",
        "notes": "Assignment scope test",
    }

    team_assignment = client.post(
        f"/teams/{team_id}/workouts",
        json=workout_data,
        headers=coach_headers,
    )
    individual_assignment = client.post(
        f"/teams/{team_id}/workouts",
        json={**workout_data, "exercise": "Deadlift", "athlete_id": athlete_a_id},
        headers=coach_headers,
    )
    assert team_assignment.status_code == 200
    assert individual_assignment.status_code == 200

    athlete_a_workouts = client.get(
        "/my-team-workouts", headers=athlete_a_headers
    ).json()
    athlete_b_workouts = client.get(
        "/my-team-workouts", headers=athlete_b_headers
    ).json()
    assert {workout["exercise"] for workout in athlete_a_workouts} == {
        "Squat", "Deadlift"
    }
    assert {workout["exercise"] for workout in athlete_b_workouts} == {"Squat"}

    coach_view = client.get(
        f"/teams/{team_id}/workouts", headers=coach_headers
    ).json()
    individual = next(workout for workout in coach_view if workout["exercise"] == "Deadlift")
    assert individual["assigned_athlete_id"] == athlete_a_id
    assert individual["assigned_athlete_name"] == "athlete_a_visibility"

    athlete_view = client.get(
        f"/teams/{team_id}/workouts", headers=athlete_b_headers
    ).json()
    assert {workout["exercise"] for workout in athlete_view} == {"Squat"}


def test_individual_assignment_rejects_non_member_and_athlete_assignment():
    team_id, _, outsider_id, coach_headers, athlete_headers, _ = (
        create_assignment_test_team("authorization")
    )
    workout_data = {
        "exercise": "Squat",
        "sets": 3,
        "reps": 8,
        "scheduled_date": "2026-11-22",
    }

    athlete_response = client.post(
        f"/teams/{team_id}/workouts",
        json={**workout_data, "athlete_id": outsider_id},
        headers=athlete_headers,
    )
    non_member_response = client.post(
        f"/teams/{team_id}/workouts",
        json={**workout_data, "athlete_id": outsider_id},
        headers=coach_headers,
    )
    assert athlete_response.status_code == 403
    assert non_member_response.status_code == 400


def test_individual_assignment_blocks_other_athlete_completion():
    team_id, athlete_a_id, _, coach_headers, athlete_a_headers, athlete_b_headers = (
        create_assignment_test_team("completion")
    )
    assigned = client.post(
        f"/teams/{team_id}/workouts",
        json={
            "exercise": "Bench Press",
            "sets": 3,
            "reps": 8,
            "scheduled_date": "2026-11-22",
            "athlete_id": athlete_a_id,
        },
        headers=coach_headers,
    )
    workout_id = assigned.json()["workout_id"]
    completion_data = {"completed_sets": 3, "completed_reps": 8}

    other_response = client.post(
        f"/team-workouts/{workout_id}/complete",
        json=completion_data,
        headers=athlete_b_headers,
    )
    assigned_response = client.post(
        f"/team-workouts/{workout_id}/complete",
        json=completion_data,
        headers=athlete_a_headers,
    )
    assert other_response.status_code == 403
    assert assigned_response.status_code == 200


def test_team_analytics_count_individual_assignments_for_selected_athlete():
    team_id, athlete_a_id, _, coach_headers, athlete_a_headers, athlete_b_headers = (
        create_assignment_test_team("analytics")
    )
    workout_data = {
        "exercise": "Row",
        "sets": 3,
        "reps": 10,
        "target_weight": 50,
        "scheduled_date": "2026-11-22",
    }
    team_assignment = client.post(
        f"/teams/{team_id}/workouts", json=workout_data, headers=coach_headers
    ).json()
    individual_assignment = client.post(
        f"/teams/{team_id}/workouts",
        json={**workout_data, "athlete_id": athlete_a_id},
        headers=coach_headers,
    ).json()

    for workout_id, headers in (
        (team_assignment["workout_id"], athlete_a_headers),
        (individual_assignment["workout_id"], athlete_a_headers),
    ):
        response = client.post(
            f"/team-workouts/{workout_id}/complete",
            json={"completed_sets": 3, "completed_reps": 10, "actual_weight": 50},
            headers=headers,
        )
        assert response.status_code == 200

    progress = client.get(
        f"/teams/{team_id}/strength-progress", headers=coach_headers
    ).json()
    assert progress["total_assigned"] == 3
    assert progress["completed_count"] == 2
    progress_by_name = {
        athlete["athlete"]: athlete for athlete in progress["athlete_progress"]
    }
    assert progress_by_name["athlete_a_analytics"]["assigned"] == 2
    assert progress_by_name["athlete_a_analytics"]["completed"] == 2
    assert progress_by_name["athlete_b_analytics"]["assigned"] == 1
    assert progress_by_name["athlete_b_analytics"]["completed"] == 0

    consistency = client.get(
        f"/teams/{team_id}/athlete-consistency", headers=coach_headers
    ).json()["athlete_consistency"]
    consistency_by_name = {athlete["athlete"]: athlete for athlete in consistency}
    assert consistency_by_name["athlete_a_analytics"]["assigned"] == 2
    assert consistency_by_name["athlete_b_analytics"]["assigned"] == 1


def test_strength_history_filters_individual_assignments_by_athlete():
    team_id, athlete_a_id, _, coach_headers, athlete_a_headers, athlete_b_headers = (
        create_assignment_test_team("strength_history")
    )
    base_workout = {
        "exercise": "Team Squat",
        "sets": 3,
        "reps": 8,
        "scheduled_date": "2026-11-22",
    }
    team_assignment = client.post(
        f"/teams/{team_id}/workouts",
        json=base_workout,
        headers=coach_headers,
    ).json()
    individual_assignment = client.post(
        f"/teams/{team_id}/workouts",
        json={**base_workout, "exercise": "indy test", "athlete_id": athlete_a_id},
        headers=coach_headers,
    ).json()

    for workout_id, athlete_headers in (
        (team_assignment["workout_id"], athlete_a_headers),
        (team_assignment["workout_id"], athlete_b_headers),
        (individual_assignment["workout_id"], athlete_a_headers),
    ):
        response = client.post(
            f"/team-workouts/{workout_id}/complete",
            json={"completed_sets": 3, "completed_reps": 8, "actual_weight": 100},
            headers=athlete_headers,
        )
        assert response.status_code == 200

    response = client.get(
        f"/teams/{team_id}/strength-history",
        headers=coach_headers,
    )
    assert response.status_code == 200

    history_by_athlete = {}
    for record in response.json()["strength_history"]:
        history_by_athlete.setdefault(record["athlete"], set()).add(
            record["exercise"]
        )

    assert history_by_athlete["athlete_a_strength_history"] == {
        "Team Squat", "indy test"
    }
    assert history_by_athlete["athlete_b_strength_history"] == {"Team Squat"}

def test_athlete_can_complete_assigned_workout():
    # Register a coach and an athlete.
    client.post(
        "/users",
        json={"username": "coach4", "password": "StrongPass123"},
    )

    client.post(
        "/users",
        json={"username": "athlete4", "password": "StrongPass123"},
    )

    # Change the coach's role to coach.
    db = TestingSessionLocal()
    coach = db.query(models.User).filter(
        models.User.username == "coach4"
    ).first()

    coach.role = "coach"
    db.commit()
    db.close()

    # Log in as the coach and athlete.
    coach_login = client.post(
        "/login",
        data={"username": "coach4", "password": "StrongPass123"},
    )

    athlete_login = client.post(
        "/login",
        data={"username": "athlete4", "password": "StrongPass123"},
    )

    coach_headers = session_headers(coach_login)
    athlete_headers = session_headers(athlete_login)

    # Coach creates a team.
    team_response = client.post(
        "/teams",
        json={"name": "SEMO Track & Field"},
        headers=coach_headers,
    )

    assert team_response.status_code == 200
    team_id = team_response.json()["id"]
    invite_code = team_response.json()["invite_code"]

    # Athlete joins the team.
    join_response = client.post(
        "/teams/join",
        json={"invite_code": invite_code},
        headers=athlete_headers,
    )

    assert join_response.status_code == 200

    # Coach assigns a workout.
    workout_response = client.post(
        f"/teams/{team_id}/workouts",
        json={
            "exercise": "Squat",
            "sets": 4,
            "reps": 8,
            "target_weight": 185,
            "scheduled_date": "2026-11-22",
            "notes": "Focus on form",
        },
        headers=coach_headers,
    )

    assert workout_response.status_code == 200
    workout_id = workout_response.json()["workout_id"]

    # Athlete marks the assigned workout as completed.
    response = client.post(
        f"/team-workouts/{workout_id}/complete",
        json={
            "completed_sets": 4,
            "completed_reps": 8,
            "actual_weight": 175,
        },
        headers=athlete_headers,
    )

    assert response.status_code == 200
    assert response.json()["message"] == "Workout completed successfully"

def test_athlete_cannot_complete_same_workout_twice():
    # Register a coach and an athlete.
    client.post(
        "/users",
        json={"username": "coach5", "password": "StrongPass123"},
    )

    client.post(
        "/users",
        json={"username": "athlete5", "password": "StrongPass123"},
    )

    # Change the coach's role to coach.
    db = TestingSessionLocal()
    coach = db.query(models.User).filter(
        models.User.username == "coach5"
    ).first()

    coach.role = "coach"
    db.commit()
    db.close()

    # Log in as the coach and athlete.
    coach_login = client.post(
        "/login",
        data={"username": "coach5", "password": "StrongPass123"},
    )

    athlete_login = client.post(
        "/login",
        data={"username": "athlete5", "password": "StrongPass123"},
    )

    coach_headers = session_headers(coach_login)
    athlete_headers = session_headers(athlete_login)

    # Coach creates a team.
    team_response = client.post(
        "/teams",
        json={"name": "SEMO Track & Field"},
        headers=coach_headers,
    )

    assert team_response.status_code == 200
    team_id = team_response.json()["id"]
    invite_code = team_response.json()["invite_code"]

    # Athlete joins the team.
    join_response = client.post(
        "/teams/join",
        json={"invite_code": invite_code},
        headers=athlete_headers,
    )

    assert join_response.status_code == 200

    # Coach assigns a workout.
    workout_response = client.post(
        f"/teams/{team_id}/workouts",
        json={
            "exercise": "Bench Press",
            "sets": 3,
            "reps": 10,
            "target_weight": 135,
            "scheduled_date": "2026-11-22",
            "notes": "Test workout",
        },
        headers=coach_headers,
    )

    assert workout_response.status_code == 200
    workout_id = workout_response.json()["workout_id"]

    # Athlete completes the assigned workout.
    first_response = client.post(
        f"/team-workouts/{workout_id}/complete",
        json={
            "completed_sets": 3,
            "completed_reps": 10,
            "actual_weight": 135,
        },
        headers=athlete_headers,
    )

    assert first_response.status_code == 200

    # Athlete tries to complete the same workout again.
    second_response = client.post(
        f"/team-workouts/{workout_id}/complete",
        json={
            "completed_sets": 3,
            "completed_reps": 10,
            "actual_weight": 135,
        },
        headers=athlete_headers,
    )

    assert second_response.status_code == 400


def test_database_rejects_duplicate_workout_completion_pair():
    team_id, _, _, coach_headers, athlete_headers, _ = (
        create_assignment_test_team("unique_completion")
    )
    assigned = client.post(
        f"/teams/{team_id}/workouts",
        json={
            "exercise": "Squat",
            "sets": 3,
            "reps": 8,
            "scheduled_date": "2026-11-22",
        },
        headers=coach_headers,
    ).json()
    completion_response = client.post(
        f"/team-workouts/{assigned['workout_id']}/complete",
        json={"completed_sets": 3, "completed_reps": 8, "actual_weight": 100},
        headers=athlete_headers,
    )
    assert completion_response.status_code == 200

    db = TestingSessionLocal()
    original = db.query(models.WorkoutCompletion).filter(
        models.WorkoutCompletion.team_workout_id == assigned["workout_id"]
    ).one()
    duplicate = models.WorkoutCompletion(
        team_workout_id=original.team_workout_id,
        user_id=original.user_id,
        completed_sets=original.completed_sets,
        completed_reps=original.completed_reps,
        actual_weight=original.actual_weight,
    )
    db.add(duplicate)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    assert db.query(models.WorkoutCompletion).filter(
        models.WorkoutCompletion.team_workout_id == assigned["workout_id"],
        models.WorkoutCompletion.user_id == original.user_id,
    ).count() == 1
    db.close()


def test_backend_rolls_back_and_returns_already_completed_on_unique_conflict(
    monkeypatch,
):
    team_id, _, _, coach_headers, athlete_headers, _ = (
        create_assignment_test_team("unique_race")
    )
    assigned = client.post(
        f"/teams/{team_id}/workouts",
        json={
            "exercise": "Bench Press",
            "sets": 3,
            "reps": 8,
            "scheduled_date": "2026-11-22",
        },
        headers=coach_headers,
    ).json()
    db = TestingSessionLocal()
    athlete = db.query(models.User).filter(
        models.User.username == "athlete_a_unique_race"
    ).one()
    rollback_called = False
    original_rollback = db.rollback

    def fail_commit_with_unique_conflict():
        raise IntegrityError(
            "INSERT INTO workout_completions",
            {},
            Exception(
                "UNIQUE constraint failed: "
                "workout_completions.team_workout_id, workout_completions.user_id"
            ),
        )

    def tracked_rollback():
        nonlocal rollback_called
        rollback_called = True
        original_rollback()

    monkeypatch.setattr(db, "commit", fail_commit_with_unique_conflict)
    monkeypatch.setattr(db, "rollback", tracked_rollback)

    with pytest.raises(HTTPException) as error:
        complete_team_workout(
            assigned["workout_id"],
            WorkoutCompletionCreate(
                completed_sets=3,
                completed_reps=8,
                actual_weight=100,
            ),
            db,
            athlete,
        )

    assert error.value.status_code == 400
    assert error.value.detail == "You have already completed this workout"
    assert rollback_called
    db.close()

