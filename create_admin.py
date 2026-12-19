import argparse
import getpass
import re
import sqlite3
import sys
from hmac import compare_digest

from werkzeug.security import generate_password_hash

from database import (
    get_pending_mysql_sync_count,
    insert_admin,
    sync_pending_to_mysql,
)


def main():
    parser = argparse.ArgumentParser(
        description="Create an admin account for the Alphonce Metely marketplace."
    )
    parser.add_argument("username", help="Admin username (3-50 letters, numbers, . _ or -).")
    args = parser.parse_args()
    username = args.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,50}", username):
        parser.error("Username must be 3-50 characters: letters, numbers, dot, underscore or hyphen.")

    password = getpass.getpass("Admin password (at least 12 characters): ")
    confirmation = getpass.getpass("Confirm admin password: ")
    if len(password) < 12:
        parser.error("Password must contain at least 12 characters.")
    if not compare_digest(password, confirmation):
        parser.error("The passwords do not match.")

    try:
        insert_admin(username, generate_password_hash(password))
    except sqlite3.IntegrityError:
        print("That admin username already exists.", file=sys.stderr)
        return 1

    sync_pending_to_mysql()
    pending_count = get_pending_mysql_sync_count()
    if pending_count:
        print(
            f"Admin account '{username}' created in SQLite. "
            f"{pending_count} change(s) are queued for MySQL sync."
        )
    else:
        print(f"Admin account '{username}' created and mirrored to MySQL.")
    print("Sign in at /admin/login.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
