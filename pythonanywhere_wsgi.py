import os
import sys

PROJECT_DIR = "/home/USERNAME/alphonce_metely_marketplace"

if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

os.chdir(PROJECT_DIR)

from app import app as application

from database import initialize_sqlite_database

initialize_sqlite_database()
