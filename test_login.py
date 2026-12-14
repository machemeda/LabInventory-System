from app import app
from models import User
from werkzeug.security import check_password_hash
from getpass import getpass

with app.app_context():

    username = input("Enter your database username: ").strip()
    password = getpass("Enter your password: ")

    user = User.query.filter_by(username=username).first()

    if user is None:
        print("RESULT: USER NOT FOUND")

    else:
        print("User found:", user.username)
        print("Role:", user.role)

        if check_password_hash(user.password_hash, password):
            print("RESULT: PASSWORD IS CORRECT")
        else:
            print("RESULT: PASSWORD DOES NOT MATCH")
