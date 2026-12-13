"""overmind-desk against one fake HTTP server standing in for every service
(real response shapes, routed by path prefix), through FastMCP's in-memory
client: the tool list, health with a stopped container and the VPN state,
title lookup across Seerr/Radarr/Jellyfin, queue wording, the release
explanation and its per-title limit, remote access diagnosis, escalations,
the hourly cap, redaction, and /healthz; then each fix, its guard, its limit
and the check it makes afterwards (FixTest), and the restart rules.
  cd services/overmind-desk && python -m unittest discover -s tests -v"""
import asyncio
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from fastmcp import Client  # noqa: E402
from fastmcp.exceptions import ToolError  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from overmind_desk.config import Config, Service  # noqa: E402
from overmind_desk.escalations import Escalations  # noqa: E402
from overmind_desk.http import ServiceError  # noqa: E402
from overmind_desk.redact import Redactor  # noqa: E402
from overmind_desk.server import create_app  # noqa: E402
from overmind_desk.tools import categorize  # noqa: E402

PUBLIC_JF = "https://overmind-01.example.ts.net:8443"
PUBLIC_SEERR = "https://overmind-01.example.ts.net:10000"

ROUTES = {
    "/jellyfin/health": (200, "Healthy"),
    "/jellyfin/Items": (200, {"Items": [{"Name": "Dune", "ProductionYear": 2021,
                                         "Id": "a1b2c3d4e5f60718293a4b5c6d7e8f90"}]}),
    "/seerr/api/v1/status": (200, {"version": "3.5.2"}),
    "/seerr/api/v1/search": (200, {"results": [
        {"id": 438631, "mediaType": "movie", "title": "Dune", "releaseDate": "2021-09-15",
         "mediaInfo": {"status": 3}},
        {"id": 999, "mediaType": "person", "name": "Someone"},
        {"id": 1399, "mediaType": "tv", "name": "Twin Peaks", "firstAirDate": "1990-04-08",
         "mediaInfo": {"status": 4, "tvdbId": 70533}}]}),
    "/seerr/api/v1/movie/438631": (200, {"mediaInfo": {"status": 3, "requests": [
        {"status": 2, "requestedBy": {"displayName": "Aunt May", "email": "may@example.com"}}]}}),
    "/seerr/api/v1/tv/1399": (200, {"mediaInfo": {"status": 4, "requests": [{"status": 5}]}}),
    "/sonarr/ping": (200, {"status": "OK"}),
    "/sonarr/api/v3/health": (200, [{"type": "warning", "source": "IndexerCheck",
                                     "message": "Indexers unavailable: see http://10.0.0.5:9696/x"}]),
    "/sonarr/api/v3/series": (200, [{"id": 7, "title": "Twin Peaks", "tvdbId": 70533, "monitored": True,
                                     "runtime": 47, "qualityProfileId": 6,
                                     "statistics": {"episodeFileCount": 8, "episodeCount": 30, "totalEpisodeCount": 48},
                                     "seasons": [{"seasonNumber": 0, "monitored": False},
                                                 {"seasonNumber": 1, "monitored": True,
                                                  "statistics": {"percentOfEpisodes": 100}},
                                                 {"seasonNumber": 2, "monitored": True,
                                                  "statistics": {"percentOfEpisodes": 0}}]}]),
    "/sonarr/api/v3/queue": (200, {"records": []}),
    "/radarr/ping": (200, {"status": "OK"}),
    "/radarr/api/v3/health": (200, []),
    "/radarr/api/v3/movie": (200, [{"id": 10, "title": "Dune", "year": 2021, "tmdbId": 438631, "monitored": True,
                                    "hasFile": False, "runtime": 155, "qualityProfileId": 6}]),
    "/radarr/api/v3/queue": (200, {"records": [
        {"movieId": 10, "movie": {"title": "Dune", "year": 2021}, "size": 1000, "sizeleft": 0,
         "status": "completed", "trackedDownloadState": "importBlocked",
         "statusMessages": [{"title": "Dune.2021.mkv.exe",
                             "messages": ["Caution: Found executable file /downloads/complete/Dune/Dune.exe"]}]}]}),
    "/radarr/api/v3/release": (200, [
        {"title": "Dune.2160p", "size": 60_000_000_000, "seeders": 50, "approved": False,
         "rejections": ["2160p is not wanted in profile"]},
        {"title": "Dune.1080p.BluRay", "size": 14_000_000_000, "seeders": 80, "approved": False,
         "guid": "guid-bluray", "indexerId": 2, "indexer": "LimeTorrents",
         "rejections": ["Maximum size: 5.7 GB, found 14 GB"]},
        {"title": "Dune.1080p.dead", "size": 3_000_000_000, "seeders": 0, "approved": False,
         "rejections": [{"reason": "Not enough seeders: 0. Minimum seeders: 1"}]}]),
    "/radarr/api/v3/qualityprofile/6": (200, {"name": "Default", "items": [
        {"quality": {"name": "Bluray-2160p"}, "allowed": False},
        {"name": "WEB 1080p", "allowed": True, "items": [{"quality": {"name": "WEBDL-1080p"}},
                                                          {"quality": {"name": "WEBRip-1080p"}}]},
        {"quality": {"name": "Bluray-1080p"}, "allowed": True}]}),
    "/radarr/api/v3/qualitydefinition": (200, [{"quality": {"name": "Bluray-1080p"}, "maxSize": 38},
                                               {"quality": {"name": "WEBDL-1080p"}, "maxSize": 38},
                                               {"quality": {"name": "Bluray-2160p"}, "maxSize": 400}]),
    "/prowlarr/ping": (200, {"status": "OK"}),
    "/prowlarr/api/v1/health": (200, [{"type": "error", "source": "IndexerProxyStatusCheck",
                                       "message": "All indexer proxies are unavailable due to failures"}]),
    "/prowlarr/api/v1/indexer": (200, [{"enable": True}, {"enable": True}]),
    "/prowlarr/api/v1/indexerstatus": (200, [{"indexerId": 2}]),
    "/bazarr/api/system/status": (200, {"data": {"bazarr_version": "1.6.2"}}),
    "/bazarr/api/system/languages": (200, [{"name": "English", "code2": "en", "enabled": True},
                                           {"name": "French", "code2": "fr", "enabled": False},
                                           {"name": "Spanish", "code2": "es", "enabled": True}]),
    "/jellyfin/Users": (200, [
        {"Name": "May", "Id": "aaaa1111bbbb2222cccc3333dddd4444", "HasPassword": True,
         "LastLoginDate": "2026-12-01T10:00:00Z",
         "Policy": {"IsDisabled": False, "EnableAllFolders": True, "EnabledFolders": [], "EnableRemoteAccess": True,
                    "RemoteClientBitrateLimit": 8000000, "EnableVideoPlaybackTranscoding": True},
         "Configuration": {"AudioLanguagePreference": "eng", "SubtitleMode": "Smart",
                           "SubtitleLanguagePreference": "eng"}},
        {"Name": "ben", "Id": "eeee5555ffff6666aaaa7777bbbb8888", "HasPassword": True,
         "Policy": {"IsDisabled": True, "InvalidLoginAttemptCount": 3, "EnableAllFolders": False,
                    "EnabledFolders": ["f137a2dd-0000-0000-0000-000000000001"], "EnableRemoteAccess": False,
                    "EnableVideoPlaybackTranscoding": True},
         "Configuration": {"SubtitleMode": "Default"}}]),
    "/jellyfin/Library/MediaFolders": (200, {"Items": [{"Name": "Movies", "Id": "f137a2dd000000000000000000000001"},
                                                       {"Name": "Shows", "Id": "a656b907000000000000000000000002"}]}),
    "/seerr/api/v1/user": (200, {"results": [
        {"id": 3, "displayName": "May", "email": "may@example.com", "jellyfinUsername": "may",
         "jellyfinUserId": "aaaa1111bbbb2222cccc3333dddd4444", "permissions": 8352, "requestCount": 4},
        {"id": 9, "displayName": "Kerrigan", "email": "kerrigan@desk.invalid", "username": "Kerrigan",
         "permissions": 8352, "movieQuotaLimit": 20, "movieQuotaDays": 7, "tvQuotaLimit": 10, "tvQuotaDays": 7}]}),
    "/seerr/api/v1/user/9/quota": (200, {"movie": {"days": 7, "limit": 20, "used": 2, "restricted": False},
                                         "tv": {"days": 7, "limit": 10, "used": 0, "restricted": False}}),
    "/seerr/api/v1/user/3/quota": (200, {"movie": {"days": 7, "limit": 10, "used": 3, "restricted": False},
                                         "tv": {"days": 7, "limit": 5, "used": 5, "restricted": True}}),
    "/seerr/api/v1/settings/main": (200, {"apiKey": "0123456789abcdef0123456789abcdef",
                                          "mediaServerLogin": True, "newPlexLogin": True, "defaultPermissions": 32,
                                          "defaultQuotas": {"movie": {"quotaLimit": 10, "quotaDays": 7},
                                                            "tv": {"quotaLimit": 5, "quotaDays": 7}}}),
    "/maintainerr/api/rules/constants": (200, {"applications": [
        {"id": 1, "name": "Jellyfin", "props": [{"id": 1, "name": "isWatched"}, {"id": 2, "name": "lastViewedAt"},
                                                {"id": 3, "name": "favoritedBy"}, {"id": 4, "name": "sw_watchers"},
                                                {"id": 5, "name": "sw_lastWatched"}, {"id": 6, "name": "sw_favoritedBy"},
                                                {"id": 7, "name": "sw_favoritedBy_including_parent"}]},
        {"id": 2, "name": "Sonarr", "props": [{"id": 1, "name": "ended"}]}]}),
    "/cleanuparr/health": (200, "healthy"),
    "/cleanuparr/api/events": (200, {"items": [], "totalCount": 0}),
    "/cleanuparr/api/strikes": (200, {"items": [], "totalCount": 0}),
}


def _rule(app, prop, action, value=None):
    j = {"firstVal": [app, prop], "action": action, "operator": None if value is None else 0}
    if value is not None:
        j["customVal"] = {"ruleTypeId": 0, "value": str(value)}
    return {"isActive": True, "section": 0, "ruleJson": json.dumps(j)}


def _group(name, kind, rules, grace=14):
    return {"name": name, "isActive": True, "dataType": kind, "rules": rules,
            "collection": {"isActive": True, "deleteAfterDays": grace, "arrAction": 0}}


def maintainerr_rules(days=30, show_extra=()):
    s = days * 86400
    return [_group("Leaving Soon — Movies", "movie", [_rule(1, 1, 2, 1), _rule(1, 2, 5, s), _rule(1, 3, 14, 0)]),
            _group("Leaving Soon — TV", "show", [_rule(1, 4, 18), _rule(1, 5, 5, s), _rule(1, 6, 14, 0),
                                                _rule(2, 1, 2, 1), *show_extra]),
            _group("Leaving Soon — Episodes", "episode", [_rule(1, 1, 2, 1), _rule(1, 2, 5, s), _rule(1, 7, 14, 0)])]


