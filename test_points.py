import os
os.environ["DATABASE_URL"] = "sqlite:///test_points.db"

from app import (app, db, User, Topic, QuizAttempt, points_for_result,
                 record_quiz_result, total_points)

with app.app_context():
    assert "test_points" in str(db.engine.url), "Refusing to run on the real database"
    db.drop_all()
    db.create_all()

    user = User(username="tester", email="t@test.com", password_hash="x", role="student")
    topic = Topic(name="Test topic")
    db.session.add_all([user, topic])
    db.session.commit()

    assert points_for_result(0, 0) == 0
    assert points_for_result(60, 80) == 20
    assert points_for_result(80, 70) == 0

    earned = [record_quiz_result(user.id, topic.id, s) for s in [60, 80, 70, 90, 90]]
    assert earned == [60, 20, 0, 10, 0], earned
    assert total_points(user.id) == 90

    # every try is saved as its own row, even when it earns no points
    saved = [a.score for a in QuizAttempt.query.order_by(QuizAttempt.id).all()]
    assert saved == [60, 80, 70, 90, 90], saved

    try:
        record_quiz_result(user.id, topic.id, 110)
        raise AssertionError("A score of 110 should be rejected")
    except ValueError:
        pass
    assert QuizAttempt.query.count() == 5, "A rejected score must not be saved"

    print("All points tests passed.")