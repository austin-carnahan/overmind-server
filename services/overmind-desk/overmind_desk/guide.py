"""The pinned "start here" post, rendered from start-here.md with live settings.

  overmind-desk guide            what would change (nothing is sent)
  overmind-desk guide --apply    edit the pinned post to match; the daily timer runs this

The day counts, request limit and subtitle languages come from Maintainerr,
Seerr and Bazarr on every render, so the post follows the live settings by
itself. Two things stop an update and ping the admin in the channel instead
(once per distinct problem):
  - Maintainerr's rules no longer have the shape section 4's wording
    describes (the template's `retention-rules:` line), or a slot can't be
    filled: the wording needs a person.
  - The pinned post was edited by hand in Discord since the last update:
    copy the edit into start-here.md, then run with --apply.
Kerrigan's server_guide tool returns the same rendered text and the live
settings (live_settings) it was rendered from."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from .http import ServiceError, request

TEMPLATE = Path(__file__).resolve().parent.parent / "start-here.md"
COLOR = 8081366
EMBEDS_MAX = 6000        # Discord: all embeds of one message together
DESCRIPTION_MAX = 4096
UA = {"User-Agent": "overmind-desk-guide/1.0"}

# Maintainerr's rule properties in plain words, for live_settings (the
# template's own wording is checked against the shape, not generated).
WORDS = {
    "isWatched": "someone has watched it",
    "lastViewedAt": "nobody has played it for {days} days",
    "sw_lastWatched": "nobody has played any of it for {days} days",
    "sw_watchers": "someone has started watching it",
    "favoritedBy": "nobody has favorited it",
    "sw_favoritedBy": "nobody has favorited the show",
    "sw_favoritedBy_including_parent": "nobody has favorited the episode, its season or its show",
    "ended": "the show has ended",
}
KIND = {"movie": "Movies", "show": "Shows (the whole show)", "episode": "Episodes"}
BEFORE_DAYS = 5          # Maintainerr's "before (days ago)" action; its value is seconds


# ---------------------------------------------------------------------------
# Live settings


def _days(seconds) -> int | None:
    try:
        return round(int(seconds) / 86400)
    except (TypeError, ValueError):
        return None


def retention(groups: list, constants: dict) -> dict:
    """Active Maintainerr rule groups as shape, day counts and plain words."""
    names = {}
    for app in constants.get("applications") or []:
        for prop in app.get("props") or []:
            names[(app.get("id"), prop.get("id"))] = prop.get("name")
    shape, idle, grace, rules, problems = {}, set(), set(), [], []
    for g in groups:
        coll = g.get("collection") or {}
        if not g.get("isActive") or coll.get("isActive") is False:
            continue
        kind = g.get("dataType") or "?"
        props, words = [], []
        for r in g.get("rules") or []:
            if r.get("isActive") is False:
                continue
            j = json.loads(r["ruleJson"]) if isinstance(r.get("ruleJson"), str) else (r.get("ruleJson") or {})
            first = j.get("firstVal") or [None, None]
            prop = names.get(tuple(first[:2]), f"property {first[1]}")
            if j.get("operator") not in (None, 0):
                problems.append(f"{g.get('name')}: a rule is joined with OR, which the post's wording doesn't cover")
            days = None
            if j.get("action") == BEFORE_DAYS:
                days = _days((j.get("customVal") or {}).get("value"))
                idle.add(days)
            props.append(prop)
            words.append(WORDS.get(prop, prop).format(days=days))
        if coll.get("arrAction") not in (None, 0):
            problems.append(f"{g.get('name')}: its action isn't 'delete' any more")
        grace.add(coll.get("deleteAfterDays"))
        shape[kind] = ",".join(sorted(props))
        rules.append(f"{KIND.get(kind, kind)}: deleted once {', '.join(words)}; first shown in Leaving Soon for "
                     f"{coll.get('deleteAfterDays')} days. A favorite from anyone keeps it.")
    if len(idle) > 1:
        problems.append(f"the rule groups use different idle periods ({sorted(idle, key=str)} days)")
    if len(grace) > 1:
        problems.append(f"the rule groups use different Leaving Soon periods ({sorted(grace, key=str)} days)")
    return {"shape": "; ".join(f"{k}={v}" for k, v in sorted(shape.items())),
            "idle_days": next(iter(idle)) if len(idle) == 1 else None,
            "grace_days": next(iter(grace)) if len(grace) == 1 else None,
            "rules": rules, "problems": problems}


def request_limit(quotas: dict) -> str:
    def part(q, noun):
        limit, days = (q or {}).get("quotaLimit"), (q or {}).get("quotaDays")
        if not limit:
            return None, None
        return f"{limit} {noun}", days
    movies, md = part(quotas.get("movie"), "movies")
    seasons, td = part(quotas.get("tv"), "seasons")
    if not movies and not seasons:
        return "none"
    span = lambda d: "per week" if d == 7 else "per day" if d == 1 else f"every {d} days"
    if movies and seasons and md == td:
        return f"{movies} and {seasons} per person {span(md)}"
    return ", ".join(f"{p} per person {span(d)}" for p, d in ((movies, md), (seasons, td)) if p)


def live_settings(c) -> dict:
    groups, constants = c.maintainerr_rules()
    ret = retention(groups, constants)
    langs = c.bazarr_languages()
    return {"deletion": ret["rules"], "leaving_soon_days": ret["grace_days"], "idle_days": ret["idle_days"],
            "request_limit": request_limit(c.seerr_quotas()), "subtitle_languages": langs,
            "_shape": ret["shape"], "_problems": ret["problems"]}


# ---------------------------------------------------------------------------
# Rendering


def parse(text: str) -> tuple:
    """(expected retention shape, [(title, body)]) from start-here.md."""
    m = re.search(r"^retention-rules:\s*(.+?)\s*$", text, re.M)
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S).strip("\n")
    sections, title, lines = [], None, []
    for line in body.splitlines():
        if line.startswith("# "):
            if title is not None:
                sections.append((title, "\n".join(lines).strip()))
            title, lines = line[2:].strip(), []
        elif title is not None:
            lines.append(line)
    if title is not None:
        sections.append((title, "\n".join(lines).strip()))
    return (m.group(1) if m else ""), sections


def render(text: str, live: dict, cfg) -> tuple:
    """(embeds, problems). Problems mean the post shouldn't be published as it is."""
    expected, sections = parse(text)
    problems = list(live["_problems"])
    if expected != live["_shape"]:
        problems.append(f"Maintainerr's rules changed: section 4 was written for `{expected}`, "
                        f"the live rules are `{live['_shape']}`")
    values = {"jellyfin_url": cfg.jellyfin_public_url, "seerr_url": cfg.seerr_public_url,
              "admin": cfg.admin_name, "venmo": cfg.venmo,
              "idle_days": live["idle_days"], "grace_days": live["leaving_soon_days"],
              "request_limit": live["request_limit"],
              "subtitle_languages": ", ".join(live["subtitle_languages"]) or None}

    def fill(m):
        v = values.get(m.group(1))
        if v in (None, ""):
            problems.append(f"no value for {{{{{m.group(1)}}}}}")
            return m.group(0)
        return str(v)
    sub = lambda s: re.sub(r"\{\{(\w+)\}\}", fill, s)
    embeds = [{"title": sub(t), "description": sub(d), "color": COLOR} for t, d in sections]
    total = sum(len(e["title"]) + len(e["description"]) for e in embeds)
    if total > EMBEDS_MAX:
        problems.append(f"the post is {total} characters; Discord allows {EMBEDS_MAX}")
    problems += [f"section {e['title']!r} is over {DESCRIPTION_MAX} characters" for e in embeds
                 if len(e["description"]) > DESCRIPTION_MAX]
    return embeds, list(dict.fromkeys(problems))