ROUTES["/maintainerr/api/rules"] = (200, maintainerr_rules())

WRITES = {}   # (method, path) -> (status, body) or fn(query, body) -> (status, body); default (200, {})


class Fake(BaseHTTPRequestHandler):
    calls = []
    writes = []

    def log_message(self, *a):
        pass

    def _send(self, status, body, headers=None):
        raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = urlsplit(self.path).path
        Fake.calls.append(self.path)
        status, body = ROUTES.get(path, (404, {"error": "no route"}))
        self._send(status, body)

    def do_POST(self):
        if self.path.startswith("/transmission"):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("X-Transmission-Session-Id") != "sid1":
                return self._send(409, "", {"X-Transmission-Session-Id": "sid1"})
            body = json.loads(raw or b"{}")
            if body.get("method") == "torrent-add":
                Fake.writes.append(("RPC", "torrent-add", "", body.get("arguments")))
                return self._send(200, {"result": "success", "arguments": {"torrent-added": {"id": 1}}})
            return self._send(200, {"result": "success", "arguments": {
                "activeTorrentCount": 2, "pausedTorrentCount": 1, "torrentCount": 3}})
        self._write()

    def _write(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.loads(raw) if raw else None
        parts = urlsplit(self.path)
        Fake.writes.append((self.command, parts.path, parts.query, body))
        handler = WRITES.get((self.command, parts.path), (200, {}))
        status, out = handler(parts.query, body) if callable(handler) else handler
        self._send(status, out)

    do_PUT = do_PATCH = do_DELETE = _write


def make_cfg(base: str, state_dir: str, calls_per_hour=200, missing=()) -> Config:
    return Config(
        jellyfin=Service(f"{base}/jellyfin", "k"), seerr=Service(f"{base}/seerr", "k"),
        sonarr=Service(f"{base}/sonarr", "k"), radarr=Service(f"{base}/radarr", "k"),
        prowlarr=Service(f"{base}/prowlarr", "k"), bazarr=Service(f"{base}/bazarr", "k"),
        cleanuparr=Service(f"{base}/cleanuparr", "k"),
        transmission_url=f"{base}/transmission/rpc", transmission_user="u", transmission_pass="p",
        jellyfin_public_url=PUBLIC_JF, seerr_public_url=PUBLIC_SEERR,
        storage_paths=(state_dir,), state_dir=state_dir, svc="/nonexistent/overmind-svc",
        calls_per_hour=calls_per_hour, host="127.0.0.1", port=0, timeout_s=5, missing=tuple(missing),
        maintainerr=Service(f"{base}/maintainerr"), operator_id="42", admin_name="@Admin", venmo="@Donate")


class DeskBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.states = {"gluetun": "running (healthy)", "bazarr": "exited"}
        self.probe_results = {PUBLIC_JF: 200}
        self.app = self.build()

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, **kw):
        def probe(url, path):
            if url in self.probe_results:
                return self.probe_results[url]
            raise ServiceError("public route failed (TimeoutError)")
        return create_app(make_cfg(self.base, self.tmp.name, **kw), probe=probe,
                          svc_state=lambda name: self.states.get(name, "running"))

    def call(self, tool, args=None, app=None):
        async def go():
            async with Client(app or self.app) as c:
                return (await c.call_tool(tool, args or {})).data
        return asyncio.run(go())


class DeskTest(DeskBase):
    def test_tool_list_is_fixed(self):
        async def go():
            async with Client(self.app) as c:
                return sorted(t.name for t in await c.list_tools())
        self.assertEqual(asyncio.run(go()), sorted([
            "service_health", "find_title", "queue_summary", "why_nothing_qualifies", "indexer_health",
            "storage_level", "remote_access_check", "cleanuparr_recent", "escalate",
            "refresh_library", "refresh_metadata", "research", "subtitle_search", "retry_request",
            "cancel_request", "restart_service", "promote_early_release", "propose_download",
            "proposal_status", "server_guide", "account_check", "request_title", "discover_titles", "more_like",
            "scores", "fresh_picks", "fresh_posted", "server_snapshot", "switch_to_early_release"]))

    def test_service_health(self):
        r = self.call("service_health")
        by = {s["service"]: s for s in r["services"]}
        self.assertEqual(by["Jellyfin"]["status"], "working")
        self.assertEqual(by["Bazarr"]["status"], "stopped")
        self.assertEqual(by["Transmission"]["details"], ["2 active, 1 paused, 3 total"])
        self.assertEqual(by["Sonarr"]["status"], "working")           # a warning isn't an error
        self.assertIn("[link]", by["Sonarr"]["details"][0])            # redacted URL
        self.assertNotIn("10.0.0.5", json.dumps(r))
        self.assertEqual(r["vpn"], "connected")
        self.assertEqual(by["Prowlarr"], {"service": "Prowlarr", "status": "working", "details": []})  # idle proxy
        self.states["gluetun"] = "running (unhealthy)"
        self.assertEqual(self.call("service_health")["vpn"], "not connected")

    def test_find_title(self):
        r = self.call("find_title", {"title": "dune"})
        dune, peaks = r["matches"]
        self.assertEqual(dune["seerr"], "processing")
        self.assertEqual(dune["requests"], ["approved"])
        self.assertEqual(dune["downloader"], {"added": True, "monitored": True, "file": "no file yet"})
        self.assertEqual(dune["downloading"][0]["state"], "downloaded, but can't be imported")
        self.assertIn("[path]", dune["downloading"][0]["problems"][0])
        self.assertNotIn("/downloads", json.dumps(r))
        self.assertTrue(dune["in_jellyfin"])
        self.assertEqual(peaks["downloader"]["episodes"],
                         "8 of the 30 wanted episodes are on the server; the show has 48, "
                         "the rest aren't being fetched (not monitored)")
        self.assertEqual(peaks["requests"], ["completed"])
        self.assertNotIn("Aunt May", json.dumps(r))      # who asked is never shown
        self.assertNotIn("example.com", json.dumps(r))
        self.assertEqual(peaks["type"], "TV show")

    def test_queue_summary(self):
        r = self.call("queue_summary")
        self.assertEqual(r["count"], 1)
        self.assertEqual(r["downloads"][0]["what"], "Dune (2021)")
        self.assertEqual(r["downloads"][0]["progress_percent"], 100)

    def test_server_snapshot(self):
        import datetime as dt
        recent = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")
        saved = dict(ROUTES)
        ROUTES["/jellyfin/Items"] = (200, {"Items": [
            {"Type": "Movie", "Name": "Arrival", "ProductionYear": 2016, "DateCreated": recent},
            {"Type": "Episode", "Name": "Pilot", "SeriesName": "Severance", "DateCreated": recent},
            {"Type": "Episode", "Name": "Two", "SeriesName": "Severance", "DateCreated": recent},
            {"Type": "Movie", "Name": "Old News", "ProductionYear": 1999, "DateCreated": "2020-01-01T00:00:00Z"}]})
        ROUTES["/jellyfin/Items/Counts"] = (200, {"MovieCount": 120, "SeriesCount": 30, "EpisodeCount": 900})
        ROUTES["/radarr/api/v3/movie"] = (200, saved["/radarr/api/v3/movie"][1] + [
            {"id": 11, "title": "Heat", "year": 1995, "tmdbId": 949, "monitored": True, "hasFile": False,
             "isAvailable": True, "added": "2026-12-01T00:00:00Z"},
            {"id": 13, "title": "The Shop Around the Corner", "year": 1940, "monitored": True, "hasFile": False}])
        ROUTES["/radarr/api/v3/queue"] = (200, {"records": saved["/radarr/api/v3/queue"][1]["records"] + [
            {"movieId": 13, "movie": {"title": "The Shop Around the Corner", "year": 1940}, "size": 10,
             "sizeleft": 5, "trackedDownloadState": "downloading"}]})
        try:
            r = self.call("server_snapshot")
        finally:
            ROUTES.clear(); ROUTES.update(saved)
        self.assertEqual(r["downloading"][0]["what"], "Dune (2021)")
        self.assertEqual(r["new_on_server"]["movies"], ["Arrival (2016)"])           # Old News is too old
        self.assertEqual(r["new_on_server"]["shows"], ["Severance: 2 new episodes"])
        waiting = r["requested_waiting_for_a_copy"]["newest"]
        self.assertIn("Heat (1995)", waiting)
        self.assertNotIn("Dune (2021)", waiting)                                    # it's in the queue
        self.assertNotIn("The Shop Around the Corner (1940)", waiting)              # matched by id, not name
        self.assertIn("Twin Peaks: 22 episodes missing", waiting)
        self.assertEqual(r["library"], {"movies": 120, "shows": 30, "episodes": 900})
        self.assertIn("level", r["space"])
        self.assertEqual(r["errors"], [])

    def test_why_nothing_qualifies_and_limit(self):
        r = self.call("why_nothing_qualifies", {"title": "dune"})
        self.assertEqual(r["releases_found"], 3)
        self.assertEqual(r["acceptable"], 0)
        self.assertEqual(r["rejected_by_reason"], {"quality_not_wanted": 1, "too_big": 1, "no_seeders": 1})
        self.assertEqual(r["limits"]["largest_allowed_gb"], round(38 * 155 / 1024, 1))
        self.assertEqual(r["limits"]["allowed_qualities"], ["Bluray-1080p", "WEBDL-1080p", "WEBRip-1080p"])
        self.assertEqual(r["smallest_copy_gb"], 3.0)
        again = self.call("why_nothing_qualifies", {"title": "dune"})
        self.assertTrue(again["limited"])

    def test_why_nothing_qualifies_picks_incomplete_season(self):
        Fake.calls.clear()
        search = ROUTES["/seerr/api/v1/search"]
        ROUTES["/seerr/api/v1/search"] = (200, {"results": [search[1]["results"][2]]})   # Twin Peaks only
        ROUTES["/sonarr/api/v3/release"] = (200, [])
        try:
            r = self.call("why_nothing_qualifies", {"title": "twin peaks"})
        finally:
            del ROUTES["/sonarr/api/v3/release"]
            ROUTES["/seerr/api/v1/search"] = search
        self.assertEqual(r["title"], "Twin Peaks")
        self.assertEqual(r["season"], 2)                 # season 1 is complete, specials are skipped
        self.assertEqual(r["releases_found"], 0)
        self.assertTrue(any("seriesId=7" in c and "seasonNumber=2" in c for c in Fake.calls))

    def test_categorize(self):
        self.assertEqual(categorize("Maximum size: 5.7 GB, found 14 GB"), "too_big")
        self.assertEqual(categorize("Minimum size: 100 MB, found 50 MB"), "too_small")
        self.assertEqual(categorize("Not enough seeders: 0"), "no_seeders")
        self.assertEqual(categorize("Remux-1080p is not wanted in profile"), "quality_not_wanted")
        self.assertEqual(categorize("Release is blocklisted"), "blocklisted")
        self.assertEqual(categorize("something new"), "other")

    def test_remote_access(self):
        r = self.call("remote_access_check")
        self.assertEqual(r["jellyfin_from_outside"], "reachable")
        self.assertEqual(r["seerr_from_outside"], "not reachable")
        self.assertEqual(r["jellyfin_address"], PUBLIC_JF)            # allowed through redaction
        self.assertIn("their device", r["diagnosis"])
        self.probe_results = {}
        r = self.call("remote_access_check", app=self.build())
        self.assertIn("Escalate", r["diagnosis"])

    def test_escalate(self):
        r = self.call("escalate", {"symptom": "Twin Peaks S2 never came", "findings": "nothing under the cap",
                                   "suggestion": "allow a larger copy", "asked_by": "aunt-may"})
        self.assertTrue(r["recorded"])
        recs = Escalations(self.tmp.name).recent(1)
        self.assertEqual(recs[0]["asked_by"], "aunt-may")
        self.assertEqual(recs[0]["id"], r["id"])

    def test_hourly_cap(self):
        app = self.build(calls_per_hour=2)
        self.call("storage_level", app=app)
        self.call("storage_level", app=app)
        with self.assertRaises(ToolError):
            self.call("storage_level", app=app)

    def test_indexers_storage_cleanuparr(self):
        self.assertEqual(self.call("indexer_health"),
                         {"status": "some failing", "enabled": 2, "failing": 1, "health_issues": 0})
        storage = self.call("storage_level")
        self.assertIn(storage["level"], ("plenty", "getting full", "full"))
        self.assertRegex(storage["free"], r"^\d+(\.\d)? [GT]B$")
        self.assertTrue(0 <= storage["used_percent"] <= 100)
        self.assertEqual(self.call("cleanuparr_recent")["events"], [])

    def test_account_check(self):
        may = self.call("account_check", {"username": "@may"})
        self.assertEqual(may["jellyfin"]["account"], "working")
        self.assertEqual(may["jellyfin"]["libraries"], "all")
        self.assertEqual(may["jellyfin"]["streaming_cap_outside_home"], "8 Mbps")
        self.assertIn("preferred language", may["jellyfin"]["subtitles"])
        self.assertEqual(may["seerr"]["account"], "working")
        self.assertTrue(may["seerr"]["movies_approved_automatically"])
        self.assertTrue(may["seerr"]["can_pick_movie_profile"])
        self.assertEqual(may["seerr"]["movie_requests"], "3 of 10 movies used in the last 7 days")
        self.assertIn("limit reached", may["seerr"]["show_requests"])
        text = json.dumps(may)
        for secret in ("may@example.com", "aaaa1111", "requestCount", "2026-12-01"):
            self.assertNotIn(secret, text)

        ben = self.call("account_check", {"username": "Ben"})
        self.assertIn("wrong passwords", ben["jellyfin"]["account"])
        self.assertEqual(ben["jellyfin"]["libraries"], ["Movies"])
        self.assertFalse(ben["jellyfin"]["has_signed_in"])
        self.assertIn("first time they sign in", ben["seerr"]["account"])
        self.assertEqual(ben["seerr"]["after_first_sign_in"]["can_request_movies"], True)
        self.assertEqual(ben["seerr"]["after_first_sign_in"]["movies_approved_automatically"], False)

        self.assertFalse(self.call("account_check", {"username": "nobody"})["found"])

    def test_service_error_is_reported_not_leaked(self):
        ROUTES["/prowlarr/api/v1/indexer"] = (500, {"error": "boom at /config/x"})
        try:
            with self.assertRaises(ToolError) as cm:
                self.call("indexer_health")
        finally:
            ROUTES["/prowlarr/api/v1/indexer"] = (200, [{"enable": True}, {"enable": True}])
        self.assertIn("HTTP 500", str(cm.exception))
        self.assertNotIn("/config", str(cm.exception))

    def test_healthz(self):
        with TestClient(self.app.http_app()) as http:
            self.assertEqual(http.get("/healthz").status_code, 200)
        broken = create_app(make_cfg(self.base, self.tmp.name, missing=("JELLYFIN_KEY",)))
        with TestClient(broken.http_app()) as http:
            r = http.get("/healthz")
            self.assertEqual(r.status_code, 503)
            self.assertEqual(r.json()["missing"], ["JELLYFIN_KEY"])


