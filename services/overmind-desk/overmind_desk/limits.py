"""Rate limits, in memory: a desk restart clears them, which is acceptable
for searches and refreshes. Restart limits are persisted (restarts.py)."""
import threading
import time


class Limits:
    def __init__(self, calls_per_hour: int, clock=time.monotonic):
        self.calls_per_hour = calls_per_hour
        self.clock = clock
        self._calls = []
        self._last = {}
        self._lock = threading.Lock()

    def call(self) -> bool:
        """Count one tool call against the hourly cap; False when over it."""
        now = self.clock()
        with self._lock:
            self._calls = [t for t in self._calls if now - t < 3600]
            if len(self._calls) >= self.calls_per_hour:
                return False
            self._calls.append(now)
            return True

    def once_per(self, key: str, seconds: float) -> float:
        """0 if allowed now (and records it), else seconds until it's allowed."""
        now = self.clock()
        with self._lock:
            last = self._last.get(key)
            if last is not None and now - last < seconds:
                return seconds - (now - last)
            self._last[key] = now
            return 0.0

    def forget(self, key: str):
        """Undo a once_per that led nowhere (the call failed), so a retry isn't refused."""
        with self._lock:
            self._last.pop(key, None)
