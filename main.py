import secrets
from dotenv import load_dotenv
import os

load_dotenv()

from fastapi.staticfiles import StaticFiles
from openai import OpenAI
from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import FileResponse 

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

from pydantic import BaseModel, ConfigDict, Field
from database import engine, Base, SessionLocal
import models
from passlib.context import CryptContext
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm 
from jose import JWTError, jwt
from datetime import date, datetime, timezone, timedelta
from ai_service import generate_ai_recommendation

app = FastAPI()

app.mount("/frontend", StaticFiles(directory="frontend"), name="frontend")

pwd_context = CryptContext(
    schemes=["bcrypt"],
    deprecated="auto"
)

SECRET_KEY = os.getenv("SECRET_KEY")

if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY is missing. Check your .env file.")

ALGORITHM = "HS256"
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")

Base.metadata.create_all(bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_current_user(
        token: str = Depends(oauth2_scheme),
        db=Depends(get_db)
):
    try:
        payload = jwt.decode(
            token,
            SECRET_KEY,
            algorithms=[ALGORITHM]
        )

        user_id = payload.get("sub")

        if user_id is None:
            raise HTTPException(
                status_code=401,
                detail="Invalid token"
            )
        
    except JWTError:
        raise HTTPException(
            status_code=401,
            detail="Invalid token"
        )

    user = db.query(models.User).filter(
        models.User.id == int(user_id)
    ).first()

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="User not found"
        )
    return user

@app.get("/users/me")
def read_current_user(
    current_user=Depends(get_current_user)
):
    return {
        "id": current_user.id,
        "username": current_user.username,
        "role": current_user.role
    }
    
class UserCreate(BaseModel):
    username: str
    password: str = Field(min_length=12, max_length=72)

class LoginRequest(BaseModel):
    username: str
    password: str

class WeeklyGoalUpdate(BaseModel):
    weekly_goal: int = Field(ge=1, le=7)

class TeamCreate(BaseModel):
    name: str

class TeamJoin(BaseModel):
    invite_code: str

class TeamWorkoutCreate(BaseModel):
    exercise: str
    sets: int
    reps: int
    target_weight: float | None = None
    scheduled_date: date
    notes: str | None = None

class WorkoutCompletionCreate(BaseModel):
    completed_sets: int
    completed_reps: int
    actual_weight: float | None = None

def require_coach(
    current_user=Depends(get_current_user)
):
    if current_user.role != "coach":
        raise HTTPException(
            status_code=403,
            detail="Only coaches can perform this action"
        )

    return current_user

@app.post("/login")
def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db=Depends(get_db)
):
    db_user = db.query(models.User).filter(
        models.User.username == form_data.username
    ).first()

    if not db_user:
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password"
        )

    if not pwd_context.verify(
        form_data.password, 
        db_user.password_hash
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password"
        )

    
    token_data = {
        "sub": str(db_user.id),
        "username": db_user.username,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=60)
    }

    token = jwt.encode(
        token_data,
        SECRET_KEY,
        algorithm=ALGORITHM
    )


    return {
        "access_token": token,
        "token_type": "bearer"
    }


@app.post("/users")
def create_user(user: UserCreate, db=Depends(get_db)):
    existing_user = db.query(models.User).filter(
        models.User.username == user.username
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="Username already exists"
        )

    password_hash = pwd_context.hash(user.password)

    db_user = models.User(
        username=user.username,
        password_hash=password_hash
    )
    
    db.add(db_user)
    db.commit()
    db.refresh(db_user)

    return {
        "id": db_user.id,
        "username": db_user.username
    }

class Workout(BaseModel):
    exercise: str = Field(min_length=1, max_length=100)
    sets: int = Field(ge=1)
    reps: int = Field(ge=1)
    weight: float = Field(ge=0)
    workout_date: date | None = None

class WorkoutResponse(BaseModel):
    id: int
    exercise: str
    sets: int
    reps: int
    weight: float
    workout_date: date
    user_id: int
    created_at: datetime
    volume: float

    model_config = ConfigDict(from_attributes=True)

@app.get("/")
def home():
    return {"message": "AI Fitness Tracker API is running!"}

