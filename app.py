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
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///mathquest.db"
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


if __name__ == "__main__":
    app.run(debug=True, port=5001)