"""overmind-desk MCP server: the only tools Kerrigan's Discord help desk has.

Every tool call is counted against an hourly cap, logged to the journal, and
its result redacted (no keys, addresses, internal host names, links or paths)
before the agent sees it. Diagnosis (tools.py), fixes (fixes.py) and
escalation.

Environment: see config.py and env.example. Runs on 127.0.0.1:8003."""
import json
import logging
import sys
import time

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import fixes, guide, recommend, svc, tools
from .config import Config
from .escalations import Escalations
from .http import ServiceError
from .limits import Limits
from .redact import Redactor
from .remote import probe_public
from .proposals import Proposals
from .restarts import RestartLog
from .services import Clients

log = logging.getLogger("overmind-desk")

INSTRUCTIONS = """Tools for helping friends and family with the Overmind media server (Jellyfin for
watching, Seerr for requesting, Sonarr/Radarr/Prowlarr/Transmission for downloading, Bazarr for
subtitles, Cleanuparr for clearing bad downloads, Maintainerr for clearing watched titles). Diagnose
with these tools before answering; for questions about how the server works, use server_guide, and
for one person's account settings, account_check; for recommendations, server_snapshot first, then discover_titles, more_like and
scores (post each title with its link; on_server says whether it's here, downloading now or waiting).
For what's on the server or arriving, server_snapshot. Never claim something is fixed unless a tool
confirmed it. When a problem needs the admin, use escalate. A result with "done": false is a refusal
or a question to put to the person; "escalate": true means pass it on. restart_service,
cancel_request, request_title and switch_to_early_release only describe what they would do until
called again with confirm=true. For a movie, find_title and request_title give its release stage (not
out, in theaters, out on digital or disc) with advice: follow it."""


