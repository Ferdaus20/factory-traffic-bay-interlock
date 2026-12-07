from django.apps import AppConfig


class TrafficConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "traffic"

    def ready(self):
        # Do NOT touch the database in ready(): migrations may not have
        # run yet, and Django warns against DB access during app
        # initialisation. Junction A is seeded lazily on the first
        # request (tick_all() calls ensure_seed_junction()).
        # WAL mode is set here (persistent per database file) so readers
        # do not block the writer.
        try:
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute("PRAGMA journal_mode=WAL;")
        except Exception:
            pass
        # NOTE: the 1s background ticker (traffic/ticker.py) is intentionally
        # NOT started. During testing it deadlocked with request threads:
        # it took the per-junction lock while a request thread held a DB
        # transaction and vice versa, and SQLite's single-writer lock
        # never cleared. The state machine does not need it — every
        # junction read already calls tick_all(), and the frontend polls
        # every 2s, so phases advance on every poll. Re-enable the ticker
        # only on PostgreSQL/MySQL, where row locking works properly.
