const API_URL = window.location.origin;

const loginButton = document.getElementById("login-button");
const loginMessage = document.getElementById("login-message");
const dashboard = document.getElementById("dashboard");
const coachDashboard = document.getElementById("coach-dashboard");
const logoutButton = document.getElementById("logout-button");

let strengthProgressionChart = null;
let trainingVolumeChart = null;

loginButton.addEventListener("click", login);
logoutButton.addEventListener("click", logout);

// Remove any bearer token left by an earlier version of the app.
localStorage.removeItem("token");

function getCsrfToken() {
    const csrfCookie = document.cookie
        .split(";")
        .map(cookie => cookie.trim())
        .find(cookie => cookie.startsWith("csrf_token="));

    return csrfCookie
        ? decodeURIComponent(csrfCookie.slice("csrf_token=".length))
        : "";
}

function getCsrfHeaders() {
    return { "X-CSRF-Token": getCsrfToken() };
}


// =========================
// LOGIN
// =========================

async function login() {

    const username =
        document.getElementById("username").value;

    const password =
        document.getElementById("password").value;

    if (!username || !password) {

        loginMessage.textContent =
            "Please enter your username and password.";

        return;
    }

    try {

        const formData = new URLSearchParams();

        formData.append("username", username);
        formData.append("password", password);

        const response = await fetch(
            `${API_URL}/login`,
            {
                method: "POST",

                headers: {
                    "Content-Type":
                        "application/x-www-form-urlencoded"
                },

                body: formData
            }
        );

        const data = await response.json();

        if (!response.ok) {

            loginMessage.textContent =
                data.detail || "Login failed.";

            return;
        }

        const userResponse = await fetch(
            `${API_URL}/users/me`,
            { credentials: "same-origin" }
        );

        if (!userResponse.ok) {
            throw new Error("Unable to get user information.");
        }

        const user = await userResponse.json();

        localStorage.setItem("role", user.role);
        logoutButton.hidden = false;
        console.log("Logged-in user:", user);

        loginMessage.textContent =
             `Login successful! Role: ${user.role}`;

        document.querySelector(".login-section").style.display = "none";

        if (user.role === "coach") {

            dashboard.style.display = "none";
            coachDashboard.style.display = "block";

            await loadCoachDashboard();

        } else {

            coachDashboard.style.display = "none";
            dashboard.style.display = "block";

            await loadDashboard();

        }

    } catch (error) {

        console.error(error);

        loginMessage.textContent =
            "Unable to connect to the server.";
    }
}

async function logout() {
    try {
        const response = await fetch(`${API_URL}/logout`, {
            method: "POST",
            credentials: "same-origin",
            headers: getCsrfHeaders()
        });

        if (!response.ok) {
            const data = await response.json();
            throw new Error(data.detail || "Unable to log out.");
        }

        localStorage.removeItem("role");
        localStorage.removeItem("token");
        dashboard.style.display = "none";
        coachDashboard.style.display = "none";
        document.querySelector(".login-section").style.display = "block";
        document.getElementById("username").value = "";
        document.getElementById("password").value = "";
        loginMessage.textContent = "You have been logged out.";
        logoutButton.hidden = true;
        window.teamWorkouts = [];
        window.coachTeams = [];

        [
            "workout-list",
            "team-workouts-list",
            "calendar-workouts",
            "calendar-grid",
            "coach-teams",
            "team-details",
            "strength-stats"
        ].forEach(id => {
            document.getElementById(id).replaceChildren();
        });

        document.getElementById("workout-count").textContent = "0";
        document.getElementById("total-sets").textContent = "0";
        document.getElementById("total-reps").textContent = "0";
        document.getElementById("total-volume").textContent = "0 lbs";
        document.getElementById("weekly-goal").value = "4";
        document.getElementById("weekly-goal-progress").textContent =
            "Loading weekly progress...";
        document.getElementById("weekly-progress-bar").value = 0;
        document.getElementById("weekly-goal-message").textContent = "";
        document.getElementById("ai-result").textContent =
            "Your recommendation will appear here.";
        document.getElementById("team-strength-progress").style.display = "none";

        ["exercise", "workout-date", "sets", "reps", "weight", "calendar-date"].forEach(id => {
            document.getElementById(id).value = "";
        });
        const exerciseSelect = document.getElementById("exercise-select");
        exerciseSelect.replaceChildren();
        const exercisePlaceholder = document.createElement("option");
        exercisePlaceholder.value = "";
        exercisePlaceholder.textContent = "Select an exercise";
        exerciseSelect.appendChild(exercisePlaceholder);

        const addWorkoutButton = document.getElementById("add-workout-button");
        delete addWorkoutButton.dataset.editingId;
        addWorkoutButton.textContent = "Add Workout";
        document.getElementById("workout-message").textContent = "";

        if (strengthProgressionChart) {
            strengthProgressionChart.destroy();
            strengthProgressionChart = null;
        }
        if (progressChart) {
            progressChart.destroy();
            progressChart = null;
        }
        if (trainingVolumeChart) {
            trainingVolumeChart.destroy();
            trainingVolumeChart = null;
        }
    } catch (error) {
        console.error(error);
        loginMessage.textContent = error.message;
    }
}


// =========================
// LOAD DASHBOARD
// =========================

async function loadDashboard() {

    try {

        const response = await fetch(
            `${API_URL}/workouts/history`,
            { credentials: "same-origin" }
        );

        if (!response.ok) {

            throw new Error(
                "Unable to load workouts"
            );
        }

        const workouts =
            await response.json();

        displayWorkouts(workouts);

        displayCalendarWorkouts(workouts);

        renderMonthlyCalendar(workouts);

        updateStats(workouts);

        loadWeeklyGoal();

        loadTeamWorkouts();

    } catch (error) {

        console.error(error);

        document.getElementById(
            "workout-list"
        ).innerHTML =
            "<p>Unable to load workouts.</p>";
    }
}

// =========================
// LOAD TEAM WORKOUTS
// =========================

