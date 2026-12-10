"""Kerrigan's requests: her own Seerr account, which request_title files
under, and the log of who asked for each one (Seerr shows only "Kerrigan").

  python -m overmind_desk.desk_requests [--days N]   requests she filed, and who asked
  python -m overmind_desk.desk_requests account [--apply]
      make her Seerr account if it's missing and set its limit (needs the
      desk's env: Seerr URL and key)"""
import argparse
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

# A shared weekly limit for everything requested through Kerrigan, on top of
# the confirm step: a brake on a runaway conversation, not a fairness rule.
MOVIE_LIMIT, TV_LIMIT, LIMIT_DAYS = 20, 10, 7
DISPLAY_NAME = "Kerrigan"


class RequestLog:
    def __init__(self, state_dir: str):
        self.path = Path(state_dir) / "requests.jsonl"

    def add(self, **fields) -> dict:
        record = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **fields}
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


    def by_request_id(self) -> dict:
        """Seerr request id -> the log entry that filed it (who asked). Entries before request_id was
        logged carry the id only in their result text ("request 36 approved")."""
        if not self.path.exists():
            return {}
        out = {}
        for line in self.path.read_text().splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            rid = rec.get("request_id")
            if rid is None:
                m = re.match(r"request (\d+) ", str(rec.get("result") or ""))
                rid = m.group(1) if m else None
            if rid is not None:
                out[str(rid)] = rec
        return out


def desk_user(c) -> dict | None:
    """Kerrigan's Seerr user, matched by the configured email."""
    want = c.cfg.seerr_user.lower()
    return next((u for u in c.seerr_users() if str(u.get("email") or "").lower() == want), None)


def ensure_account(c, apply: bool, out=print) -> int:
    user = desk_user(c)
    if user is None:
        if not apply:
            out(f"would create Seerr user {DISPLAY_NAME} ({c.cfg.seerr_user}) with the default permissions")
            return 0
        # Nobody signs in as her: a random password that isn't kept.
        status, user = c.seerr_post("/user", {"email": c.cfg.seerr_user, "username": DISPLAY_NAME,
                                              "password": secrets.token_urlsafe(32)})
        if status != 201 or not isinstance(user, dict):
            out(f"creating the Seerr user failed: HTTP {status}")
            return 1
        out(f"created Seerr user {DISPLAY_NAME} (id {user['id']})")
    want = (MOVIE_LIMIT, LIMIT_DAYS, TV_LIMIT, LIMIT_DAYS)
    have = (user.get("movieQuotaLimit"), user.get("movieQuotaDays"), user.get("tvQuotaLimit"), user.get("tvQuotaDays"))
    if have == want:
        out(f"Seerr user {DISPLAY_NAME} (id {user['id']}) is set up: {MOVIE_LIMIT} movies and {TV_LIMIT} seasons "
            f"per {LIMIT_DAYS} days")
        return 0
    if not apply:
        out(f"would set {DISPLAY_NAME}'s limit to {MOVIE_LIMIT} movies and {TV_LIMIT} seasons per {LIMIT_DAYS} days")
        return 0
    status, _ = c.seerr_post(f"/user/{int(user['id'])}/settings/main", {
        "username": DISPLAY_NAME, "email": c.cfg.seerr_user, "movieQuotaLimit": MOVIE_LIMIT,
        "movieQuotaDays": LIMIT_DAYS, "tvQuotaLimit": TV_LIMIT, "tvQuotaDays": LIMIT_DAYS})
    if status != 200:
        out(f"setting the limit failed: HTTP {status}")
        return 1
    out(f"set {DISPLAY_NAME}'s limit to {MOVIE_LIMIT} movies and {TV_LIMIT} seasons per {LIMIT_DAYS} days")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="overmind-desk requests")
    ap.add_argument("what", nargs="?", choices=["account"])
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--days", type=float, default=7)
    args = ap.parse_args(argv)
    if args.what == "account":
        from .config import Config
        from .services import Clients
        return ensure_account(Clients(Config.from_env()), args.apply)
    for r in RequestLog(os.environ.get("OVERMIND_DESK_STATE_DIR", "/var/lib/overmind/desk")).recent(args.days):
        seasons = f" seasons {r['seasons']}" if r.get("seasons") else ""
        print(f"{r['time'][:16]}  {r.get('title')}{seasons} [{r.get('profile', 'Default')}]  asked by "
              f"{r.get('asked_by') or '?'}  -> {r.get('result')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
