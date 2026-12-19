import logging

from database import get_pending_mysql_sync_count, sync_pending_to_mysql


def main():
    logging.basicConfig(level=logging.INFO)
    synced = sync_pending_to_mysql()
    pending = get_pending_mysql_sync_count()
    print(f"Synchronized {synced} change(s); {pending} change(s) remain queued.")
    return 0 if pending == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