async function loadTeamWorkouts() {

    console.log("loadTeamWorkouts is running");

    try {

        const response = await fetch(
            `${API_URL}/my-team-workouts`,
            {
                credentials: "same-origin"
            }
        );

        if (!response.ok) {
            throw new Error("Unable to load team workouts.");
        }

        const workouts = await response.json();

        window.teamWorkouts = workouts;

        const container = document.getElementById(
            "team-workouts-list"
        );

        container.innerHTML = "";

        if (workouts.length === 0) {
            container.innerHTML =
                "<p>No team workouts assigned yet.</p>";
            return;
        }

        workouts.forEach(workout => {

            const workoutCard = document.createElement("div");
            workoutCard.className = "workout-item";

            const heading = document.createElement("h3");
            heading.textContent = workout.exercise;
            workoutCard.appendChild(heading);

            const teamName = document.createElement("p");
            teamName.textContent = `Team: ${workout.team_name}`;
            workoutCard.appendChild(teamName);

            const assignmentTarget = document.createElement("p");
            assignmentTarget.textContent = workout.assigned_athlete_name
                ? `Assigned to: ${workout.assigned_athlete_name}`
                : "Assigned to: Entire team";
            workoutCard.appendChild(assignmentTarget);

            const target = document.createElement("p");
            target.textContent = `Target: ${workout.sets} sets x ${workout.reps} reps`;
            workoutCard.appendChild(target);

            const scheduledDate = document.createElement("p");
            scheduledDate.textContent = `Scheduled Date: ${workout.scheduled_date}`;
            workoutCard.appendChild(scheduledDate);

            const targetWeight = document.createElement("p");
            targetWeight.textContent = `Target Weight: ${workout.target_weight ?? "Not specified"} lbs`;
            workoutCard.appendChild(targetWeight);

            const notes = document.createElement("p");
            notes.textContent = workout.notes ?? "";
            workoutCard.appendChild(notes);

            const completeHeading = document.createElement("h4");
            completeHeading.textContent = "Complete Workout";
            workoutCard.appendChild(completeHeading);

            const setsLabel = document.createElement("label");
            setsLabel.textContent = "Actual Sets:";
            workoutCard.appendChild(setsLabel);

            const setsInput = document.createElement("input");
            setsInput.type = "number";
            setsInput.id = `actual-sets-${workout.id}`;
            setsInput.min = "1";
            setsInput.value = workout.sets;
            workoutCard.appendChild(setsInput);

            const repsLabel = document.createElement("label");
            repsLabel.textContent = "Actual Reps:";
            workoutCard.appendChild(repsLabel);

            const repsInput = document.createElement("input");
            repsInput.type = "number";
            repsInput.id = `actual-reps-${workout.id}`;
            repsInput.min = "1";
            repsInput.value = workout.reps;
            workoutCard.appendChild(repsInput);

            const weightLabel = document.createElement("label");
            weightLabel.textContent = "Actual Weight:";
            workoutCard.appendChild(weightLabel);

            const weightInput = document.createElement("input");
            weightInput.type = "number";
            weightInput.id = `actual-weight-${workout.id}`;
            weightInput.min = "0";
            weightInput.placeholder = "Weight lifted";
            workoutCard.appendChild(weightInput);

            const completeButton = document.createElement("button");
            completeButton.id = `complete-workout-${workout.id}`;
            completeButton.textContent = "Mark Complete";
            workoutCard.appendChild(completeButton);

            completeButton.addEventListener("click", async () => {
                if (completeButton.disabled) {
                    return;
                }

                const originalText = completeButton.textContent;
                completeButton.disabled = true;
                completeButton.textContent = "Saving...";

                try {
                    const completedSets = Number(
                        document.getElementById(`actual-sets-${workout.id}`).value
                    );

                    const completedReps = Number(
                        document.getElementById(`actual-reps-${workout.id}`).value
                    );

                    const actualWeight = Number(
                        document.getElementById(`actual-weight-${workout.id}`).value
                    );

                    const response = await fetch(
                        `${API_URL}/team-workouts/${workout.id}/complete`,
                        {
                            method: "POST",
                            headers: {
                                "Content-Type": "application/json",
                                ...getCsrfHeaders()
                            },
                            body: JSON.stringify({
                                completed_sets: completedSets,
                                completed_reps: completedReps,
                                actual_weight: actualWeight
                            })
                        }
                    );

                    if (!response.ok) {
                        const error = await response.json();
                        alert(error.detail || "Unable to complete workout.");
                        return;
                    }

                    alert("Workout completed successfully!");

                    await loadTeamWorkouts();
                } catch (error) {
                    console.error(error);
                    alert(error.message || "Unable to complete workout.");
                } finally {
                    completeButton.disabled = false;
                    completeButton.textContent = originalText;
                }
            });

            container.appendChild(workoutCard);

        });

    } catch (error) {

        console.error(error);

        document.getElementById(
            "team-workouts-list"
        ).innerHTML =
            "<p>Unable to load team workouts.</p>";
    }
}

// =========================
// LOAD WEEKLY GOAL
// =========================

async function loadWeeklyGoal() {

    try {

        const response = await fetch(
            `${API_URL}/goals/weekly`,
            { credentials: "same-origin" }
        );

        if (!response.ok) {
            throw new Error("Unable to load weekly goal");
        }

        const data = await response.json();

        document.getElementById("weekly-goal").value =
            data.weekly_goal;

        document.getElementById("weekly-goal-progress").textContent =
            `${data.completed_days} of ${data.weekly_goal} workout days completed`;

        document.getElementById("weekly-progress-bar").value =
            data.progress_percentage;

        document.getElementById("weekly-goal-message").textContent =
            data.remaining_days === 0
                ? "Weekly goal completed! Great work!"
                : `${data.remaining_days} more workout days to reach your goal.`;

    } catch (error) {

        console.error(error);

        document.getElementById("weekly-goal-progress").textContent =
            "Unable to load weekly progress.";
    }
}

// =========================
// SAVE WEEKLY GOAL
// =========================

async function saveWeeklyGoal() {

    try {

        document.getElementById("weekly-goal-message").textContent =
            "Saving your goal...";

        const weeklyGoal = Number(
            document.getElementById("weekly-goal").value
        );

        const response = await fetch(
            `${API_URL}/goals/weekly`,
            {
                method: "PUT",
                headers: {
                    "Content-Type": "application/json",
                    ...getCsrfHeaders()
                },
                body: JSON.stringify({
                    weekly_goal: weeklyGoal
                })
            }
        );

        if (!response.ok) {
            throw new Error("Unable to save weekly goal");
        }

        document.getElementById("weekly-goal-message").textContent =
            "Weekly goal saved successfully!";

        await loadWeeklyGoal();

    } catch (error) {

        console.error(error);

        document.getElementById("weekly-goal-message").textContent =
            "Unable to save weekly goal.";
    }
}

// =========================
// UPDATE STATISTICS
// =========================

function updateStats(workouts) {

    const workoutCount =
        workouts.length;

    const totalSets =
        workouts.reduce(
            (total, workout) =>
                total + workout.sets,
            0
        );

    const totalReps =
        workouts.reduce(
            (total, workout) =>
                total + workout.reps,
            0
        );

    const totalVolume =
        workouts.reduce(
            (total, workout) =>
                total + workout.volume,
            0
        );

    document.getElementById(
        "workout-count"
    ).textContent = workoutCount;

    document.getElementById(
        "total-sets"
    ).textContent = totalSets;

    document.getElementById(
        "total-reps"
    ).textContent = totalReps;

    document.getElementById(
        "total-volume"
    ).textContent =
        `${totalVolume} lbs`;

    updateProgressChart(workouts);
}