class FixBase(DeskBase):
    """Fake services that record writes. Routes changed by a test are restored by setUp/tearDown."""

    def setUp(self):
        self.saved = dict(ROUTES)
        Fake.writes.clear()
        WRITES.clear()
        self.restarted = []
        super().setUp()

    def tearDown(self):
        ROUTES.clear()
        ROUTES.update(self.saved)
        WRITES.clear()
        super().tearDown()

    def build(self, **kw):
        def probe(url, path):
            raise ServiceError("unused")

        def restarter(name):
            self.restarted.append(name)
            self.states[name] = "running"
            return True, f"restart {name}: ok"
        return create_app(make_cfg(self.base, self.tmp.name, **kw), probe=probe, restarter=restarter,
                          svc_state=lambda name: self.states.get(name, "running"), sleep=lambda s: None)

    def writes(self, method=None):
        return [w for w in Fake.writes if method in (None, w[0])]



class FixTest(FixBase):
    """Each fix, its guard, its limit and the check it makes afterwards."""

    def test_refresh_library_and_limit(self):
        self.assertTrue(self.call("refresh_library")["done"])
        self.assertEqual([(m, p) for m, p, _, _ in self.writes()], [("POST", "/jellyfin/Library/Refresh")])
        again = self.call("refresh_library")
        self.assertTrue(again["limited"])
        self.assertEqual(len(self.writes()), 1)

    def test_refresh_metadata(self):
        r = self.call("refresh_metadata", {"title": "Dune"})
        self.assertEqual(r["refreshed"], "Dune (2021)")
        (m, p, q, _), = self.writes()
        self.assertEqual(p, "/jellyfin/Items/a1b2c3d4e5f60718293a4b5c6d7e8f90/Refresh")
        self.assertIn("metadataRefreshMode=FullRefresh", q)
        self.assertIn("replaceAllImages=true", q)
        self.assertNotIn("a1b2c3d4", json.dumps(r))

    def test_refresh_metadata_asks_which(self):
        ROUTES["/jellyfin/Items"] = (200, {"Items": [{"Name": "Dune", "ProductionYear": 2021, "Id": "x1"},
                                                     {"Name": "Dune", "ProductionYear": 1984, "Id": "x2"}]})
        r = self.call("refresh_metadata", {"title": "Dune"})
        self.assertFalse(r["done"])
        self.assertEqual(r["matches"], ["Dune (1984)", "Dune (2021)"])
        self.assertEqual(self.writes(), [])
        r = self.call("refresh_metadata", {"title": "Dune", "year": 1984})
        self.assertEqual(self.writes()[0][1], "/jellyfin/Items/x2/Refresh")

    def test_research_movie(self):
        WRITES[("POST", "/radarr/api/v3/command")] = (201, {"id": 123, "status": "queued"})
        ROUTES["/radarr/api/v3/command/123"] = (200, {"id": 123, "status": "completed"})
        r = self.call("research", {"title": "dune"})
        self.assertTrue(r["done"])
        self.assertEqual(r["search"], "finished")
        self.assertEqual(r["downloading_now"][0]["what"], "Dune (2021)")    # the queue is checked afterwards
        (m, p, _, body), = self.writes()
        self.assertEqual((m, p, body), ("POST", "/radarr/api/v3/command", {"name": "MoviesSearch", "movieIds": [10]}))
        self.assertTrue(self.call("research", {"title": "dune"})["limited"])

    def test_research_show_season_guards(self):
        ROUTES["/seerr/api/v1/search"] = (200, {"results": [self.saved["/seerr/api/v1/search"][1]["results"][2]]})
        WRITES[("POST", "/sonarr/api/v3/command")] = (201, {"id": 5})
        ROUTES["/sonarr/api/v3/command/5"] = (200, {"status": "completed"})
        self.assertIn("Every episode of season 1", self.call("research", {"title": "twin peaks", "season": 1})["reason"])
        self.assertIn("not monitored", self.call("research", {"title": "twin peaks", "season": 0})["reason"])
        r = self.call("research", {"title": "twin peaks", "season": 2})
        self.assertEqual(r["downloading_now"], [])
        self.assertIn("why_nothing_qualifies", r["note"])
        self.assertEqual(self.writes()[0][3], {"name": "SeasonSearch", "seriesId": 7, "seasonNumber": 2})

    def test_research_refuses_unmonitored(self):
        ROUTES["/radarr/api/v3/movie"] = (200, [{**self.saved["/radarr/api/v3/movie"][1][0], "monitored": False}])
        r = self.call("research", {"title": "dune"})
        self.assertIn("not monitored", r["reason"])
        self.assertEqual(self.writes(), [])

    def _early(self, **movie):
        ROUTES["/radarr/api/v3/qualityprofile"] = (200, [{"id": 6, "name": "Default"},
                                                         {"id": 8, "name": "Early Release - Temporary"}])
        ROUTES["/radarr/api/v3/queue"] = (200, {"records": []})
        ROUTES["/radarr/api/v3/movie"] = (200, [{**self.saved["/radarr/api/v3/movie"][1][0], "qualityProfileId": 8,
                                                 **movie}])
        ROUTES["/radarr/api/v3/movie/10"] = (200, {"id": 10, "qualityProfileId": 8})
        WRITES[("POST", "/radarr/api/v3/command")] = (201, {"id": 9})
        ROUTES["/radarr/api/v3/command/9"] = (200, {"status": "completed"})

        def switch(q, body):
            ROUTES["/radarr/api/v3/movie/10"] = (200, {"id": 10, "qualityProfileId": body["qualityProfileId"]})
            return 202, []
        WRITES[("PUT", "/radarr/api/v3/movie/editor")] = switch

    def test_promote_only_from_early_release(self):
        self._early(qualityProfileId=6)
        r = self.call("promote_early_release", {"title": "dune", "year": 2021})
        self.assertIn("isn't on Early Release", r["reason"])
        self._early(monitored=False, digitalRelease="2026-01-01T00:00:00Z")
        self.assertIn("not monitored", self.call("promote_early_release", {"title": "dune"})["reason"])
        self.assertEqual(self.writes(), [])

    def test_promote_after_release_date(self):
        self._early(digitalRelease="2026-01-10T00:00:00Z", physicalRelease="2099-01-01T00:00:00Z")
        r = self.call("promote_early_release", {"title": "dune", "year": 2021})
        self.assertTrue(r["done"])
        self.assertEqual(r["because"], "released 2026-01-10")
        self.assertEqual([(m, p, b) for m, p, _, b in self.writes()],
                         [("PUT", "/radarr/api/v3/movie/editor", {"movieIds": [10], "qualityProfileId": 6}),
                          ("POST", "/radarr/api/v3/command", {"name": "MoviesSearch", "movieIds": [10]})])
        self.assertTrue(self.call("promote_early_release", {"title": "dune"})["limited"])
        self.assertTrue(self.call("research", {"title": "dune"})["limited"])      # shared with re-searches
        self._early()
        self.assertIn("Early Release", self.call("find_title", {"title": "dune"})["matches"][0]["downloader"]["profile"])

    def test_promote_without_date_needs_proper_copies(self):
        self._early(physicalRelease="2099-01-01T00:00:00Z")
        r = self.call("promote_early_release", {"title": "dune"})
        self.assertIn("proper_copy_out", r["reason"])
        cam = {"title": "Dune.CAM", "size": 1_500_000_000, "seeders": 90, "approved": True,
               "quality": {"quality": {"name": "CAM"}}, "rejections": []}
        ROUTES["/radarr/api/v3/release"] = (200, [cam, {
            "title": "Dune.2021.1080p.WEB-DL.huge", "size": 9_000_000_000, "seeders": 40, "approved": False,
            "quality": {"quality": {"name": "WEBDL-1080p"}}, "rejections": ["WEBDL-1080p is not wanted in profile"]}])
        r = self.call("promote_early_release", {"title": "dune", "proper_copy_out": True})
        self.assertFalse(r["done"])
        self.assertEqual(r["proper_copies"], 0)                                  # too big for Default
        self.assertEqual(self.writes(), [])

        self.setUp_limits_cleared()
        ROUTES["/radarr/api/v3/release"] = (200, [cam, {
            "title": "Dune.2021.1080p.WEB-DL", "size": 3_000_000_000, "seeders": 12, "approved": False,
            "quality": {"quality": {"name": "WEBDL-1080p"}}, "rejections": ["WEBDL-1080p is not wanted in profile"]}])
        r = self.call("promote_early_release", {"title": "dune", "proper_copy_out": True})
        self.assertTrue(r["done"])
        self.assertEqual(r["because"], "1 proper copies found (WEBDL-1080p)")
        self.assertEqual(self.writes("PUT")[0][3], {"movieIds": [10], "qualityProfileId": 6})

    def setUp_limits_cleared(self):
        self.app = self.build()          # a fresh desk: in-memory limits start empty

    def test_subtitle_search(self):
        self.assertIn("isn't on the server", self.call("subtitle_search", {"title": "dune"})["reason"])
        ROUTES["/seerr/api/v1/search"] = (200, {"results": [self.saved["/seerr/api/v1/search"][1]["results"][2]]})
        ROUTES["/bazarr/api/episodes"] = (200, {"data": [{"missing_subtitles": []},
                                                         {"missing_subtitles": [{"name": "English", "code2": "en"}]}]})
        r = self.call("subtitle_search", {"title": "twin peaks"})
        self.assertEqual(r["episodes_missing_subtitles"], {"before": 1, "after": 1})
        (m, p, q, _), = self.writes()
        self.assertEqual((m, p, q), ("PATCH", "/bazarr/api/series", "seriesid=7&action=search-missing"))

    def test_subtitle_search_nothing_missing(self):
        ROUTES["/radarr/api/v3/movie"] = (200, [{**self.saved["/radarr/api/v3/movie"][1][0], "hasFile": True}])
        ROUTES["/bazarr/api/movies"] = (200, {"data": [{"missing_subtitles": []}]})
        r = self.call("subtitle_search", {"title": "dune"})
        self.assertTrue(r["nothing_missing"])
        self.assertEqual(self.writes(), [])

    def test_retry_request(self):
        self.assertIn("nothing to retry", self.call("retry_request", {"title": "dune"})["reason"])
        ROUTES["/seerr/api/v1/movie/438631"] = (200, {"mediaInfo": {"status": 2, "requests": [{"id": 55, "status": 4}]}})
        WRITES[("POST", "/seerr/api/v1/request/55/retry")] = (200, {"id": 55, "status": 2})
        r = self.call("retry_request", {"title": "dune", "year": 2021})
        self.assertEqual(r["request_now"], ["approved"])
        self.assertTrue(self.call("retry_request", {"title": "dune"})["limited"])
        self.assertEqual(len(self.writes()), 1)

    def test_cancel_refused_while_downloading_or_on_server(self):
        r = self.call("cancel_request", {"title": "dune", "year": 2021, "confirm": True})
        self.assertFalse(r["done"])
        self.assertTrue(r["escalate"])
        self.assertIn("downloading right now", r["reason"])
        r = self.call("cancel_request", {"title": "twin peaks", "year": 1990, "confirm": True})
        self.assertIn("on the server", r["reason"])
        self.assertEqual(self.writes(), [])

    def test_cancel_two_step(self):
        ROUTES["/radarr/api/v3/queue"] = (200, {"records": []})
        ROUTES["/seerr/api/v1/movie/438631"] = (200, {"mediaInfo": {"status": 3, "requests": [{"id": 77, "status": 2}]}})
        ROUTES["/radarr/api/v3/movie/10"] = (200, {"id": 10, "monitored": True})
        preview = self.call("cancel_request", {"title": "dune", "year": 2021})
        self.assertEqual(preview["would_cancel"], "Dune (2021)")
        self.assertEqual(self.writes(), [])

        def unmonitor(q, body):
            ROUTES["/radarr/api/v3/movie/10"] = (200, {"id": 10, "monitored": body["monitored"]})
            return 202, []

        def delete(q, body):
            ROUTES["/seerr/api/v1/movie/438631"] = (200, {"mediaInfo": {"status": 1, "requests": []}})
            return 204, ""
        WRITES[("PUT", "/radarr/api/v3/movie/editor")] = unmonitor
        WRITES[("DELETE", "/seerr/api/v1/request/77")] = delete
        r = self.call("cancel_request", {"title": "dune", "year": 2021, "confirm": True})
        self.assertTrue(r["done"])
        self.assertEqual(r["downloader"], "stopped looking for it")
        self.assertEqual(r["requests_left"], 0)
        self.assertEqual([(m, p, b) for m, p, _, b in self.writes()],
                         [("PUT", "/radarr/api/v3/movie/editor", {"movieIds": [10], "monitored": False}),
                          ("DELETE", "/seerr/api/v1/request/77", None)])
        self.assertFalse(any("/file" in p for _, p, _, _ in self.writes()))

    def test_restart_rules(self):
        r = self.call("restart_service", {"service": "jellyfin", "confirm": True})
        self.assertIn("is working", r["reason"])                       # healthy: refused
        self.assertIn("Only", self.call("restart_service", {"service": "gluetun", "confirm": True})["reason"])
        preview = self.call("restart_service", {"service": "bazarr"})    # setUp: bazarr exited
        self.assertEqual(preview["would_restart"], "Bazarr")
        self.assertEqual(self.restarted, [])
        r = self.call("restart_service", {"service": "bazarr", "confirm": True})
        self.assertTrue(r["working_now"])
        self.assertEqual(self.restarted, ["bazarr"])
        self.states["bazarr"] = "exited"                                 # broken again the same day
        r = self.call("restart_service", {"service": "bazarr", "confirm": True})
        self.assertTrue(r["escalate"])
        self.assertEqual(self.restarted, ["bazarr"])
        # persisted: a new desk process keeps the history
        self.assertTrue(self.call("restart_service", {"service": "bazarr", "confirm": True}, app=self.build())["escalate"])

    def test_restart_still_broken(self):
        ROUTES["/prowlarr/ping"] = (500, {})
        r = self.call("restart_service", {"service": "prowlarr", "confirm": True})
        self.assertEqual(self.restarted, ["prowlarr"])
        self.assertFalse(r["working_now"])
        self.assertIn("escalate", r["note"])


