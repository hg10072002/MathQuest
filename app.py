from datetime import datetime, timedelta, timezone
from functools import wraps
import os
import random
import uuid
from flask import (Flask, render_template, request, redirect, url_for, flash,
                   send_from_directory, abort)
from flask_sqlalchemy import SQLAlchemy
from flask_login import (LoginManager, UserMixin, login_user, logout_user,
                         login_required, current_user)
from itsdangerous import URLSafeTimedSerializer, BadSignature
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-later")
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///mathquest.db")
app.config["UPLOAD_FOLDER"] = os.path.join(app.root_path, "uploads")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB
# Password reset. There is no email server yet, so in demo mode the reset link
# is shown on the page. Before real use: set this to False and email the link.
app.config["RESET_LINK_ON_SCREEN"] = True
app.config["RESET_TOKEN_MAX_AGE"] = 30 * 60  # reset links last 30 minutes
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

ALLOWED_EXTENSIONS = {"pdf", "doc", "docx", "ppt", "pptx", "txt"}
DOCUMENT_TYPES_IN_BROWSER = {"pdf", "txt"}  # these can open in a new tab
MIN_PASSWORD_LENGTH = 8
PASS_MARK = 70
MALAYSIA_TZ = timezone(timedelta(hours=8))  # Malaysia has no daylight saving

db = SQLAlchemy(app)

login_manager = LoginManager(app)
login_manager.login_view = "admin_login"


def utcnow():
    """Current time in UTC without a timezone tag, the way we store it."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@app.template_filter("local_time")
def local_time(value):
    """Show a stored UTC time as Malaysia time."""
    if value is None:
        return "-"
    return value.replace(tzinfo=timezone.utc).astimezone(MALAYSIA_TZ).strftime("%d %b %Y, %I:%M %p")


@app.context_processor
def inject_constants():
    return {"PASS_MARK": PASS_MARK, "MIN_PASSWORD_LENGTH": MIN_PASSWORD_LENGTH}


# ---------------------------------------------------------------- models ---

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(10), nullable=False, default="student")


class Topic(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)


class Lesson(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topic.id"), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    summary = db.Column(db.String(200))  # short "what is this lesson about"
    content = db.Column(db.Text, nullable=False)
    video_url = db.Column(db.String(255))
    document_filename = db.Column(db.String(255))  # name stored on disk
    document_original = db.Column(db.String(255))  # name shown to the user
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)
    topic = db.relationship("Topic")

    @property
    def can_preview(self):
        """True if the document can open inside a browser tab (PDF or text)."""
        if not self.document_filename:
            return False
        return self.document_filename.rsplit(".", 1)[-1].lower() in DOCUMENT_TYPES_IN_BROWSER


class TopicProgress(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    topic_id = db.Column(db.Integer, db.ForeignKey("topic.id"), nullable=False)
    best_score = db.Column(db.Integer, nullable=False, default=0)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    topic = db.relationship("Topic")
    __table_args__ = (db.UniqueConstraint("user_id", "topic_id"),)


class QuizAttempt(db.Model):
    """One row for every quiz try, so we can show history and averages."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    topic_id = db.Column(db.Integer, db.ForeignKey("topic.id"), nullable=False)
    score = db.Column(db.Integer, nullable=False)
    attempted_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    topic = db.relationship("Topic")
    __table_args__ = (db.Index("ix_attempt_user_topic", "user_id", "topic_id"),)


class ActivityLog(db.Model):
    """Who did what, and when. Shown on the Activity log page."""
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    username = db.Column(db.String(50), nullable=False)  # copied, so the log survives deleted users
    action = db.Column(db.String(40), nullable=False)
    detail = db.Column(db.String(255), nullable=False, default="")


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def log_activity(action, detail="", user=None):
    """Adds a log entry. The caller commits, so it saves together with the change."""
    if user is None and current_user.is_authenticated:
        user = current_user
    db.session.add(ActivityLog(
        user_id=user.id if user else None,
        username=user.username if user else "unknown",
        action=action,
        detail=detail[:255]))


# --------------------------------------------------------- request hooks ---

