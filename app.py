
import os
from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash
from database import get_db_connection
from matching import find_matches
import uuid
from werkzeug.utils import secure_filename



from database import init_db
from datetime import datetime

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY")

if not app.secret_key:
    raise RuntimeError(
        "SECRET_KEY is not configured. Set it before starting the app."
    )


# PROFILE PICTURE CONFIGURATION
UPLOAD_FOLDER = os.path.join(
    app.root_path,
    "static",
    "uploads",
    "profile_pics"
)

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

ALLOWED_PROFILE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024
def active_user_required():
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return False

    connection = get_db_connection()

    try:
        user = connection.execute(
            "SELECT is_admin FROM users WHERE id = ?",
            (session["user_id"],)
        ).fetchone()

        if user is None:
            session.clear()
            flash("Your account could not be found. Please log in again.", "error")
            return False

        # Check whether the account has been deactivated.
        # This assumes deactivation is stored in an is_active column.
        active_column = connection.execute(
            "PRAGMA table_info(users)"
        ).fetchall()

        column_names = [column["name"] for column in active_column]

        if "is_active" in column_names:
            status = connection.execute(
                "SELECT is_active FROM users WHERE id = ?",
                (session["user_id"],)
            ).fetchone()

            if status["is_active"] == 0:
                session.clear()
                flash("Your account has been deactivated.", "error")
                return False

        return True

    except Exception:
        app.logger.exception("Could not verify account status")
        flash("Unable to verify your account. Please try again.", "error")
        return False

    finally:
        connection.close()


# =========================
# NOTIFICATION SYSTEM
# =========================

def ensure_notifications_table(connection):
    """Create the notifications table if it does not exist."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            link TEXT NOT NULL DEFAULT '/notifications',
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
                ON DELETE CASCADE
        )
    """)


def create_notification(user_id, title, message, link="/notifications"):
    """Save a notification for a student."""
    connection = get_db_connection()

    try:
        ensure_notifications_table(connection)

        connection.execute("""
            INSERT INTO notifications
                (user_id, title, message, link, is_read, created_at)
            VALUES (?, ?, ?, ?, 0, ?)
        """, (
            user_id,
            title,
            message,
            link,
            datetime.now().isoformat(timespec="seconds")
        ))

        connection.commit()

    except Exception:
        connection.rollback()
        app.logger.exception("Could not create notification")

    finally:
        connection.close()


@app.context_processor
def notification_counts():
    """Make the unread notification count available to every template."""
    if "user_id" not in session:
        return {"unread_notifications": 0, "unread_messages": 0}

    connection = get_db_connection()

    try:
        ensure_notifications_table(connection)

        result = connection.execute("""
            SELECT COUNT(*) AS total
            FROM notifications
            WHERE user_id = ? AND is_read = 0
        """, (session["user_id"],)).fetchone()

        unread_messages = connection.execute("""
            SELECT COUNT(*) AS total
            FROM messages
            WHERE receiver_id = ? AND is_read = 0
        """, (session["user_id"],)).fetchone()["total"]

        return {
            "unread_notifications": result["total"],
            "unread_messages": unread_messages
        }

    except Exception:
        app.logger.exception("Could not count notifications")
        return {"unread_notifications": 0}

    finally:
        connection.close()


# VIEW NOTIFICATIONS
@app.route("/notifications")
def notifications():
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()

    try:
        ensure_notifications_table(connection)

        items = connection.execute("""
            SELECT id, title, message, link, is_read, created_at
            FROM notifications
            WHERE user_id = ?
            ORDER BY id DESC
        """, (session["user_id"],)).fetchall()

        return render_template(
            "notifications.html",
            notifications=items
        )

    finally:
        connection.close()


# MARK ONE NOTIFICATION AS READ
@app.route("/notifications/<int:notification_id>/read", methods=["POST"])
def mark_notification_read(notification_id):
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()

    try:
        ensure_notifications_table(connection)

        item = connection.execute("""
            SELECT link
            FROM notifications
            WHERE id = ? AND user_id = ?
        """, (notification_id, session["user_id"])).fetchone()

        if item is None:
            flash("Notification not found.", "error")
            return redirect(url_for("notifications"))

        connection.execute("""
            UPDATE notifications
            SET is_read = 1
            WHERE id = ? AND user_id = ?
        """, (notification_id, session["user_id"]))

        connection.commit()

        target = item["link"] or url_for("notifications")

        # Only allow local application paths.
        if not target.startswith("/") or target.startswith("//"):
            target = url_for("notifications")

        return redirect(target)

    except Exception:
        connection.rollback()
        app.logger.exception("Could not mark notification as read")
        flash("Could not update the notification.", "error")
        return redirect(url_for("notifications"))

    finally:
        connection.close()


# MARK ALL NOTIFICATIONS AS READ
@app.route("/notifications/read-all", methods=["POST"])
def mark_all_notifications_read():
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()

    try:
        ensure_notifications_table(connection)

        connection.execute("""
            UPDATE notifications
            SET is_read = 1
            WHERE user_id = ? AND is_read = 0
        """, (session["user_id"],))

        connection.commit()

        create_notification(
            receiver_id,
            "New exchange request",
            f"{session.get('user_name', 'A student')} sent you an "
            f"exchange request: teach {teach_skill} and learn {learn_skill}.",
            url_for("requests")
        )

        flash("Your exchange request has been sent!", "success")
        return redirect(url_for("requests"))

    except Exception:
        connection.rollback()
        app.logger.exception("Could not mark notifications as read")
        flash("Could not update notifications.", "error")

    finally:
        connection.close()

    return redirect(url_for("notifications"))