class ProposalTest(FixBase):
    MAGNET = "magnet:?xt=urn:btih:" + "c" * 40 + "&dn=Dune.2021.1080p.WEB-DL"

    def propose(self, **kw):
        args = {"title": "dune", "year": 2021, "source": "web", "release_title": "Dune.2021.1080p.WEB-DL",
                "why_missed": "not on our indexers", "link": self.MAGNET, "page_url": "https://example.org/t/1",
                "size_gb": 3.1, "seeders": 25, "quality": "WEBDL-1080p", "asked_by": "aunt-may", **kw}
        return self.call("propose_download", args)

    def test_candidates_listed(self):
        r = self.call("why_nothing_qualifies", {"title": "dune"})
        names = [x["release"] for x in r["candidates"]]
        self.assertNotIn("Dune.2160p", names)                          # 4K is never offered
        self.assertEqual(names[0], "Dune.1080p.BluRay")                 # most seeders first
        self.assertIn("Maximum size", r["candidates"][0]["turned_down_because"])

    def test_propose_validation(self):
        self.assertIn("magnet link", self.propose(link="ftp://example.org/x.torrent")["reason"])
        self.assertIn("magnet link", self.propose(link="magnet:?dn=no-hash")["reason"])
        page = self.propose(link="https://archive.org/details/TheTerrorOfTinyTown1938_802")["reason"]
        self.assertIn("not the .torrent file", page)
        self.assertIn("archive.org/download/<identifier>/<identifier>_archive.torrent", page)
        self.assertIn("page where", self.propose(page_url="")["reason"])
        self.assertIn("4K", self.propose(release_title="Dune.2021.2160p.UHD")["reason"])
        self.assertIn("season", self.propose(title="twin peaks", year=1990)["reason"])
        r = self.propose()
        self.assertTrue(r["done"])
        self.assertNotIn("btih", json.dumps(r))
        self.assertIn("already a proposal", self.propose()["reason"])
        st = self.call("proposal_status", {"title": "dune"})
        self.assertEqual(st["proposals"][0]["status"], "waiting for the admin")
        self.assertEqual(self.writes(), [])                             # filing downloads nothing

    def test_approve_indexer_copy(self):
        from overmind_desk.proposals import Proposals, approve
        from overmind_desk.services import Clients
        pid = self.propose(source="indexer", release_title="Dune.1080p.BluRay", link="", page_url="")["proposal"]
        props = Proposals(self.tmp.name)
        out = approve(Clients(make_cfg(self.base, self.tmp.name)), props, pid)
        self.assertIn("grabbed", out)
        self.assertEqual(self.writes("POST")[-1][1:], ("/radarr/api/v3/release", "", {"guid": "guid-bluray", "indexerId": 2}))
        self.assertEqual(props.get(pid)["status"], "approved")
        self.assertIn("already approved", approve(Clients(make_cfg(self.base, self.tmp.name)), props, pid))

    def test_approve_web_push_then_force(self):
        from overmind_desk.proposals import Proposals, approve
        from overmind_desk.services import Clients
        pid = self.propose()["proposal"]
        props, clients = Proposals(self.tmp.name), Clients(make_cfg(self.base, self.tmp.name))
        WRITES[("POST", "/radarr/api/v3/release/push")] = (200, [{"approved": False,
                                                                  "rejections": ["WEBDL-1080p is not wanted in profile"]}])
        ROUTES["/radarr/api/v3/downloadclient"] = (200, [{"enable": True, "implementation": "Transmission",
                                                          "fields": [{"name": "movieCategory", "value": "radarr"}]}])
        out = approve(clients, props, pid)
        self.assertIn("--force", out)
        self.assertEqual(props.get(pid)["status"], "pending")
        push = self.writes("POST")[-1]
        self.assertEqual((push[1], push[3]["magnetUrl"], push[3]["protocol"]),
                         ("/radarr/api/v3/release/push", self.MAGNET, "torrent"))
        out = approve(clients, props, pid, force=True)
        self.assertIn("forced", out)
        self.assertEqual(self.writes("RPC")[-1][3], {"filename": self.MAGNET, "labels": ["radarr"]})
        self.assertEqual(props.get(pid)["status"], "approved")

    def test_torrent_file_link(self):
        from overmind_desk.proposals import Proposals, approve
        from overmind_desk.services import Clients
        url = "https://archive.org/download/dune/dune_archive.torrent"
        pid = self.propose(link=url)["proposal"]
        WRITES[("POST", "/radarr/api/v3/release/push")] = (200, [{"approved": True}])
        self.assertIn("accepted", approve(Clients(make_cfg(self.base, self.tmp.name)), Proposals(self.tmp.name), pid))
        body = self.writes("POST")[-1][3]
        self.assertEqual(body["downloadUrl"], url)
        self.assertNotIn("magnetUrl", body)

    def test_decline_reason_reaches_status(self):
        from overmind_desk.proposals import Proposals
        pid = self.propose()["proposal"]
        Proposals(self.tmp.name).decide(pid, "declined", reason="that upload looks fake")
        st = self.call("proposal_status", {"title": "dune"})["proposals"][0]
        self.assertEqual((st["status"], st["admin_said"]), ("declined by the admin", "that upload looks fake"))


