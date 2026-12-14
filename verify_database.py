from app import app
from database import db
from models import Laboratory
from sqlalchemy import inspect

with app.app_context():
    inspector = inspect(db.engine)

    print("\nDATABASE TABLES:")
    for table in inspector.get_table_names():
        print("-", table)

    print("\nREGISTERED LABORATORIES:")
    laboratories = Laboratory.query.order_by(Laboratory.id).all()

    for lab in laboratories:
        print(f"{lab.id}. {lab.name}")

    print("\nTotal laboratories:", len(laboratories))