@app.after_request
def add_security_headers(response):
    # Stops the browser showing old pages from its cache (e.g. after pressing Back)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    # Stops the browser guessing a file's type, so an upload cannot pretend to be a web page
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.errorhandler(413)
def file_too_large(e):
    flash("File is too large (maximum 5 MB).", "error")
    return redirect(url_for("lessons"))


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != "admin":
            flash("Admins only.", "error")
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return wrapper


# ------------------------------------------------- points and quiz results ---

def points_for_result(previous_best, new_score):
    """Points are only earned for improving on the best score so far."""
    return max(0, new_score - previous_best)


def record_quiz_result(user_id, topic_id, score, attempted_at=None):
    """Called after every quiz attempt. Returns the points earned."""
    if score < 0 or score > 100:
        raise ValueError("Score must be between 0 and 100.")
    progress = TopicProgress.query.filter_by(user_id=user_id, topic_id=topic_id).first()
    if progress is None:
        progress = TopicProgress(user_id=user_id, topic_id=topic_id,
                                 best_score=0, attempts=0)
        db.session.add(progress)
    earned = points_for_result(progress.best_score, score)
    progress.attempts += 1
    if score > progress.best_score:
        progress.best_score = score
    db.session.add(QuizAttempt(user_id=user_id, topic_id=topic_id, score=score,
                               attempted_at=attempted_at or utcnow()))
    db.session.commit()
    return earned


def total_points(user_id):
    """Each improvement adds points, so the total equals the sum of the best scores."""
    rows = TopicProgress.query.filter_by(user_id=user_id).all()
    return sum(row.best_score for row in rows)


def build_results(user_id, topic_id=None, window=5):
    """Everything the results page shows for one student (and optionally one topic)."""
    query = QuizAttempt.query.filter_by(user_id=user_id)
    if topic_id:
        query = query.filter_by(topic_id=topic_id)
    newest_first = query.order_by(QuizAttempt.attempted_at.desc(),
                                  QuizAttempt.id.desc()).all()
    recent = newest_first[:window]
    # Split the tries into a better half and a lower half, so no try appears
    # in both lists. With an odd number, the extra try goes to the better half.
    # sorted() keeps the newest-first order for equal scores.
    best_first = sorted(newest_first, key=lambda a: -a.score)
    lower_count = len(best_first) // 2
    better_half = best_first[:len(best_first) - lower_count]
    lower_half = best_first[len(best_first) - lower_count:]
    top = better_half[:10]
    lowest = sorted(lower_half, key=lambda a: a.score)[:10]
    return {
        "total": len(newest_first),
        "best": max((a.score for a in newest_first), default=None),
        "average": round(sum(a.score for a in recent) / len(recent), 1) if recent else None,
        "average_count": len(recent),
        "window": window,
        "top": top,
        "lowest": lowest,
    }


def add_sample_attempts(user_id, count=12):
    """Developer tool: makes demo data spread over the last few days."""
    topics = Topic.query.all()
    now = utcnow()
    for i in range(count):
        record_quiz_result(user_id, random.choice(topics).id,
                           random.choice(range(30, 101, 10)),
                           attempted_at=now - timedelta(hours=(count - i) * 5))


# ------------------------------------------------------ password reset ---

def reset_serializer():
    return URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="password-reset")


def make_reset_token(user):
    # The end of the current password hash is inside the token. After the
    # password changes, the hash changes, so the old link stops working.
    return reset_serializer().dumps({"id": user.id, "h": user.password_hash[-12:]})


def user_from_reset_token(token):
    try:
        data = reset_serializer().loads(token, max_age=app.config["RESET_TOKEN_MAX_AGE"])
    except BadSignature:  # also covers expired links
        return None
    user = db.session.get(User, data.get("id"))
    if user is None or user.password_hash[-12:] != data.get("h"):
        return None
    return user