@app.route("/")
def home():
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        department = request.form.get("department", "").strip()
        level = request.form.get("level", "")

        if not all([name, email, password, department, level]):
            flash("Please fill in every field.", "error")
            return redirect(url_for("register"))

        if len(password) < 8:
            flash("Password must be at least 8 characters.", "error")
            return redirect(url_for("register"))

        try:
            level = int(level)
            if level not in [100, 200, 300, 400, 500, 600]:
                raise ValueError
        except ValueError:
            flash("Please select a valid level.", "error")
            return redirect(url_for("register"))

        connection = get_db_connection()

        try:
            connection.execute(
                """INSERT INTO users
                (name, email, password, department, level, created_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    name,
                    email,
                    generate_password_hash(password),
                    department,
                    level,
                    datetime.now().isoformat(timespec="seconds")
                )
            )
            connection.commit()
            flash("Account created! You can now log in.", "success")
            return redirect(url_for("login"))

        except Exception as error:
            if "UNIQUE constraint failed" in str(error):
                flash("That email is already registered.", "error")
            else:
                app.logger.exception("Registration failed")
                flash("Registration failed. Please try again.", "error")
        finally:
            connection.close()

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        connection = get_db_connection()
        user = connection.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
        connection.close()

        if user and check_password_hash(user["password"], password):
            if "is_active" in user.keys() and int(user["is_active"]) == 0:
                flash("This account has been deactivated. Please contact the administrator.", "error")
                return render_template("login.html")

            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            session["is_admin"] = int(user["is_admin"])

            if session["is_admin"] == 1:
                return redirect(url_for("admin_dashboard"))

            return redirect(url_for("dashboard"))

        flash("Incorrect email or password.", "error")

    return render_template("login.html")


@app.route("/dashboard")
def dashboard():
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()
    try:
        student = connection.execute(
            "SELECT name, profile_picture FROM users WHERE id = ?",
            (session["user_id"],)
        ).fetchone()
        return render_template(
            "dashboard.html",
            name=session.get("user_name"),
            student=student
        )
    finally:
        connection.close()


@app.route("/logout")
def logout():
    session.clear()
    flash("You have logged out.", "success")
    return redirect(url_for("home"))




@app.route("/skills", methods=["GET", "POST"])
def skills():
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    connection = get_db_connection()

    try:
        default_skills = [
            ("Python Programming", "Technology"),
            ("Web Development", "Technology"),
            ("Graphic Design", "Design"),
            ("UI/UX Design", "Design"),
            ("Database Management", "Technology"),
            ("Video Editing", "Media"),
            ("Data Analysis", "Technology"),
            ("Microsoft Excel", "Productivity"),
            ("Public Speaking", "Communication"),
            ("Mathematics", "Academics"),
            ("Photography", "Media"),
            ("Content Writing", "Communication"),
        ]

        connection.executemany(
            "INSERT OR IGNORE INTO skills (name, category) VALUES (?, ?)",
            default_skills
        )
        connection.commit()

        if request.method == "POST":
            teach_ids = request.form.getlist("teach_skills")
            learn_ids = request.form.getlist("learn_skills")

            if set(teach_ids) & set(learn_ids):
                flash("Choose different skills for teaching and learning.", "error")
                return redirect(url_for("skills"))

            all_ids = teach_ids + learn_ids
            if any(not value.isdigit() for value in all_ids):
                flash("Invalid skill selection.", "error")
                return redirect(url_for("skills"))

            unique_ids = list(set(all_ids))
            if unique_ids:
                placeholders = ",".join("?" for _ in unique_ids)
                valid_ids = connection.execute(
                    f"SELECT id FROM skills WHERE id IN ({placeholders})",
                    tuple(int(value) for value in unique_ids)
                ).fetchall()

                if len(valid_ids) != len(unique_ids):
                    flash("One or more selected skills are invalid.", "error")
                    return redirect(url_for("skills"))

            connection.execute(
                "DELETE FROM user_skills WHERE user_id = ?",
                (user_id,)
            )

            for skill_id in teach_ids:
                connection.execute(
                    """INSERT INTO user_skills (user_id, skill_id, skill_type)
                       VALUES (?, ?, 'TEACH')""",
                    (user_id, int(skill_id))
                )

            for skill_id in learn_ids:
                connection.execute(
                    """INSERT INTO user_skills (user_id, skill_id, skill_type)
                       VALUES (?, ?, 'LEARN')""",
                    (user_id, int(skill_id))
                )

            connection.commit()
            flash("Your skills have been saved!", "success")
            return redirect(url_for("skills"))

        available_skills = connection.execute(
            "SELECT * FROM skills ORDER BY category, name"
        ).fetchall()

        selected_skills = connection.execute(
            """SELECT skill_id, skill_type FROM user_skills
               WHERE user_id = ?""",
            (user_id,)
        ).fetchall()

        teach_selected = [
            str(row["skill_id"]) for row in selected_skills
            if row["skill_type"] == "TEACH"
        ]
        learn_selected = [
            str(row["skill_id"]) for row in selected_skills
            if row["skill_type"] == "LEARN"
        ]

        return render_template(
            "skills.html",
            skills=available_skills,
            teach_selected=teach_selected,
            learn_selected=learn_selected
        )

    except Exception:
        connection.rollback()
        app.logger.exception("Could not save student skills")
        flash("Something went wrong while saving your skills.", "error")
        return redirect(url_for("dashboard"))

    finally:
        connection.close()



# =========================
# ASSIGNMENT HELP DESK
# =========================

def ensure_assignment_tables(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS assignment_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            course TEXT NOT NULL,
            description TEXT NOT NULL,
            deadline TEXT DEFAULT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS assignment_replies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            reply TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (post_id) REFERENCES assignment_posts(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)


@app.route("/assignments", methods=["GET", "POST"])
def assignments():
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()
    try:
        ensure_assignment_tables(connection)

        if request.method == "POST":
            title = request.form.get("title", "").strip()
            course = request.form.get("course", "").strip()
            description = request.form.get("description", "").strip()
            deadline = request.form.get("deadline", "").strip() or None

            if not title or not course or not description:
                flash("Please complete the title, course and description.", "error")
            elif len(title) > 120 or len(course) > 100 or len(description) > 5000:
                flash("Please shorten your assignment details and try again.", "error")
            else:
                connection.execute("""
                    INSERT INTO assignment_posts
                        (user_id, title, course, description, deadline, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (session["user_id"], title, course, description, deadline,
                      datetime.now().isoformat(timespec="seconds")))
                connection.commit()
                flash("Your assignment post is now visible to other students.", "success")
                return redirect(url_for("assignments"))

        posts = connection.execute("""
            SELECT p.*, u.name AS student_name, u.profile_picture,
                   (SELECT COUNT(*) FROM assignment_replies r WHERE r.post_id = p.id) AS reply_count
            FROM assignment_posts p
            JOIN users u ON u.id = p.user_id
            ORDER BY p.created_at DESC
        """).fetchall()
        return render_template("assignments.html", posts=posts, current_user_id=session["user_id"])
    finally:
        connection.close()


@app.route("/assignments/<int:post_id>", methods=["GET", "POST"])
def assignment_detail(post_id):
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()
    try:
        ensure_assignment_tables(connection)
        post = connection.execute("""
            SELECT p.*, u.name AS student_name, u.profile_picture
            FROM assignment_posts p JOIN users u ON u.id = p.user_id
            WHERE p.id = ?
        """, (post_id,)).fetchone()
        if post is None:
            flash("That assignment post could not be found.", "error")
            return redirect(url_for("assignments"))

        if request.method == "POST":
            reply = request.form.get("reply", "").strip()
            if not reply:
                flash("Write a response before submitting.", "error")
            elif len(reply) > 3000:
                flash("Please keep your response under 3,000 characters.", "error")
            else:
                connection.execute("""
                    INSERT INTO assignment_replies (post_id, user_id, reply, created_at)
                    VALUES (?, ?, ?, ?)
                """, (post_id, session["user_id"], reply,
                      datetime.now().isoformat(timespec="seconds")))
                connection.commit()
                flash("Your response has been posted.", "success")
                return redirect(url_for("assignment_detail", post_id=post_id))

        replies = connection.execute("""
            SELECT r.*, u.name AS student_name, u.profile_picture
            FROM assignment_replies r JOIN users u ON u.id = r.user_id
            WHERE r.post_id = ? ORDER BY r.created_at ASC
        """, (post_id,)).fetchall()
        return render_template("assignment_detail.html", post=post, replies=replies, current_user_id=session["user_id"])
    finally:
        connection.close()


@app.route("/assignments/<int:post_id>/delete", methods=["POST"])
def delete_assignment(post_id):
    if not active_user_required():
        return redirect(url_for("login"))
    connection = get_db_connection()
    try:
        ensure_assignment_tables(connection)
        result = connection.execute(
            "DELETE FROM assignment_posts WHERE id = ? AND user_id = ?",
            (post_id, session["user_id"])
        )
        connection.commit()
        flash("Assignment post deleted." if result.rowcount else "You can only delete your own posts.",
              "success" if result.rowcount else "error")
        return redirect(url_for("assignments"))
    finally:
        connection.close()

@app.route("/matches")
def matches():
    if not active_user_required():
        return redirect(url_for("login"))

    student_matches = find_matches(session["user_id"])

    return render_template(
        "matches.html",
        matches=student_matches
    )


@app.route("/send-request/<int:receiver_id>", methods=["POST"])
def send_exchange_request(receiver_id):
    if not active_user_required():
        return redirect(url_for("login"))

    sender_id = session["user_id"]

    if sender_id == receiver_id:
        flash("You cannot send a request to yourself.", "error")
        return redirect(url_for("matches"))

    teach_skill = request.form.get("teach_skill", "").strip()
    learn_skill = request.form.get("learn_skill", "").strip()
    message = request.form.get("message", "").strip()

    if not teach_skill or not learn_skill:
        flash("Please select both exchange skills.", "error")
        return redirect(url_for("matches"))

    connection = get_db_connection()

    try:
        receiver = connection.execute(
            "SELECT id FROM users WHERE id = ?",
            (receiver_id,)
        ).fetchone()

        if receiver is None:
            flash("That student could not be found.", "error")
            return redirect(url_for("matches"))

        # Confirm that the sender can teach the first skill
        # and the receiver wants to learn it.
        sender_can_teach = connection.execute(
            """
            SELECT 1
            FROM user_skills us
            JOIN skills s ON s.id = us.skill_id
            WHERE us.user_id = ?
              AND us.skill_type = 'TEACH'
              AND s.name = ?
            """,
            (sender_id, teach_skill)
        ).fetchone()

        receiver_wants_to_learn = connection.execute(
            """
            SELECT 1
            FROM user_skills us
            JOIN skills s ON s.id = us.skill_id
            WHERE us.user_id = ?
              AND us.skill_type = 'LEARN'
              AND s.name = ?
            """,
            (receiver_id, teach_skill)
        ).fetchone()

        # Confirm that the receiver can teach the second skill
        # and the sender wants to learn it.
        receiver_can_teach = connection.execute(
            """
            SELECT 1
            FROM user_skills us
            JOIN skills s ON s.id = us.skill_id
            WHERE us.user_id = ?
              AND us.skill_type = 'TEACH'
              AND s.name = ?
            """,
            (receiver_id, learn_skill)
        ).fetchone()

        sender_wants_to_learn = connection.execute(
            """
            SELECT 1
            FROM user_skills us
            JOIN skills s ON s.id = us.skill_id
            WHERE us.user_id = ?
              AND us.skill_type = 'LEARN'
              AND s.name = ?
            """,
            (sender_id, learn_skill)
        ).fetchone()

        if not all([
            sender_can_teach,
            receiver_wants_to_learn,
            receiver_can_teach,
            sender_wants_to_learn
        ]):
            flash(
                "Those skills are not a valid exchange between you.",
                "error"
            )
            return redirect(url_for("matches"))

        duplicate = connection.execute(
            """
            SELECT id FROM exchange_requests
            WHERE sender_id = ?
              AND receiver_id = ?
              AND teach_skill = ?
              AND learn_skill = ?
              AND status = 'PENDING'
            """,
            (sender_id, receiver_id, teach_skill, learn_skill)
        ).fetchone()

        if duplicate:
            flash("You already have a pending request for this exchange.", "error")
            return redirect(url_for("requests"))

        connection.execute(
            """
            INSERT INTO exchange_requests
            (sender_id, receiver_id, teach_skill, learn_skill,
             message, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            (
                sender_id,
                receiver_id,
                teach_skill,
                learn_skill,
                message,
                datetime.now().isoformat(timespec="seconds")
            )
        )

        connection.commit()
        flash("Your exchange request has been sent!", "success")
        return redirect(url_for("requests"))

    except Exception:
        connection.rollback()
        app.logger.exception("Could not send exchange request")
        flash("Could not send the request. Please try again.", "error")
        return redirect(url_for("matches"))

    finally:
        connection.close()


@app.route("/requests")
def requests():
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    connection = get_db_connection()

    try:
        incoming = connection.execute(
            """
            SELECT er.*, u.name AS student_name, u.profile_picture AS student_picture
            FROM exchange_requests er
            JOIN users u ON u.id = er.sender_id
            WHERE er.receiver_id = ?
            ORDER BY er.created_at DESC
            """,
            (user_id,)
        ).fetchall()

        outgoing = connection.execute(
            """
            SELECT er.*, u.name AS student_name, u.profile_picture AS student_picture
            FROM exchange_requests er
            JOIN users u ON u.id = er.receiver_id
            WHERE er.sender_id = ?
            ORDER BY er.created_at DESC
            """,
            (user_id,)
        ).fetchall()

        return render_template(
            "requests.html",
            incoming=incoming,
            outgoing=outgoing
        )

    finally:
        connection.close()


@app.route("/requests/<int:request_id>/<action>", methods=["POST"])
def update_exchange_request(request_id, action):
    if not active_user_required():
        return redirect(url_for("login"))

    if action not in ("accept", "decline"):
        flash("Invalid request action.", "error")
        return redirect(url_for("requests"))

    connection = get_db_connection()

    try:
        exchange = connection.execute(
            """
            SELECT * FROM exchange_requests
            WHERE id = ? AND receiver_id = ? AND status = 'PENDING'
            """,
            (request_id, session["user_id"])
        ).fetchone()

        if exchange is None:
            flash(
                "Request not found, already handled, or not addressed to you.",
                "error"
            )
            return redirect(url_for("requests"))

        new_status = "ACCEPTED" if action == "accept" else "DECLINED"

        connection.execute(
            """
            UPDATE exchange_requests
            SET status = ?
            WHERE id = ? AND receiver_id = ? AND status = 'PENDING'
            """,
            (new_status, request_id, session["user_id"])
        )

        connection.commit()
        create_notification(
            exchange["sender_id"],
            f"Exchange request {new_status.lower()}",
            f"Your exchange request to "
            f"{session.get('user_name', 'the student')} was "
            f"{new_status.lower()}.",
            url_for("requests")
        )

        flash(f"Request {new_status.lower()}.", "success")

    except Exception:
        connection.rollback()
        app.logger.exception("Could not update exchange request")
        flash("Could not update the request. Please try again.", "error")

    finally:
        connection.close()

    return redirect(url_for("requests"))


def ensure_ratings_table(connection):
    """Create the exchange ratings table without changing existing data."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS exchange_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            history_id INTEGER NOT NULL,
            reviewer_id INTEGER NOT NULL,
            reviewee_id INTEGER NOT NULL,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            review TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (history_id) REFERENCES exchange_history(id) ON DELETE CASCADE,
            FOREIGN KEY (reviewer_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (reviewee_id) REFERENCES users(id) ON DELETE CASCADE,
            UNIQUE(history_id, reviewer_id),
            CHECK(reviewer_id != reviewee_id)
        )
    """)


@app.route("/history")
def history():
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    connection = get_db_connection()

    try:
        ensure_ratings_table(connection)
        records = connection.execute(
            """
            SELECT
                eh.id,
                eh.request_id,
                eh.skills_exchanged,
                eh.completed_at,
                u.id AS partner_id,
                u.name AS partner_name,
                u.profile_picture AS partner_picture,
                own.rating AS my_rating,
                own.review AS my_review,
                COALESCE((
                    SELECT ROUND(AVG(r.rating), 1)
                    FROM exchange_reviews r
                    WHERE r.reviewee_id = u.id
                ), 0) AS partner_average,
                (
                    SELECT COUNT(*)
                    FROM exchange_reviews r
                    WHERE r.reviewee_id = u.id
                ) AS partner_review_count
            FROM exchange_history eh
            JOIN users u
              ON u.id = CASE
                  WHEN eh.student_one = ?
                  THEN eh.student_two
                  ELSE eh.student_one
              END
            LEFT JOIN exchange_reviews own
              ON own.history_id = eh.id
             AND own.reviewer_id = ?
            WHERE eh.student_one = ? OR eh.student_two = ?
            ORDER BY eh.completed_at DESC
            """,
            (user_id, user_id, user_id, user_id)
        ).fetchall()

        received_reviews = connection.execute(
            """
            SELECT r.rating, r.review, r.created_at,
                   u.name AS reviewer_name, u.profile_picture AS reviewer_picture,
                   eh.skills_exchanged
            FROM exchange_reviews r
            JOIN users u ON u.id = r.reviewer_id
            JOIN exchange_history eh ON eh.id = r.history_id
            WHERE r.reviewee_id = ?
            ORDER BY r.created_at DESC
            LIMIT 20
            """,
            (user_id,)
        ).fetchall()

        return render_template(
            "history.html",
            records=records,
            received_reviews=received_reviews
        )

    finally:
        connection.close()


@app.route("/requests/<int:request_id>/complete", methods=["POST"])
def complete_exchange(request_id):
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    connection = get_db_connection()

    try:
        exchange = connection.execute(
            """
            SELECT *
            FROM exchange_requests
            WHERE id = ?
              AND (sender_id = ? OR receiver_id = ?)
              AND status = 'ACCEPTED'
            """,
            (request_id, user_id, user_id)
        ).fetchone()

        if exchange is None:
            flash(
                "Only participants in an accepted exchange can complete it.",
                "error"
            )
            return redirect(url_for("requests"))

        skills_exchanged = (
            f"{exchange['teach_skill']} / {exchange['learn_skill']}"
        )

        connection.execute(
            """
            INSERT INTO exchange_history
            (request_id, student_one, student_two,
             skills_exchanged, completed_at)
            SELECT ?, ?, ?, ?, ?
            WHERE NOT EXISTS (
                SELECT 1 FROM exchange_history WHERE request_id = ?
            )
            """,
            (
                request_id,
                exchange["sender_id"],
                exchange["receiver_id"],
                skills_exchanged,
                datetime.now().isoformat(timespec="seconds"),
                request_id
            )
        )

        connection.execute(
            """
            UPDATE exchange_requests
            SET status = 'COMPLETED'
            WHERE id = ? AND status = 'ACCEPTED'
            """,
            (request_id,)
        )

        connection.commit()
        flash("Exchange marked as completed!", "success")

    except Exception:
        connection.rollback()
        app.logger.exception("Could not complete exchange")
        flash("Could not complete the exchange. Please try again.", "error")

    finally:
        connection.close()

    return redirect(url_for("requests"))



@app.route("/history/<int:history_id>/review", methods=["POST"])
def submit_exchange_review(history_id):
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    rating_text = request.form.get("rating", "").strip()
    review_text = request.form.get("review", "").strip()

    try:
        rating = int(rating_text)
    except (TypeError, ValueError):
        flash("Please choose a rating from 1 to 5 stars.", "error")
        return redirect(url_for("history"))

    if rating < 1 or rating > 5:
        flash("Please choose a rating from 1 to 5 stars.", "error")
        return redirect(url_for("history"))

    if len(review_text) > 500:
        flash("Your review must be 500 characters or fewer.", "error")
        return redirect(url_for("history"))

    connection = get_db_connection()

    try:
        ensure_ratings_table(connection)
        completed_exchange = connection.execute(
            """
            SELECT id, student_one, student_two
            FROM exchange_history
            WHERE id = ? AND (student_one = ? OR student_two = ?)
            """,
            (history_id, user_id, user_id)
        ).fetchone()

        if completed_exchange is None:
            flash("You can review only an exchange you participated in.", "error")
            return redirect(url_for("history"))

        partner_id = (
            completed_exchange["student_two"]
            if completed_exchange["student_one"] == user_id
            else completed_exchange["student_one"]
        )

        already_reviewed = connection.execute(
            """
            SELECT id FROM exchange_reviews
            WHERE history_id = ? AND reviewer_id = ?
            """,
            (history_id, user_id)
        ).fetchone()

        if already_reviewed:
            flash("You have already reviewed this exchange.", "error")
            return redirect(url_for("history"))

        connection.execute(
            """
            INSERT INTO exchange_reviews
                (history_id, reviewer_id, reviewee_id, rating, review, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                history_id, user_id, partner_id, rating, review_text,
                datetime.now().isoformat(timespec="seconds")
            )
        )

        connection.commit()

        # Notify the other student using the existing notification system.
        create_notification(
            partner_id,
            "New exchange review",
            f"{session.get('user_name', 'Your exchange partner')} left you "
            f"a {rating}-star review.",
            url_for("history")
        )

        flash("Thank you! Your review has been saved.", "success")

    except Exception:
        connection.rollback()
        app.logger.exception("Could not save exchange review")
        flash("Could not save your review. Please try again.", "error")

    finally:
        connection.close()

    return redirect(url_for("history"))



@app.route("/profile", methods=["GET", "POST"])
def profile():
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    connection = get_db_connection()

    try:
        if request.method == "POST":
            bio = request.form.get("bio", "").strip()
            picture = request.files.get("profile_picture")

            if len(bio) > 500:
                flash("Your bio must be 500 characters or fewer.", "error")
                return redirect(url_for("profile"))

            new_picture_name = None

            if picture and picture.filename:
                original_name = secure_filename(picture.filename)

                if (
                    "." not in original_name
                    or original_name.rsplit(".", 1)[1].lower()
                    not in ALLOWED_PROFILE_EXTENSIONS
                ):
                    flash(
                        "Please upload a JPG, JPEG, PNG or WEBP image.",
                        "error"
                    )
                    return redirect(url_for("profile"))

                extension = original_name.rsplit(".", 1)[1].lower()
                new_picture_name = f"{uuid.uuid4().hex}.{extension}"

                picture.save(
                    os.path.join(UPLOAD_FOLDER, new_picture_name)
                )

            current_user = connection.execute(
                "SELECT profile_picture FROM users WHERE id = ?",
                (user_id,)
            ).fetchone()

            if new_picture_name:
                connection.execute("""
                    UPDATE users
                    SET bio = ?, profile_picture = ?
                    WHERE id = ?
                """, (bio, new_picture_name, user_id))
            else:
                connection.execute("""
                    UPDATE users
                    SET bio = ?
                    WHERE id = ?
                """, (bio, user_id))

            connection.commit()

            if new_picture_name and current_user["profile_picture"]:
                old_path = os.path.join(
                    UPLOAD_FOLDER,
                    current_user["profile_picture"]
                )

                if os.path.isfile(old_path):
                    os.remove(old_path)

            flash("Your profile has been updated!", "success")
            return redirect(url_for("profile"))

        ensure_ratings_table(connection)

        student = connection.execute("""
            SELECT u.id, u.name, u.email, u.department, u.level,
                   u.bio, u.profile_picture,
                   COALESCE((
                       SELECT ROUND(AVG(r.rating), 1)
                       FROM exchange_reviews r
                       WHERE r.reviewee_id = u.id
                   ), 0) AS average_rating,
                   (
                       SELECT COUNT(*)
                       FROM exchange_reviews r
                       WHERE r.reviewee_id = u.id
                   ) AS review_count
            FROM users u
            WHERE u.id = ?
        """, (user_id,)).fetchone()

        profile_reviews = connection.execute("""
            SELECT r.rating, r.review, r.created_at,
                   reviewer.name AS reviewer_name,
                   reviewer.profile_picture AS reviewer_picture,
                   eh.skills_exchanged
            FROM exchange_reviews r
            JOIN users reviewer ON reviewer.id = r.reviewer_id
            JOIN exchange_history eh ON eh.id = r.history_id
            WHERE r.reviewee_id = ?
            ORDER BY r.created_at DESC
            LIMIT 10
        """, (user_id,)).fetchall()

        skills = connection.execute("""
            SELECT s.name, us.skill_type
            FROM user_skills us
            JOIN skills s ON s.id = us.skill_id
            WHERE us.user_id = ?
            ORDER BY us.skill_type, s.name
        """, (user_id,)).fetchall()

        return render_template(
            "profile.html",
            student=student,
            skills=skills,
            profile_reviews=profile_reviews
        )

    finally:
        connection.close()






@app.route("/students/<int:student_id>")
def student_profile(student_id):
    """Show a student's public profile, skills, reputation, and reviews."""
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()
    try:
        ensure_ratings_table(connection)
        student = connection.execute(
            """
            SELECT u.id, u.name, u.department, u.level, u.bio, u.profile_picture,
                   COALESCE((SELECT ROUND(AVG(r.rating), 1)
                             FROM exchange_reviews r WHERE r.reviewee_id = u.id), 0) AS average_rating,
                   (SELECT COUNT(*) FROM exchange_reviews r
                    WHERE r.reviewee_id = u.id) AS review_count
            FROM users u
            WHERE u.id = ?
            """,
            (student_id,)
        ).fetchone()
        if student is None:
            flash("That student could not be found.", "error")
            return redirect(url_for("matches"))

        skills = connection.execute(
            """
            SELECT s.name, us.skill_type
            FROM user_skills us
            JOIN skills s ON s.id = us.skill_id
            WHERE us.user_id = ?
            ORDER BY us.skill_type, s.name
            """,
            (student_id,)
        ).fetchall()
        reviews = connection.execute(
            """
            SELECT r.rating, r.review, r.created_at,
                   reviewer.name AS reviewer_name,
                   reviewer.profile_picture AS reviewer_picture,
                   eh.skills_exchanged
            FROM exchange_reviews r
            JOIN users reviewer ON reviewer.id = r.reviewer_id
            JOIN exchange_history eh ON eh.id = r.history_id
            WHERE r.reviewee_id = ?
            ORDER BY r.created_at DESC
            LIMIT 20
            """,
            (student_id,)
        ).fetchall()
        return render_template("student_profile.html", student=student,
                               skills=skills, reviews=reviews)
    finally:
        connection.close()


# MESSAGING: LIST CONVERSATIONS
@app.route("/messages")
def messages():
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    connection = get_db_connection()

    try:
        ensure_assignment_tables(connection)
        conversations = connection.execute("""
            SELECT
                u.id AS student_id,
                u.name AS student_name,
                u.profile_picture AS student_picture,
                (
                    SELECT m.content
                    FROM messages m
                    WHERE
                        (m.sender_id = ? AND m.receiver_id = u.id)
                        OR
                        (m.sender_id = u.id AND m.receiver_id = ?)
                    ORDER BY m.id DESC
                    LIMIT 1
                ) AS last_message,
                (
                    SELECT m.sent_at
                    FROM messages m
                    WHERE
                        (m.sender_id = ? AND m.receiver_id = u.id)
                        OR
                        (m.sender_id = u.id AND m.receiver_id = ?)
                    ORDER BY m.id DESC
                    LIMIT 1
                ) AS last_message_at,
                (
                    SELECT COUNT(*)
                    FROM messages m
                    WHERE m.sender_id = u.id
                      AND m.receiver_id = ?
                      AND m.is_read = 0
                ) AS unread_count
            FROM users u
            WHERE u.id != ?
              AND (
                  EXISTS (
                      SELECT 1
                      FROM exchange_requests er
                      WHERE (
                          (er.sender_id = ? AND er.receiver_id = u.id)
                          OR
                          (er.sender_id = u.id AND er.receiver_id = ?)
                      )
                      AND er.status IN ('ACCEPTED', 'COMPLETED')
                  )
                  OR EXISTS (
                      SELECT 1
                      FROM assignment_posts ap
                      JOIN assignment_replies ar ON ar.post_id = ap.id
                      WHERE (ap.user_id = ? AND ar.user_id = u.id)
                         OR (ap.user_id = u.id AND ar.user_id = ?)
                  )
              )
            ORDER BY
                last_message_at IS NULL,
                last_message_at DESC,
                u.name COLLATE NOCASE
        """, (
            user_id, user_id,
            user_id, user_id,
            user_id, user_id,
            user_id, user_id,
            user_id, user_id
        )).fetchall()

        return render_template(
            "messages.html",
            conversations=conversations
        )

    finally:
        connection.close()


# MESSAGING: OPEN A PRIVATE CONVERSATION
@app.route("/messages/<int:student_id>", methods=["GET", "POST"])
def conversation(student_id):
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]

    if student_id == user_id:
        flash("You cannot message yourself.", "error")
        return redirect(url_for("messages"))

    connection = get_db_connection()

    try:
        ensure_assignment_tables(connection)
        # Allow private chats for accepted exchanges or assignment post/reply pairs.
        partner = connection.execute("""
            SELECT id, name, profile_picture
            FROM users
            WHERE id = ?
              AND (
                EXISTS (
                  SELECT 1
                  FROM exchange_requests er
                  WHERE (
                      (er.sender_id = ? AND er.receiver_id = users.id)
                      OR
                      (er.sender_id = users.id AND er.receiver_id = ?)
                  )
                  AND er.status IN ('ACCEPTED', 'COMPLETED')
              )
                OR EXISTS (
                  SELECT 1
                  FROM assignment_posts ap
                  JOIN assignment_replies ar ON ar.post_id = ap.id
                  WHERE (ap.user_id = ? AND ar.user_id = users.id)
                     OR (ap.user_id = users.id AND ar.user_id = ?)
                )
              )
        """, (student_id, user_id, user_id, user_id, user_id)).fetchone()

        if partner is None:
            flash(
                "You can only message students connected to an accepted exchange.",
                "error"
            )
            return redirect(url_for("messages"))

        if request.method == "POST":
            content = request.form.get("content", "").strip()

            if not content:
                flash("Please enter a message.", "error")

            elif len(content) > 2000:
                flash("Messages must be 2,000 characters or fewer.", "error")

            else:
                connection.execute("""
                    INSERT INTO messages
                        (sender_id, receiver_id, content, sent_at)
                    VALUES (?, ?, ?, ?)
                """, (
                    user_id,
                    student_id,
                    content,
                    datetime.now().isoformat(timespec="seconds")
                ))

                connection.commit()

                # Notify the recipient after the message has been saved.
                create_notification(
                    student_id,
                    f"New message from {session.get('user_name', 'a student')}",
                    content[:180],
                    url_for("conversation", student_id=user_id)
                )

                return redirect(
                    url_for("conversation", student_id=student_id)
                )

        # Mark messages from this student as read.
        connection.execute("""
            UPDATE messages
            SET is_read = 1
            WHERE sender_id = ?
              AND receiver_id = ?
              AND is_read = 0
        """, (student_id, user_id))

        connection.commit()

        chat_messages = connection.execute("""
            SELECT m.id, m.sender_id, m.receiver_id, m.content, m.sent_at,
                   sender.profile_picture AS sender_picture,
                   receiver.profile_picture AS receiver_picture
            FROM messages m
            JOIN users sender ON sender.id = m.sender_id
            JOIN users receiver ON receiver.id = m.receiver_id
            WHERE
                (sender_id = ? AND receiver_id = ?)
                OR
                (sender_id = ? AND receiver_id = ?)
            ORDER BY m.id ASC
        """, (
            user_id, student_id,
            student_id, user_id
        )).fetchall()

        return render_template(
            "conversation.html",
            partner=partner,
            chat_messages=chat_messages,
            current_user_id=user_id
        )

    finally:
        connection.close()


