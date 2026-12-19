from sqlalchemy import inspect, text
from werkzeug.security import generate_password_hash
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

# Columns added after the first version of the database was made.
# db.create_all() makes new tables but never adds columns to old tables,
# so we add them here without deleting any data.
NEW_COLUMNS = {
    "lesson": {
        "summary": "VARCHAR(200)",
        "created_at": "DATETIME",
        "updated_at": "DATETIME",
    },
}


def add_missing_columns():
    inspector = inspect(db.engine)
    for table, columns in NEW_COLUMNS.items():
        if not inspector.has_table(table):
            continue
        existing = {c["name"] for c in inspector.get_columns(table)}
        for name, column_type in columns.items():
            if name not in existing:
                db.session.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {column_type}"))
                print(f"Added column {table}.{name}")
    db.session.commit()


with app.app_context():
    db.create_all()
    add_missing_columns()
    if not User.query.filter_by(username="admin").first():
        db.session.add(User(username="admin", email="admin@test.com",
                            password_hash=generate_password_hash("admin123"),
                            role="admin"))
    if not User.query.filter_by(username="student1").first():
        db.session.add(User(username="student1", email="s1@test.com",
                            password_hash=generate_password_hash("student123"),
                            role="student"))
    if Topic.query.count() == 0:
        for name in TOPICS:
            db.session.add(Topic(name=name))
    db.session.commit()
    print("Seeded.")