@app.get("/workouts", response_model=list[WorkoutResponse])
def get_all_workouts(
    exercise: str | None = None,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    query = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id
    )

    if exercise:
        query = query.filter(
            models.Workout.exercise.ilike(exercise)
        )

    workouts = query.order_by(
       models.Workout.created_at.desc()
    ).all()

    return [
        {
           "id": workout.id,
           "exercise": workout.exercise,
           "sets": workout.sets,
           "reps": workout.reps,
           "weight": workout.weight,
           "workout_date": workout.workout_date,
           "user_id": workout.user_id,
           "created_at": workout.created_at,
           "volume": workout.sets * workout.reps * workout.weight
        }
        for workout in workouts
    ]

@app.get("/workouts/history", response_model=list[WorkoutResponse])
def workout_history(
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id
    ).order_by(
        models.Workout.created_at.desc()
    ).all()

    return [
            {
               "id": workout.id,
               "exercise": workout.exercise,
               "sets": workout.sets,
               "reps": workout.reps,
               "weight": workout.weight,
               "workout_date": workout.workout_date,
               "user_id": workout.user_id,
               "created_at": workout.created_at,
               "volume": workout.sets * workout.reps * workout.weight
            }
            for workout in workouts
        ]

@app.get("/workouts/pr/{exercise}")
def get_personal_record(
    exercise: str,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workout = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id,
        models.Workout.exercise.ilike(exercise)
    ).order_by(
        models.Workout.weight.desc()
    ).first()

    if workout is None:
        raise HTTPException(
            status_code=404,
            detail="No workouts found for this exercise"
        )

    return {
        "exercise": workout.exercise,
        "weight": workout.weight,
        "sets": workout.sets,
        "reps": workout.reps,
        "workout_id": workout.id,
        "achieved_at": workout.created_at
    }

@app.get("/workouts/progress/{exercise}")
def get_progress(
    exercise: str,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id,
        models.Workout.exercise.ilike(exercise)
    ).order_by(
        models.Workout.created_at.asc()
    ).all()

    if not workouts:
        raise HTTPException(
            status_code=404,
            detail="No workouts found for this exercise"
        )

    first_workout = workouts[0]
    latest_workout = workouts[-1]

    return {
        "exercise": latest_workout.exercise,
        "first_weight": first_workout.weight,
        "latest_weight": latest_workout.weight,
        "first_workout_id": first_workout.id,
        "latest_workout_id": latest_workout.id
    }

@app.get("/workouts/volume/{excercise}")
def get_workout_volume(
    exercise: str,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id,
        models.Workout.exercise.ilike(exercise)
    ).all()

    if not workouts:
        raise HTTPException(
            status_code=404,
            detail="No workouts found for this exercise"
        )

    total_volume = sum(
        workout.sets * workout.reps * workout.weight
        for workout in workouts
    )

    return {
        "exercise": exercise,
        "total_volume": total_volume,
        "workout_count": len(workouts)
    }

@app.get("/workout/analytics/weekly")
def get_weekly_analytics(
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=7)

    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id,
        models.Workout.created_at >= week_ago
    ).all()

    total_sets = sum(workout.sets for workout in workouts)
    total_reps = sum(workout.reps for workout in workouts)

    total_volume = sum(
        workout.sets * workout.reps * workout.weight
        for workout in workouts
    )

    exercise_counts = {}

    for workout in workouts:
        exercise_counts[workout.exercise] = (
            exercise_counts.get(workout.exercise, 0) + workout.sets
        )

    most_trained_exercise = (
        max(exercise_counts, key=exercise_counts.get)
        if exercise_counts
        else None
    )

    return {
        "workout_count": len(workouts),
        "total_sets": total_sets,
        "total_reps": total_reps,
        "total_volume": total_volume,
        "most_trained_exercise": most_trained_exercise
    }