# AVAILABILITY: VIEW AND ADD AVAILABLE TIMES
@app.route("/availability", methods=["GET", "POST"])
def availability():
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    connection = get_db_connection()

    try:
        if request.method == "POST":
            day = request.form.get("day", "").strip()
            start_time = request.form.get("start_time", "").strip()
            end_time = request.form.get("end_time", "").strip()

            valid_days = [
                "Monday", "Tuesday", "Wednesday", "Thursday",
                "Friday", "Saturday", "Sunday"
            ]

            if day not in valid_days or not start_time or not end_time:
                flash("Please enter a valid day and both times.", "error")

            elif start_time >= end_time:
                flash("End time must be later than start time.", "error")

            else:
                # Prevent duplicate slots for the same student.
                duplicate = connection.execute("""
                    SELECT id
                    FROM availability
                    WHERE user_id = ?
                      AND day = ?
                      AND start_time = ?
                      AND end_time = ?
                """, (user_id, day, start_time, end_time)).fetchone()

                if duplicate:
                    flash("You have already added that time slot.", "error")
                else:
                    connection.execute("""
                        INSERT INTO availability
                            (user_id, day, start_time, end_time)
                        VALUES (?, ?, ?, ?)
                    """, (user_id, day, start_time, end_time))

                    connection.commit()
                    flash("Availability saved successfully!", "success")
                    return redirect(url_for("availability"))

        availability_slots = connection.execute("""
            SELECT id, day, start_time, end_time
            FROM availability
            WHERE user_id = ?
            ORDER BY
                CASE day
                    WHEN 'Monday' THEN 1
                    WHEN 'Tuesday' THEN 2
                    WHEN 'Wednesday' THEN 3
                    WHEN 'Thursday' THEN 4
                    WHEN 'Friday' THEN 5
                    WHEN 'Saturday' THEN 6
                    WHEN 'Sunday' THEN 7
                END,
                start_time
        """, (user_id,)).fetchall()

        return render_template(
            "availability.html",
            availability_slots=availability_slots
        )

    except Exception:
        connection.rollback()
        app.logger.exception("Availability operation failed")
        flash("Something went wrong. Please try again.", "error")
        return redirect(url_for("dashboard"))

    finally:
        connection.close()


