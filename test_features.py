"""Automatic tests for the supervisor feedback features.
Run with:  python3 test_features.py
Uses its own test database and upload folder, so real data is never touched."""
import io
import os
import re
import tempfile
from datetime import timedelta

os.environ["DATABASE_URL"] = "sqlite:///test_features.db"

from werkzeug.security import generate_password_hash
from app import (app, db, User, Topic, Lesson, ActivityLog, QuizAttempt, utcnow,
                 record_quiz_result, build_results, make_reset_token,
                 user_from_reset_token, check_new_password)

app.config["UPLOAD_FOLDER"] = tempfile.mkdtemp()
app.config["TESTING"] = True


def fresh_database():
    assert "test_features" in str(db.engine.url), "Refusing to run on the real database"
    db.drop_all()
    db.create_all()
    db.session.add_all([
        User(username="admin", email="admin@test.com", role="admin",
             password_hash=generate_password_hash("admin123")),
        User(username="student1", email="s1@test.com", role="student",
             password_hash=generate_password_hash("student123")),
        Topic(name="Money"), Topic(name="Space"),
    ])
    db.session.commit()


def login(client, username="admin", password="admin123"):
    return client.post("/admin/login", data={"username": username, "password": password},
                       follow_redirects=True)


def lesson_form(**overrides):
    data = {"topic_id": "1", "title": "Adding money", "summary": "How to add ringgit and sen.",
            "content": "Lesson text", "video_url": ""}
    data.update(overrides)
    return data