// =========================
// DISPLAY WORKOUTS
// =========================

function displayWorkouts(workouts) {

    const workoutList =
        document.getElementById(
            "workout-list"
        );

    if (workouts.length === 0) {

        workoutList.innerHTML =
            "<p>No workouts recorded yet.</p>";

        return;
    }

    workoutList.innerHTML = "";

    workouts.forEach(workout => {
        const workoutItem = document.createElement("div");
        workoutItem.className = "workout-item";

        const exercise = document.createElement("strong");
        exercise.textContent = workout.exercise;
        workoutItem.appendChild(exercise);

        const date = document.createElement("p");
        date.textContent = `Date: ${workout.workout_date}`;
        workoutItem.appendChild(date);

        const details = document.createElement("p");
        details.textContent = `${workout.sets} sets × ${workout.reps} reps @ ${workout.weight} lbs`;
        workoutItem.appendChild(details);

        const volume = document.createElement("p");
        volume.textContent = `Volume: ${workout.volume} lbs`;
        workoutItem.appendChild(volume);

        const editButton = document.createElement("button");
        editButton.className = "edit-button";
        editButton.textContent = "Edit";
        editButton.addEventListener("click", () => editWorkout(workout.id));
        workoutItem.appendChild(editButton);

        const deleteButton = document.createElement("button");
        deleteButton.className = "delete-button";
        deleteButton.textContent = "Delete";
        deleteButton.addEventListener("click", () => deleteWorkout(workout.id));
        workoutItem.appendChild(deleteButton);

        workoutList.appendChild(workoutItem);
    });
}

// =========================
// WORKOUT CALENDAR
// =========================

function displayCalendarWorkouts(workouts) {

    const calendarDate =
        document.getElementById("calendar-date").value;

    const calendarWorkouts =
        document.getElementById("calendar-workouts");

    const teamWorkouts =
        window.teamWorkouts || [];

    if (!calendarDate) {
        calendarWorkouts.innerHTML =
            "<p>Select a date to view workouts.</p>";
        return;
    }

    // Personal workouts for selected date
    const selectedWorkouts =
        workouts.filter(
            workout => workout.workout_date === calendarDate
        );

    // Coach-assigned workouts for selected date
    const selectedTeamWorkouts =
        teamWorkouts.filter(
            workout => workout.scheduled_date === calendarDate
        );

    if (
        selectedWorkouts.length === 0 &&
        selectedTeamWorkouts.length === 0
    ) {
        calendarWorkouts.innerHTML =
            "<p>No workouts scheduled for this date.</p>";
        return;
    }

    calendarWorkouts.innerHTML = "";

    // Display personal workouts
    if (selectedWorkouts.length > 0) {

        const heading = document.createElement("h3");
        heading.textContent = "My Workouts";
        calendarWorkouts.appendChild(heading);

        selectedWorkouts.forEach(workout => {
            const workoutItem = document.createElement("div");
            workoutItem.className = "workout-item";

            const exercise = document.createElement("strong");
            exercise.textContent = workout.exercise;
            workoutItem.appendChild(exercise);

            const details = document.createElement("p");
            details.textContent = `${workout.sets} sets × ${workout.reps} reps @ ${workout.weight} lbs`;
            workoutItem.appendChild(details);

            const volume = document.createElement("p");
            volume.textContent = `Volume: ${workout.volume} lbs`;
            workoutItem.appendChild(volume);

            calendarWorkouts.appendChild(workoutItem);
        });
    }

    // Display coach-assigned workouts
    if (selectedTeamWorkouts.length > 0) {

        const heading = document.createElement("h3");
        heading.textContent = "Coach-Assigned Workouts";
        calendarWorkouts.appendChild(heading);

        selectedTeamWorkouts.forEach(workout => {
            const workoutItem = document.createElement("div");
            workoutItem.className = "workout-item";

            const exercise = document.createElement("strong");
            exercise.textContent = workout.exercise;
            workoutItem.appendChild(exercise);

            const team = document.createElement("p");
            team.textContent = `Team: ${workout.team_name}`;
            workoutItem.appendChild(team);

            const assignmentTarget = document.createElement("p");
            assignmentTarget.textContent = workout.assigned_athlete_name
                ? `Assigned to: ${workout.assigned_athlete_name}`
                : "Assigned to: Entire team";
            workoutItem.appendChild(assignmentTarget);

            const target = document.createElement("p");
            target.textContent = `Target: ${workout.sets} sets × ${workout.reps} reps`;
            workoutItem.appendChild(target);

            const targetWeight = document.createElement("p");
            targetWeight.textContent = `Target Weight: ${workout.target_weight ?? "Not specified"} lbs`;
            workoutItem.appendChild(targetWeight);

            const notes = document.createElement("p");
            notes.textContent = workout.notes ?? "";
            workoutItem.appendChild(notes);

            calendarWorkouts.appendChild(workoutItem);
        });
    }
}


// =========================
// MONTHLY CALENDAR
// =========================

let calendarDisplayedMonth = new Date();

function renderMonthlyCalendar(workouts) {

    const calendarGrid =
        document.getElementById("calendar-grid");

    const monthLabel =
        document.getElementById("calendar-month-label");

    const selectedDateInput =
        document.getElementById("calendar-date");

    const year = calendarDisplayedMonth.getFullYear();
    const month = calendarDisplayedMonth.getMonth();

    monthLabel.textContent =
        calendarDisplayedMonth.toLocaleDateString(
            "en-US",
            {
                month: "long",
                year: "numeric"
            }
        );

    const firstDay = new Date(year, month, 1).getDay();
    const daysInMonth = new Date(year, month + 1, 0).getDate();

    const workoutDates = new Set(
        workouts.map(workout => workout.workout_date)
    );

    calendarGrid.innerHTML = "";

    // Empty spaces before the first day
    for (let i = 0; i < firstDay; i++) {
        const blank = document.createElement("div");
        blank.className = "calendar-empty";
        calendarGrid.appendChild(blank);
    }

    // Create each day of the month
    for (let day = 1; day <= daysInMonth; day++) {

        const dateString =
            `${year}-${String(month + 1).padStart(2, "0")}-${String(day).padStart(2, "0")}`;

        const button = document.createElement("button");
        button.type = "button";
        button.className = "calendar-day";
        button.textContent = day;

        if (workoutDates.has(dateString)) {
            button.classList.add("has-workout");
            button.title = "Workout recorded";
        }

        if (selectedDateInput.value === dateString) {
            button.classList.add("selected-day");
        }

        button.addEventListener("click", function () {
            selectedDateInput.value = dateString;
            displayCalendarWorkouts(workouts);
            renderMonthlyCalendar(workouts);
        });

        calendarGrid.appendChild(button);
    }
}

