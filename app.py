from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import (LoginManager, UserMixin, login_user, logout_user, login_required, current_user)
from werkzeug.security import check_password_hash
app = Flask(__name__)
app.config["SECRET_KEY"] = "change-this-later"
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///mathquest.db"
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
    topic = db.relationship("Topic")

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != "admin":
            flash("Admins only.")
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
                flash("This login is for administrators only.")
                return redirect(url_for("admin_login"))
            login_user(user)
            return redirect(url_for("dashboard"))
        flash("Wrong username or password.")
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


@app.route("/admin/lessons/add", methods=["GET", "POST"])
@admin_required
def add_lesson():
    if request.method == "POST":
        data, error = read_lesson_form()
        if error:
            flash(error)
        else:
            db.session.add(Lesson(**data))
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
        if error:
            flash(error)
        else:
            for key, value in data.items():
                setattr(lesson, key, value)
            db.session.commit()
            flash("Lesson updated.")
            return redirect(url_for("lessons"))
    return render_template("lesson_form.html", lesson=lesson,
                           topics=Topic.query.all())


@app.route("/admin/lessons/<int:lesson_id>/delete", methods=["POST"])
@admin_required
def delete_lesson(lesson_id):
    lesson = db.get_or_404(Lesson, lesson_id)
    db.session.delete(lesson)
    db.session.commit()
    flash("Lesson deleted.")
    return redirect(url_for("lessons"))


if __name__ == "__main__":
    app.run(debug=True, port=5001)