ARRIVAL = {"id": 329865, "mediaType": "movie", "title": "Arrival", "releaseDate": "2016-11-10"}
BEAR = {"id": 136315, "mediaType": "tv", "name": "The Bear", "firstAirDate": "2022-06-23", "mediaInfo": {"status": 4}}


class RequestTest(FixBase):
    """request_title: files under Kerrigan's Seerr account after a dry run; refuses duplicates, wrong
    seasons, misplaced Early Release and a used-up limit; logs who asked."""

    def setUp(self):
        super().setUp()
        ROUTES["/seerr/api/v1/search"] = (200, {"results": [ARRIVAL, BEAR,
                                                            {**ARRIVAL, "id": 1, "title": "Arrival II"}]})
        ROUTES["/seerr/api/v1/movie/329865"] = (200, {"releases": {"results": [
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "release_date": "2016-11-11T00:00:00.000Z"},
                                                   {"type": 4, "release_date": "2017-01-31T00:00:00.000Z"}]}]}})
        ROUTES["/seerr/api/v1/tv/136315"] = (200, {
            "seasons": [{"seasonNumber": n} for n in range(4)],
            "mediaInfo": {"status": 4, "seasons": [{"seasonNumber": 1, "status": 5}]}})
        ROUTES["/radarr/api/v3/qualityprofile"] = (200, [{"id": 6, "name": "Default"},
                                                         {"id": 8, "name": "Early Release - Temporary"}])
        WRITES[("POST", "/seerr/api/v1/request")] = (201, {"id": 501, "status": 2})

    def requests(self):
        return [w for w in self.writes("POST") if w[1] == "/seerr/api/v1/request"]

    def test_movie_dry_run_then_request(self):
        r = self.call("request_title", {"title": "arrival", "asked_by": "aunt-may"})
        self.assertFalse(r["done"])
        release = r["would_request"].pop("release")
        self.assertEqual(r["would_request"], {"title": "Arrival (2016)", "type": "movie", "profile": "Default"})
        self.assertEqual((release["stage"], release["digital"]), ("out", "2017-01-31"))
        self.assertEqual(r["your_limit"], "18 of 20 movies left this week")
        self.assertIn("asked_by_id (the sender's id", r["next"])
        self.assertEqual(self.requests(), [])
        r = self.call("request_title", {"title": "arrival", "confirm": True, "asked_by": "aunt-may",
                                        "asked_by_id": "123456789012345678"})
        self.assertTrue(r["done"])
        self.assertEqual(r["status"], "approved")
        self.assertEqual(self.requests()[0][3], {"mediaType": "movie", "mediaId": 329865, "is4k": False, "userId": 9})
        self.assertIn("one short line", r["next"])              # released: searching is true
        self.assertIn("searching for it now", r["next"])
        self.assertIn("Don't explain the updates on every request", r["next"])
        log = (Path(self.tmp.name) / "requests.jsonl").read_text()
        self.assertIn("aunt-may", log)
        self.assertIn("request 501 approved", log)
        entry = json.loads(log.splitlines()[-1])
        self.assertEqual((entry["asked_by_id"], entry["request_id"]), ("123456789012345678", 501))

    def test_show_needs_seasons_and_skips_ones_already_there(self):
        self.assertIn("which seasons", self.call("request_title", {"title": "The Bear"})["reason"])
        self.assertIn("no season 7", self.call("request_title", {"title": "The Bear", "seasons": [7]})["reason"])
        self.assertIn("already", self.call("request_title", {"title": "The Bear", "seasons": [1]})["reason"])
        r = self.call("request_title", {"title": "The Bear", "seasons": [1, 2, 3], "confirm": True})
        self.assertTrue(r["done"])
        self.assertEqual(r["requested"]["seasons"], [2, 3])
        self.assertEqual(self.requests()[0][3]["seasons"], [2, 3])

    def test_refusals(self):
        ROUTES["/seerr/api/v1/search"] = (200, {"results": [
            {"id": 438631, "mediaType": "movie", "title": "Dune", "releaseDate": "2021-09-15", "mediaInfo": {"status": 3}},
            {"id": 2, "mediaType": "movie", "title": "Dune", "releaseDate": "1984-12-14"}]})
        r = self.call("request_title", {"title": "Dune"})
        self.assertEqual([m["tmdb_id"] for m in r["matches"]], [438631, 2])             # ask which
        self.assertIn("already requested", self.call("request_title", {"title": "Dune", "tmdb_id": 438631})["reason"])
        self.assertIn("already requested", self.call("request_title", {"title": "Dune", "year": 2021})["reason"])
        ROUTES["/seerr/api/v1/search"] = (200, {"results": [ARRIVAL]})
        r = self.call("request_title", {"title": "Arrival", "early_release": True})
        self.assertIn("already out on digital", r["reason"])                           # Early Release refused
        ROUTES["/seerr/api/v1/user/9/quota"] = (200, {"movie": {"limit": 20, "used": 20, "restricted": True}})
        self.assertIn("used up", self.call("request_title", {"title": "Arrival"})["reason"])
        self.assertEqual(self.requests(), [])

    def test_early_release_in_theaters(self):
        ROUTES["/seerr/api/v1/search"] = (200, {"results": [ARRIVAL]})
        ROUTES["/seerr/api/v1/movie/329865"] = (200, {"releases": {"results": [
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "release_date": _days_ago(20) + "T00:00:00.000Z"},
                                                   {"type": 4, "release_date": "2999-01-01T00:00:00.000Z"}]}]}})
        dry = self.call("request_title", {"title": "Arrival"})
        self.assertEqual(dry["would_request"]["release"]["stage"], "in_theaters")
        self.assertIn("expected 2999-01-01", dry["would_request"]["release"]["advice"])
        r = self.call("request_title", {"title": "Arrival", "early_release": True, "confirm": True})
        self.assertTrue(r["done"])
        self.assertEqual(self.requests()[0][3]["profileId"], 8)
        self.assertIn("It's on Early Release", r["next"])

    def test_confirmation_matches_the_release_stage(self):
        from overmind_desk.fixes import _after_request
        theaters = _after_request("movie", {"profile": "Default",
                                            "release": {"stage": "in_theaters", "digital": "2999-01-01"}})
        self.assertIn("nothing downloads until the digital release (expected 2999-01-01)", theaters)
        self.assertNotIn("searching for it now", theaters)
        not_out = _after_request("movie", {"profile": "Default",
                                           "release": {"stage": "not_out", "theatrical": "2999-02-02"}})
        self.assertIn("It isn't out yet (in theaters 2999-02-02)", not_out)
        self.assertNotIn("searching for it now", not_out)
        self.assertIn("searching for it now", _after_request("tv", {"seasons": [1]}))

    def test_seerr_refusal_is_reported(self):
        WRITES[("POST", "/seerr/api/v1/request")] = (403, {"message": "Movie Quota exceeded."})
        r = self.call("request_title", {"title": "Arrival", "confirm": True})
        self.assertFalse(r["done"])
        self.assertIn("Quota exceeded", r["reason"])

    def test_account_setup(self):
        from overmind_desk.desk_requests import ensure_account
        from overmind_desk.services import Clients
        c, said = Clients(make_cfg(self.base, self.tmp.name)), []
        self.assertEqual(ensure_account(c, apply=True, out=said.append), 0)            # already set up
        self.assertIn("is set up", said[-1])
        self.assertEqual(self.writes("POST"), [])
        users = ROUTES["/seerr/api/v1/user"][1]["results"]
        ROUTES["/seerr/api/v1/user"] = (200, {"results": [u for u in users if u["id"] != 9]})
        WRITES[("POST", "/seerr/api/v1/user")] = (201, {"id": 12})
        self.assertEqual(ensure_account(c, apply=False, out=said.append), 0)
        self.assertEqual(self.writes("POST"), [])                                      # dry run writes nothing
        self.assertEqual(ensure_account(c, apply=True, out=said.append), 0)
        create, limit = self.writes("POST")
        self.assertEqual(create[3]["email"], "kerrigan@desk.invalid")
        self.assertEqual(limit[1], "/seerr/api/v1/user/12/settings/main")
        self.assertEqual(limit[3]["movieQuotaLimit"], 20)

    def test_no_desk_account(self):
        users = ROUTES["/seerr/api/v1/user"][1]["results"]
        ROUTES["/seerr/api/v1/user"] = (200, {"results": [u for u in users if u["id"] != 9]})
        r = self.call("request_title", {"title": "Arrival"})
        self.assertTrue(r["escalate"])


def _days_ago(n):
    import datetime as dt
    return (dt.date.today() - dt.timedelta(days=n)).isoformat()


FRESH = {"id": 1001, "title": "Fresh One", "releaseDate": "2026-09-01", "voteAverage": 7.5, "voteCount": 300,
         "overview": "A new one."}
STALE = {"id": 1002, "title": "Stale", "releaseDate": "2026-08-01", "voteAverage": 7.9, "voteCount": 900}
CULT = {"id": 2001, "title": "Cult Gem", "releaseDate": "1985-05-01", "voteAverage": 7.8, "voteCount": 900,
        "overview": "Odd and great."}
FAMOUS = {"id": 2002, "title": "Too Famous", "releaseDate": "1994-01-01", "voteAverage": 8.5, "voteCount": 30000}


