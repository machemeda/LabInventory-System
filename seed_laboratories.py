from app import app
from database import db
from models import Laboratory

laboratories = [
    "Electronics Laboratory",
    "Electrical Machines Laboratory",
    "Power Systems Laboratory",
    "Control Systems Laboratory",
    "Communication Engineering Laboratory",
    "Computer Hardware Laboratory",
    "Embedded Systems and IoT Laboratory",
    "Digital Electronics Laboratory"
]

with app.app_context():
    for name in laboratories:
        existing = Laboratory.query.filter_by(name=name).first()

        if not existing:
            db.session.add(Laboratory(name=name))

    db.session.commit()

    print("Eight laboratories registered successfully!")