// =========================
// DELETE WORKOUT
// =========================

async function deleteWorkout(workoutId) {

    const confirmed =
        confirm(
            "Are you sure you want to delete this workout?"
        );

    if (!confirmed) {
        return;
    }

    try {

        const response = await fetch(
            `${API_URL}/workouts/${workoutId}`,
            {
                method: "DELETE",

                headers: {
                    ...getCsrfHeaders()
                }
            }
        );

        const data =
            await response.json();

        if (!response.ok) {

            throw new Error(
                data.detail ||
                "Unable to delete workout."
            );
        }

        await loadDashboard();

    } catch (error) {

        console.error(error);

        alert(error.message);
    }
}


// =========================
// AI RECOMMENDATION
// =========================

const aiButton =
    document.getElementById("ai-button");

const aiResult =
    document.getElementById("ai-result");

aiButton.addEventListener(
    "click",
    getAIRecommendation
);


async function getAIRecommendation() {

    aiResult.innerHTML =
        "<p>Analyzing your workouts...</p>";

    try {

        const response = await fetch(
            `${API_URL}/ai/recommendation/mock`,
            {
                headers: {
                    "Accept": "application/json"
                }
            }
        );

        const data =
            await response.json();

        if (!response.ok) {

            throw new Error(
                data.detail ||
                "Unable to get recommendation."
            );
        }

        aiResult.innerHTML = "";

        const analysis = document.createElement("p");
        const analysisLabel = document.createElement("strong");
        analysisLabel.textContent = "Analysis:";
        analysis.appendChild(analysisLabel);
        analysis.append(` ${data.analysis ?? ""}`);
        aiResult.appendChild(analysis);

        const observation = document.createElement("p");
        const observationLabel = document.createElement("strong");
        observationLabel.textContent = "Positive Observation:";
        observation.appendChild(observationLabel);
        observation.append(` ${data.positive_observation ?? ""}`);
        aiResult.appendChild(observation);

        const recommendation = document.createElement("p");
        const recommendationLabel = document.createElement("strong");
        recommendationLabel.textContent = "Recommendation:";
        recommendation.appendChild(recommendationLabel);
        recommendation.append(` ${data.recommendation ?? ""}`);
        aiResult.appendChild(recommendation);

    } catch (error) {

        console.error(error);

        aiResult.innerHTML =
            "<p>Unable to get AI recommendation.</p>";
    }
}


// =========================
// ADD WORKOUT
// =========================

const addWorkoutButton =
    document.getElementById(
        "add-workout-button"
    );

const workoutMessage =
    document.getElementById(
        "workout-message"
    );

addWorkoutButton.addEventListener(
    "click",
    addWorkout
);


async function addWorkout() {

    const exercise =
        document.getElementById("exercise").value;

    const sets =
        Number(
            document.getElementById("sets").value
        );

    const reps =
        Number(
            document.getElementById("reps").value
        );

    const weight =
        Number(
            document.getElementById("weight").value
        );

    const workoutDate =
        document.getElementById("workout-date").value;

    if (
        !exercise ||
        !sets ||
        !reps ||
        weight < 0
    ) {

        workoutMessage.textContent =
            "Please enter all workout information.";

        return;
    }

    // Check if we are editing an existing workout
    const editingId =
        document.getElementById(
            "add-workout-button"
        ).dataset.editingId;

    try {

        let response;

        if (editingId) {

            // UPDATE existing workout
            response = await fetch(
                `${API_URL}/workouts/${editingId}`,
                {
                    method: "PUT",

                    headers: {
                        "Content-Type":
                            "application/json",
                        ...getCsrfHeaders()
                    },

                    body: JSON.stringify({
                        exercise: exercise,
                        sets: sets,
                        reps: reps,
                        weight: weight,
                        workout_date: workoutDate || null
                    })
                }
            );

        } else {

            // ADD new workout
            response = await fetch(
                `${API_URL}/workouts`,
                {
                    method: "POST",

                    headers: {
                        "Content-Type":
                            "application/json",
                        ...getCsrfHeaders()
                    },

                    body: JSON.stringify({
                        exercise: exercise,
                        sets: sets,
                        reps: reps,
                        weight: weight,
                        workout_date: workoutDate || null
                    })
                }
            );
        }

        const data =
            await response.json();

        if (!response.ok) {

            throw new Error(
                data.detail ||
                "Unable to save workout."
            );
        }

        if (editingId) {

            workoutMessage.textContent =
                "Workout updated successfully!";

        } else {

            workoutMessage.textContent =
                "Workout added successfully!";
        }

        // Clear the form
        document.getElementById(
            "exercise"
        ).value = "";

        document.getElementById(
            "sets"
        ).value = "";

        document.getElementById(
            "reps"
        ).value = "";

        document.getElementById(
            "weight"
        ).value = "";

        document.getElementById(
        "workout-date"
        ).value = "";

        // Reset button
        const button =
            document.getElementById(
                "add-workout-button"
            );

        button.textContent =
            "Add Workout";

        delete button.dataset.editingId;

        // Refresh dashboard
        await loadDashboard();

    } catch (error) {

        console.error(error);

        workoutMessage.textContent =
            error.message;
    }
}


// =========================
// EDIT WORKOUT
// =========================

window.editWorkout = async function(workoutId) {

    try {

        // Get the workout information
        const response = await fetch(
            `${API_URL}/workouts/history`,
            {
                headers: {
                    "Accept": "application/json"
                }
            }
        );

        if (!response.ok) {
            throw new Error(
                "Unable to load workout."
            );
        }

        const workouts =
            await response.json();

        const workout =
            workouts.find(
                item => Number(item.id) === Number(workoutId)
            );

        if (!workout) {
            alert("Workout not found.");
            return;
        }

        // Put workout information into the form
        document.getElementById(
            "exercise"
        ).value = workout.exercise;

        document.getElementById(
            "sets"
        ).value = workout.sets;

        document.getElementById(
            "reps"
        ).value = workout.reps;

        document.getElementById(
            "weight"
        ).value = workout.weight;

        document.getElementById(
        "workout-date"
        ).value = workout.workout_date;
        
        document.getElementById(
            "add-workout-button"
        ).dataset.editingId = workoutId;

        document.getElementById(
            "add-workout-button"
        ).textContent = "Update Workout";

        document.getElementById(
            "workout-message"
        ).textContent =
            "Edit the workout information and click Update Workout.";
    } catch (error) {

        console.error(error);

        alert(
            error.message ||
            "Unable to edit workout."
        );
    }
};

// =========================
// PROGRESS CHART
// =========================

let progressChart = null;

