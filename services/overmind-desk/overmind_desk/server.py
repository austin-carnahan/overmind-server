"""overmind-desk MCP server: the only tools Kerrigan's Discord help desk has.

Every tool call is counted against an hourly cap, logged to the journal, and
its result redacted (no keys, addresses, internal host names, links or paths)
before the agent sees it. Stage 2: read-only tools and escalation only.

Environment: see config.py and env.example. Runs on 127.0.0.1:8003."""
import json
import logging
import sys
import time

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import tools
from .config import Config
from .escalations import Escalations
from .http import ServiceError
from .limits import Limits
from .redact import Redactor
from .remote import probe_public
from .services import Clients

log = logging.getLogger("overmind-desk")

INSTRUCTIONS = """Tools for helping friends and family with the Overmind media server (Jellyfin for
watching, Seerr for requesting, Sonarr/Radarr/Prowlarr/Transmission for downloading, Bazarr for
subtitles, Cleanuparr for clearing bad downloads). Diagnose with these tools before answering. Never
claim something is fixed unless a tool confirmed it. When a problem needs the admin, use escalate."""


def create_app(cfg: Config | None = None, clients: Clients | None = None, probe=None, svc_state=None,
               clock=time.monotonic) -> FastMCP:
    cfg = cfg or Config.from_env()
    clients = clients or Clients(cfg)
    probe = probe or probe_public
    limits = Limits(cfg.calls_per_hour, clock)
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
        whether it's downloading right now, and whether it's in Jellyfin. Shows up to three matches."""
        return run("find_title", {"title": title}, lambda: tools.find_title(clients, title[:200]))

    @mcp.tool
    def queue_summary() -> dict:
        """Everything downloading or waiting to import right now, with progress and any problem messages
        (for example a blocked import because the file isn't a real video)."""
        return run("queue_summary", {}, lambda: tools.queue_summary(clients))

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
        """Whether the server's storage has plenty of room, is getting full, or is full."""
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