# AVAILABILITY: DELETE A TIME SLOT
@app.route("/availability/delete/<int:slot_id>", methods=["POST"])
def delete_availability(slot_id):
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()

    try:
        cursor = connection.execute("""
            DELETE FROM availability
            WHERE id = ? AND user_id = ?
        """, (slot_id, session["user_id"]))

        connection.commit()

        if cursor.rowcount:
            flash("Availability slot deleted.", "success")
        else:
            flash("Availability slot not found.", "error")

    except Exception:
        connection.rollback()
        app.logger.exception("Could not delete availability")
        flash("Could not delete the time slot.", "error")

    finally:
        connection.close()

    return redirect(url_for("availability"))




# SESSION SCHEDULING: VIEW SESSIONS AND ACCEPTED EXCHANGES
@app.route("/sessions")
def sessions():
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    connection = get_db_connection()

    try:
        accepted_exchanges = connection.execute("""
            SELECT
                er.id,
                er.sender_id,
                er.receiver_id,
                er.teach_skill,
                er.learn_skill,
                CASE
                    WHEN er.sender_id = ? THEN receiver.name
                    ELSE sender.name
                END AS partner_name,
                CASE
                    WHEN er.sender_id = ? THEN receiver.profile_picture
                    ELSE sender.profile_picture
                END AS partner_picture
            FROM exchange_requests er
            JOIN users sender ON sender.id = er.sender_id
            JOIN users receiver ON receiver.id = er.receiver_id
            WHERE (er.sender_id = ? OR er.receiver_id = ?)
              AND er.status = 'ACCEPTED'
            ORDER BY er.created_at DESC
        """, (user_id, user_id, user_id, user_id)).fetchall()

        scheduled_sessions = connection.execute("""
            SELECT
                s.*,
                er.sender_id,
                er.receiver_id,
                er.teach_skill,
                er.learn_skill,
                proposer.name AS proposer_name,
                proposer.profile_picture AS proposer_picture,
                CASE
                    WHEN er.sender_id = ? THEN receiver.name
                    ELSE sender.name
                END AS partner_name,
                CASE
                    WHEN er.sender_id = ? THEN receiver.profile_picture
                    ELSE sender.profile_picture
                END AS partner_picture
            FROM sessions s
            JOIN exchange_requests er ON er.id = s.request_id
            JOIN users proposer ON proposer.id = s.proposer_id
            JOIN users sender ON sender.id = er.sender_id
            JOIN users receiver ON receiver.id = er.receiver_id
            WHERE er.sender_id = ? OR er.receiver_id = ?
            ORDER BY
                CASE WHEN s.session_date >= date('now', 'localtime')
                     THEN 0 ELSE 1 END,
                s.session_date,
                s.start_time
        """, (user_id, user_id, user_id, user_id)).fetchall()

        return render_template(
            "sessions.html",
            accepted_exchanges=accepted_exchanges,
            scheduled_sessions=scheduled_sessions,
            current_user_id=user_id
        )

    finally:
        connection.close()


