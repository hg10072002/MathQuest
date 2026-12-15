from functools import wraps
import os
import uuid
from flask import (Flask, render_template, request, redirect, url_for, flash,
                   send_from_directory, abort)
from flask_sqlalchemy import SQLAlchemy
from flask_login import (LoginManager, UserMixin, login_user, logout_user,
                         login_required, current_user)
from werkzeug.security import check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.config["SECRET_KEY"] = "change-this-later"
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///mathquest.db")
app.config["UPLOAD_FOLDER"] = os.path.join(app.root_path, "uploads")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
ALLOWED_EXTENSIONS = {"pdf", "doc", "docx", "ppt", "pptx", "txt"}

db = SQLAlchemy(app)

login_manager = LoginManager(app)
login_manager.login_view = "admin_login"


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
    content = db.Column(db.Text, nullable=False)
    video_url = db.Column(db.String(255))
    document_filename = db.Column(db.String(255))  # name stored on disk
    document_original = db.Column(db.String(255))  # name shown to the user
    topic = db.relationship("Topic")

class TopicProgress(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    topic_id = db.Column(db.Integer, db.ForeignKey("topic.id"), nullable=False)
    best_score = db.Column(db.Integer, nullable=False, default=0)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    topic = db.relationship("Topic")
    __table_args__ = (db.UniqueConstraint("user_id", "topic_id"),)    


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


@app.after_request
def no_cache(response):
    # Stops the browser showing old pages from its cache (e.g. after pressing Back)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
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

def points_for_result(previous_best, new_score):
    """Points are only earned for improving on the best score so far."""
    return max(0, new_score - previous_best)


def record_quiz_result(user_id, topic_id, score):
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
    db.session.commit()
    return earned


def total_points(user_id):
    """Each improvement adds points, so the total equals the sum of the best scores."""
    rows = TopicProgress.query.filter_by(user_id=user_id).all()
    return sum(row.best_score for row in rows)


@app.route("/")
def home():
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
    return render_template("login.html")


@app.route("/admin/logout")
def admin_logout():
    logout_user()
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def dashboard():
    return render_template("dashboard.html")


@app.route("/admin/lessons")
@admin_required
def lessons():
    topic_id = request.args.get("topic_id", type=int)
    query = Lesson.query
    if topic_id:
        query = query.filter_by(topic_id=topic_id)
    return render_template("lessons.html", lessons=query.all(),
                           topics=Topic.query.all(), selected=topic_id)


def read_lesson_form():
    """Reads the form and returns (data, error)."""
    title = request.form.get("title", "").strip()
    content = request.form.get("content", "").strip()
    video_url = request.form.get("video_url", "").strip()
    topic_id = request.form.get("topic_id", type=int)
    if not title:
        return None, "Title cannot be empty."
    if not content:
        return None, "Content cannot be empty."
    if not topic_id or not db.session.get(Topic, topic_id):
        return None, "Please choose a topic."
    return {"title": title, "content": content,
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
            db.session.add(Lesson(**data, document_filename=stored,
                                  document_original=original))
            db.session.commit()
            flash("Lesson added.")
            return redirect(url_for("lessons"))
    return render_template("lesson_form.html", lesson=None,
                           topics=Topic.query.all())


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
            if stored:
                delete_document(lesson.document_filename)  # replace the old file
                lesson.document_filename = stored
                lesson.document_original = original
            db.session.commit()
            flash("Lesson updated.")
            return redirect(url_for("lessons"))
    return render_template("lesson_form.html", lesson=lesson,
                           topics=Topic.query.all())


@app.route("/admin/lessons/<int:lesson_id>/delete", methods=["POST"])
@admin_required
def delete_lesson(lesson_id):
    lesson = db.get_or_404(Lesson, lesson_id)
    delete_document(lesson.document_filename)
    db.session.delete(lesson)
    db.session.commit()
    flash("Lesson deleted.")
    return redirect(url_for("lessons"))


@app.route("/admin/lessons/<int:lesson_id>/document")
@admin_required
def lesson_document(lesson_id):
    lesson = db.get_or_404(Lesson, lesson_id)
    if not lesson.document_filename:
        abort(404)
    return send_from_directory(app.config["UPLOAD_FOLDER"], lesson.document_filename,
                               as_attachment=True,
                               download_name=lesson.document_original)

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
        student = db.session.get(User, user_id) if user_id else None
        if not student or student.role != "student":
            flash("Please choose a student.", "error")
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