def create_app(cfg: Config | None = None, clients: Clients | None = None, probe=None, svc_state=None,
               clock=time.monotonic, restarter=None, wall_clock=time.time, sleep=time.sleep) -> FastMCP:
    cfg = cfg or Config.from_env()
    clients = clients or Clients(cfg)
    probe = probe or probe_public
    svc_state = svc_state or (lambda name: svc.container_state(cfg.svc, name))
    restarter = restarter or (lambda name: svc.restart(cfg.svc, name))
    limits = Limits(cfg.calls_per_hour, clock)
    restarts = RestartLog(cfg.state_dir, wall_clock)
    proposals = Proposals(cfg.state_dir, wall_clock)
    escalations = Escalations(cfg.state_dir)
    redact = Redactor([cfg.jellyfin_public_url, cfg.seerr_public_url])
    mcp = FastMCP("overmind-desk", instructions=INSTRUCTIONS)

    def run(name: str, args: dict, fn):
        start = time.monotonic()
        if not limits.call():
            log.warning(json.dumps({"tool": name, "args": args, "result": "hourly cap reached"}))
            raise ToolError("The help desk has had a lot of requests this hour; try again a bit later.")
        try:
            result = fn()
            outcome = "ok"
            return redact(result)
        except ServiceError as exc:
            outcome = f"service error: {exc}"
            raise ToolError(redact(f"A service didn't answer properly ({exc}).")) from None
        except ToolError:
            outcome = "refused"
            raise
        except Exception as exc:   # never leak a traceback to the agent
            outcome = f"bug: {type(exc).__name__}: {exc}"
            raise ToolError("Something went wrong inside the help desk; escalate it.") from None
        finally:
            log.info(json.dumps({"tool": name, "args": args, "result": outcome,
                                 "ms": round((time.monotonic() - start) * 1000)}))

    @mcp.tool
    def service_health() -> dict:
        """Whether each part of the media server is working: Jellyfin, Seerr, Sonarr, Radarr, Prowlarr,
        Bazarr, Transmission, Cleanuparr, and whether the VPN that downloads go through is connected.
        Start here when someone says something is broken."""
        return run("service_health", {}, lambda: tools.service_health(clients, svc_state))

    @mcp.tool
    def find_title(title: str) -> dict:
        """Look up a movie or show by name: whether it's been requested in Seerr (and the request's state),
        whether Sonarr/Radarr have it and are watching for it, how many episodes are on the server,
        whether it's downloading right now, and whether it's in Jellyfin. For a movie, its release stage
        (not out, in theaters, out on digital or disc) with the dates and advice. Shows up to three matches."""
        return run("find_title", {"title": title}, lambda: tools.find_title(clients, title[:200]))

    @mcp.tool
    def queue_summary() -> dict:
        """Everything downloading or waiting to import right now, with progress and any problem messages
        (for example a blocked import because the file isn't a real video)."""
        return run("queue_summary", {}, lambda: tools.queue_summary(clients))

    @mcp.tool
    def server_snapshot() -> dict:
        """The server's current state in one look: what's downloading now (with progress), what's new on the
        server in the last two weeks (ready to watch tonight), what's requested and still waiting for a copy,
        library size and free space. Use it before recommending, for "what's new?", "is anything coming?",
        and whenever an answer depends on what's here or on its way."""
        return run("server_snapshot", {}, lambda: tools.server_snapshot(clients, cfg.storage_paths))

    @mcp.tool
    def why_nothing_qualifies(title: str, season: int | None = None) -> dict:
        """When a requested title isn't downloading: search the indexers now and explain why the copies
        found were turned down (too big for this server's limits, quality not wanted, not released yet,
        nobody sharing it...). For a show, give the season, or the first incomplete monitored season is
        used. Searches are slow and limited to once per title per 30 minutes."""
        return run("why_nothing_qualifies", {"title": title, "season": season},
                   lambda: tools.why_nothing_qualifies(clients, title[:200], season,
                                                       lambda key: limits.once_per(key, 1800)))

    @mcp.tool
    def indexer_health() -> dict:
        """Whether the torrent indexers (the sources searches use) are working, and how many are failing."""
        return run("indexer_health", {}, lambda: tools.indexer_health(clients))

    @mcp.tool
    def storage_level() -> dict:
        """How much room is left for movies and shows: plenty, getting full or full, with the free and total
        space and the percentage used."""
        return run("storage_level", {}, lambda: tools.storage_level(cfg.storage_paths))

    @mcp.tool
    def remote_access_check() -> dict:
        """For "I can't reach Jellyfin (or Seerr) from outside the house": checks Jellyfin on the server,
        then both public addresses the way an outside visitor reaches them, and says whether the problem
        is on the server's side or theirs. Includes the addresses people should use."""
        return run("remote_access_check", {}, lambda: tools.remote_access_check(clients, probe))

    @mcp.tool
    def cleanuparr_recent(limit: int = 20) -> dict:
        """Cleanuparr's recent actions (fake or stuck downloads it blocked, removed or re-searched),
        newest first, and how many downloads currently have strikes against them."""
        return run("cleanuparr_recent", {"limit": limit}, lambda: tools.cleanuparr_recent(clients, limit))

    # --- Fixes -----------------------------------------------------------

    @mcp.tool
    def refresh_library() -> dict:
        """Ask Jellyfin to scan its library, for "it downloaded but isn't in Jellyfin". At most once
        every 15 minutes."""
        return run("refresh_library", {}, lambda: fixes.refresh_library(clients, limits.once_per))

    @mcp.tool
    def refresh_metadata(title: str, year: int | None = None) -> dict:
        """Re-fetch one Jellyfin item's details and pictures, for a wrong or missing poster or episode
        info. Give the year if there could be more than one. It doesn't rematch an item to a different
        title; escalate that."""
        return run("refresh_metadata", {"title": title, "year": year},
                   lambda: fixes.refresh_metadata(clients, title[:200], year, limits.once_per))

    @mcp.tool
    def research(title: str, year: int | None = None, season: int | None = None) -> dict:
        """Search the indexers again for a requested movie or show that's missing, and grab an acceptable
        copy if one turns up. For a show, give a season to search just that season. Reports whether
        anything is downloading afterwards. Once per title per 30 minutes."""
        return run("research", {"title": title, "year": year, "season": season},
                   lambda: fixes.research(clients, title[:200], year, season, limits.once_per, sleep=sleep))

    @mcp.tool
    def promote_early_release(title: str, year: int | None = None, proper_copy_out: bool = False) -> dict:
        """For a movie on the Early Release profile (cam copies only, for films still in theaters): switch it
        to the normal profile and search for a proper copy. Allowed once a digital or disc release date has
        passed (a daily job does this too, but TMDb dates can be missing or late). If the person says a
        proper copy is out but no date has passed, set proper_copy_out=true: the search results are checked
        first and it's promoted only if real copies turn up. Once per movie per 30 minutes, shared with
        research. Never moves a movie to Early Release."""
        return run("promote_early_release", {"title": title, "year": year, "proper_copy_out": proper_copy_out},
                   lambda: fixes.promote_early_release(clients, title[:200], year, proper_copy_out, limits.once_per,
                                                       sleep=sleep))

    @mcp.tool
    def switch_to_early_release(title: str, year: int | None = None, confirm: bool = False,
                                asked_by: str = "") -> dict:
        """For a movie that's already requested on the normal profile and still in theaters (not out on
        digital or disc), with nothing on the server or downloading: move it to Early Release so a cam copy
        comes now (worse picture and sound), replaced by a proper copy after the digital release. Only when
        the person chose that. First call without confirm; check they want a cam copy now; then call again
        with confirm=true. asked_by: their Discord name. Never for anything else."""
        return run("switch_to_early_release", {"title": title, "year": year, "confirm": confirm, "asked_by": asked_by},
                   lambda: fixes.switch_to_early_release(clients, title[:200], year, confirm, limits.once_per,
                                                         asked_by[:200], sleep=sleep))

    @mcp.tool
    def subtitle_search(title: str, year: int | None = None) -> dict:
        """Search for missing subtitles for a movie, or for every episode of a show that's on the server,
        and say what's still missing afterwards. Once per title per 30 minutes."""
        return run("subtitle_search", {"title": title, "year": year},
                   lambda: fixes.subtitle_search(clients, title[:200], year, limits.once_per))

    @mcp.tool
    def retry_request(title: str, year: int | None = None) -> dict:
        """Re-send a Seerr request that failed to reach Sonarr/Radarr (find_title shows a request as
        "failed"). Once per request per hour."""
        return run("retry_request", {"title": title, "year": year},
                   lambda: fixes.retry_request(clients, title[:200], year, limits.once_per))

    @mcp.tool
    def cancel_request(title: str, year: int | None = None, confirm: bool = False) -> dict:
        """Cancel a request: deletes it in Seerr and stops Sonarr/Radarr looking for it, touching no files.
        Refused if any of it is downloading or already on the server. First call without confirm to see
        exactly what would be cancelled; confirm the title and year with the person; then call again with
        confirm=true. It can be requested again later (request_title, or in Seerr)."""
        return run("cancel_request", {"title": title, "year": year, "confirm": confirm},
                   lambda: fixes.cancel_request(clients, title[:200], year, confirm))

    @mcp.tool
    def request_title(title: str, year: int | None = None, media_type: str | None = None,
                      seasons: list[int] | None = None, early_release: bool = False, confirm: bool = False,
                      asked_by: str = "", tmdb_id: int | None = None, asked_by_id: str = "") -> dict:
        """Request a movie or show in Seerr the normal way, under your own account (Kerrigan): approved
        automatically, then Radarr/Sonarr search and it downloads like any request. For a show, give the
        seasons they'll watch. For a movie the dry run gives its release stage and advice: in theaters,
        ask whether they want early_release=true (a cam copy now, a proper copy later) or to wait.
        Refused if it's already requested or on the server, or if your weekly limit is used up. First call
        without confirm to see exactly what would be requested; confirm with the person; then call again
        with confirm=true. asked_by: the person's Discord name; asked_by_id: their Discord user ID (the
        sender id in the message's metadata), so the update when it's ready can mention them. If several
        titles match, it lists them with a tmdb_id: ask which, then pass that tmdb_id."""
        args = {"title": title, "year": year, "media_type": media_type, "seasons": seasons,
                "early_release": early_release, "confirm": confirm, "asked_by": asked_by, "tmdb_id": tmdb_id,
                "asked_by_id": asked_by_id}
        return run("request_title", args, lambda: fixes.request_title(
            clients, title[:200], year, media_type, (seasons or [])[:50], early_release, confirm, asked_by[:200],
            tmdb_id, asked_by_id=str(asked_by_id)[:30]))

    @mcp.tool
    def restart_service(service: str, confirm: bool = False) -> dict:
        """Restart Jellyfin, Seerr, Sonarr, Radarr, Prowlarr or Bazarr, only when it's actually broken
        (service_health says stopped or not answering). At most once per service per hour and twice a
        day; a service that breaks again the same day is escalated instead. First call without confirm;
        tell the channel it will interrupt anyone using it; then call again with confirm=true. Takes up to
        a few minutes and reports whether it works afterwards."""
        return run("restart_service", {"service": service, "confirm": confirm},
                   lambda: fixes.restart_service(clients, service[:40], confirm, restarts, svc_state, restarter,
                                                 sleep=sleep))

    @mcp.tool
    def propose_download(title: str, source: str, release_title: str, why_missed: str, year: int | None = None,
                         season: int | None = None, link: str = "", page_url: str = "", size_gb: float | None = None,
                         seeders: int | None = None, quality: str = "", notes: str = "", asked_by: str = "") -> dict:
        """Ask the admin to approve downloading a specific copy the normal search missed or turned down.
        The title must already be requested (request_title or Seerr), so Sonarr/Radarr can import it. source='indexer': a
        copy from why_nothing_qualifies' candidates (release_title exactly as listed). source='web': link is
        a magnet link or an https link to the .torrent file you found, with page_url, and the size, seeders and quality the page shows. For a show,
        give the season. why_missed: why the normal search didn't get it. notes: anything the admin should
        weigh (uploader, comments, file list). No 4K or Remux. Nothing downloads until the admin approves on
        the server. Then mention the admin in the channel."""
        args = {"title": title, "source": source, "release_title": release_title, "year": year, "season": season,
                "page_url": page_url, "asked_by": asked_by}
        return run("propose_download", args, lambda: fixes.propose_download(
            clients, proposals, title[:200], source, release_title[:300], why_missed, year, season, link,
            page_url[:500], size_gb, seeders, quality[:50], notes, asked_by[:200]))

    @mcp.tool
    def proposal_status(title: str, year: int | None = None) -> dict:
        """Whether a download proposal for this title is waiting for the admin, approved, or declined (with
        the admin's reason)."""
        return run("proposal_status", {"title": title, "year": year},
                   lambda: fixes.proposal_status(clients, proposals, title[:200], year))

    @mcp.tool
    def server_guide() -> dict:
        """How the server works, for questions about its rules and setup: the channel's pinned post (getting
        an account, setting up a TV, requesting, quality profiles, request limits, what gets deleted and when,
        favorites, ground rules), rendered with the server's current settings, plus those live settings
        (deletion rules, Leaving Soon days, request limit, subtitle languages). Use it for any "how does...",
        "what's the rule for...", "how do I set up..." question."""
        return run("server_guide", {}, lambda: guide.server_guide(clients, cfg))

    @mcp.tool
    def account_check(username: str) -> dict:
        """One person's Jellyfin and Seerr account settings, by their Jellyfin username (the name they sign
        in with): whether the account works or is locked, which libraries it sees, playing from outside the
        house and any streaming cap, default audio and subtitle preferences, whether Seerr has made their
        account yet, what they may request, whether requests are approved automatically, and how much of
        the request limit they've used. Settings only: no email, password, devices or watch history."""
        return run("account_check", {"username": username[:100]}, lambda: tools.account_check(clients, username[:100]))

    # --- Recommendations (recommend.py) ----------------------------------

    @mcp.tool
    def discover_titles(kind: str = "movie", keyword: str = "", genre: str = "", year_from: int | None = None,
                        year_to: int | None = None, min_votes: int = 200, sort: str = "rating",
                        page: int = 1) -> dict:
        """Find movies or shows (kind 'movie' or 'tv') for a recommendation, from TMDB: by keyword (a theme
        or occasion: 'christmas', 'heist', 'time travel'; up to three, comma-separated), genre ('Comedy',
        'Animation'...), years, a minimum vote count (higher = better known), sorted by 'rating', 'popular'
        or 'new'. Up to 20 titles a page, each with its tmdb_id and whether it's on the server or requested.
        Then use scores for Rotten Tomatoes and the links."""
        args = {"kind": kind, "keyword": keyword, "genre": genre, "year_from": year_from, "year_to": year_to,
                "min_votes": min_votes, "sort": sort, "page": page}
        return run("discover_titles", args, lambda: recommend.discover_titles(
            clients, kind, keyword[:100], genre[:40], year_from, year_to, min_votes, sort, page))

    @mcp.tool
    def more_like(title: str, year: int | None = None, media_type: str | None = None,
                  tmdb_id: int | None = None) -> dict:
        """Movies or shows like one the person names ("we loved The Holdovers"): TMDB's recommendations
        and similar titles, each with its tmdb_id and whether it's on the server."""
        return run("more_like", {"title": title, "year": year, "media_type": media_type, "tmdb_id": tmdb_id},
                   lambda: recommend.more_like(clients, title[:200], year, media_type, tmdb_id))

    @mcp.tool
    def scores(titles: list[dict]) -> dict:
        """Rotten Tomatoes critics and audience scores (and Certified Fresh), the IMDb rating, the runtime,
        whether it's on the server, and the link to post with it (its Rotten Tomatoes page, else IMDb), for
        how critics and audiences received it, for up to 10 titles given as {"tmdb_id": ..., "media_type": "movie"
        or "tv"} or, for one from a web list, {"title": ..., "year": ...}."""
        return run("scores", {"titles": titles[:10]}, lambda: recommend.scores(clients, titles))

    @mcp.tool
    def fresh_picks() -> dict:
        """Fresh Friday's candidates: well-reviewed movies out on streaming or digital in the last two weeks
        and new shows, plus deep cuts (older, less famous, well reviewed) linked to them or cult favourites,
        all with scores and links, leaving out what Fresh Friday posted in the last six months. Slow (about
        a minute); at most once every 30 minutes."""
        def fn():
            if limits.once_per("fresh_picks", 1800):
                return {"done": False, "reason": "fresh_picks ran less than 30 minutes ago; use those results."}
            try:
                return recommend.fresh_picks(clients)
            except Exception:
                limits.forget("fresh_picks")
                raise
        return run("fresh_picks", {}, fn)

    @mcp.tool
    def fresh_posted(tmdb_ids: list[int]) -> dict:
        """After posting Fresh Friday, record the tmdb_ids you posted so they aren't suggested again for six
        months."""
        return run("fresh_posted", {"tmdb_ids": tmdb_ids[:10]}, lambda: recommend.fresh_posted(clients, tmdb_ids))

    @mcp.tool
    def escalate(symptom: str, findings: str, suggestion: str = "", asked_by: str = "") -> dict:
        """Pass a problem to the admin when you can't fix it. symptom: what the person reported, in their
        words. findings: what you checked and found. suggestion: what you think would fix it. asked_by:
        the person's Discord name. The admin reviews these; tell the person you've passed it on."""
        def fn():
            rec = escalations.add(symptom, findings, suggestion, asked_by)
            return {"recorded": True, "id": rec["id"]}
        return run("escalate", {"asked_by": asked_by}, fn)

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(request: Request) -> JSONResponse:
        """The desk's own health only: it's running and fully configured. Backends being down is
        something to report to people, not a reason to mark the desk unhealthy."""
        ok = not cfg.missing
        return JSONResponse({"ok": ok, **({"missing": list(cfg.missing)} if cfg.missing else {})},
                            status_code=200 if ok else 503)

    return mcp


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(message)s")
    cfg = Config.from_env()
    if cfg.missing:
        log.warning(json.dumps({"startup": "missing settings", "missing": list(cfg.missing)}))
    create_app(cfg).run(transport="http", host=cfg.host, port=cfg.port, show_banner=False)


if __name__ == "__main__":
    main()