with app.app_context():
    fresh_database()
    client = app.test_client()

    # ---- 1. login, eye button and styling are on the page -----------------
    page = client.get("/admin/login").get_data(as_text=True)
    assert 'data-toggle-password="password"' in page, "eye button missing on login page"
    assert "Forgot your password?" in page
    assert "Admin login" in login(client, "student1", "student123").get_data(as_text=True)
    r = login(client)
    assert "Hi, admin!" in r.get_data(as_text=True)

    # ---- 2. no caching, and Back to the login page logs you out ----------
    r = client.get("/admin")
    assert "no-store" in r.headers["Cache-Control"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    r = client.get("/admin/login")  # what pressing Back does
    assert "logged out for your safety" in r.get_data(as_text=True)
    assert client.get("/admin").status_code == 302, "still logged in after going back"

    # ---- 3. forgot / reset password --------------------------------------
    r = client.post("/forgot-password", data={"email": "ADMIN@test.com"})  # any capital letters
    link = re.search(r'href="(http[^"]*/reset-password/[^"]+)"', r.get_data(as_text=True))
    assert link, "demo mode should show the reset link"
    path = "/reset-password/" + link.group(1).split("/reset-password/")[1]

    r = client.post("/forgot-password", data={"email": "nobody@test.com"})
    assert "/reset-password/" not in r.get_data(as_text=True), "unknown email must not get a link"
    assert "reset link has been created" in r.get_data(as_text=True)

    assert 'data-toggle-password="confirm"' in client.get(path).get_data(as_text=True)
    assert "at least 8" in client.post(path, data={"password": "short", "confirm": "short"}).get_data(as_text=True)
    assert "do not match" in client.post(path, data={"password": "newpass123", "confirm": "different1"}).get_data(as_text=True)
    assert check_new_password("        ", "        ") is not None, "spaces only is not a password"

    r = client.post(path, data={"password": "newpass123", "confirm": "newpass123"}, follow_redirects=True)
    assert "password has been changed" in r.get_data(as_text=True)
    assert "Wrong username or password" in login(client, "admin", "admin123").get_data(as_text=True)
    assert "Hi, admin!" in login(client, "admin", "newpass123").get_data(as_text=True)
    client.get("/admin/logout")
    assert client.get(path).status_code == 302, "a reset link must only work once"
    assert ActivityLog.query.filter_by(action="Password reset").count() == 1
    assert user_from_reset_token("rubbish") is None

    admin = User.query.filter_by(username="admin").first()
    old_age = app.config["RESET_TOKEN_MAX_AGE"]
    app.config["RESET_TOKEN_MAX_AGE"] = -1
    assert user_from_reset_token(make_reset_token(admin)) is None, "expired link must fail"
    app.config["RESET_TOKEN_MAX_AGE"] = old_age
    assert user_from_reset_token(make_reset_token(admin)) is not None

    app.config["RESET_LINK_ON_SCREEN"] = False
    r = client.post("/forgot-password", data={"email": "admin@test.com"})
    assert "/reset-password/" not in r.get_data(as_text=True), "link must be hidden when demo mode is off"
    app.config["RESET_LINK_ON_SCREEN"] = True

    # ---- 4. lessons: summary, upload log, open in a tab, download --------
    login(client, "admin", "newpass123")
    r = client.post("/admin/lessons/add", data=lesson_form(summary=""), follow_redirects=True)
    assert "short summary" in r.get_data(as_text=True)
    r = client.post("/admin/lessons/add", data=lesson_form(summary="x" * 201), follow_redirects=True)
    assert "200 characters" in r.get_data(as_text=True)
    assert Lesson.query.count() == 0

    pdf = (io.BytesIO(b"%PDF-1.4 test"), "Adding money.pdf")
    r = client.post("/admin/lessons/add", data={**lesson_form(), "document": pdf},
                    content_type="multipart/form-data", follow_redirects=True)
    text = r.get_data(as_text=True)
    assert "Lesson added." in text and "How to add ringgit and sen." in text
    assert 'target="_blank"' in text and "download=1" in text, "needs Open and Download buttons"
    lesson = Lesson.query.first()
    assert lesson.created_at is not None and lesson.summary

    entry = ActivityLog.query.filter_by(action="Lesson added").first()
    assert entry and entry.username == "admin" and "Adding money" in entry.detail and "Adding_money.pdf" in entry.detail

    r = client.get(f"/lessons/{lesson.id}/document")
    assert r.status_code == 200 and r.headers["Content-Type"].startswith("application/pdf")
    assert "attachment" not in r.headers.get("Content-Disposition", ""), "PDF should open, not download"
    r = client.get(f"/lessons/{lesson.id}/document?download=1")
    assert "attachment" in r.headers["Content-Disposition"], "?download=1 should download"

    docx = (io.BytesIO(b"PK fake"), "Notes.docx")
    client.post("/admin/lessons/add", data={**lesson_form(title="Word lesson"), "document": docx},
                content_type="multipart/form-data")
    word = Lesson.query.filter_by(title="Word lesson").first()
    assert "attachment" in client.get(f"/lessons/{word.id}/document").headers["Content-Disposition"]
    assert "cannot open in the browser" in client.get("/admin/lessons").get_data(as_text=True)

    bad = (io.BytesIO(b"x"), "picture.png")
    r = client.post("/admin/lessons/add", data={**lesson_form(title="Bad"), "document": bad},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "Only PDF, Word" in r.get_data(as_text=True)

    r = client.post(f"/admin/lessons/{lesson.id}/edit", data=lesson_form(title="Adding money v2"),
                    follow_redirects=True)
    assert "Lesson updated." in r.get_data(as_text=True)
    assert ActivityLog.query.filter_by(action="Lesson edited").count() == 1

    stored = os.path.join(app.config["UPLOAD_FOLDER"], lesson.document_filename)
    assert os.path.exists(stored)
    client.post(f"/admin/lessons/{lesson.id}/delete")
    assert not os.path.exists(stored), "deleting a lesson must delete its file"
    assert ActivityLog.query.filter_by(action="Lesson deleted").count() == 1

    # ---- 5. activity log page --------------------------------------------
    page = client.get("/admin/activity").get_data(as_text=True)
    assert "Lesson added" in page and "Lesson deleted" in page and "Password reset" in page
    assert re.search(r"\d{2} \w{3} \d{4}, \d{2}:\d{2} (AM|PM)", page), "time should be readable"

    # ---- 6. results: split lists, averages, topic filter -----------------
    student = User.query.filter_by(username="student1").first()
    money, space = Topic.query.all()
    now = utcnow()
    scores = [30, 40, 50, 60, 70, 80, 90, 100, 20, 10, 100, 90, 80, 70, 60]  # oldest first
    for i, s in enumerate(scores):
        record_quiz_result(student.id, money.id if i % 3 else space.id, s,
                           attempted_at=now - timedelta(hours=len(scores) - i))
    all_scores = build_results(student.id, None, 5)
    assert all_scores["total"] == 15 and all_scores["best"] == 100
    assert [a.score for a in all_scores["top"]][:4] == [100, 100, 90, 90]
    assert len(all_scores["top"]) == 8 and len(all_scores["lowest"]) == 7  # 15 tries split 8 / 7
    assert [a.score for a in all_scores["lowest"]][:3] == [10, 20, 30]
    shown = [a.id for a in all_scores["top"]] + [a.id for a in all_scores["lowest"]]
    assert len(shown) == len(set(shown)) == 15, "a try must never be in both lists"
    assert all_scores["average"] == 80.0, all_scores["average"]   # newest 5: 100, 90, 80, 70, 60
    # newest 10: 100, 90, 80, 70, 60, 10, 20, 100, 90, 80 -> 700 / 10
    assert build_results(student.id, None, 10)["average"] == 70.0

    only_space = build_results(student.id, space.id, 5)
    assert only_space["total"] == 5 and only_space["best"] == 90
    assert [a.score for a in only_space["top"]] == [90, 80, 60]
    assert [a.score for a in only_space["lowest"]] == [10, 30]
    assert only_space["average"] == 54.0, only_space["average"]

    page = client.get("/admin/results").get_data(as_text=True)
    assert "Average of the last 5 tries" in page and "80.0" in page and "Top 8 scores" in page
    assert "Scores to beat" in page and "🥇" in page and "Passed" in page and "Keep going" in page
    page = client.get(f"/admin/results?student_id={student.id}&topic_id={space.id}&window=10").get_data(as_text=True)
    assert "Average of the last 5 tries" in page, "only 5 tries exist for this topic"
    assert "Only 5 tries so far" in page, "should explain why fewer than 10 tries were averaged"
    assert client.get("/admin/results?window=7").status_code == 200  # bad window falls back to 5
    assert client.get("/admin/results?student_id=9999&topic_id=9999").status_code == 200

    db.session.add(User(username="student2", email="s2@test.com", role="student",
                        password_hash=generate_password_hash("student123")))
    db.session.commit()
    student2 = User.query.filter_by(username="student2").first()
    assert "No quiz tries yet" in client.get(f"/admin/results?student_id={student2.id}").get_data(as_text=True)

    before = QuizAttempt.query.filter_by(user_id=student2.id).count()
    client.post("/admin/test-result", data={"user_id": student2.id, "action": "sample"})
    assert QuizAttempt.query.filter_by(user_id=student2.id).count() == before + 12

    # ---- 7. who may see what ---------------------------------------------
    client.get("/admin/logout")
    assert client.get("/admin/results").status_code == 302
    assert client.get("/admin/activity").status_code == 302
    assert client.get("/lessons/1/document").status_code == 302, "documents need a login"
    client = app.test_client()  # a fresh browser, now holding a student session
    from flask import g
    g.pop("_login_user", None)  # test only: our one long app context would keep the old user
    app.login_manager.session_protection = None  # test only: we build the session by hand
    with client.session_transaction() as session:
        session["_user_id"] = str(student.id)
        session["_fresh"] = True
    assert client.get("/admin/results").status_code == 302, "students must not see the results page"
    assert client.get("/admin/activity").status_code == 302
    assert client.get("/admin/lessons").status_code == 302
    r = client.get(f"/lessons/{word.id}/document")
    assert r.status_code == 200, (r.status_code, r.get_data(as_text=True)[:200])

    print("All feature tests passed.")