# SESSION SCHEDULING: PROPOSE A SESSION
@app.route(
    "/sessions/<int:request_id>/propose",
    methods=["POST"]
)
def propose_session(request_id):
    if not active_user_required():
        return redirect(url_for("login"))

    user_id = session["user_id"]
    session_date = request.form.get("session_date", "").strip()
    start_time = request.form.get("start_time", "").strip()
    end_time = request.form.get("end_time", "").strip()

    # Validate the date and times on the server.
    try:
        chosen_date = datetime.strptime(
            session_date, "%Y-%m-%d"
        ).date()

        datetime.strptime(start_time, "%H:%M")
        datetime.strptime(end_time, "%H:%M")

    except ValueError:
        flash("Please enter a valid date and time.", "error")
        return redirect(url_for("sessions"))

    if chosen_date < datetime.now().date():
        flash("You cannot schedule a session in the past.", "error")
        return redirect(url_for("sessions"))

    if start_time >= end_time:
        flash("The end time must be later than the start time.", "error")
        return redirect(url_for("sessions"))

    connection = get_db_connection()

    try:
        exchange = connection.execute("""
            SELECT *
            FROM exchange_requests
            WHERE id = ?
              AND (sender_id = ? OR receiver_id = ?)
              AND status = 'ACCEPTED'
        """, (request_id, user_id, user_id)).fetchone()

        if exchange is None:
            flash(
                "You can only schedule an accepted exchange you belong to.",
                "error"
            )
            return redirect(url_for("sessions"))

        # Both students must be available for the entire session.
        day_name = chosen_date.strftime("%A")

        for student_id in (
            exchange["sender_id"],
            exchange["receiver_id"]
        ):
            available = connection.execute("""
                SELECT 1
                FROM availability
                WHERE user_id = ?
                  AND day = ?
                  AND start_time <= ?
                  AND end_time >= ?
                LIMIT 1
            """, (
                student_id,
                day_name,
                start_time,
                end_time
            )).fetchone()

            if available is None:
                flash(
                    f"Both students must be available for the entire "
                    f"session on {day_name}, from {start_time} to "
                    f"{end_time}. Check both availability schedules.",
                    "error"
                )
                return redirect(url_for("sessions"))

        # Avoid duplicate active proposals for the same exchange and time.
        duplicate = connection.execute("""
            SELECT id
            FROM sessions
            WHERE request_id = ?
              AND session_date = ?
              AND start_time = ?
              AND end_time = ?
              AND status IN ('PENDING', 'CONFIRMED')
        """, (
            request_id,
            session_date,
            start_time,
            end_time
        )).fetchone()

        if duplicate:
            flash(
                "A pending or confirmed session already exists "
                "for that time.",
                "error"
            )
            return redirect(url_for("sessions"))

        connection.execute("""
            INSERT INTO sessions (
                request_id,
                proposer_id,
                session_date,
                start_time,
                end_time,
                status,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
        """, (
            request_id,
            user_id,
            session_date,
            start_time,
            end_time,
            datetime.now().isoformat(timespec="seconds")
        ))

        connection.commit()

        # Notify the other student that a session has been proposed.
        partner_id = (
            exchange["receiver_id"]
            if exchange["sender_id"] == user_id
            else exchange["sender_id"]
        )
        create_notification(
            partner_id,
            "New session proposal",
            f"{session.get('user_name', 'A student')} proposed a session "
            f"for {session_date} from {start_time} to {end_time}. "
            "Please confirm or decline it.",
            url_for("sessions")
        )

        flash(
            "Session proposed! Your partner can now confirm or decline it.",
            "success"
        )

    except Exception:
        connection.rollback()
        app.logger.exception("Could not propose session")
        flash("Could not propose the session. Please try again.", "error")

    finally:
        connection.close()

    return redirect(url_for("sessions"))


