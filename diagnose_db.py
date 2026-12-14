from pathlib import Path
import os
import pymysql
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

env_path = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=env_path, override=True)

username = os.getenv("DB_USER")
password = os.getenv("DB_PASSWORD")
host = os.getenv("DB_HOST")
port = int(os.getenv("DB_PORT", "3306"))
database = os.getenv("DB_NAME")

print("Configuration check:")
print("Username:", username)
print("Host:", host)
print("Database:", database)
print("Password loaded:", bool(password))
print("\nTesting direct PyMySQL connection...")

try:
    connection = pymysql.connect(
        host=host,
        port=port,
        user=username,
        password=password,
        database=database
    )
    print("PyMySQL: SUCCESS")
    connection.close()
except Exception as error:
    print("PyMySQL: FAILED:", error)

print("\nTesting SQLAlchemy connection...")

try:
    db_url = URL.create(
        drivername="mysql+pymysql",
        username=username,
        password=password,
        host=host,
        port=port,
        database=database
    )

    engine = create_engine(db_url)

    with engine.connect() as connection:
        version = connection.execute(text("SELECT VERSION()")).scalar()
        print("SQLAlchemy: SUCCESS")
        print("MariaDB version:", version)

    engine.dispose()

except Exception as error:
    print("SQLAlchemy: FAILED:", error)