function updateProgressChart(workouts) {

    const chart =
        document.getElementById("progress-chart");

    const exerciseSelect =
        document.getElementById("exercise-select");

    exerciseSelect.innerHTML =
        '<option value="">Select an exercise</option>';

    
    const exercises = [
        ...new Set(workouts.map(workout => workout.exercise))
    ];

    exercises.forEach(exercise => {

        const option = document.createElement("option");

        option.value = exercise;
        option.textContent = exercise;

        exerciseSelect.appendChild(option);
    });


    exerciseSelect.onchange = function() {

        const selectedExercise =
            exerciseSelect.value;

        const selectedWorkouts =
            workouts.filter(
                workout =>
                    workout.exercise ===
                    selectedExercise
            ).sort(
                (a, b) =>
                    new Date(a.workout_date) -
                    new Date(b.workout_date)
            );

        
        const labels = selectedWorkouts.map(
            (workout, index) => `Workout ${index + 1}`
        );

        const isBodyweight = selectedWorkouts.every(
            workout => workout.weight === 0
        );

        const progressValues = selectedWorkouts.map(
            workout => isBodyweight
                ? workout.sets * workout.reps
                : workout.volume
        );

        const metricLabel = isBodyweight
            ? "Total Reps"
            : "Training Volume (lbs)";

        if (progressChart) {
            progressChart.destroy();
        }

        progressChart = new Chart(chart, {
            type: "bar",

            data: {
                labels: labels,

            datasets: [{
                label: `${selectedExercise} ${metricLabel}`,
                data: progressValues,
                borderWidth: 1
            }]
        },

plugins: [{
    id: "barValueLabels",

    afterDatasetsDraw(chart) {
        const { ctx } = chart;

        chart.data.datasets.forEach((dataset, datasetIndex) => {
            const meta = chart.getDatasetMeta(datasetIndex);

            meta.data.forEach((bar, index) => {
                ctx.save();
                ctx.fillStyle = "#374151";
                ctx.font = "bold 14px Arial";
                ctx.textAlign = "center";

                ctx.fillText(
                    dataset.data[index],
                    bar.x,
                    bar.y - 8
                );

                ctx.restore();
            });
        });
    }
}],

            options: {
                responsive: true,
                maintainAspectRation: false,

                scales: {
                    y: {
                        beginAtZero: true
                    }
                }
            }
        });
    }
}

document.getElementById("calendar-date").addEventListener(
    "change",
    function () {
        loadDashboard();
    }
);

// Previous month button
document.getElementById("prev-month").addEventListener(
    "click",
    function () {
        calendarDisplayedMonth.setMonth(
            calendarDisplayedMonth.getMonth() - 1
        );

        loadDashboard();
    }
);

// Next month button
document.getElementById("next-month").addEventListener(
    "click",
    function () {
        calendarDisplayedMonth.setMonth(
            calendarDisplayedMonth.getMonth() + 1
        );

        loadDashboard();
    }
);

document.getElementById("save-weekly-goal")
    .addEventListener("click", saveWeeklyGoal);


// =========================
// COACH DASHBOARD
// =========================

async function loadCoachDashboard() {

    const response = await fetch(
        `${API_URL}/teams`,
        {
            credentials: "same-origin"
        }
    );

    if (!response.ok) {
        throw new Error("Unable to load teams.");
    }

    const teams = await response.json();
    window.coachTeams = teams;

    const teamsContainer =
        document.getElementById("coach-teams");

    teamsContainer.innerHTML = "";

    if (teams.length === 0) {
        teamsContainer.textContent =
            "You haven't created any teams yet.";
        return;
    }

    teams.forEach(team => {

        const teamCard = document.createElement("div");
        teamCard.className = "team-card";

        const teamName = document.createElement("h4");
        teamName.textContent = team.name;
        teamCard.appendChild(teamName);

        const athleteCount = document.createElement("p");
        athleteCount.textContent = `Athletes: ${team.athlete_count}`;
        teamCard.appendChild(athleteCount);

        const members = document.createElement("p");
        members.textContent = `Members: ${team.members
            .map(member => member.username).join(", ")}`;
        teamCard.appendChild(members);

        const viewButton = document.createElement("button");
        viewButton.textContent = "View Team";
        viewButton.addEventListener("click", () => viewTeam(team.id));
        teamCard.appendChild(viewButton);

        teamsContainer.appendChild(teamCard);

    });
}