def as_text(embeds: list) -> str:
    return "\n\n".join(f"## {e['title']}\n{e['description']}" for e in embeds)


def server_guide(c, cfg) -> dict:
    """For Kerrigan: the post as it should read now, and the live settings behind it."""
    live = live_settings(c)
    embeds, problems = render(TEMPLATE.read_text(), live, cfg)
    out = {"guide": as_text(embeds),
           "live_settings": {k: v for k, v in live.items() if not k.startswith("_")},
           "note": "The guide is the channel's pinned post. Answer from it; where it and live_settings differ, "
                   "live_settings is what the server does now."}
    if problems:
        out["note"] += " Parts of the pinned post are out of date; the admin has been told."
    return out


# ---------------------------------------------------------------------------
# Publishing (the operator's command and the daily timer)


def _norm(embeds: list) -> list:
    return [[e.get("title") or "", e.get("description") or ""] for e in embeds]


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()[:16]


class Discord:
    def __init__(self, webhook: str, message_id: str, timeout: float = 30):
        if not re.match(r"^https://(?:discord|discordapp)\.com/api/webhooks/\d+/[\w-]+$", webhook or ""):
            raise ServiceError("OVERMIND_DESK_GUIDE_WEBHOOK_URL isn't a Discord webhook URL")
        if not (message_id or "").isdigit():
            raise ServiceError("OVERMIND_DESK_GUIDE_MESSAGE_ID isn't set")
        self.hook, self.msg, self.t = webhook, message_id, timeout

    def _call(self, method, path, body=None):
        status, data, _ = request(f"{self.hook}{path}", method=method, body=body, headers=UA, timeout=self.t)
        if status not in (200, 204):
            raise ServiceError(f"Discord answered HTTP {status}")
        return data

    def embeds(self) -> list:
        return (self._call("GET", f"/messages/{self.msg}") or {}).get("embeds") or []

    def edit(self, embeds: list):
        self._call("PATCH", f"/messages/{self.msg}", {"embeds": embeds})

    def post(self, content: str, mention: str = ""):
        users = [mention] if mention.isdigit() else []
        self._call("POST", "", {"content": (f"<@{mention}> " if users else "") + content,
                                "allowed_mentions": {"users": users}})