# SESSION SCHEDULING: CONFIRM OR DECLINE A PROPOSAL
@app.route(
    "/sessions/<int:session_id>/<action>",
    methods=["POST"]
)
def respond_to_session(session_id, action):
    if not active_user_required():
        return redirect(url_for("login"))

    if action not in ("confirm", "decline"):
        flash("Invalid session action.", "error")
        return redirect(url_for("sessions"))

    user_id = session["user_id"]
    connection = get_db_connection()

    try:
        scheduled = connection.execute("""
            SELECT
                s.*,
                er.sender_id,
                er.receiver_id,
                er.status AS exchange_status
            FROM sessions s
            JOIN exchange_requests er ON er.id = s.request_id
            WHERE s.id = ?
              AND (er.sender_id = ? OR er.receiver_id = ?)
        """, (session_id, user_id, user_id)).fetchone()

        if scheduled is None:
            flash("Session not found.", "error")
            return redirect(url_for("sessions"))

        if scheduled["status"] != "PENDING":
            flash("This session proposal has already been handled.", "error")
            return redirect(url_for("sessions"))

        if scheduled["exchange_status"] != "ACCEPTED":
            flash(
                "This exchange is no longer active, so the session "
                "cannot be confirmed.",
                "error"
            )
            return redirect(url_for("sessions"))

        if scheduled["proposer_id"] == user_id:
            flash(
                "Your partner must respond to your session proposal.",
                "error"
            )
            return redirect(url_for("sessions"))

        if action == "decline":
            connection.execute("""
                UPDATE sessions
                SET status = 'DECLINED'
                WHERE id = ? AND status = 'PENDING'
            """, (session_id,))

            connection.commit()

            create_notification(
                scheduled["proposer_id"],
                "Session proposal declined",
                f"{session.get('user_name', 'Your partner')} declined "
                f"your session proposed for {scheduled['session_date']} "
                f"from {scheduled['start_time']} to {scheduled['end_time']}.",
                url_for("sessions")
            )

            flash("Session proposal declined.", "success")
            return redirect(url_for("sessions"))

        # Recheck availability when the partner confirms.
        chosen_date = datetime.strptime(
            scheduled["session_date"], "%Y-%m-%d"
        ).date()

        if chosen_date < datetime.now().date():
            flash("This proposed session date has passed.", "error")
            return redirect(url_for("sessions"))

        day_name = chosen_date.strftime("%A")

        for student_id in (
            scheduled["sender_id"],
            scheduled["receiver_id"]
        ):
            available = connection.execute("""
                SELECT 1
                FROM availability
                WHERE user_id = ?
                  AND day = ?
                  AND start_time <= ?
                  AND end_time >= ?
                LIMIT 1
            """, (
                student_id,
                day_name,
                scheduled["start_time"],
                scheduled["end_time"]
            )).fetchone()

            if available is None:
                flash(
                    "Both students must still be available for "
                    "the proposed time.",
                    "error"
                )
                return redirect(url_for("sessions"))

        # Check for overlapping confirmed sessions for either student.
        conflict = connection.execute("""
            SELECT s.id
            FROM sessions s
            JOIN exchange_requests er ON er.id = s.request_id
            WHERE s.id != ?
              AND s.session_date = ?
              AND s.status = 'CONFIRMED'
              AND (
                    er.sender_id IN (?, ?)
                    OR er.receiver_id IN (?, ?)
              )
              AND s.start_time < ?
              AND s.end_time > ?
            LIMIT 1
        """, (
            session_id,
            scheduled["session_date"],
            scheduled["sender_id"],
            scheduled["receiver_id"],
            scheduled["sender_id"],
            scheduled["receiver_id"],
            scheduled["end_time"],
            scheduled["start_time"]
        )).fetchone()

        if conflict:
            flash(
                "One of the students already has a confirmed session "
                "during that time. Decline this proposal and suggest "
                "another time.",
                "error"
            )
            return redirect(url_for("sessions"))

        cursor = connection.execute("""
            UPDATE sessions
            SET status = 'CONFIRMED'
            WHERE id = ? AND status = 'PENDING'
        """, (session_id,))

        if cursor.rowcount != 1:
            connection.rollback()
            flash("This proposal has already been handled.", "error")
            return redirect(url_for("sessions"))

        connection.commit()

        create_notification(
            scheduled["proposer_id"],
            "Session confirmed",
            f"{session.get('user_name', 'Your partner')} confirmed "
            f"your session for {scheduled['session_date']} from "
            f"{scheduled['start_time']} to {scheduled['end_time']}.",
            url_for("sessions")
        )

        flash("Session confirmed successfully!", "success")

    except Exception:
        connection.rollback()
        app.logger.exception("Could not respond to session proposal")
        flash("Could not update the session. Please try again.", "error")

    finally:
        connection.close()

    return redirect(url_for("sessions"))