@app.put("/goals/weekly")
def update_weekly_goal(
    goal: WeeklyGoalUpdate,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    current_user.weekly_goal = goal.weekly_goal

    db.commit()
    db.refresh(current_user)

    return {
        "message": "Weekly goal updated successfully",
        "weekly_goal": current_user.weekly_goal
    }

@app.get("/goals/weekly")
def get_weekly_goal_progress(
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = datetime.now(timezone.utc).date()

    week_start = today - timedelta(days=today.weekday())
    week_end = week_start + timedelta(days=6)

    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id,
        models.Workout.workout_date >= week_start,
        models.Workout.workout_date <= week_end
    ).all()

    completed_days = len({
        workout.workout_date for workout in workouts
    })

    remaining_days = max(
        current_user.weekly_goal - completed_days, 0
    )

    progress_percentage = min(
        round((completed_days / current_user.weekly_goal) * 100),
        100
    )

    return {
        "weekly_goal": current_user.weekly_goal,
        "completed_days": completed_days,
        "remaining_days": remaining_days,
        "progress_percentage": progress_percentage,
        "week_start": week_start,
        "week_end": week_end
    }

@app.get("/ai/recommendation")
def get_ai_recommendation(
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id
    ).order_by(
        models.Workout.created_at.desc()
    ).limit(10).all()

    if not workouts:
        return {
            "recommendation": "Not enough workout data yet."
        }

    total_volume = sum(
        workout.sets * workout.reps * workout.weight
        for workout in workouts
    )

    return {
        "workout_count": len(workouts),
        "total_volume": total_volume,
        "recommendation": "Your workout data has been collected. AI analysis will be added next"
    }

@app.get("/ai/test")
def test_ai():
    response = client.responses.create(
        model="gpt-5-mini",
        input="Say hello in one short sentence."
    )

    return {
        "response": response.output_text
    }

@app.get("/ai/summary")
def get_ai_summary(
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id
    ).order_by(
        models.Workout.created_at.desc()
    ).limit(10).all()

    if not workouts:
        return {
            "message": "Not enough workout data."
        }

    total_volume = sum(
        workout.sets * workout.reps * workout.weight
        for workout in workouts
    )

    total_sets = sum(
        workout.sets for workout in workouts
    )

    total_reps = sum(
        workout.reps for workout in workouts
    )

    workout_data = []

    for workout in workouts:
        workout_data.append({
            "exercise": workout.exercise,
            "sets": workout.sets,
            "reps": workout.reps,
            "weight": workout.weight,
            "volume": workout.sets * workout.reps * workout.weight,
            "date": workout.created_at
        })

    return {
        "workout": workout_data,
        "workout_count": len(workouts),
        "total_sets": total_sets,
        "total_reps": total_reps,
        "total_volume": total_volume
    }

@app.get("/ai/prompt")
def get_ai_prompt(
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id
    ).order_by(
        models.Workout.created_at.desc()
    ).limit(10).all()

    if not workouts:
        return {
            "message": "Not enough workout data to analyze."
        }

    total_volume = sum(
        workout.sets * workout.reps * workout.weight
        for workout in workouts
    )

    workout_lines = []

    for workout in workouts:
        workout_lines.append(
            f"- {workout.exercise}: "
            f"{workout.sets} sets x "
            f"{workout.reps} reps @ "
            f"{workout.weight} lbs"
        )

    workout_text = "\n".join(workout_lines)

    prompt = f"""
You are an AI fitness coach.

Analyze the athlete's recent workout data.

Recent Workouts:
{workout_text}

Total workouts: {len(workouts)}
Total training volume: {total_volume} lbs

Provide:
1. A short assessment of the athlete's recent training.
2. One positive observation.
3. One recommendation for their next workout

Keep the response concise and practical
"""

    return {
        "prompt": prompt.strip()
    }

@app.get("/ai/recommendation/mock")
def mock_ai_recommendation(
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id
    ).order_by(
        models.Workout.created_at.desc()
    ).limit(10).all()

    if not workouts:
        return {
            "recommendation": "Not enough workout data yet."
        }

    total_volume = sum(
        workout.sets * workout.reps * workout.weight
        for workout in workouts
        if workout.weight > 0
    )

    bodyweight_reps = sum(
        workout.sets * workout.reps
        for workout in workouts
        if workout.weight == 0
    )

    exercise_history = {}

    for workout in workouts:
        exercise_history.setdefault(
            workout.exercise, []
        ).append(workout)

    progression = {}

    for exercise, history in exercise_history.items():

        if len(history) >= 2:

            newest = history[0]
            previous = history[1]

            newest_performance = newest.sets * newest.reps
            previous_performance = previous.sets * previous.reps

            if newest_performance > previous_performance:
                progression[exercise] = "increasing"

            elif newest_performance < previous_performance:
                progression[exercise] = "decreasing"

            else:
                progression[exercise] = "maintaining"

    increasing_exercises = [
        exercise
        for exercise, status in progression.items()
        if status == "increasing"
    ]

    if increasing_exercises:
        positive_observation = (
            f"Your performance is improving on "
            f"{', '.join(increasing_exercises)}. "
            "Keep up the progress!"
        )

    else:
        positive_observation = (
            "You're maintaining consistency in your "
            "recent training. Keep building!"
        )

    decreasing_exercises = [
        exercise
        for exercise, status in progression.items()
        if status == "decreasing"
    ]

    if decreasing_exercises:
        recommendation = (
            f"Review your recent performance on "
            f"{', '.join(decreasing_exercises)}. "
            "Focus on proper form and gradual progression."
        )

    elif increasing_exercises:
        recommendation = (
            "You're making progress. Continue gradually "
            "increasing your reps or resistance while "
            "maintaining proper form."
        )

    else:
        recommendation = (
            "Continue building consistency and "
            "track your progress across exercises."
        )

    return {
    "analysis": (
        f"You completed {len(workouts)} recent workouts. "
        f"Weighted training volume: {total_volume:,.0f} lbs. "
        f"Bodyweight exercise reps: {bodyweight_reps:,}."
    ),
    "positive_observation": positive_observation,
    "recommendation": recommendation,
    "workout_count": len(workouts),
    "total_volume": total_volume,
    "bodyweight_reps": bodyweight_reps
    }

@app.get("/ai/recommendation/real")
def real_ai_recommendation(
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workouts = db.query(models.Workout).filter(
        models.Workout.user_id == current_user.id
    ).order_by(
        models.Workout.created_at.desc()
    ).limit(10).all()

    exercise_history = {}

    for workout in workouts:
        exercise_history.setdefault(workout.exercise, []).append({
            "date": str(workout.workout_date),
            "sets": workout.sets,
            "reps": workout.reps,
            "weight": workout.weight
        })

    if not workouts:
        return {
            "recommendation": "Not enough workout data yet."
        }

    total_volume = sum(
        workout.sets * workout.reps * workout.weight
        for workout in workouts
    )

    workout_lines = []

    for workout in workouts:
        workout_lines.append(
            f"- {workout.exercise}: "
            f"{workout.sets} sets x "
            f"{workout.reps} reps @ "
            f"{workout.weight} lbs"
        )

    workout_text = "\n".join(workout_lines)

    progression_text = ""

    for exercise, history in exercise_history.items():
        progression_text += f"\n{exercise} progression:\n"

        for workout in reversed(history):
            progression_text += (
                f"- {workout['date']}: "
                f"{workout['sets']} sets x "
                f"{workout['reps']} reps @ "
                f"{workout['weight']} lbs\n"
            )

    prompt = f"""
You are an AI fitness coach.

Analyze this athlete's recent workout data.

Recent workouts:
{workout_text}

Exercise progression:
{progression_text}

Total workouts: {len(workouts)}
Total training volume: {total_volume} lbs

Provide:
1. A short assessment.
2. One positive observation.
3. One recommendation for the next workout.

Keep the response concise and practical.
"""

    recommendation = generate_ai_recommendation(prompt)

    return {
        "recommendation": recommendation
    }
    
@app.get("/workouts/{workout_id}")
def get_workouts(
    workout_id: int,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workout = db.query(models.Workout).filter(
        models.Workout.id == workout_id,
        models.Workout.user_id == current_user.id
    ).first()

    if not workout:
        raise HTTPException(
            status_code=404,
            detail="Workout not found or does not belong to this user"
        )

    return workout

@app.post("/workouts")
def create_workout(
    workout: Workout,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    db_workout = models.Workout(
        exercise=workout.exercise,
        sets=workout.sets,
        reps=workout.reps,
        weight=workout.weight,
        workout_date=workout.workout_date or date.today(),
        user_id=current_user.id
    )

    db.add(db_workout)
    db.commit()
    db.refresh(db_workout)

    return db_workout

@app.delete("/workouts/{workout_id}")
def delete_workout(
    workout_id: int, 
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workout = db.query(models.Workout).filter(
        models.Workout.id == workout_id,
        models.Workout.user_id == current_user.id 
    ).first()

    if workout is None:
        raise HTTPException(
            status_code=404, 
            detail="Workout not found or does not belong to this user"
        )

    db.delete(workout)
    db.commit()

    return {"message": "Workout deleted successfully"}

@app.put("/workouts/{workout_id}")
def update_workout(
    workout_id: int,
    workout: Workout,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    db_workout = db.query(models.Workout).filter(
        models.Workout.id == workout_id,
        models.Workout.user_id == current_user.id
    ).first()

    if db_workout is None:
        raise HTTPException(
            status_code=404, 
            detail="Workout not found"
        )

    db_workout.exercise = workout.exercise
    db_workout.sets = workout.sets
    db_workout.reps = workout.reps
    db_workout.weight = workout.weight
    db_workout.workout_date = (
        workout.workout_date or db_workout.workout_date
    )

    db.commit()
    db.refresh(db_workout)

    return db_workout

@app.post("/teams")
def create_team(
    team: TeamCreate,
    db=Depends(get_db),
    current_user=Depends(require_coach)
):
    invite_code = secrets.token_urlsafe(8)

    db_team = models.Team(
        name=team.name,
        invite_code=invite_code,
        coach_id=current_user.id
    )

    db.add(db_team)
    db.commit()
    db.refresh(db_team)

    return {
        "id": db_team.id,
        "name": db_team.name,
        "invite_code": db_team.invite_code,
        "coach_id": db_team.coach_id
    }

@app.post("/teams/join")
def join_team(
    team_data: TeamJoin,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    team = db.query(models.Team).filter(
        models.Team.invite_code == team_data.invite_code
    ).first()

    if team is None:
        raise HTTPException(
            status_code=404,
            detail="Team not found"
        )

    existing_member = db.query(models.TeamMember).filter(
        models.TeamMember.user_id == current_user.id,
        models.TeamMember.team_id == team.id
    ).first()

    if existing_member:
        raise HTTPException(
            status_code=400,
            detail="You are already a member of this team"
        )

    membership = models.TeamMember(
        user_id=current_user.id,
        team_id=team.id
    )

    db.add(membership)
    db.commit()

    return {
        "message": "Successfully joined team",
        "team_name": team.name
    }

@app.get("/teams")
def get_coach_teams(
    db=Depends(get_db),
    current_user=Depends(require_coach)
):
    teams = db.query(models.Team).filter(
        models.Team.coach_id == current_user.id
    ).all()

    results = []

    for team in teams:
        athletes = db.query(models.User.username).join(
            models.TeamMember,
            models.TeamMember.user_id == models.User.id
        ).filter(
            models.TeamMember.team_id == team.id
        ).all()

        results.append({
            "id": team.id,
            "name": team.name,
            "athletes": [athlete[0] for athlete in athletes],
            "athlete_count": len(athletes)
        })

    return results

@app.post("/teams/{team_id}/workouts")
def assign_team_workout(
    team_id: int,
    workout: TeamWorkoutCreate,
    db=Depends(get_db),
    current_user=Depends(require_coach)
):
    team = db.query(models.Team).filter(
        models.Team.id == team_id,
        models.Team.coach_id == current_user.id
    ).first()

    if team is None:
        raise HTTPException(
            status_code=404,
            detail="Team not found"
        )

    db_workout = models.TeamWorkout(
        team_id=team.id,
        exercise=workout.exercise,
        sets=workout.sets,
        reps=workout.reps,
        target_weight=workout.target_weight,
        scheduled_date=workout.scheduled_date,
        notes=workout.notes
    )

    db.add(db_workout)
    db.commit()
    db.refresh(db_workout)

    return {
        "message": "Workout assigned successfully",
        "workout_id": db_workout.id,
        "team_name": team.name,
        "exercise": db_workout.exercise
    }

@app.get("/teams/{team_id}/workouts")
def get_team_workouts(
    team_id: int,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    team = db.query(models.Team).filter(
        models.Team.id == team_id
    ).first()

    if team is None:
        raise HTTPException(
            status_code=404,
            detail="Team not found"
        )

    is_coach = team.coach_id == current_user.id

    is_member = db.query(models.TeamMember).filter(
        models.TeamMember.team_id == team_id,
        models.TeamMember.user_id == current_user.id
    ).first()

    if not is_coach and not is_member:
        raise HTTPException(
            status_code=403,
            detail="You are not a member of this team"
        )

    workouts = db.query(models.TeamWorkout).filter(
        models.TeamWorkout.team_id == team_id
    ).order_by(models.TeamWorkout.scheduled_date).all()

    return [
        {
            "id": workout.id,
            "exercise": workout.exercise,
            "sets": workout.sets,
            "reps": workout.reps,
            "target_weight": workout.target_weight,
            "scheduled_date": workout.scheduled_date,
            "notes": workout.notes
        }
        for workout in workouts
    ]

@app.get("/my-team-workouts")
def get_my_team_workouts(
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    workouts = db.query(
        models.TeamWorkout,
        models.Team.name
    ).join(
        models.TeamMember,
        models.TeamMember.team_id == models.TeamWorkout.team_id
    ).join(
        models.Team,
        models.Team.id == models.TeamWorkout.team_id
    ).filter(
        models.TeamMember.user_id == current_user.id
    ).order_by(
        models.TeamWorkout.scheduled_date
    ).all()

    return [
        {
            "id": workout.id,
            "exercise": workout.exercise,
            "sets": workout.sets,
            "reps": workout.reps,
            "target_weight": workout.target_weight,
            "scheduled_date": workout.scheduled_date,
            "notes": workout.notes,
            "team_name": team_name
        }
        for workout, team_name in workouts
    ]

@app.post("/team-workouts/{team_workout_id}/complete")
def complete_team_workout(
    team_workout_id: int,
    completion: WorkoutCompletionCreate,
    db=Depends(get_db),
    current_user=Depends(get_current_user)
):
    team_workout = db.query(models.TeamWorkout).filter(
        models.TeamWorkout.id == team_workout_id
    ).first()

    if team_workout is None:
        raise HTTPException(
            status_code=404,
            detail="Assigned workout not found"
        )

    membership = db.query(models.TeamMember).filter(
        models.TeamMember.team_id == team_workout.team_id,
        models.TeamMember.user_id == current_user.id
    ).first()

    if membership is None:
        raise HTTPException(
            status_code=403,
            detail="You are not a member of this team"
        )

    existing_completion = db.query(models.WorkoutCompletion).filter(
        models.WorkoutCompletion.team_workout_id == team_workout_id,
        models.WorkoutCompletion.user_id == current_user.id
    ).first()

    if existing_completion:
        raise HTTPException(
            status_code=400,
            detail="You have already completed this workout"
        )

    db_completion = models.WorkoutCompletion(
        team_workout_id=team_workout_id,
        user_id=current_user.id,
        completed_sets=completion.completed_sets,
        completed_reps=completion.completed_reps,
        actual_weight=completion.actual_weight
    )

    db.add(db_completion)
    db.commit()
    db.refresh(db_completion)

    return {
        "message": "Workout completed successfully",
        "completion_id": db_completion.id,
        "exercise": team_workout.exercise
    }

@app.get("/team-workouts/{team_workout_id}/completions")
def get_workout_completions(
    team_workout_id: int,
    db=Depends(get_db),
    current_user=Depends(require_coach)
):
    team_workout = db.query(models.TeamWorkout).join(
        models.Team,
        models.TeamWorkout.team_id == models.Team.id
    ).filter(
        models.TeamWorkout.id == team_workout_id,
        models.Team.coach_id == current_user.id
    ).first()

    if team_workout is None:
        raise HTTPException(
            status_code=404,
            detail="Assigned workout not found"
        )

    athletes = db.query(models.User).join(
        models.TeamMember,
        models.TeamMember.user_id == models.User.id
    ).filter(
        models.TeamMember.team_id == team_workout.team_id
    ).all()

    completions = db.query(models.WorkoutCompletion).filter(
        models.WorkoutCompletion.team_workout_id == team_workout_id
    ).all()

    completion_by_user = {
        completion.user_id: completion
        for completion in completions
    }

    results = []

    for athlete in athletes:
        completion = completion_by_user.get(athlete.id)

        results.append({
            "athlete": athlete.username,
            "completed": completion is not None,
            "completed_sets": completion.completed_sets if completion else None,
            "completed_reps": completion.completed_reps if completion else None,
            "actual_weight": completion.actual_weight if completion else None
        })

    return {
        "exercise": team_workout.exercise,
        "athlete_count": len(athletes),
        "completed_count": len(completions),
        "athletes": results
    }

@app.get("/teams/{team_id}/strength-progress")
def get_team_strength_progress(
    team_id: int,
    db=Depends(get_db),
    current_user=Depends(require_coach)
):
    team = db.query(models.Team).filter(
        models.Team.id == team_id,
        models.Team.coach_id == current_user.id
    ).first()

    if team is None:
        raise HTTPException(
            status_code=404,
            detail="Team not found"
        )

    athletes = db.query(models.User).join(
        models.TeamMember,
        models.TeamMember.user_id == models.User.id
    ).filter(
        models.TeamMember.team_id == team_id
    ).all()

    workouts = db.query(models.TeamWorkout).filter(
        models.TeamWorkout.team_id == team_id
    ).all()

    completions = db.query(models.WorkoutCompletion).join(
        models.TeamWorkout,
        models.WorkoutCompletion.team_workout_id == models.TeamWorkout.id
    ).filter(
        models.TeamWorkout.team_id == team_id
    ).all()

    total_assigned = len(workouts) * len(athletes)
    completed_count = len(completions)

    completion_rate = (
        completed_count / total_assigned * 100
        if total_assigned > 0
        else 0
    )

    exercise_frequency = {}

    for completion in completions:

        workout = next(
            (
                workout for workout in workouts
                if workout.id == completion.team_workout_id
            ),
            None
        )

        if workout:
            exercise = workout.exercise

            exercise_frequency[exercise] = (
                exercise_frequency.get(exercise, 0) + 1
            )

    most_completed_exercises = [
        {
            "exercise": exercise,
            "completed_count": count
        }
        for exercise, count in sorted(
            exercise_frequency.items(),
            key=lambda item: item[1],
            reverse=True
        )
    ]

    athlete_progress = []

    for athlete in athletes:

        athlete_completed = sum(
            1 for completion in completions
            if completion.user_id == athlete.id
        )

        athlete_progress.append({
            "athlete": athlete.username,
            "completed": athlete_completed,
            "assigned": len(workouts)
        })

    return {
        "team_name": team.name,
        "total_assigned": total_assigned,
        "completed_count": completed_count,
        "completion_rate": round(completion_rate, 1),
        "athlete_progress": athlete_progress,
        "most_completed_exercises": most_completed_exercises
    }

@app.get("/teams/{team_id}/athlete-consistency")
def get_athlete_consistency(
    team_id: int,
    db=Depends(get_db),
    current_user=Depends(require_coach)
):
    team = db.query(models.Team).filter(
        models.Team.id == team_id,
        models.Team.coach_id == current_user.id
    ).first()

    if team is None:
        raise HTTPException(
            status_code=404,
            detail="Team not found"
        )

    athletes = db.query(models.User).join(
        models.TeamMember,
        models.TeamMember.user_id == models.User.id
    ).filter(
        models.TeamMember.team_id == team_id
    ).all()

    workouts = db.query(models.TeamWorkout).filter(
        models.TeamWorkout.team_id == team_id
    ).all()

    completions = db.query(models.WorkoutCompletion).join(
        models.TeamWorkout,
        models.WorkoutCompletion.team_workout_id == models.TeamWorkout.id
    ).filter(
        models.TeamWorkout.team_id == team_id
    ).all()

    today = date.today()

    # Get the current week's Monday
    current_week = today - timedelta(days=today.weekday())

    weekly_dates = [
        current_week - timedelta(weeks=i)
        for i in reversed(range(4))
    ]

    athlete_consistency = []

    for athlete in athletes:

        athlete_completions = [
            completion for completion in completions
            if completion.user_id == athlete.id
        ]

        completed_workout_ids = {
            completion.team_workout_id
            for completion in athlete_completions
        }

        completed = len(completed_workout_ids)

        missed = sum(
            1 for workout in workouts
            if workout.scheduled_date < today
            and workout.id not in completed_workout_ids
        )

        upcoming = sum(
            1 for workout in workouts
            if workout.scheduled_date >= today
            and workout.id not in completed_workout_ids
        )

        assigned = len(workouts)

        completion_rate = (
            completed / assigned * 100
            if assigned > 0
            else 0
        )

        weekly_consistency = []

        for week_start in weekly_dates:

            week_end = week_start + timedelta(days=7)

            weekly_completed = sum(
                1 for workout_id in completed_workout_ids
                if any(
                    completion.team_workout_id == workout_id
                    and week_start <= completion.completed_at.date() < week_end
                    for completion in athlete_completions
                )
            )

            weekly_consistency.append({
                "week_start": week_start.isoformat(),
                "completed": weekly_completed
            })

        athlete_consistency.append({
            "athlete": athlete.username,
            "assigned": assigned,
            "completed": completed,
            "missed": missed,
            "upcoming": upcoming,
            "completion_rate": round(completion_rate, 1),
            "weekly_consistency": weekly_consistency
        })

    athlete_consistency.sort(
        key=lambda athlete: athlete["completion_rate"],
        reverse=True
    )

    for index, athlete in enumerate(athlete_consistency):
        athlete["rank"] = index + 1

    return {
        "team_name": team.name,
        "athlete_consistency": athlete_consistency
    }


@app.get("/teams/{team_id}/strength-history")
def get_team_strength_history(
    team_id: int,
    db=Depends(get_db),
    current_user=Depends(require_coach)
):
    team = db.query(models.Team).filter(
        models.Team.id == team_id,
        models.Team.coach_id == current_user.id
    ).first()

    if team is None:
        raise HTTPException(
            status_code=404,
            detail="Team not found"
        )

    athletes = db.query(models.User).join(
        models.TeamMember,
        models.TeamMember.user_id == models.User.id
    ).filter(
        models.TeamMember.team_id == team_id
    ).all()

    workouts = db.query(models.TeamWorkout).filter(
        models.TeamWorkout.team_id == team_id
    ).all()

    completions = db.query(models.WorkoutCompletion).join(
        models.TeamWorkout,
        models.WorkoutCompletion.team_workout_id == models.TeamWorkout.id
    ).filter(
        models.TeamWorkout.team_id == team_id,
        models.WorkoutCompletion.actual_weight.isnot(None)
    ).order_by(
        models.WorkoutCompletion.completed_at.asc()
    ).all()

    strength_history = []

    for completion in completions:

        workout = next(
            (
                workout for workout in workouts
                if workout.id == completion.team_workout_id
            ),
            None
        )

        athlete = next(
            (
                athlete for athlete in athletes
                if athlete.id == completion.user_id
            ),
            None
        )

        if workout and athlete:
            strength_history.append({
                "athlete": athlete.username,
                "exercise": workout.exercise,
                "weight": completion.actual_weight,
                "date": completion.completed_at.isoformat()
            })

    return {
        "team_name": team.name,
        "strength_history": strength_history
    }


@app.delete("/team-workouts/{team_workout_id}")
def delete_team_workout(
    team_workout_id: int,
    db=Depends(get_db),
    current_user=Depends(require_coach)
):
    team_workout = db.query(models.TeamWorkout).join(
        models.Team,
        models.TeamWorkout.team_id == models.Team.id
    ).filter(
        models.TeamWorkout.id == team_workout_id,
        models.Team.coach_id == current_user.id
    ).first()

    if team_workout is None:
        raise HTTPException(
            status_code=404,
            detail="Assigned workout not found"
        )

    db.query(models.WorkoutCompletion).filter(
        models.WorkoutCompletion.team_workout_id == team_workout_id
    ).delete(synchronize_session=False)

    db.delete(team_workout)
    db.commit()

    return {
        "message": "Assigned workout deleted successfully"
    }


@app.get("/teams/{team_id}/training-volume")
def get_team_training_volume(
    team_id: int,
    db=Depends(get_db),
    current_user=Depends(require_coach)
):
    team = db.query(models.Team).filter(
        models.Team.id == team_id,
        models.Team.coach_id == current_user.id
    ).first()

    if team is None:
        raise HTTPException(
            status_code=404,
            detail="Team not found"
        )

    athletes = db.query(models.User).join(
        models.TeamMember,
        models.TeamMember.user_id == models.User.id
    ).filter(
        models.TeamMember.team_id == team_id
    ).all()

    completions = db.query(models.WorkoutCompletion).join(
        models.TeamWorkout,
        models.WorkoutCompletion.team_workout_id == models.TeamWorkout.id
    ).filter(
        models.TeamWorkout.team_id == team_id
    ).order_by(
        models.WorkoutCompletion.completed_at.asc()
    ).all()

    workouts = db.query(models.TeamWorkout).filter(
        models.TeamWorkout.team_id == team_id
    ).all()

    athlete_volume = []

    for athlete in athletes:

        total_volume = 0
        exercise_max_weights = {}
        volume_history = []

        for completion in completions:

            if completion.user_id != athlete.id:
                continue

            workout = next(
                (
                    workout for workout in workouts
                    if workout.id == completion.team_workout_id
                ),
                None
            )

            if workout is None:
                continue

            if completion.actual_weight is None:
                continue

            volume = (
                completion.completed_sets
                * completion.completed_reps
                * completion.actual_weight
            )

            total_volume += volume

            volume_history.append({
                "exercise": workout.exercise,
                "date": completion.completed_at.isoformat(),
                "volume": round(volume, 2)
            })

            exercise = workout.exercise

            if (
                exercise not in exercise_max_weights
                or completion.actual_weight > exercise_max_weights[exercise]
            ):
                exercise_max_weights[exercise] = completion.actual_weight

        athlete_volume.append({
            "athlete": athlete.username,
            "total_volume": round(total_volume, 2),
            "exercise_max_weights": [
                {
                    "exercise": exercise,
                    "max_weight": weight
                }
                for exercise, weight in exercise_max_weights.items()
            ],
            "volume_history": volume_history
        })

    return {
        "team_name": team.name,
        "athlete_volume": athlete_volume
    }