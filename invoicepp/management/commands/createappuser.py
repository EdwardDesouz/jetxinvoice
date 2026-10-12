"""Create the first (or any) user in the manageuser table.

Run:  python manage.py createappuser
"""
from getpass import getpass

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, IntegrityError


class Command(BaseCommand):
    help = "Create a user in the manageuser table (asks for the password safely)."

    def handle(self, *args, **options):
        username = input("Username: ").strip()
        department = input("Department: ").strip().upper()
        admin = input("Admin (can manage users)? [y/N]: ").strip().lower() == "y"
        password = getpass("Password: ")
        again = getpass("Password (again): ")

        if len(username) < 3 or not department:
            raise CommandError("Username (3+ characters) and department are required.")
        if len(password) < 6:
            raise CommandError("Password must be at least 6 characters.")
        if password != again:
            raise CommandError("Passwords do not match.")

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO manageuser (username, password, department, is_admin) "
                    "VALUES (%s, %s, %s, %s)",
                    [username, make_password(password), department, 1 if admin else 0],
                )
        except IntegrityError:
            raise CommandError("That username already exists.")

        self.stdout.write(self.style.SUCCESS(f"User '{username}' created."))