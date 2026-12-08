"""Keep a job lease alive while slow work runs (ADR-104).

`Heartbeat` calls `renew(connection)` every third of the lease from a background thread and stops at a ceiling, on
the first failed renewal, or when the block ends. Callers must not use the connection inside the block: the thread
uses it, and a transaction opened by the caller at the same time would swallow the renewal.
"""

import threading
import time


class Heartbeat:
    def __init__(self, connection, renew, *, lease_seconds: float, ceiling: float):
        self._connection, self._renew = connection, renew
        self._interval = lease_seconds / 3
        self._deadline = time.monotonic() + ceiling
        self._stop = threading.Event()
        self.lost = False
        self.renewals = 0
        self._thread = threading.Thread(target=self._run, name='lease-heartbeat', daemon=True)

    def _run(self):
        while not self._stop.wait(self._interval):
            if time.monotonic() >= self._deadline:
                return
            try:
                if not self._renew(self._connection):
                    self.lost = True
                    return
                self.renewals += 1
            except Exception:  # noqa: BLE001 - a broken renewal must never crash the work; the lease simply lapses
                self.lost = True
                return

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join()
        return False
