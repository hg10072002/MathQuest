from werkzeug.security import generate_password_hash, check_password_hash
from app import app, db, User, Topic

TOPICS = [
    "Whole Numbers and Basic Operations",
    "Fractions, Decimals and Percentages",
    "Money",
    "Time and Measurement",
    "Space",
    "Coordinates, Ratio and Proportion",
    "Data Handling",
    "Probability",
]
with app.app_context():
    db.create_all()
    if not User.query.filter_by(username="admin").first():
        db.session.add(User(username="admin", email="admin@test.com", password_hash=generate_password_hash("admin123"), role="admin"))

    if not User.query.filter_by(username="student1").first():
        db.session.add(User(username="student1", email= "s1@test.com", password_hash=generate_password_hash("student123"), role="student"))
    if Topic.query.count() == 0:
        for name in TOPICS:
            db.session.add(Topic(name=name))
    db.session.commit()
    print("Seeded.")        
