"""Background ticker: advances the state machine once a second.

This is the ONLY background thread, and it never sleeps inside a request —
it sleeps in its own thread between ticks, then calls the same
``tick_all()`` that read requests also call. If the thread is not running
(for example under a test runner), state still advances because every
junction read calls ``tick_all()`` first.
"""

import threading
import time

_started = False
_guard = threading.Lock()


def start_ticker():
    global _started
    with _guard:
        if _started:
            return
        _started = True
        thread = threading.Thread(target=_loop, name="junction-ticker", daemon=True)
        thread.start()


def _loop():
    from .services import tick_all

    while True:
        try:
            tick_all()
        except Exception as exc:
            # The ticker must never die because of one bad tick; the next
            # tick (or the next read request) retries. A missing table
            # (migrations not run yet / test database being built) is
            # expected and silent; anything else is logged once per tick.
            from django.db import OperationalError

            if not isinstance(exc, OperationalError):
                import traceback

                traceback.print_exc()
        time.sleep(1)