async function viewTeam(teamId) {

    const response = await fetch(
        `${API_URL}/teams/${teamId}/workouts`,
        {
            credentials: "same-origin"
        }
    );

    if (!response.ok) {
        throw new Error("Unable to load team workouts.");
    }

    const workouts = await response.json();

    const detailsContainer =
        document.getElementById("team-details");

    detailsContainer.innerHTML = `
        <h3>Team Workouts</h3>

        <h3>Assign New Workout</h3>

        <form id="assign-workout-form">

            <input type="text" id="workout-exercise"
                placeholder="Exercise name" required>

            <input type="number" id="workout-sets"
                placeholder="Sets" min="1" required>

            <input type="number" id="workout-reps"
                placeholder="Reps" min="1" required>

            <input type="number" id="workout-weight"
                placeholder="Target weight (lbs)" min="0" required>

            <input
                type="text"
                id="coach-workout-date"
                placeholder="YYYY-MM-DD"
                required
            >

            <textarea id="workout-notes"
                placeholder="Workout notes (optional)"></textarea>

            <label for="workout-assignee">Assign to</label>
            <select id="workout-assignee">
                <option value="">Entire team</option>
            </select>

            <button type="submit">Assign Workout</button>

        </form>
    `;

    const selectedTeam = (window.coachTeams || []).find(
        team => Number(team.id) === Number(teamId)
    );
    const assigneeSelect = document.getElementById("workout-assignee");
    (selectedTeam?.members || []).forEach(member => {
        const option = document.createElement("option");
        option.value = String(member.id);
        option.textContent = member.username;
        assigneeSelect.appendChild(option);
    });

const dateInput = document.getElementById("coach-workout-date");

const today = new Date();

const localDate = new Date(
    today.getTime() - today.getTimezoneOffset() * 60000
).toISOString().split("T")[0];

if (!dateInput.value) {
    dateInput.value = localDate;
}

dateInput.addEventListener("input", () => {
    console.log("Date picker input:", dateInput.value);
});

console.log("Date after defaulting:", dateInput.value);

    // Handle workout assignment
    const assignForm =
        document.getElementById("assign-workout-form");

    assignForm.addEventListener("submit", async (event) => {

        event.preventDefault();

        const dateElement = document.getElementById("coach-workout-date");

        const workoutDate = dateElement.value;

        alert("Displayed date: " + dateElement.value);

        if (!workoutDate) {
            alert("Please select a workout date.");
            return;
        }

        const workoutData = {
            exercise: document.getElementById("workout-exercise").value,
            sets: Number(document.getElementById("workout-sets").value),
            reps: Number(document.getElementById("workout-reps").value),
            target_weight: Number(document.getElementById("workout-weight").value),
            scheduled_date: workoutDate,
            notes: document.getElementById("workout-notes").value,
            athlete_id: document.getElementById("workout-assignee").value
                ? Number(document.getElementById("workout-assignee").value)
                : null
        };

        const assignResponse = await fetch(
            `${API_URL}/teams/${teamId}/workouts`,
            {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    ...getCsrfHeaders()
                },
                body: JSON.stringify(workoutData)
            }
        );

        if (!assignResponse.ok) {
            const errorDetails = await assignResponse.text();

            alert("Error: " + errorDetails);

            console.log("Assignment error:", errorDetails);

            return;
        }

        alert("Workout assigned successfully!");

        await viewTeam(teamId);

    });

    // Display assigned workouts
    if (workouts.length === 0) {
        const message = document.createElement("p");
        message.textContent = "This team has no assigned workouts yet.";
        detailsContainer.appendChild(message);
        return;
    }

    for (const workout of workouts) {

        const workoutCard = document.createElement("div");

        workoutCard.className = "workout-item";

        const exercise = document.createElement("h4");
        exercise.textContent = workout.exercise;
        workoutCard.appendChild(exercise);

        const target = document.createElement("p");
        target.textContent = `Target: ${workout.sets} sets x ${workout.reps} reps`;
        workoutCard.appendChild(target);

        const assignmentTarget = document.createElement("p");
        assignmentTarget.textContent = workout.assigned_athlete_name
            ? `Assigned to: ${workout.assigned_athlete_name}`
            : "Assigned to: Entire team";
        workoutCard.appendChild(assignmentTarget);

        const scheduledDate = document.createElement("p");
        scheduledDate.textContent = `Scheduled Date: ${workout.scheduled_date}`;
        workoutCard.appendChild(scheduledDate);

        const completionLoading = document.createElement("p");
        completionLoading.className = "completion-loading";
        completionLoading.textContent = "Loading completion status...";
        workoutCard.appendChild(completionLoading);

        detailsContainer.appendChild(workoutCard);

        const deleteButton = document.createElement("button");

    deleteButton.textContent = "Delete Assignment";

    deleteButton.style.backgroundColor = "#dc2626";
    deleteButton.style.color = "white";
    deleteButton.style.border = "none";
    deleteButton.style.padding = "8px 12px";
    deleteButton.style.borderRadius = "6px";
    deleteButton.style.cursor = "pointer";

    deleteButton.addEventListener("click", async () => {

        const confirmed = confirm(
            `Are you sure you want to delete ${workout.exercise}?`
        );

        if (!confirmed) {
            return;
        }

        const deleteResponse = await fetch(
            `${API_URL}/team-workouts/${workout.id}`,
            {
                method: "DELETE",
                headers: {
                    ...getCsrfHeaders()
            }
        }
    );

    if (!deleteResponse.ok) {
        alert("Unable to delete workout.");
        return;
    }

    alert("Workout assignment deleted!");

    await viewTeam(teamId);
});

workoutCard.appendChild(deleteButton);

        const completionResponse = await fetch(
            `${API_URL}/team-workouts/${workout.id}/completions`,
            {
                credentials: "same-origin"
            }
        );

        if (!completionResponse.ok) {
            throw new Error("Unable to load completion status.");
        }

        const completionData = await completionResponse.json();

        const status = document.createElement("div");

        const completionSummary = document.createElement("p");
        completionSummary.textContent = `Completed: ${completionData.completed_count} / ${completionData.athlete_count}`;
        status.appendChild(completionSummary);

        completionData.athletes.forEach(athlete => {

            const athleteInfo = document.createElement("p");

            if (athlete.completed) {
                athleteInfo.textContent =
                    `${athlete.athlete}: Completed - ${athlete.completed_sets} sets x ${athlete.completed_reps} reps at ${athlete.actual_weight} lbs`;
            } else {
                athleteInfo.textContent =
                    `${athlete.athlete}: Not completed`;
            }

            status.appendChild(athleteInfo);

        });

        completionLoading.remove();

        workoutCard.appendChild(status);
    }

    await loadTeamStrengthProgress(teamId);
}