# ADMIN DASHBOARD
@app.route("/admin")
def admin_dashboard():
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()

    try:
        # Verify the role from the database on every request.
        current_user = connection.execute(
            "SELECT is_admin FROM users WHERE id = ?",
            (session["user_id"],)
        ).fetchone()

        if current_user is None or int(current_user["is_admin"] or 0) != 1:
            session["is_admin"] = 0
            flash("You do not have permission to access the admin dashboard.", "error")
            return redirect(url_for("dashboard"))

        session["is_admin"] = 1

        stats = {
            "total_users": connection.execute(
                "SELECT COUNT(*) FROM users"
            ).fetchone()[0],
            "total_skills": connection.execute(
                "SELECT COUNT(*) FROM skills"
            ).fetchone()[0],
            "total_requests": connection.execute(
                "SELECT COUNT(*) FROM exchange_requests"
            ).fetchone()[0],
            "pending_requests": connection.execute(
                "SELECT COUNT(*) FROM exchange_requests WHERE UPPER(status) = 'PENDING'"
            ).fetchone()[0],
            "completed_exchanges": connection.execute(
                "SELECT COUNT(*) FROM exchange_requests WHERE UPPER(status) = 'COMPLETED'"
            ).fetchone()[0],
        }

        # Student registrations by month (last six months)
        registration_rows = connection.execute("""
            SELECT strftime('%Y-%m', created_at) AS month, COUNT(*) AS total
            FROM users
            WHERE created_at IS NOT NULL
              AND date(created_at) >= date('now', 'start of month', '-5 months')
            GROUP BY strftime('%Y-%m', created_at)
            ORDER BY month
        """).fetchall()
        registration_labels = [row["month"] for row in registration_rows]
        registration_values = [row["total"] for row in registration_rows]

        # Exchange requests grouped by status
        status_rows = connection.execute("""
            SELECT UPPER(status) AS status, COUNT(*) AS total
            FROM exchange_requests
            GROUP BY UPPER(status)
            ORDER BY status
        """).fetchall()
        status_labels = [row["status"] or "UNKNOWN" for row in status_rows]
        status_values = [row["total"] for row in status_rows]

        # Most popular skills based on student selections
        popular_skill_rows = connection.execute("""
            SELECT s.name, COUNT(*) AS total
            FROM user_skills us
            JOIN skills s ON s.id = us.skill_id
            GROUP BY s.id, s.name
            ORDER BY total DESC, s.name ASC
            LIMIT 8
        """).fetchall()
        popular_skill_labels = [row["name"] for row in popular_skill_rows]
        popular_skill_values = [row["total"] for row in popular_skill_rows]

        search_query = request.args.get("q", "").strip()
        student_filter = request.args.get("status", "all").strip().lower()
        if student_filter not in ("all", "active", "inactive"):
            student_filter = "all"

        student_sql = """
            SELECT id, name, email, department, level, created_at,
                   COALESCE(is_active, 1) AS is_active
            FROM users
            WHERE (name LIKE ? OR email LIKE ? OR department LIKE ?)
        """
        search_pattern = f"%{search_query}%"
        student_params = [search_pattern, search_pattern, search_pattern]
        if student_filter == "active":
            student_sql += " AND COALESCE(is_active, 1) = 1"
        elif student_filter == "inactive":
            student_sql += " AND COALESCE(is_active, 1) = 0"
        student_sql += " ORDER BY name COLLATE NOCASE ASC"
        recent_students = connection.execute(student_sql, student_params).fetchall()

        recent_requests = connection.execute("""
            SELECT er.id, er.teach_skill, er.learn_skill, er.status, er.created_at,
                   sender.name AS sender_name, receiver.name AS receiver_name
            FROM exchange_requests er
            JOIN users sender ON sender.id = er.sender_id
            JOIN users receiver ON receiver.id = er.receiver_id
            ORDER BY er.created_at DESC, er.id DESC
            LIMIT 10
        """).fetchall()

        return render_template(
            "admin.html",
            stats=stats,
            total_students=stats["total_users"],
            total_skills=stats["total_skills"],
            total_requests=stats["total_requests"],
            pending_requests=stats["pending_requests"],
            students=recent_students,
            recent_students=recent_students,
            recent_requests=recent_requests,
            search_query=search_query,
            student_filter=student_filter,
            registration_labels=registration_labels,
            registration_values=registration_values,
            status_labels=status_labels,
            status_values=status_values,
            popular_skill_labels=popular_skill_labels,
            popular_skill_values=popular_skill_values,
        )

    except Exception:
        app.logger.exception("Could not load admin dashboard")
        flash("Could not load the admin dashboard. Please try again.", "error")
        return redirect(url_for("dashboard"))

    finally:
        connection.close()



