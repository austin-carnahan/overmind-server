"""Download proposals: Kerrigan files them (propose_download), the operator
approves or declines them on the server, never in Discord.

  overmind-desk proposals [--all]          what's waiting (or everything)
  overmind-desk approve <id> [--force]     grab it through Sonarr/Radarr
  overmind-desk decline <id> [reason]

Approving goes through the normal pipeline: the Arr grabs the copy (a forced
grab of a release its own indexers found, or a push of a magnet or .torrent
link found on the web), Transmission downloads it behind the VPN, and the Arr imports it with
its usual checks. A pushed magnet the Arr turns down is only added with
--force, to Transmission under the Arr's own label, so the Arr still tracks
and imports it. One JSON object per line in <state>/proposals.jsonl; a
decision appends an update for the same id."""
import argparse
import json
import os
import re
import sys
import threading
import time
import uuid
from pathlib import Path

from .http import ServiceError

LIMIT = 2000
MAX_PENDING = 20
TOO_BIG = re.compile(r"(?i)(?<![a-z0-9])(2160p|4k|uhd|remux)(?![a-z0-9])")
MAGNET = re.compile(r"^magnet:\?\S*xt=urn:btih:([0-9a-fA-F]{40}|[A-Za-z2-7]{32})(?![0-9A-Za-z])")


def check_link(link: str) -> str:
    """'' if it's a BitTorrent magnet link or an https link to a .torrent file, else what's wrong."""
    link = link.strip()
    if len(link) > 4000:
        return "That link is too long."
    if MAGNET.match(link) or re.match(r"^https://[^\s/]+/\S*\.torrent(?:[?#]\S*)?$", link, re.I):
        return ""
    if re.match(r"^https://", link):
        return ("That's a web page, not the .torrent file. Give the magnet link or the link that downloads the "
                ".torrent file itself, ending in .torrent. On archive.org that's "
                "archive.org/download/<identifier>/<identifier>_archive.torrent with https:// in front, where "
                "<identifier> is the last part of the archive.org/details/<identifier> page address.")
    return "Give a magnet link (magnet:?xt=urn:btih:...) or an https link to the .torrent file."


class Proposals:
    def __init__(self, state_dir: str, clock=time.time):
        self.path = Path(state_dir) / "proposals.jsonl"
        self.clock = clock
        self._lock = threading.Lock()

    def _lines(self) -> list:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def all(self) -> list:
        """Proposals with their latest state, oldest first."""
        merged = {}
        for rec in self._lines():
            if rec.get("id") in merged:
                merged[rec["id"]].update(rec)
            elif rec.get("kind") == "proposal":
                merged[rec["id"]] = dict(rec)
        return list(merged.values())

    def get(self, pid: str) -> dict | None:
        return next((p for p in self.all() if p["id"] == pid), None)

    def pending(self) -> list:
        return [p for p in self.all() if p.get("status") == "pending"]

    def _append(self, rec: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
        with os.fdopen(fd, "a") as f:
            f.write(json.dumps(rec) + "\n")

    def add(self, fields: dict) -> dict | str:
        """The record, or why it was refused."""
        with self._lock:
            pending = self.pending()
            if any(p["arr"] == fields["arr"] and p["arr_id"] == fields["arr_id"]
                   and p.get("season") == fields.get("season") for p in pending):
                return "There's already a proposal waiting for this title; the admin will get to it."
            if len(pending) >= MAX_PENDING:
                return "Too many proposals are waiting for the admin already; escalate instead."
            rec = {"kind": "proposal", "id": uuid.uuid4().hex[:6], "status": "pending",
                   "time": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.clock())),
                   **{k: (v[:LIMIT] if isinstance(v, str) else v) for k, v in fields.items()}}
            self._append(rec)
            return rec

    def decide(self, pid: str, status: str, **extra):
        with self._lock:
            self._append({"kind": "decision", "id": pid, "status": status,
                          "decided": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.clock())),
                          **extra})


# ---------------------------------------------------------------------------
# Approval (operator, on the server)


def _download_label(c, arr: str) -> str:
    field = "movieCategory" if arr == "radarr" else "tvCategory"
    for client in c.arr_download_clients(arr):
        if client.get("enable") and client.get("implementation") == "Transmission":
            for f in client.get("fields") or []:
                if f.get("name") == field and f.get("value"):
                    return f["value"]
    raise ServiceError(f"{arr} has no enabled Transmission client with a {field}")