class RecommendTest(FixBase):
    """discover_titles, more_like, scores (links survive redaction, IMDb fallback), Fresh Friday's
    candidates (new = out at home in the last two weeks; deep cuts old, known-but-not-famous, well
    reviewed), the posted record, and fresh_picks' limit."""

    def setUp(self):
        super().setUp()
        rt = "https://www.rottentomatoes.com/m/fresh_one"
        ROUTES.update({
            "/seerr/api/v1/search/keyword": (200, {"results": [{"id": 207317, "name": "christmas"}]}),
            "/seerr/api/v1/genres/movie": (200, [{"id": 16, "name": "Animation"}]),
            "/seerr/api/v1/discover/movies": (200, {"results": [FRESH, STALE, {**CULT, "mediaInfo": {"status": 5}},
                                                                CULT]}),
            "/seerr/api/v1/discover/tv": (200, {"results": [
                {"id": 3001, "name": "New Show", "firstAirDate": _days_ago(10), "voteAverage": 8.0}]}),
            "/seerr/api/v1/movie/1001": (200, {"title": "Fresh One", "releaseDate": "2026-09-01", "runtime": 101,
                                               "imdbId": "tt1000001", "releases": {"results": [{"iso_3166_1": "US",
                                               "release_dates": [{"type": 3, "release_date": "2026-09-01T00:00Z"},
                                                                 {"type": 4, "release_date": _days_ago(5) + "T00:00Z"}]}]}}),
            "/seerr/api/v1/movie/1002": (200, {"title": "Stale", "releases": {"results": [{"iso_3166_1": "US",
                                               "release_dates": [{"type": 4, "release_date": _days_ago(60) + "T00:00Z"}]}]}}),
            "/seerr/api/v1/movie/2001": (200, {"title": "Cult Gem", "releaseDate": "1985-05-01", "runtime": 94,
                                               "imdbId": "tt0088888"}),
            "/seerr/api/v1/movie/1001/ratingscombined": (200, {"rt": {"criticsScore": 92, "audienceScore": 88,
                                                                      "criticsRating": "Certified Fresh", "url": rt},
                                                               "imdb": {"criticsScore": 7.6}}),
            "/seerr/api/v1/movie/1001/recommendations": (200, {"results": [CULT, FAMOUS]}),
            "/seerr/api/v1/movie/1001/similar": (200, {"results": [STALE]}),
            "/seerr/api/v1/tv/3001": (200, {"name": "New Show", "firstAirDate": _days_ago(10),
                                            "externalIds": {"imdbId": "tt3000001"}}),
            "/seerr/api/v1/tv/3001/ratings": (200, {"criticsScore": 90, "url": "https://www.rottentomatoes.com/tv/new_show"}),
        })
        self.saved_tv = ROUTES["/seerr/api/v1/discover/tv"]

    def test_discover(self):
        r = self.call("discover_titles", {"keyword": "christmas"})
        self.assertEqual([t["title"] for t in r["titles"]][:2], ["Fresh One", "Stale"])
        self.assertEqual(r["titles"][2]["on_server"], "yes")
        self.assertIn("keywords=207317", next(u for u in Fake.calls if "/discover/movies" in u))
        self.assertIn("genres", self.call("discover_titles", {"genre": "Westerns"}))

    def test_scores_keep_review_links(self):
        r = self.call("scores", {"titles": [{"tmdb_id": 1001, "media_type": "movie"},
                                            {"tmdb_id": 2001, "media_type": "movie"},
                                            {"tmdb_id": 3001, "media_type": "tv"}]})
        fresh, cult, show = r["titles"]
        self.assertEqual(fresh["link"], "https://www.rottentomatoes.com/m/fresh_one")      # not "[link]"
        self.assertEqual((fresh["rt_critics"], fresh["rt_label"]), (92, "Certified Fresh"))
        self.assertEqual(fresh["reception"], "critics love it")
        self.assertIn("no Rotten Tomatoes score", cult["reception"])
        from overmind_desk.recommend import reception
        self.assertEqual(reception(66, 81, "Fresh"), "critics mixed")                 # Home Alone
        self.assertIn("audiences like it far more", reception(35, 89, "Rotten"))      # Super Troopers
        self.assertEqual(reception(79, 80, "Certified Fresh"), "critics love it")
        self.assertEqual(cult["link"], "https://www.imdb.com/title/tt0088888/")           # IMDb fallback
        self.assertIsNone(cult["rt_critics"])
        self.assertEqual(show["link"], "https://www.rottentomatoes.com/tv/new_show")

    def test_scores_by_title(self):
        ROUTES["/seerr/api/v1/search"] = (200, {"results": [{**CULT, "mediaType": "movie"}]})
        r = self.call("scores", {"titles": [{"title": "Cult Gem", "year": 1985}]})
        self.assertEqual(r["titles"][0]["link"], "https://www.imdb.com/title/tt0088888/")

    def test_downloading_shows_in_on_server(self):
        saved = dict(ROUTES)
        ROUTES["/radarr/api/v3/movie"] = (200, [{"id": 12, "title": "Fresh One", "tmdbId": 1001}])
        ROUTES["/radarr/api/v3/queue"] = (200, {"records": [
            {"movieId": 12, "movie": {"title": "Fresh One"}, "size": 1000, "sizeleft": 600,
             "status": "downloading", "trackedDownloadState": "downloading", "timeleft": "00:20:00"}]})
        try:
            r = self.call("scores", {"titles": [{"tmdb_id": 1001, "media_type": "movie"},
                                                {"tmdb_id": 2001, "media_type": "movie"}]})
        finally:
            ROUTES.clear(); ROUTES.update(saved)
        self.assertEqual(r["titles"][0]["on_server"], "downloading now, 40%, 00:20:00 left")
        self.assertEqual(r["titles"][1]["on_server"], "no")

    def test_more_like(self):
        r = self.call("more_like", {"title": "Fresh One", "tmdb_id": 1001, "media_type": "movie"})
        self.assertEqual([t["title"] for t in r["titles"]], ["Cult Gem", "Too Famous", "Stale"])

    def test_fresh_picks_and_posted(self):
        from overmind_desk import recommend
        from overmind_desk.services import Clients
        c = Clients(make_cfg(self.base, self.tmp.name))
        r = recommend.fresh_picks(c)
        self.assertEqual([t["title"] for t in r["new"]], ["Fresh One", "New Show"])        # Stale: out 60 days ago
        self.assertEqual([t["title"] for t in r["deep_cuts"]], ["Cult Gem"])               # not Too Famous
        self.assertEqual(r["deep_cuts"][0]["why"], "if you like Fresh One")
        self.assertTrue(recommend.fresh_posted(c, [1001, 2001])["done"])
        r = recommend.fresh_picks(c)
        self.assertEqual([t["title"] for t in r["new"]], ["New Show"])
        self.assertEqual(r["deep_cuts"], [])

    def test_fresh_picks_limit(self):
        self.call("fresh_picks")
        self.assertIn("30 minutes", self.call("fresh_picks")["reason"])
        self.assertTrue(any("query=cult%20film" in u for u in Fake.calls))           # no '+': Seerr rejects it

    def test_failed_fresh_picks_can_retry(self):
        ROUTES["/seerr/api/v1/discover/tv"] = (400, {"message": "bad"})
        with self.assertRaises(ToolError):
            self.call("fresh_picks")
        ROUTES["/seerr/api/v1/discover/tv"] = self.saved_tv
        self.assertIn("new", self.call("fresh_picks"))


class GuideTest(DeskBase):
    """The pinned post rendered from start-here.md with live settings, and its updates."""

    def setUp(self):
        super().setUp()
        from overmind_desk import guide
        self.guide = guide
        self.cfg = make_cfg(self.base, self.tmp.name)
        self.clients = __import__("overmind_desk.services", fromlist=["Clients"]).Clients(self.cfg)
        self.d = guide.Discord.__new__(guide.Discord)
        self.d.hook, self.d.msg, self.d.t = f"{self.base}/discord", "123", 5
        self.saved = dict(ROUTES)
        Fake.writes = []

    def tearDown(self):
        ROUTES.clear()
        ROUTES.update(self.saved)
        super().tearDown()

    def rendered(self):
        return self.guide.render(self.guide.TEMPLATE.read_text(), self.guide.live_settings(self.clients), self.cfg)

    def pinned(self, embeds):
        ROUTES["/discord/messages/123"] = (200, {"id": "123", "embeds": embeds})

    def sync(self, apply=True):
        out = []
        return self.guide.sync(self.clients, self.cfg, self.d, apply, out.append), out

    def test_render_fills_live_values(self):
        embeds, problems = self.rendered()
        self.assertEqual(problems, [])
        text = self.guide.as_text(embeds)
        self.assertIn("**Limit:** 10 movies and 5 seasons per person per week.", text)
        self.assertIn("for **30 days**", text)
        self.assertIn("for **14 days**", text)
        self.assertIn("subtitles (English, Spanish)", text)
        self.assertIn(PUBLIC_JF, text)
        self.assertNotIn("{{", text)
        self.assertLessEqual(sum(len(e["title"]) + len(e["description"]) for e in embeds), 6000)

    def test_day_counts_follow_maintainerr(self):
        ROUTES["/maintainerr/api/rules"] = (200, maintainerr_rules(days=45))
        embeds, problems = self.rendered()
        self.assertEqual(problems, [])
        self.assertIn("for **45 days**", self.guide.as_text(embeds))

    def test_changed_rule_shape_is_a_problem(self):
        ROUTES["/maintainerr/api/rules"] = (200, maintainerr_rules(show_extra=[_rule(1, 1, 2, 1)]))
        _, problems = self.rendered()
        self.assertTrue(any("rules changed" in p for p in problems))

    def test_publishes_then_stays_quiet(self):
        self.pinned([{"title": "old", "description": "old"}])
        code, out = self.sync()
        self.assertEqual(code, 0)
        patch = [w for w in Fake.writes if w[0] == "PATCH"]
        self.assertEqual(patch[0][1], "/discord/messages/123")
        posted = [w[3]["content"] for w in Fake.writes if w[0] == "POST"]
        self.assertTrue(posted[0].startswith("📌 The pinned start-here post was updated"))
        self.pinned(patch[0][3]["embeds"])            # Discord now has what was sent
        Fake.writes = []
        code, out = self.sync()
        self.assertEqual((code, Fake.writes), (0, []))
        self.assertIn("up to date", out[-1])

    def test_hand_edit_is_not_overwritten_and_pings_once(self):
        embeds, _ = self.rendered()
        self.pinned(embeds)
        self.sync()                                    # records what's published
        self.pinned([dict(e, description=e["description"] + " (edited)") if i == 0 else e
                     for i, e in enumerate(embeds)])
        ROUTES["/maintainerr/api/rules"] = (200, maintainerr_rules(days=45))
        Fake.writes = []
        code, _ = self.sync()
        self.assertEqual(code, 1)
        self.assertFalse([w for w in Fake.writes if w[0] == "PATCH"])
        ping = [w[3] for w in Fake.writes if w[0] == "POST"]
        self.assertIn("edited in Discord", ping[0]["content"])
        self.assertTrue(ping[0]["content"].startswith("<@42> "))
        self.assertEqual(ping[0]["allowed_mentions"], {"users": ["42"]})
        Fake.writes = []
        self.sync()
        self.assertEqual(Fake.writes, [])              # same problem: no second ping

    def test_dry_run_changes_nothing(self):
        self.pinned([{"title": "old", "description": "old"}])
        code, out = self.sync(apply=False)
        self.assertEqual((code, Fake.writes), (0, []))
        self.assertIn("dry run", out[-1])

    def test_server_guide_tool(self):
        r = self.call("server_guide")
        self.assertIn("4. What gets deleted", r["guide"])
        self.assertIn(PUBLIC_JF, r["guide"])           # the public address survives redaction
        self.assertEqual(r["live_settings"]["leaving_soon_days"], 14)
        self.assertEqual(r["live_settings"]["subtitle_languages"], ["English", "Spanish"])
        self.assertTrue(any(d.startswith("Shows (the whole show): deleted once someone has started")
                            for d in r["live_settings"]["deletion"]))
        self.assertNotIn("0123456789abcdef", json.dumps(r))
        self.assertNotIn("out of date", r["note"])