def check_new_password(password, confirm):
    """Returns an error message, or None if the new password is fine."""
    if len(password) < MIN_PASSWORD_LENGTH or not password.strip():
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if password != confirm:
        return "The two passwords do not match."
    return None


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    submitted = False
    reset_link = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not email:
            flash("Please type your email address.", "error")
        else:
            submitted = True
            user = User.query.filter(db.func.lower(User.email) == email).first()
            if user:
                link = url_for("reset_password", token=make_reset_token(user), _external=True)
                print(f"[DEMO] Password reset link for {user.username}: {link}")
                if app.config["RESET_LINK_ON_SCREEN"]:
                    reset_link = link
    return render_template("forgot_password.html", submitted=submitted,
                           reset_link=reset_link)


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = user_from_reset_token(token)
    if user is None:
        flash("This reset link is not valid or has run out. Please ask for a new one.", "error")
        return redirect(url_for("forgot_password"))
    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        error = check_new_password(password, confirm)
        if error:
            flash(error, "error")
        else:
            user.password_hash = generate_password_hash(password)
            log_activity("Password reset", f"Password changed for {user.username}", user=user)
            db.session.commit()
            flash("Your password has been changed. Please log in.")
            return redirect(url_for("admin_login"))
    return render_template("reset_password.html", token=token, username=user.username)


# ------------------------------------------------------- login / logout ---