async function loadTeamStrengthProgress(teamId) {

    const response = await fetch(
        `${API_URL}/teams/${teamId}/strength-progress`,
        {
            credentials: "same-origin"
        }
    );

    if (!response.ok) {
        throw new Error("Unable to load team strength progress.");
    }

    const data = await response.json();

    const progressSection =
        document.getElementById("team-strength-progress");

    const statsContainer =
        document.getElementById("strength-stats");

    progressSection.style.display = "block";

    statsContainer.innerHTML = `
        <div class="strength-stats-grid">

            <div class="strength-stat-card">
                <h4>Total Assigned</h4>
                <p id="team-total-assigned"></p>
            </div>

            <div class="strength-stat-card">
                <h4>Workouts Completed</h4>
                <p id="team-completed-count"></p>
            </div>

            <div class="strength-stat-card">
                <h4>Completion Rate</h4>
                <p id="team-completion-rate"></p>
            </div>

    </div>

    <div class="athlete-progress-card">
        <h4>Athlete Progress</h4>
        <div id="athlete-progress-list"></div>
    </div>

    <div class="exercise-frequency-card">
        <h4>Most Frequently Completed Exercises</h4>
        <div id="exercise-frequency-list"></div>
    </div>

    <div class="strength-progression-card">

        <h4>Maximum Weight Progression</h4>

        <label for="strength-athlete-select">
            Select Athlete
        </label>

        <select id="strength-athlete-select">
            <option value="">Select an athlete</option>
        </select>

        <label for="strength-exercise-select">
            Select Exercise
        </label>

        <select id="strength-exercise-select">
            <option value="">Select an exercise</option>
        </select>

        <canvas id="strength-progression-chart"></canvas>

    </div>

    <div class="athlete-consistency-card">

        <h4>Athlete Workout Consistency</h4>

        <div id="athlete-consistency-list">
            <p>Loading athlete consistency...</p>
        </div>

    </div>

    </div>

    <div class="training-volume-card">

        <h4>Athlete Training Volume</h4>

        <div id="training-volume-list">
            <p>Loading training volume...</p>
        </div>

    </div>

    <div class="training-volume-chart-card">
        <h4>Training Volume Over Time</h4>

    <div class="volume-chart-filters">
        <div>
            <label for="volume-athlete-select">Select Athlete</label>
            <select id="volume-athlete-select">
                <option value="">Select an athlete</option>
            </select>
        </div>

        <div>
            <label for="volume-exercise-select">Select Exercise</label>
            <select id="volume-exercise-select">
                <option value="">Select an exercise</option>
            </select>
        </div>
    </div>

    <canvas id="training-volume-chart"></canvas>
</div>

`;

    document.getElementById("team-total-assigned").textContent =
        data.total_assigned;
    document.getElementById("team-completed-count").textContent =
        data.completed_count;
    document.getElementById("team-completion-rate").textContent =
        `${data.completion_rate}%`;

    const athleteProgressList =
        document.getElementById("athlete-progress-list");

    data.athlete_progress.forEach(athlete => {

        const athleteInfo = document.createElement("p");

        athleteInfo.textContent =
            `${athlete.athlete}: ${athlete.completed} / ${athlete.assigned} workouts completed`;

    athleteProgressList.appendChild(athleteInfo);

    });

    const exerciseFrequencyList =
        document.getElementById("exercise-frequency-list");

    data.most_completed_exercises.forEach(exercise => {

        const exerciseInfo = document.createElement("p");

        exerciseInfo.textContent =
            `${exercise.exercise}: ${exercise.completed_count} completions`;

        exerciseFrequencyList.appendChild(exerciseInfo);

    });

    // Load strength history
    const historyResponse = await fetch(
        `${API_URL}/teams/${teamId}/strength-history`,
        {
            credentials: "same-origin"
        }
    );

    if (!historyResponse.ok) {
        throw new Error("Unable to load strength history.");
    }

    const historyData = await historyResponse.json();

    console.log("Strength history:", historyData);

        const athleteSelect =
        document.getElementById("strength-athlete-select");

    const exerciseSelect =
        document.getElementById("strength-exercise-select");

    const athletes = [
        ...new Set(
            historyData.strength_history.map(item => item.athlete)
        )
    ];

    athletes.forEach(athlete => {
        const option = document.createElement("option");
        option.value = athlete;
        option.textContent = athlete;
        athleteSelect.appendChild(option);
    });

    function updateStrengthExerciseOptions() {
        const selectedAthlete = athleteSelect.value;
        const athleteHistory = historyData.strength_history.filter(
            item => item.athlete === selectedAthlete
        );
        const exercises = [...new Set(
            athleteHistory.map(item => item.exercise)
        )];

        exerciseSelect.replaceChildren();
        const placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.textContent = "Select an exercise";
        exerciseSelect.appendChild(placeholder);

        exercises.forEach(exercise => {
            const option = document.createElement("option");
            option.value = exercise;
            option.textContent = exercise;
            exerciseSelect.appendChild(option);
        });

        exerciseSelect.value = exercises[0] || "";
        updateStrengthChart();
    }

    function updateStrengthChart() {

        const selectedAthlete = athleteSelect.value;
        const selectedExercise = exerciseSelect.value;

        const filteredHistory = historyData.strength_history.filter(
            item =>
                item.athlete === selectedAthlete &&
                item.exercise === selectedExercise
        );

        const chartLabels = filteredHistory.map(item =>
            new Date(item.date).toLocaleDateString()
        );

        const chartWeights = filteredHistory.map(item => item.weight);

        const chartCanvas =
            document.getElementById("strength-progression-chart");

        if (strengthProgressionChart) {
            strengthProgressionChart.destroy();
            strengthProgressionChart = null;
        }

        if (!selectedAthlete || !selectedExercise || filteredHistory.length === 0) {
            return;
        }

        strengthProgressionChart = new Chart(chartCanvas, {
                type: "line",

                data: {
                    labels: chartLabels,

                    datasets: [{
                        label: `${selectedExercise} Weight (lbs)`,
                        data: chartWeights,
                        borderWidth: 3,
                        tension: 0.3
                    }]
                },

                options: {
                    responsive: true,

                    scales: {
                        y: {
                            beginAtZero: true,
                            title: {
                                display: true,
                                text: "Weight (lbs)"
                            }
                        },

                        x: {
                            title: {
                                display: true,
                                text: "Date"
                            }
                        }
                    }
                }
        });
    }

    athleteSelect.addEventListener("change", updateStrengthExerciseOptions);
    exerciseSelect.addEventListener("change", updateStrengthChart);

    if (athletes.length > 0) {
        athleteSelect.value = athletes[0];
        updateStrengthExerciseOptions();
    } else {
        updateStrengthChart();
        }

            // Load athlete consistency
            const consistencyResponse = await fetch(
                `${API_URL}/teams/${teamId}/athlete-consistency`,
                {
                    credentials: "same-origin"
            }
        );

        if (!consistencyResponse.ok) {
            throw new Error("Unable to load athlete consistency.");
        }

        const consistencyData = await consistencyResponse.json();

        console.log("Athlete consistency:", consistencyData);

        const consistencyList =
            document.getElementById("athlete-consistency-list");

        consistencyList.innerHTML = "";

        consistencyData.athlete_consistency.forEach(athlete => {

            const athleteCard = document.createElement("div");

            athleteCard.className = "consistency-athlete";

            const athleteHeading = document.createElement("h5");
            athleteHeading.textContent = `#${athlete.rank} - ${athlete.athlete}`;
            athleteCard.appendChild(athleteHeading);

            const progressSection = document.createElement("div");
            progressSection.className = "consistency-progress-section";

            const progressLabel = document.createElement("div");
            progressLabel.className = "consistency-progress-label";
            const progressLabelText = document.createElement("span");
            progressLabelText.textContent = "Completion Rate";
            const progressValue = document.createElement("strong");
            progressValue.textContent = `${athlete.completion_rate}%`;
            progressLabel.append(progressLabelText, progressValue);
            progressSection.appendChild(progressLabel);

            const progressTrack = document.createElement("div");
            progressTrack.className = "consistency-progress-track";
            const progressFill = document.createElement("div");
            progressFill.className = "consistency-progress-fill";
            const completionRate = Number(athlete.completion_rate);
            const safeCompletionRate = Number.isFinite(completionRate)
                ? Math.min(100, Math.max(0, completionRate))
                : 0;
            progressFill.style.width = `${safeCompletionRate}%`;
            progressTrack.appendChild(progressFill);
            progressSection.appendChild(progressTrack);
            athleteCard.appendChild(progressSection);

            const statsGrid = document.createElement("div");
            statsGrid.className = "consistency-stats-grid";

            const appendConsistencyStat = (label, value) => {
                const stat = document.createElement("div");
                stat.className = "consistency-stat";
                const statLabel = document.createElement("span");
                statLabel.textContent = label;
                const statValue = document.createElement("strong");
                statValue.textContent = value;
                stat.append(statLabel, statValue);
                statsGrid.appendChild(stat);
            };

            appendConsistencyStat("Completed", athlete.completed);
            appendConsistencyStat("Missed", athlete.missed);
            appendConsistencyStat("Upcoming", athlete.upcoming);
            athleteCard.appendChild(statsGrid);

            const assigned = document.createElement("p");
            assigned.className = "consistency-assigned";
            assigned.textContent = `Total Assigned: ${athlete.assigned}`;
            athleteCard.appendChild(assigned);

            const weeklyHeading = document.createElement("h6");
            weeklyHeading.textContent = "Weekly Consistency";
            athleteCard.appendChild(weeklyHeading);

            athlete.weekly_consistency.forEach(week => {

                    const weekInfo = document.createElement("p");

               
weekInfo.textContent = (() => {
    const weekStart = new Date(`${week.week_start}T12:00:00`);
    const weekEnd = new Date(weekStart);

    weekEnd.setDate(weekEnd.getDate() + 6);

    const formatDate = (date) => {
        return date.toLocaleDateString("en-US", {
            month: "short",
            day: "numeric",
            year: "numeric"
        });
    };

    return `Week of ${formatDate(weekStart)}–${formatDate(weekEnd)}: ${week.completed} completed`;
})();

athleteCard.appendChild(weekInfo);

});

consistencyList.appendChild(athleteCard);

});

// Load athlete training volume
const volumeResponse = await fetch(
    `${API_URL}/teams/${teamId}/training-volume`,
    {
        credentials: "same-origin"
    }
);

if (!volumeResponse.ok) {
    throw new Error("Unable to load training volume.");
}

const volumeData = await volumeResponse.json();

console.log("Training volume:", volumeData);

const volumeList =
    document.getElementById("training-volume-list");

volumeList.innerHTML = "";

volumeData.athlete_volume.forEach(athlete => {

    const athleteCard = document.createElement("div");

    athleteCard.className = "volume-athlete";

    const athleteName = document.createElement("h5");
    athleteName.textContent = athlete.athlete;
    athleteCard.appendChild(athleteName);

    const volumeLabel = document.createElement("span");
    volumeLabel.textContent = "Total Training Volume";
    athleteCard.appendChild(volumeLabel);

    const totalVolume = document.createElement("strong");
    totalVolume.textContent = `${Number(athlete.total_volume).toLocaleString()} lbs`;
    athleteCard.appendChild(totalVolume);

    const description = document.createElement("p");
    description.textContent = "Combined workload across completed exercises";
    athleteCard.appendChild(description);

    const maxWeights = document.createElement("div");
    maxWeights.className = "athlete-max-weights";
    const maxWeightsHeading = document.createElement("h6");
    maxWeightsHeading.textContent = "Heaviest Recorded Weight";
    maxWeights.appendChild(maxWeightsHeading);

    athlete.exercise_max_weights.forEach(exercise => {
        const exerciseRow = document.createElement("div");
        exerciseRow.className = "exercise-max-weight";

        const exerciseName = document.createElement("span");
        exerciseName.textContent = exercise.exercise;
        exerciseRow.appendChild(exerciseName);

        const maxWeight = document.createElement("strong");
        maxWeight.textContent = `${exercise.max_weight} lbs`;
        exerciseRow.appendChild(maxWeight);

        maxWeights.appendChild(exerciseRow);
    });

    if (athlete.exercise_max_weights.length === 0) {
        const emptyMessage = document.createElement("p");
        emptyMessage.textContent = "No recorded weights yet.";
        maxWeights.appendChild(emptyMessage);
    }

    athleteCard.appendChild(maxWeights);

    volumeList.appendChild(athleteCard);

});

// Training Volume Over Time Chart

const volumeAthleteSelect =
    document.getElementById("volume-athlete-select");

const volumeExerciseSelect =
    document.getElementById("volume-exercise-select");

const volumeChartCanvas =
    document.getElementById("training-volume-chart");

// Populate athlete dropdown
volumeAthleteSelect.innerHTML = "";

volumeData.athlete_volume.forEach(athlete => {
    const option = document.createElement("option");

    option.value = athlete.athlete;
    option.textContent = athlete.athlete;

    volumeAthleteSelect.appendChild(option);
});

// Populate exercises for selected athlete
function updateVolumeExerciseOptions() {

    const selectedAthlete = volumeData.athlete_volume.find(
        athlete => athlete.athlete === volumeAthleteSelect.value
    );

    volumeExerciseSelect.innerHTML = "";

    if (!selectedAthlete) {
        return;
    }

    const exercises = [
        ...new Set(
            selectedAthlete.volume_history.map(
                workout => workout.exercise
            )
        )
    ];

    exercises.forEach(exercise => {
        const option = document.createElement("option");

        option.value = exercise;
        option.textContent = exercise;

        volumeExerciseSelect.appendChild(option);
    });
}

// Build chart using selected athlete and exercise
function updateTrainingVolumeChart() {

    const selectedAthlete = volumeData.athlete_volume.find(
        athlete => athlete.athlete === volumeAthleteSelect.value
    );

    if (!selectedAthlete) {
        return;
    }

    const selectedExercise = volumeExerciseSelect.value;

    const history = selectedAthlete.volume_history.filter(
        workout => workout.exercise === selectedExercise
    );

    const weeklyVolume = {};

    history.forEach(workout => {
        const date = new Date(workout.date);
        const day = date.getDay();
        const difference = day === 0 ? -6 : 1 - day;

        date.setDate(date.getDate() + difference);

        const weekStart = date.toLocaleDateString("en-CA");

        weeklyVolume[weekStart] =
            (weeklyVolume[weekStart] || 0) + workout.volume;
    });

    const labels = Object.keys(weeklyVolume).sort();

    const values = labels.map(week => weeklyVolume[week]);

    if (trainingVolumeChart) {
        trainingVolumeChart.destroy();
    }

    trainingVolumeChart = new Chart(volumeChartCanvas, {
        type: "bar",
        data: {
            labels: labels,
            datasets: [{
                label: "Weekly Training Volume (lbs)",
                data: values,
                borderWidth: 1
            }]
        },
        options: {
            responsive: true,
            plugins: {
                legend: {
                    display: true
                }
            },
            scales: {
                x: {
                    title: {
                        display: true,
                        text: "Week Starting"
                    }
                },
                y: {
                    beginAtZero: true,
                    title: {
                        display: true,
                        text: "Training Volume (lbs)"
                    }
                }
            }
        }
    });
}

// Update dropdowns and chart
updateVolumeExerciseOptions();
updateTrainingVolumeChart();

volumeAthleteSelect.addEventListener("change", () => {
    updateVolumeExerciseOptions();
    updateTrainingVolumeChart();
});

volumeExerciseSelect.addEventListener(
    "change",
    updateTrainingVolumeChart
)};
