"""Restart history, persisted in the state directory so the limits survive a
desk restart: one JSON object per line, {"service", "time" (epoch)}.

Rules (design note, "Restarts"): at most one restart per service per hour,
two a day overall, and a service already restarted today that is broken
again is escalated instead of restarted. "Today" is the host's local day."""
import json
import os
import threading
import time
from pathlib import Path

PER_SERVICE_S = 3600
PER_DAY = 2


class RestartLog:
    def __init__(self, state_dir: str, clock=time.time):
        self.path = Path(state_dir) / "restarts.jsonl"
        self.clock = clock
        self._lock = threading.Lock()

    def _records(self) -> list:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text().splitlines():
            try:
                rec = json.loads(line)
                out.append({"service": str(rec["service"]), "time": float(rec["time"])})
            except (ValueError, KeyError, TypeError):
                continue
        return out

    def _today(self, t: float) -> tuple:
        lt = time.localtime(t)
        return lt.tm_year, lt.tm_yday

    def refusal(self, service: str) -> str:
        """'' if a restart of `service` is allowed now, else why not (in words for the agent)."""
        now = self.clock()
        recs = self._records()
        today = [r for r in recs if self._today(r["time"]) == self._today(now)]
        mine = [r for r in recs if r["service"] == service]
        if any(r["service"] == service for r in today):
            return (f"{service} was already restarted today and is broken again. A second restart can hide a real "
                    "fault, so escalate it instead.")
        if any(now - r["time"] < PER_SERVICE_S for r in mine):
            return f"{service} was restarted less than an hour ago. Escalate it instead."
        if len(today) >= PER_DAY:
            return f"There have already been {PER_DAY} restarts today, the daily limit. Escalate it instead."
        return ""

    def claim(self, service: str) -> str:
        """Check and record in one step: '' and recorded, or the refusal. Recorded before the restart
        runs, so a restart that takes the desk down with it still counts."""
        with self._lock:
            why = self.refusal(service)
            if why:
                return why
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
            with os.fdopen(fd, "a") as f:
                f.write(json.dumps({"service": service, "time": self.clock()}) + "\n")
            return ""