@app.route("/")
def home():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    return redirect(url_for("admin_login"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password):
            if user.role != "admin":
                flash("This login is for administrators only.", "error")
                return redirect(url_for("admin_login"))
            login_user(user)
            return redirect(url_for("dashboard"))
        flash("Wrong username or password.", "error")
        return redirect(url_for("admin_login"))
    elif current_user.is_authenticated:
        # Someone pressed Back from the dashboard: log them out for safety
        logout_user()
        flash("You went back to the login page, so you were logged out for your safety.")
    return render_template("login.html")


@app.route("/admin/logout")
def admin_logout():
    logout_user()
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def dashboard():
    stats = {"lessons": Lesson.query.count(),
             "students": User.query.filter_by(role="student").count(),
             "attempts": QuizAttempt.query.count()}
    return render_template("dashboard.html", stats=stats)


# ---------------------------------------------------------------- lessons ---

@app.route("/admin/lessons")
@admin_required
def lessons():
    topic_id = request.args.get("topic_id", type=int)
    query = Lesson.query
    if topic_id:
        query = query.filter_by(topic_id=topic_id)
    return render_template("lessons.html", lessons=query.order_by(Lesson.id).all(),
                           topics=Topic.query.all(), selected=topic_id)


def read_lesson_form():
    """Reads the form and returns (data, error)."""
    title = request.form.get("title", "").strip()
    summary = request.form.get("summary", "").strip()
    content = request.form.get("content", "").strip()
    video_url = request.form.get("video_url", "").strip()
    topic_id = request.form.get("topic_id", type=int)
    if not title:
        return None, "Title cannot be empty."
    if not summary:
        return None, "Please write a short summary of the lesson."
    if len(summary) > 200:
        return None, "The summary must be 200 characters or fewer."
    if not content:
        return None, "Content cannot be empty."
    if not topic_id or not db.session.get(Topic, topic_id):
        return None, "Please choose a topic."
    return {"title": title, "summary": summary, "content": content,
            "video_url": video_url, "topic_id": topic_id}, None


def save_document(file):
    """Saves an uploaded file. Returns (stored_name, original_name, error)."""
    if not file or file.filename == "":
        return None, None, None  # no file chosen, which is fine
    original = secure_filename(file.filename)
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in ALLOWED_EXTENSIONS:
        return None, None, "Only PDF, Word, PowerPoint or text files are allowed."
    stored = uuid.uuid4().hex + "." + ext
    file.save(os.path.join(app.config["UPLOAD_FOLDER"], stored))
    return stored, original, None


def delete_document(stored_name):
    if stored_name:
        path = os.path.join(app.config["UPLOAD_FOLDER"], stored_name)
        if os.path.exists(path):
            os.remove(path)


@app.route("/admin/lessons/add", methods=["GET", "POST"])
@admin_required
def add_lesson():
    if request.method == "POST":
        data, error = read_lesson_form()
        stored = original = None
        if not error:
            stored, original, error = save_document(request.files.get("document"))
        if error:
            flash(error, "error")
        else:
            lesson = Lesson(**data, document_filename=stored, document_original=original)
            db.session.add(lesson)
            detail = f'"{lesson.title}" in {db.session.get(Topic, lesson.topic_id).name}'
            if original:
                detail += f" (file: {original})"
            log_activity("Lesson added", detail)
            db.session.commit()
            flash("Lesson added.")
            return redirect(url_for("lessons"))
    return render_template("lesson_form.html", lesson=None, topics=Topic.query.all())


@app.route("/admin/lessons/<int:lesson_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_lesson(lesson_id):
    lesson = db.get_or_404(Lesson, lesson_id)
    if request.method == "POST":
        data, error = read_lesson_form()
        stored = original = None
        if not error:
            stored, original, error = save_document(request.files.get("document"))
        if error:
            flash(error, "error")
        else:
            for key, value in data.items():
                setattr(lesson, key, value)
            detail = f'"{lesson.title}"'
            if stored:
                delete_document(lesson.document_filename)  # replace the old file
                lesson.document_filename = stored
                lesson.document_original = original
                detail += f" (new file: {original})"
            log_activity("Lesson edited", detail)
            db.session.commit()
            flash("Lesson updated.")
            return redirect(url_for("lessons"))
    return render_template("lesson_form.html", lesson=lesson, topics=Topic.query.all())


@app.route("/admin/lessons/<int:lesson_id>/delete", methods=["POST"])
@admin_required
def delete_lesson(lesson_id):
    lesson = db.get_or_404(Lesson, lesson_id)
    log_activity("Lesson deleted", f'"{lesson.title}"')
    delete_document(lesson.document_filename)
    db.session.delete(lesson)
    db.session.commit()
    flash("Lesson deleted.")
    return redirect(url_for("lessons"))


@app.route("/lessons/<int:lesson_id>/document")
@login_required
def lesson_document(lesson_id):
    """Opens PDF and text files in the browser. ?download=1 forces a download."""
    lesson = db.get_or_404(Lesson, lesson_id)
    if not lesson.document_filename:
        abort(404)
    as_download = request.args.get("download") == "1" or not lesson.can_preview
    return send_from_directory(app.config["UPLOAD_FOLDER"], lesson.document_filename,
                               as_attachment=as_download,
                               download_name=lesson.document_original)


# ------------------------------------------- results, activity, dev tools ---

@app.route("/admin/results")
@admin_required
def results():
    students = User.query.filter_by(role="student").order_by(User.username).all()
    topics = Topic.query.all()
    student = None
    student_id = request.args.get("student_id", type=int)
    if student_id:
        candidate = db.session.get(User, student_id)
        if candidate and candidate.role == "student":
            student = candidate
    if student is None and students:
        student = students[0]
    topic = None
    topic_id = request.args.get("topic_id", type=int)
    if topic_id:
        topic = db.session.get(Topic, topic_id)
    window = request.args.get("window", 5, type=int)
    if window not in (5, 10):
        window = 5
    data = build_results(student.id, topic.id if topic else None, window) if student else None
    return render_template("results.html", students=students, topics=topics,
                           student=student, topic=topic, window=window, data=data)


@app.route("/admin/activity")
@admin_required
def activity_log():
    entries = (ActivityLog.query
               .order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc())
               .limit(200).all())
    return render_template("activity.html", entries=entries)


@app.route("/admin/test-result", methods=["GET", "POST"])
@admin_required
def test_result():
    students = User.query.filter_by(role="student").all()
    topics = Topic.query.all()
    selected = None
    if request.method == "POST":
        user_id = request.form.get("user_id", type=int)
        topic_id = request.form.get("topic_id", type=int)
        score = request.form.get("score", type=int)
        action = request.form.get("action", "submit")
        student = db.session.get(User, user_id) if user_id else None
        if not student or student.role != "student":
            flash("Please choose a student.", "error")
        elif action == "sample":
            add_sample_attempts(student.id)
            selected = student
            flash("Added 12 sample quiz tries. Open the Results page to see them.")
        elif not topic_id or not db.session.get(Topic, topic_id):
            flash("Please choose a topic.", "error")
        elif score is None or score < 0 or score > 100 or score % 10 != 0:
            flash("Score must be 0 to 100 in steps of 10.", "error")
        else:
            earned = record_quiz_result(student.id, topic_id, score)
            selected = student
            flash(f"Earned {earned} points. Total points: {total_points(student.id)}.")
    rows = []
    total = 0
    if selected:
        rows = TopicProgress.query.filter_by(user_id=selected.id).all()
        total = total_points(selected.id)
    return render_template("test_result.html", students=students, topics=topics,
                           selected=selected, rows=rows, total=total)


if __name__ == "__main__":
    app.run(debug=True, port=5001)