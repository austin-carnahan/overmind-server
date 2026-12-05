"""The escalation log: one JSON object per line, appended by the desk and
read by the operator (`overmind-desk escalations`).

  python -m overmind_desk.escalations [--days N]"""
import argparse
import json
import os
import time
import uuid
from pathlib import Path

LIMIT = 2000   # characters per field; members' words are kept, not essays


class Escalations:
    def __init__(self, state_dir: str):
        self.path = Path(state_dir) / "escalations.jsonl"

    def add(self, symptom: str, findings: str, suggestion: str = "", asked_by: str = "") -> dict:
        record = {"id": uuid.uuid4().hex[:8], "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                  "asked_by": asked_by[:200], "symptom": symptom[:LIMIT], "findings": findings[:LIMIT],
                  "suggestion": suggestion[:LIMIT]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
        with os.fdopen(fd, "a") as f:
            f.write(json.dumps(record) + "\n")
        return record

    def recent(self, days: float = 7) -> list:
        if not self.path.exists():
            return []
        cutoff = time.time() - days * 86400
        out = []
        for line in self.path.read_text().splitlines():
            try:
                rec = json.loads(line)
                if time.mktime(time.strptime(rec["time"][:19], "%Y-%m-%dT%H:%M:%S")) >= cutoff:
                    out.append(rec)
            except (ValueError, KeyError):
                continue
        return out


def main():
    ap = argparse.ArgumentParser(description="Show recent help-desk escalations.")
    ap.add_argument("--days", type=float, default=7)
    args = ap.parse_args()
    state = os.environ.get("OVERMIND_DESK_STATE_DIR", "/var/lib/overmind/desk")
    recs = Escalations(state).recent(args.days)
    if not recs:
        print(f"No escalations in the last {args.days:g} days.")
    for r in recs:
        print(f"[{r['time']}] {r['id']}  from {r.get('asked_by') or 'unknown'}")
        print(f"  symptom:    {r['symptom']}")
        print(f"  found:      {r['findings']}")
        if r.get("suggestion"):
            print(f"  suggestion: {r['suggestion']}")
        print()


if __name__ == "__main__":
    main()