def approve(c, props: Proposals, pid: str, force: bool = False) -> str:
    p = props.get(pid)
    if not p:
        return f"no proposal {pid}"
    if p["status"] != "pending":
        return f"{pid} is already {p['status']}"
    arr = p["arr"]
    if p["source"] == "indexer":
        params = {"movieId": p["arr_id"]} if arr == "radarr" else {"seriesId": p["arr_id"],
                                                                   "seasonNumber": p.get("season")}
        releases = c.releases(arr, **params)
        rel = next((r for r in releases if r.get("title") == p["release_title"]), None) or next(
            (r for r in releases if (r.get("title") or "").casefold() == p["release_title"].casefold()), None)
        if not rel:
            return (f"{p['release_title']!r} isn't in {arr}'s search results any more; nothing grabbed. "
                    f"Decline it, or ask for a fresh proposal.")
        c.arr_grab(arr, rel["guid"], rel["indexerId"])
        props.decide(pid, "approved", how=f"{arr} grabbed it from {rel.get('indexer', 'its indexer')}")
        return f"approved: {arr} grabbed {p['release_title']!r}; follow it in {arr}'s Activity › Queue"
    decisions = c.arr_push(arr, p["release_title"], p["link"])
    d = decisions[0] if decisions else {}
    if d.get("approved"):
        props.decide(pid, "approved", how=f"pushed to {arr}, which accepted it")
        return f"approved: {arr} accepted the pushed link and sent it to Transmission"
    reasons = [r if isinstance(r, str) else r.get("reason", "") for r in d.get("rejections") or []]
    if not force:
        return (f"{arr} turned the pushed link down: {'; '.join(reasons) or 'no reason given'}. Nothing changed. "
                f"Re-run with --force to add it to Transmission under {arr}'s label anyway "
                f"({arr} then imports it if it recognises the name).")
    label = _download_label(c, arr)
    c.transmission("torrent-add", {"filename": p["link"], "labels": [label]})
    props.decide(pid, "approved", how=f"added to Transmission with the {label!r} label (forced)")
    return (f"approved (forced): added to Transmission with the {label!r} label. If {arr} can't match the name, "
            f"it shows in {arr}'s Activity › Queue for a manual import.")


def _show(p: dict) -> str:
    lines = [f"[{p['id']}] {p['status'].upper()}  {p.get('title')}"
             + (f" season {p['season']}" if p.get("season") is not None else "")
             + f"  (asked by {p.get('asked_by') or 'unknown'}, {p.get('time')})",
             f"  source:   {p['source']}" + (f"  {p.get('page_url')}" if p.get("page_url") else ""),
             f"  release:  {p.get('release_title')}",
             f"  size {p.get('size_gb')} GB, seeders {p.get('seeders')}, quality {p.get('quality') or '?'}",
             f"  missed because: {p.get('why_missed')}"]
    if p.get("notes"):
        lines.append(f"  notes:    {p['notes']}")
    if p.get("link"):
        lines.append(f"  link:     {p['link'][:120]}{'…' if len(p['link']) > 120 else ''}")
    if p.get("decided"):
        lines.append(f"  decided:  {p['decided']} {p.get('how') or p.get('reason') or ''}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Review Kerrigan's download proposals.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("proposals")
    ls.add_argument("--all", action="store_true")
    a = sub.add_parser("approve")
    a.add_argument("id")
    a.add_argument("--force", action="store_true")
    d = sub.add_parser("decline")
    d.add_argument("id")
    d.add_argument("reason", nargs="*")
    args = ap.parse_args()
    state = os.environ.get("OVERMIND_DESK_STATE_DIR", "/var/lib/overmind/desk")
    props = Proposals(state)
    if args.cmd == "proposals":
        shown = props.all() if args.all else props.pending()
        print("\n\n".join(_show(p) for p in shown) if shown else "No proposals waiting.")
        return
    if args.cmd == "decline":
        p = props.get(args.id)
        if not p or p["status"] != "pending":
            sys.exit(f"no pending proposal {args.id}")
        props.decide(args.id, "declined", reason=" ".join(args.reason))
        print(f"declined {args.id}")
        return
    from .config import Config
    from .services import Clients
    cfg = Config.from_env()
    try:
        print(approve(Clients(cfg), props, args.id, args.force))
    except ServiceError as exc:
        sys.exit(f"nothing approved: {exc}")


if __name__ == "__main__":
    main()