class RestartLogTest(unittest.TestCase):
    def test_limits(self):
        from overmind_desk.restarts import RestartLog
        now = [time.mktime((2026, 12, 5, 9, 0, 0, 0, 0, -1))]
        with tempfile.TemporaryDirectory() as d:
            log = RestartLog(d, clock=lambda: now[0])
            self.assertEqual(log.claim("jellyfin"), "")
            self.assertIn("already restarted today", log.claim("jellyfin"))
            now[0] += 600
            self.assertEqual(log.claim("seerr"), "")
            self.assertIn("daily limit", log.claim("radarr"))
            now[0] = time.mktime((2026, 12, 6, 0, 30, 0, 0, 0, -1))      # next day
            self.assertEqual(log.claim("radarr"), "")
            now[0] = time.mktime((2026, 12, 5, 23, 50, 0, 0, 0, -1))     # an hour rule across midnight
            log2 = RestartLog(d + "/b", clock=lambda: now[0])
            log2.claim("sonarr")
            now[0] += 1200
            self.assertIn("less than an hour", log2.claim("sonarr"))


class FillEnvTest(unittest.TestCase):
    SERVE = {"AllowFunnel": {"h.example.ts.net:8443": True, "h.example.ts.net:10000": True,
                             "h.example.ts.net:443": True},
             "Web": {"h.example.ts.net:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8096"}}},
                     "h.example.ts.net:10000": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:5055"}}},
                     "h.example.ts.net:18789": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:18789"}}},
                     "h.example.ts.net:443": {"Handlers": {"/x/": {"Path": "/srv/demo"}}}}}

    def test_funnel_urls(self):
        from overmind_desk.fill_env import funnel_urls
        self.assertEqual(funnel_urls(self.SERVE), {"8096": "https://h.example.ts.net:8443",
                                                   "5055": "https://h.example.ts.net:10000"})

    def test_fill_never_overwrites(self):
        from overmind_desk.fill_env import fill, sources
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "var/lib/overmind/sonarr/config").mkdir(parents=True)
            (root / "var/lib/overmind/sonarr/config/config.xml").write_text(
                "<Config><ApiKey>sonarrkey</ApiKey></Config>")
            (root / "opt/overmind/services/transmission").mkdir(parents=True)
            (root / "opt/overmind/services/transmission/.env").write_text("USER=tu\nPASS='tp'\n")
            (root / "var/lib/overmind/disk-check").mkdir(parents=True)
            (root / "var/lib/overmind/disk-check/discord.env").write_text(
                "DISCORD_WEBHOOK_URL='https://discord.com/api/webhooks/1/tok'\n")
            jf = root / "jf"
            jf.write_text("jfkey\n")
            env = root / "env"
            env.write_text("# comment\nOVERMIND_DESK_SONARR_KEY=\nOVERMIND_DESK_RADARR_KEY=\n"
                           "OVERMIND_DESK_TRANSMISSION_USER=already\nOVERMIND_DESK_TRANSMISSION_PASS=\n"
                           "OVERMIND_DESK_JELLYFIN_KEY=\nOVERMIND_DESK_JELLYFIN_PUBLIC_URL=\n"
                           "OVERMIND_DESK_GUIDE_WEBHOOK_URL=\n")
            env.chmod(0o640)
            filled, empty = fill(str(env), sources(root, str(jf), self.SERVE))
            text = env.read_text()
            self.assertIn("OVERMIND_DESK_SONARR_KEY=sonarrkey\n", text)
            self.assertIn("OVERMIND_DESK_TRANSMISSION_USER=already\n", text)   # set: untouched
            self.assertIn("OVERMIND_DESK_TRANSMISSION_PASS=tp\n", text)
            self.assertIn("OVERMIND_DESK_JELLYFIN_KEY=jfkey\n", text)
            self.assertIn("OVERMIND_DESK_JELLYFIN_PUBLIC_URL=https://h.example.ts.net:8443\n", text)
            self.assertIn("OVERMIND_DESK_GUIDE_WEBHOOK_URL=https://discord.com/api/webhooks/1/tok\n", text)
            self.assertTrue(text.startswith("# comment\n"))
            self.assertEqual(empty, ["OVERMIND_DESK_RADARR_KEY"])
            self.assertEqual(env.stat().st_mode & 0o777, 0o640)


class RedactTest(unittest.TestCase):
    def test_review_links(self):
        r = Redactor([PUBLIC_JF])
        for url in ("https://www.rottentomatoes.com/m/klaus", "https://www.rottentomatoes.com/tv/the_bear/s02",
                    "https://www.imdb.com/title/tt0038650/"):
            self.assertEqual(r(f"see {url} now"), f"see {url} now")
        self.assertEqual(r("https://www.rottentomatoes.com/search?search=x"), "[link]")
        self.assertEqual(r("https://evil.example/m/https://www.imdb.com/title/tt1234567/"), "[link]")
        self.assertEqual(r("[Klaus](<https://www.rottentomatoes.com/m/klaus>)"),
                         "[Klaus](<https://www.rottentomatoes.com/m/klaus>)")

    def test_redaction(self):
        r = Redactor([PUBLIC_JF])
        self.assertEqual(r("key 0123456789abcdef0123456789abcdef here"), "key [key] here")
        self.assertEqual(r("at 10.20.30.40:5555"), "at [address]")
        self.assertEqual(r("Sonarr 4.0.20.3014"), "Sonarr 4.0.20.3014")
        self.assertEqual(r("host overmind-01 and gluetun"), "host [server] and [server]")
        self.assertEqual(r("see http://sonarr:8989/x"), "see [link]")
        self.assertEqual(r(f"go to {PUBLIC_JF}"), f"go to {PUBLIC_JF}")
        self.assertEqual(r("file /mnt/library/movies/Dune (2021)/Dune.mkv"), "file [path]")
        self.assertEqual(r("Found executable file /downloads/x.exe"), "Found executable file [path]")
        self.assertEqual(r({"a": ["/config/app.db"]}), {"a": ["[path]"]})
        self.assertEqual(r("3/4 episodes, 50/50 split"), "3/4 episodes, 50/50 split")


if __name__ == "__main__":
    unittest.main()


class ReleaseTest(unittest.TestCase):
    """The release stage from TMDb's dates: US first, and an old theatrical-only film counts as out."""

    def stage(self, *dates, today="2026-12-09"):
        from overmind_desk.release import movie_release
        results = {}
        for kind, day, cc in dates:
            results.setdefault(cc, []).append({"type": kind, "release_date": day + "T00:00:00.000Z"})
        return movie_release({"releases": {"results": [{"iso_3166_1": cc, "release_dates": v}
                                                       for cc, v in results.items()]}}, today)

    def test_stages(self):
        self.assertEqual(self.stage()["stage"], "unknown")
        r = self.stage((3, "2027-03-01", "US"))
        self.assertEqual((r["stage"], r["theatrical"]), ("not_out", "2027-03-01"))
        r = self.stage((3, "2026-11-20", "FR"), (3, "2026-11-27", "US"), (4, "2027-01-20", "FR"), (4, "2027-01-06", "US"))
        self.assertEqual((r["stage"], r["theatrical"], r["digital"], r["digital_out"]),
                         ("in_theaters", "2026-11-27", "2027-01-06", False))                     # US dates first
        self.assertIn("Early Release", r["advice"])
        r = self.stage((3, "2026-10-01", "US"), (4, "2026-12-01", "GB"))
        self.assertEqual((r["stage"], r["digital_out"]), ("out", True))                          # digital anywhere
        r = self.stage((3, "1958-05-09", "US"))
        self.assertEqual(r["stage"], "out")                                                     # Vertigo: no digital date


class SwitchEarlyReleaseTest(FixBase):
    """switch_to_early_release: only a requested movie on Default, in theaters, with nothing on the server or
    downloading; a dry run, then the profile change and a search."""

    def setUp(self):
        super().setUp()
        ROUTES["/radarr/api/v3/queue"] = (200, {"records": []})
        ROUTES["/radarr/api/v3/qualityprofile"] = (200, [{"id": 6, "name": "Default"},
                                                         {"id": 8, "name": "Early Release - Temporary"}])
        ROUTES["/radarr/api/v3/movie/10"] = (200, {"id": 10, "qualityProfileId": 8})
        self.theaters(_days_ago(10))

    def theaters(self, day, digital="2999-01-01"):
        ROUTES["/seerr/api/v1/movie/438631"] = (200, {"mediaInfo": {"status": 3}, "releases": {"results": [
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "release_date": day + "T00:00:00.000Z"},
                                                   {"type": 4, "release_date": digital + "T00:00:00.000Z"}]}]}})

    def test_dry_run_then_switch(self):
        r = self.call("switch_to_early_release", {"title": "Dune", "year": 2021})
        self.assertEqual((r["done"], r["would_switch"]), (False, "Dune (2021)"))
        self.assertEqual(self.writes(), [])
        r = self.call("switch_to_early_release", {"title": "Dune", "year": 2021, "confirm": True, "asked_by": "may"})
        self.assertTrue(r["done"])
        put = [w for w in self.writes("PUT") if w[1] == "/radarr/api/v3/movie/editor"]
        self.assertEqual(put[0][3], {"movieIds": [10], "qualityProfileId": 8})
        self.assertTrue(any(w[1] == "/radarr/api/v3/command" for w in self.writes("POST")))
        self.assertIn("switched to Early Release", (Path(self.tmp.name) / "requests.jsonl").read_text())

    def test_refusals(self):
        self.theaters("2021-09-15", "2021-10-21")
        self.assertIn("already out", self.call("switch_to_early_release", {"title": "Dune", "confirm": True})["reason"])
        self.theaters("2999-01-01")
        self.assertIn("isn't in theaters", self.call("switch_to_early_release", {"title": "Dune"})["reason"])
        self.theaters(_days_ago(10))
        movies = ROUTES["/radarr/api/v3/movie"][1]
        ROUTES["/radarr/api/v3/movie"] = (200, [{**movies[0], "qualityProfileId": 8}])
        self.assertIn("already on Early Release", self.call("switch_to_early_release", {"title": "Dune"})["reason"])
        ROUTES["/radarr/api/v3/movie"] = (200, [{**movies[0], "hasFile": True}])
        self.assertIn("already on the server", self.call("switch_to_early_release", {"title": "Dune"})["reason"])
        self.assertEqual(self.writes(), [])