def sync(c, cfg, discord: Discord, apply: bool, out=print) -> int:
    """0 when the post is (now) current or there was nothing to do, 1 when it needs a person."""
    state_path = Path(cfg.state_dir) / "guide.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    save = lambda: state_path.write_text(json.dumps(state))

    def needs_person(reason: str) -> int:
        out(f"not updated: {reason}")
        key = _digest(reason)
        if apply and state.get("pinged") != key:
            discord.post(f"The pinned start-here post needs you: {reason}", cfg.operator_id)
            state["pinged"] = key
            save()
            out("pinged the admin in the channel")
        return 1

    embeds, problems = render(TEMPLATE.read_text(), live_settings(c), cfg)
    if problems:
        return needs_person("; ".join(problems) + ".")
    live = _norm(discord.embeds())
    new = _norm(embeds)
    if live == new:
        state.update(published=_digest(live), pinged=None)
        save()
        out("the pinned post is up to date")
        return 0
    if state.get("published") and _digest(live) != state["published"]:
        return needs_person("it was edited in Discord since the last update, so I didn't overwrite it. "
                            "Put the edit in the repo's start-here.md, then run `overmind-desk guide --apply`.")
    old = dict((t, d) for t, d in live)
    changed = [t for t, d in new if old.get(t) != d] + [t for t in old if t not in dict(new)]
    out("sections that change: " + ", ".join(changed))
    if not apply:
        out("(dry run; --apply edits the post)")
        return 0
    discord.edit(embeds)
    state.update(published=_digest(new), pinged=None)
    save()
    discord.post("📌 The pinned start-here post was updated: " + ", ".join(changed) + ".")
    out("edited the pinned post and said so in the channel")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Render the pinned start-here post and update it.")
    ap.add_argument("--apply", action="store_true", help="edit the pinned post (default: show what would change)")
    ap.add_argument("--print", action="store_true", help="print the rendered post and stop")
    args = ap.parse_args()
    from .config import Config
    from .services import Clients
    cfg = Config.from_env()
    c = Clients(cfg)
    try:
        if args.print:
            embeds, problems = render(TEMPLATE.read_text(), live_settings(c), cfg)
            print(as_text(embeds))
            print("\nproblems: " + ("; ".join(problems) or "none"))
            return
        sys.exit(sync(c, cfg, Discord(cfg.guide_webhook_url, cfg.guide_message_id), args.apply))
    except ServiceError as exc:
        sys.exit(f"nothing changed: {exc}")


if __name__ == "__main__":
    main()
