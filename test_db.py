import os
import pymysql
from dotenv import load_dotenv

load_dotenv()

try:
    connection = pymysql.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME")
    )

    print("SUCCESS: Python connected to MariaDB!")

    with connection.cursor() as cursor:
        cursor.execute("SELECT VERSION()")
        print("MariaDB version:", cursor.fetchone()[0])

    connection.close()

except Exception as error:
    print("DATABASE CONNECTION FAILED:", error)