def _iso_ago(hours):
    import datetime as dt
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class UpdatesTest(FixBase):
    """The request updates: a first run posts nothing; then ready (with the mention from the request log or
    the Seerr name), failed, stuck with near-misses (quiet until something new), stage changes, and the
    Early Release cam then proper copy. Posts that fail are retried."""

    def setUp(self):
        super().setUp()
        from overmind_desk import updates
        from overmind_desk.services import Clients
        self.updates, self.c = updates, Clients(make_cfg(self.base, self.tmp.name))
        self.posts, self.post_ok, self.alerts, self.code = [], True, [], None
        ROUTES["/radarr/api/v3/queue"] = (200, {"records": []})
        ROUTES["/radarr/api/v3/qualityprofile"] = (200, [{"id": 6, "name": "Default"},
                                                         {"id": 8, "name": "Early Release - Temporary"}])
        ROUTES["/radarr/api/v3/movie"] = (200, [
            {"id": 20, "title": "Arrival", "year": 2016, "tmdbId": 329865, "monitored": True, "hasFile": False,
             "qualityProfileId": 6},
            {"id": 10, "title": "Dune", "year": 2021, "tmdbId": 438631, "monitored": True, "hasFile": False,
             "runtime": 155, "qualityProfileId": 6}])
        ROUTES["/seerr/api/v1/movie/438631"] = (200, {"title": "Dune", "releases": {"results": [
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "release_date": "2021-10-22T00:00:00.000Z"},
                                                   {"type": 4, "release_date": "2021-10-22T00:00:00.000Z"}]}]}})
        ROUTES["/seerr/api/v1/movie/329865"] = (200, {"title": "Arrival"})
        ROUTES["/seerr/api/v1/movie/1"] = (200, {"title": "Arrival II", "releaseDate": "2018-01-01"})
        self.requests = [
            {"id": 101, "status": 2, "type": "movie", "createdAt": _iso_ago(1), "media": {"tmdbId": 329865},
             "requestedBy": {"id": 9, "displayName": "Kerrigan"}},
            {"id": 102, "status": 2, "type": "movie", "createdAt": _iso_ago(24), "media": {"tmdbId": 438631},
             "requestedBy": {"id": 5, "displayName": "May"}},
            {"id": 103, "status": 4, "type": "movie", "createdAt": _iso_ago(30), "media": {"tmdbId": 1},
             "requestedBy": {"id": 6, "displayName": "Ben"}}]
        self.set_requests()
        (Path(self.tmp.name) / "requests.jsonl").write_text(json.dumps(
            {"time": "2026-12-09T09:00:00-0600", "title": "Arrival (2016)", "asked_by": "ember",
             "asked_by_id": "777777777777777777", "request_id": 101, "result": "request 101 approved"}) + "\n")

    def set_requests(self):
        ROUTES["/seerr/api/v1/request"] = (200, {"results": list(self.requests)})

    def test_mention_falls_back_to_the_id_logged_under_the_same_name(self):
        from overmind_desk import updates
        log = Path(self.tmp.name) / "requests.jsonl"
        with log.open("a") as f:
            f.write(json.dumps({"title": "Sicario (2015)", "asked_by": "ember", "asked_by_id": "",
                                "request_id": 104, "result": "request 104 approved"}) + "\n")
            f.write(json.dumps({"title": "Heat (1995)", "asked_by": "someone-else", "asked_by_id": "",
                                "request_id": 105, "result": "request 105 approved"}) + "\n")
        look = updates.Run(self.c)
        kerrigan = {"id": look.me}
        self.assertEqual(look.who({"id": 104, "requestedBy": kerrigan}), "<@777777777777777777> ")
        self.assertEqual(look.who({"id": 105, "requestedBy": kerrigan}), "someone-else: ")

    def post(self, text):
        if self.post_ok:
            self.posts.append(text)
        return self.post_ok

    def run_once(self, apply=True, hours_later=0):
        said = []
        self.code = self.updates.run(self.c, apply, post=self.post, now=time.time() + hours_later * 3600,
                                     out=said.append, alert=self.alert)
        return said

    def alert(self, text):
        self.alerts.append(text)
        return True

    def set_movie(self, movie_id, **fields):
        movies = ROUTES["/radarr/api/v3/movie"][1]
        ROUTES["/radarr/api/v3/movie"] = (200, [{**m, **fields} if m["id"] == movie_id else m for m in movies])

    def test_first_run_posts_nothing_then_changes_post(self):
        self.assertIn("posted nothing", self.run_once()[0])
        self.assertEqual(self.posts, [])
        self.set_movie(20, hasFile=True, movieFile={"quality": {"quality": {"name": "Bluray-1080p"}}})
        self.run_once()
        stuck, ready = self.posts                                                       # oldest request first
        self.assertEqual(ready, "🎬 <@777777777777777777> **Arrival (2016)** is ready to watch on Jellyfin.")
        self.assertTrue(stuck.startswith("🔎 May: nothing for **Dune (2021)** fits"))
        self.assertIn("too big for the server (limit", stuck)
        self.assertNotIn("2160p", stuck)                                                # 4K is never offered
        self.assertFalse(any("Arrival II" in p for p in self.posts))                    # failed before the first run
        self.run_once()
        self.run_once(hours_later=24 * 4)                                               # same near-misses: quiet
        self.assertEqual(len(self.posts), 2)

    def test_failed_and_stage_posts(self):
        self.run_once()
        self.requests.append({"id": 104, "status": 4, "type": "movie", "createdAt": _iso_ago(0.5),
                              "media": {"tmdbId": 1}, "requestedBy": {"id": 6, "displayName": "Ben"}})
        ROUTES["/seerr/api/v1/movie/329865"] = (200, {"title": "Arrival", "releases": {"results": [
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "release_date": _days_ago(10) + "T00:00:00.000Z"}]}]}})
        self.set_requests()
        self.run_once(hours_later=7)
        failed = [p for p in self.posts if "didn't reach" in p]
        self.assertEqual(failed, ["⚠️ Ben: the request for **Arrival II (2018)** didn't reach the downloader. Reply "
                                  "here and Kerrigan can retry it."])
        theaters = [p for p in self.posts if "still in theaters" in p]
        self.assertEqual(len(theaters), 1)
        self.assertIn("<@777777777777777777> **Arrival (2016)** is still in theaters (no digital release date yet)",
                      theaters[0])

    def test_cam_then_proper_copy(self):
        self.run_once()
        self.set_movie(20, hasFile=True, qualityProfileId=8, movieFile={"quality": {"quality": {"name": "TELESYNC"}}})
        self.run_once()
        self.assertIn("a cam copy of **Arrival (2016)**", self.posts[-1])
        self.set_movie(20, hasFile=True, qualityProfileId=6, movieFile={"quality": {"quality": {"name": "WEBDL-1080p"}}})
        self.run_once()
        self.assertIn("the proper copy of **Arrival (2016)** has replaced the cam", self.posts[-1])
        self.assertFalse(any("is ready to watch" in p for p in self.posts))

    def test_failed_posts_exit_1_and_ping_the_admin_once_a_day(self):
        self.run_once()
        self.assertEqual(self.code, 0)
        self.set_movie(20, hasFile=True, movieFile={"quality": {"quality": {"name": "Bluray-1080p"}}})
        self.post_ok = False
        said = self.run_once()
        self.assertEqual(self.code, 1)
        self.assertEqual(len(self.alerts), 1)
        self.assertRegex(self.alerts[0], r"aren't reaching this channel: \d waiting, failing since ")
        self.assertIn("pinged the admin in the channel", said)
        self.run_once(hours_later=1)                       # still failing: exit 1, no second ping yet
        self.assertEqual((self.code, len(self.alerts)), (1, 1))
        self.run_once(hours_later=25)                      # a day on: pinged again
        self.assertEqual((self.code, len(self.alerts)), (1, 2))
        self.post_ok = True
        self.run_once(hours_later=26)                      # works again: the late post goes out, state clears
        self.assertEqual(self.code, 0)
        self.assertTrue(any("**Arrival (2016)** is ready" in p for p in self.posts))
        self.assertNotIn("post_failures", json.loads((Path(self.tmp.name) / "updates.json").read_text()))

    def test_no_webhook_means_no_alert_function(self):
        self.assertIsNone(self.updates.alert_with_webhook(self.c.cfg))

    def test_dry_run_changes_nothing_and_failed_posts_retry(self):
        self.run_once()
        state = (Path(self.tmp.name) / "updates.json").read_text()
        self.set_movie(20, hasFile=True, movieFile={"quality": {"quality": {"name": "Bluray-1080p"}}})
        said = self.run_once(apply=False)
        self.assertTrue(any("would post" in x and "Arrival" in x for x in said))
        self.assertEqual((Path(self.tmp.name) / "updates.json").read_text(), state)
        self.post_ok = False
        self.run_once()
        self.post_ok = True
        self.run_once()
        self.assertEqual(sum("Arrival (2016)** is ready" in p for p in self.posts), 1)


class FreshRequestsTest(RecommendTest):
    """Fresh Friday takes in the week's requests: listed by title, used as deep-cut anchors, never offered."""

    def test_requested_this_week(self):
        from overmind_desk import recommend
        from overmind_desk.services import Clients
        ROUTES["/seerr/api/v1/request"] = (200, {"results": [
            {"id": 1, "status": 2, "type": "movie", "createdAt": _iso_ago(30), "media": {"tmdbId": 1002},
             "requestedBy": {"id": 3}},
            {"id": 2, "status": 2, "type": "movie", "createdAt": _iso_ago(24 * 20), "media": {"tmdbId": 1001}}]})
        ROUTES["/seerr/api/v1/movie/1002/recommendations"] = (200, {"results": [
            {**CULT, "id": 2003, "title": "Other Gem"}]})
        ROUTES["/seerr/api/v1/movie/2003"] = (200, {"title": "Other Gem", "releaseDate": "1985-05-01"})
        r = recommend.fresh_picks(Clients(make_cfg(self.base, self.tmp.name)))
        self.assertEqual(r["requested_this_week"], ["Stale"])
        self.assertIn("since Stale was requested this week", [d["why"] for d in r["deep_cuts"]])
        self.assertNotIn("May", json.dumps(r))