# ADMIN USER MANAGEMENT: VIEW A STUDENT'S DETAILS
@app.route("/admin/users/<int:student_id>")
def admin_user_detail(student_id):
    if not active_user_required():
        return redirect(url_for("login"))

    connection = get_db_connection()
    try:
        admin = connection.execute(
            "SELECT is_admin FROM users WHERE id = ?", (session["user_id"],)
        ).fetchone()
        if admin is None or int(admin["is_admin"]) != 1:
            flash("You do not have permission to manage students.", "error")
            return redirect(url_for("dashboard"))

        student = connection.execute("""
            SELECT id, name, email, department, level, bio, created_at,
                   COALESCE(is_active, 1) AS is_active, is_admin
            FROM users WHERE id = ?
        """, (student_id,)).fetchone()
        if student is None:
            flash("Student not found.", "error")
            return redirect(url_for("admin_dashboard"))

        skills = connection.execute("""
            SELECT s.name, us.skill_type
            FROM user_skills us JOIN skills s ON s.id = us.skill_id
            WHERE us.user_id = ? ORDER BY us.skill_type, s.name
        """, (student_id,)).fetchall()

        exchange_count = connection.execute("""
            SELECT COUNT(*) FROM exchange_requests
            WHERE sender_id = ? OR receiver_id = ?
        """, (student_id, student_id)).fetchone()[0]

        return render_template(
            "admin_user.html", student=student, skills=skills,
            exchange_count=exchange_count
        )
    except Exception:
        app.logger.exception("Could not load student details")
        flash("Could not load student details. Please try again.", "error")
        return redirect(url_for("admin_dashboard"))
    finally:
        connection.close()


# ADMIN USER MANAGEMENT: DEACTIVATE OR REACTIVATE A STUDENT ACCOUNT
@app.route("/admin/users/<int:student_id>/<action>", methods=["POST"])
def admin_toggle_user(student_id, action):
    if not active_user_required():
        return redirect(url_for("login"))

    if action not in ("deactivate", "reactivate"):
        flash("Invalid account action.", "error")
        return redirect(url_for("admin_dashboard"))

    connection = get_db_connection()
    try:
        admin = connection.execute(
            "SELECT is_admin FROM users WHERE id = ?",
            (session["user_id"],)
        ).fetchone()

        if admin is None or int(admin["is_admin"] or 0) != 1:
            flash("You do not have permission to manage students.", "error")
            return redirect(url_for("dashboard"))

        student = connection.execute(
            "SELECT id, is_admin FROM users WHERE id = ?",
            (student_id,)
        ).fetchone()

        if student is None:
            flash("Student not found.", "error")
            return redirect(url_for("admin_dashboard"))

        if int(student["is_admin"] or 0) == 1:
            flash("Admin accounts cannot be deactivated here.", "error")
            return redirect(url_for("admin_user_detail", student_id=student_id))

        active_value = 0 if action == "deactivate" else 1
        connection.execute(
            "UPDATE users SET is_active = ? WHERE id = ? AND COALESCE(is_admin, 0) = 0",
            (active_value, student_id)
        )
        connection.commit()
        flash(
            "Student account deactivated." if active_value == 0
            else "Student account reactivated.",
            "success"
        )
        return redirect(url_for("admin_user_detail", student_id=student_id))

    except Exception:
        connection.rollback()
        app.logger.exception("Could not update student account status")
        flash("Could not update the account. Please try again.", "error")
        return redirect(url_for("admin_dashboard"))

    finally:
        connection.close()



# =========================
# BASIC SUPPORT CHATBOT
# =========================

@app.route("/api/ai-support", methods=["POST"])
def ai_support():
    """Return a predefined support answer; no external AI API is used."""
    if "user_id" not in session:
        return {"error": "Please log in to use Support Chatbot."}, 401

    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip().lower()

    if not message:
        return {"error": "Please enter a question."}, 400
    if len(message) > 2000:
        return {"error": "Your question is too long. Please keep it under 2,000 characters."}, 400

    # Match common ways students may phrase the same support question.
    answer_groups = [
        (["hello", "hi", "hey", "good morning", "good afternoon", "good evening"],
         "Hello! Welcome to StudentSkillExchange. I can guide you with accounts, profiles, skills, assignments, matches and messages. What would you like help with?"),
        (["register", "sign up", "create account", "new account", "join"],
         "To create an account, select Get Started or Register, complete the required details, and submit the form. Then log in using your new account details. Use an email address you can access."),
        (["login", "log in", "sign in", "can't access", "cannot access", "password"],
         "To log in, open the Login page and enter the email and password you used when registering. If your details are rejected, check for typing mistakes and make sure you are using the correct account."),
        (["profile picture", "profile photo", "upload picture", "change picture", "change photo", "avatar"],
         "Open My Profile, choose the profile-picture upload control, select an image, and save your profile. If the new picture does not appear, refresh the page and check that the image was saved successfully."),
        (["edit profile", "update profile", "change department", "change level", "my profile"],
         "Open My Profile to review and update the profile information available to your account. Save your changes before leaving the page."),
        (["find matches", "matching", "matches", "skill partner", "exchange partner", "find partner"],
         "Open Find Matches to see students whose teaching and learning interests may complement yours. Review their skills and send an exchange request when you find a suitable partner."),
        (["my skills", "add skill", "choose skill", "teach", "learn skill", "skills page"],
         "Open My Skills. Choose the skills you can teach and the skills you want to learn, then save your selections. Keeping these details up to date helps the matching feature find suitable partners."),
        (["assignment", "post assignment", "upload assignment", "assignment help", "homework post"],
         "Open Assignments and use the post form to share your assignment title, course or subject, and a clear description. Add a deadline if needed, then publish it so other students can view it and offer help."),
        (["comment", "reply", "answer assignment", "respond to assignment", "solution"],
         "Open the assignment post you want to help with and use its response or comment section to share a useful explanation. Keep replies respectful and explain the steps so the student can learn."),
        (["message", "private message", "chat", "text someone", "send message"],
         "Open Messages to view your conversations. From an assignment response, the assignment owner can also use the private-message link beside a student's reply to contact that student."),
        (["request", "exchange request", "accept request", "decline request"],
         "Open Requests to review incoming and outgoing skill-exchange requests. You can accept or decline incoming requests from that page."),
        (["session", "schedule", "meeting", "availability", "available time"],
         "Use Availability to share times when you can meet. The Sessions page helps you review scheduled skill-exchange sessions."),
        (["notification", "notifications", "alert"],
         "Open Notifications to review updates about activity on your account. You can also use the notification controls to mark items as read."),
        (["history", "completed exchange", "review", "rating"],
         "Open History to review completed skill exchanges. Where available, you can leave a rating or review for your exchange partner."),
        (["admin", "administrator", "report a problem", "technical problem", "bug", "error"],
         "If you encounter a website problem, note the page you were using and the exact error message. Contact the site administrator or project support with those details. Do not share your password."),
        (["programming", "python", "html", "css", "javascript", "flask", "database", "sql"],
         "I can provide basic guidance about using the StudentSkillExchange website, but this support chatbot uses predefined answers and cannot solve new programming questions like a generative AI. Try asking a specific website-support question, or use your course materials and lecturer's guidance for programming help."),
        (["help", "what can you do", "options", "menu", "support"],
         "I can help with these StudentSkillExchange features:\n• Registration and login\n• Profiles and profile pictures\n• Skills and Find Matches\n• Assignment posts and replies\n• Private messages\n• Requests, availability and sessions\n• Notifications and exchange history\n\nType a question about any of these topics.")
    ]

    # Pick the most relevant matching group based on matching phrases.
    best_answer = None
    best_score = 0
    for phrases, answer in answer_groups:
        score = 0
        for phrase in phrases:
            if phrase in message:
                score = max(score, len(phrase.split()) + 1)
        if score > best_score:
            best_score = score
            best_answer = answer

    if not best_answer:
        best_answer = (
            "Sorry, I don't have a predefined answer for that question yet. "
            "Try asking about registration, login, profile pictures, skills, "
            "Find Matches, assignments, comments, private messages, requests, "
            "sessions or notifications. You can also contact the site administrator."
        )

    return {"reply": best_answer}


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
