"""overmind-desk against one fake HTTP server standing in for every service
(real response shapes, routed by path prefix), through FastMCP's in-memory
client: the tool list, health with a stopped container and the VPN state,
title lookup across Seerr/Radarr/Jellyfin, queue wording, the release
explanation and its per-title limit, remote access diagnosis, escalations,
the hourly cap, redaction, and /healthz.
  cd services/overmind-desk && python -m unittest discover -s tests -v"""
import asyncio
import json
import sys
import tempfile
import threading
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
    "/jellyfin/Items": (200, {"Items": [{"Name": "Dune", "ProductionYear": 2021}]}),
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
    "/prowlarr/api/v1/health": (200, []),
    "/prowlarr/api/v1/indexer": (200, [{"enable": True}, {"enable": True}]),
    "/prowlarr/api/v1/indexerstatus": (200, [{"indexerId": 2}]),
    "/bazarr/api/system/status": (200, {"data": {"bazarr_version": "1.6.2"}}),
    "/cleanuparr/health": (200, "healthy"),
    "/cleanuparr/api/events": (200, {"items": [], "totalCount": 0}),
    "/cleanuparr/api/strikes": (200, {"items": [], "totalCount": 0}),
}


class Fake(BaseHTTPRequestHandler):
    calls = []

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
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if self.path.startswith("/transmission"):
            if self.headers.get("X-Transmission-Session-Id") != "sid1":
                return self._send(409, "", {"X-Transmission-Session-Id": "sid1"})
            return self._send(200, {"result": "success", "arguments": {
                "activeTorrentCount": 2, "pausedTorrentCount": 1, "torrentCount": 3}})
        self._send(404, {})


def make_cfg(base: str, state_dir: str, calls_per_hour=200, missing=()) -> Config:
    return Config(
        jellyfin=Service(f"{base}/jellyfin", "k"), seerr=Service(f"{base}/seerr", "k"),
        sonarr=Service(f"{base}/sonarr", "k"), radarr=Service(f"{base}/radarr", "k"),
        prowlarr=Service(f"{base}/prowlarr", "k"), bazarr=Service(f"{base}/bazarr", "k"),
        cleanuparr=Service(f"{base}/cleanuparr", "k"),
        transmission_url=f"{base}/transmission/rpc", transmission_user="u", transmission_pass="p",
        jellyfin_public_url=PUBLIC_JF, seerr_public_url=PUBLIC_SEERR,
        storage_paths=(state_dir,), state_dir=state_dir, svc="/nonexistent/overmind-svc",
        calls_per_hour=calls_per_hour, host="127.0.0.1", port=0, timeout_s=5, missing=tuple(missing))


class DeskTest(unittest.TestCase):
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

    def test_tool_list_is_fixed(self):
        async def go():
            async with Client(self.app) as c:
                return sorted(t.name for t in await c.list_tools())
        self.assertEqual(asyncio.run(go()), sorted([
            "service_health", "find_title", "queue_summary", "why_nothing_qualifies", "indexer_health",
            "storage_level", "remote_access_check", "cleanuparr_recent", "escalate"]))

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
        self.assertIn(self.call("storage_level")["level"], ("plenty", "getting full", "full"))
        self.assertEqual(self.call("cleanuparr_recent")["events"], [])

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
            jf = root / "jf"
            jf.write_text("jfkey\n")
            env = root / "env"
            env.write_text("# comment\nOVERMIND_DESK_SONARR_KEY=\nOVERMIND_DESK_RADARR_KEY=\n"
                           "OVERMIND_DESK_TRANSMISSION_USER=already\nOVERMIND_DESK_TRANSMISSION_PASS=\n"
                           "OVERMIND_DESK_JELLYFIN_KEY=\nOVERMIND_DESK_JELLYFIN_PUBLIC_URL=\n")
            env.chmod(0o640)
            filled, empty = fill(str(env), sources(root, str(jf), self.SERVE))
            text = env.read_text()
            self.assertIn("OVERMIND_DESK_SONARR_KEY=sonarrkey\n", text)
            self.assertIn("OVERMIND_DESK_TRANSMISSION_USER=already\n", text)   # set: untouched
            self.assertIn("OVERMIND_DESK_TRANSMISSION_PASS=tp\n", text)
            self.assertIn("OVERMIND_DESK_JELLYFIN_KEY=jfkey\n", text)
            self.assertIn("OVERMIND_DESK_JELLYFIN_PUBLIC_URL=https://h.example.ts.net:8443\n", text)
            self.assertTrue(text.startswith("# comment\n"))
            self.assertEqual(empty, ["OVERMIND_DESK_RADARR_KEY"])
            self.assertEqual(env.stat().st_mode & 0o777, 0o640)


class RedactTest(unittest.TestCase):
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
