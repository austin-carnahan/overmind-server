"""Thin clients for the services the desk looks at. Each returns plain
Python data; wording for people happens in tools.py and fixes.py, and
redaction in server.py. The writes (Stage 3) are grouped at the end."""
import base64
import time
import urllib.parse

from .config import Config
from .http import ServiceError, get_json, request

# Seerr's enums (seerr-api.yml, 3.5.x)
MEDIA_STATUS = {1: "unknown", 2: "pending", 3: "processing", 4: "partly available", 5: "available",
                6: "blocklisted", 7: "deleted"}
REQUEST_STATUS = {1: "waiting for approval", 2: "approved", 3: "declined", 4: "failed", 5: "completed"}

# Health checks that aren't a problem here. Prowlarr's indexer proxy is the
# Cloudflare solver, wired in but idle: no search uses it, and its health ping
# fails (services/cloudflare-solver/README.md). Remove this if an indexer
# starts needing it.
IGNORED_HEALTH = {("prowlarr", "IndexerProxyStatusCheck")}


class Clients:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.t = cfg.timeout_s
        self._transmission_sid = ""

    # --- Jellyfin -------------------------------------------------------
    def _jf_headers(self):
        return {"Authorization": f'MediaBrowser Token="{self.cfg.jellyfin.key}"'}

    def jellyfin_health(self) -> bool:
        status, _, _ = request(f"{self.cfg.jellyfin.url}/health", timeout=self.t)
        return status == 200

    def jellyfin_search(self, title: str, limit: int = 5) -> list:
        q = urllib.parse.urlencode({"searchTerm": title, "IncludeItemTypes": "Movie,Series",
                                    "Recursive": "true", "Limit": str(int(limit)), "Fields": "ProductionYear"})
        data = get_json(f"{self.cfg.jellyfin.url}/Items?{q}", headers=self._jf_headers(), timeout=self.t) or {}
        return data.get("Items", [])

    def jellyfin_recent(self, limit: int = 150) -> list:
        """Movies and episodes, newest added first."""
        q = urllib.parse.urlencode({"SortBy": "DateCreated", "SortOrder": "Descending", "Recursive": "true",
                                    "IncludeItemTypes": "Movie,Episode", "Limit": str(int(limit)),
                                    "Fields": "DateCreated,ProductionYear"})
        data = get_json(f"{self.cfg.jellyfin.url}/Items?{q}", headers=self._jf_headers(), timeout=self.t) or {}
        return data.get("Items", [])

    def jellyfin_counts(self) -> dict:
        return get_json(f"{self.cfg.jellyfin.url}/Items/Counts", headers=self._jf_headers(), timeout=self.t) or {}

    def jellyfin_users(self) -> list:
        return get_json(f"{self.cfg.jellyfin.url}/Users", headers=self._jf_headers(), timeout=self.t) or []

    def jellyfin_libraries(self) -> dict:
        """Library id (no dashes, lower case) -> name."""
        data = get_json(f"{self.cfg.jellyfin.url}/Library/MediaFolders", headers=self._jf_headers(),
                        timeout=self.t) or {}
        return {str(f.get("Id", "")).replace("-", "").lower(): f.get("Name") for f in data.get("Items", [])}

    # --- Seerr ----------------------------------------------------------
    def _seerr(self, path):
        return get_json(f"{self.cfg.seerr.url}/api/v1{path}", headers={"X-Api-Key": self.cfg.seerr.key},
                        timeout=self.t)

    def seerr_status(self) -> dict:
        return get_json(f"{self.cfg.seerr.url}/api/v1/status", timeout=self.t) or {}

    def seerr_search(self, title: str) -> list:
        # Seerr rejects '+' for spaces: encode everything.
        data = self._seerr(f"/search?query={urllib.parse.quote(title, safe='')}&page=1") or {}
        return [r for r in data.get("results", []) if r.get("mediaType") in ("movie", "tv")]

    def seerr_users(self) -> list:
        return (self._seerr("/user?take=500") or {}).get("results", [])

    def seerr_requests(self, take: int = 100) -> list:
        """The newest requests (any status), each with its media and requestedBy."""
        return (self._seerr(f"/request?take={int(take)}&skip=0&sort=added&filter=all") or {}).get("results", [])

    def seerr_discord_id(self, user_id: int) -> str:
        """The Discord user ID a person set in Seerr (Profile > Notifications > Discord), or ''."""
        data = self._seerr(f"/user/{int(user_id)}/settings/notifications") or {}
        value = str(data.get("discordId") or "")
        return value if value.isdigit() else ""

    def seerr_quota(self, user_id: int) -> dict:
        return self._seerr(f"/user/{int(user_id)}/quota") or {}

    def seerr_signin_settings(self) -> dict:
        """Whether new Jellyfin users may sign in to Seerr, and the permissions they get. The settings hold
        the API key: only these fields leave here."""
        m = self._seerr("/settings/main") or {}
        return {"media_server_login": bool(m.get("mediaServerLogin")), "new_login": bool(m.get("newPlexLogin")),
                "default_permissions": int(m.get("defaultPermissions") or 0)}

    def seerr_post(self, path: str, body: dict) -> tuple:
        """(HTTP status, body) without raising on 4xx: Seerr explains refusals (limit reached, already
        requested) in the body's message."""
        status, data, _ = request(f"{self.cfg.seerr.url}/api/v1{path}", method="POST", body=body,
                                  headers={"X-Api-Key": self.cfg.seerr.key}, timeout=max(self.t, 30))
        if status >= 500 or status == 0:
            raise ServiceError(f"HTTP {status}")
        return status, data

    # TMDB through Seerr, for recommendations (recommend.py): no key of its own.
    def seerr_get(self, path: str, **params) -> dict | list:
        # Seerr rejects '+' for spaces: percent-encode everything.
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")},
                                   quote_via=urllib.parse.quote, safe="")
        return self._seerr(path + (f"?{q}" if q else "")) or {}

    def seerr_ratings(self, media_type: str, tmdb_id: int) -> dict:
        """Movies: {"rt": {...}, "imdb": {...}}; shows: Rotten Tomatoes only. {} when there's none."""
        assert media_type in ("movie", "tv")
        path = f"/movie/{int(tmdb_id)}/ratingscombined" if media_type == "movie" else f"/tv/{int(tmdb_id)}/ratings"
        status, data, _ = request(f"{self.cfg.seerr.url}/api/v1{path}", headers={"X-Api-Key": self.cfg.seerr.key},
                                  timeout=self.t)
        if status != 200 or not isinstance(data, dict):
            return {}
        return data if media_type == "movie" else {"rt": data}

    def seerr_details(self, media_type: str, tmdb_id: int) -> dict:
        """Movie or show details; unlike search results, its mediaInfo includes the requests."""
        assert media_type in ("movie", "tv")
        return self._seerr(f"/{media_type}/{int(tmdb_id)}") or {}

    # --- Sonarr / Radarr / Prowlarr -------------------------------------
    def _arr(self, name: str, path: str, version: str = "v3", timeout: float | None = None):
        svc = getattr(self.cfg, name)
        return get_json(f"{svc.url}/api/{version}{path}", headers={"X-Api-Key": svc.key},
                        timeout=timeout or self.t)

    def arr_ping(self, name: str) -> bool:
        svc = getattr(self.cfg, name)
        status, data, _ = request(f"{svc.url}/ping", timeout=self.t)
        return status == 200 and isinstance(data, dict) and data.get("status") == "OK"

    def arr_health(self, name: str) -> list:
        version = "v1" if name == "prowlarr" else "v3"
        return [i for i in self._arr(name, "/health", version) or []
                if (name, i.get("source")) not in IGNORED_HEALTH]

    def radarr_movies(self) -> list:
        return self._arr("radarr", "/movie") or []

    def sonarr_series(self) -> list:
        return self._arr("sonarr", "/series") or []

    def arr_item(self, name: str, item_id: int) -> dict:
        return self._arr(name, f"/movie/{int(item_id)}" if name == "radarr" else f"/series/{int(item_id)}") or {}

    def queue(self, name: str) -> list:
        extra = "&includeMovie=true" if name == "radarr" else "&includeSeries=true&includeEpisode=true"
        data = self._arr(name, f"/queue?pageSize=100{extra}") or {}
        return data.get("records", [])

    def quality_profiles(self, name: str) -> list:
        return self._arr(name, "/qualityprofile") or []

    def quality_profile(self, name: str, profile_id: int) -> dict:
        return self._arr(name, f"/qualityprofile/{int(profile_id)}") or {}

    def quality_definitions(self, name: str) -> list:
        return self._arr(name, "/qualitydefinition") or []

    def releases(self, name: str, **params) -> list:
        """A live indexer search (slow; the caller rate-limits it)."""
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        return self._arr(name, f"/release?{q}", timeout=max(self.t, 90)) or []

    def prowlarr_indexers(self) -> list:
        return self._arr("prowlarr", "/indexer", "v1") or []

    def prowlarr_indexer_status(self) -> list:
        return self._arr("prowlarr", "/indexerstatus", "v1") or []

    # --- Bazarr ---------------------------------------------------------
    def bazarr_ok(self) -> bool:
        data = get_json(f"{self.cfg.bazarr.url}/api/system/status",
                        headers={"X-API-KEY": self.cfg.bazarr.key}, timeout=self.t) or {}
        return bool(data.get("data"))

    def bazarr_languages(self) -> list:
        """Names of the languages Bazarr fetches subtitles in."""
        data = get_json(f"{self.cfg.bazarr.url}/api/system/languages",
                        headers={"X-API-KEY": self.cfg.bazarr.key}, timeout=self.t) or []
        return [l.get("name") for l in data if l.get("enabled")]

    # --- Maintainerr (loopback, no authentication) and Seerr settings ----
    def maintainerr_rules(self) -> tuple:
        """(rule groups, rule constants): the constants name the property ids the rules use."""
        base = f"{self.cfg.maintainerr.url}/api"
        return (get_json(f"{base}/rules", timeout=self.t) or [],
                get_json(f"{base}/rules/constants", timeout=self.t) or {})

    def seerr_quotas(self) -> dict:
        """Seerr's default request limits for new users. The settings hold the API key: only the quotas leave here."""
        return (self._seerr("/settings/main") or {}).get("defaultQuotas") or {}

    def bazarr_badges(self) -> dict:
        return get_json(f"{self.cfg.bazarr.url}/api/badges",
                        headers={"X-API-KEY": self.cfg.bazarr.key}, timeout=self.t) or {}

    def bazarr_missing(self, kind: str, arr_id: int) -> list:
        """Missing subtitle languages: one list for a movie, one per episode for a show."""
        path = f"movies?radarrid[]={int(arr_id)}" if kind == "movie" else f"episodes?seriesid[]={int(arr_id)}"
        data = get_json(f"{self.cfg.bazarr.url}/api/{path}", headers={"X-API-KEY": self.cfg.bazarr.key},
                        timeout=self.t) or {}
        return [[m.get("name") or m.get("code2") or "?" for m in (row.get("missing_subtitles") or [])]
                for row in data.get("data") or []]

    # --- Transmission (through gluetun) ---------------------------------
    def transmission(self, method: str, arguments: dict | None = None) -> dict:
        auth = base64.b64encode(f"{self.cfg.transmission_user}:{self.cfg.transmission_pass}".encode()).decode()
        body = {"method": method, **({"arguments": arguments} if arguments else {})}
        for _ in range(2):
            status, data, headers = request(self.cfg.transmission_url, method="POST", body=body, timeout=self.t,
                                            headers={"Authorization": f"Basic {auth}",
                                                     "X-Transmission-Session-Id": self._transmission_sid})
            if status == 409:
                self._transmission_sid = headers.get("X-Transmission-Session-Id", "")
                continue
            if status != 200 or not isinstance(data, dict) or data.get("result") != "success":
                raise ServiceError(f"HTTP {status}")
            return data.get("arguments", {})
        raise ServiceError("session handshake failed")

    # --- Writes (Stage 3). Each one is a single, named change; nothing here
    #     deletes files, removes downloads or changes settings. -----------
    def _write(self, url: str, headers: dict, method: str, body=None) -> int:
        status, _, _ = request(url, headers=headers, method=method, body=body, timeout=self.t)
        if not 200 <= status < 300:
            raise ServiceError(f"HTTP {status}")
        return status

    def jellyfin_refresh_library(self):
        self._write(f"{self.cfg.jellyfin.url}/Library/Refresh", self._jf_headers(), "POST", b"")

    def jellyfin_refresh_item(self, item_id: str):
        q = urllib.parse.urlencode({"metadataRefreshMode": "FullRefresh", "imageRefreshMode": "FullRefresh",
                                    "replaceAllMetadata": "false", "replaceAllImages": "true"})
        self._write(f"{self.cfg.jellyfin.url}/Items/{urllib.parse.quote(item_id)}/Refresh?{q}",
                    self._jf_headers(), "POST", b"")

    def arr_command(self, name: str, body: dict) -> dict:
        svc = getattr(self.cfg, name)
        status, data, _ = request(f"{svc.url}/api/v3/command", headers={"X-Api-Key": svc.key}, method="POST",
                                  body=body, timeout=self.t)
        if not 200 <= status < 300 or not isinstance(data, dict):
            raise ServiceError(f"HTTP {status}")
        return data

    def arr_command_status(self, name: str, command_id: int) -> dict:
        return self._arr(name, f"/command/{int(command_id)}") or {}

    def arr_set_monitored(self, name: str, item_id: int, monitored: bool):
        svc = getattr(self.cfg, name)
        path, key = ("/movie/editor", "movieIds") if name == "radarr" else ("/series/editor", "seriesIds")
        self._write(f"{svc.url}/api/v3{path}", {"X-Api-Key": svc.key}, "PUT",
                    {key: [int(item_id)], "monitored": bool(monitored)})

    # Grabs: only the operator's approval CLI (proposals.py) calls these; no MCP tool does.
    def arr_grab(self, name: str, guid: str, indexer_id: int):
        """Grab one release from the Arr's own search results, as its "download anyway" button does."""
        svc = getattr(self.cfg, name)
        self._write(f"{svc.url}/api/v3/release", {"X-Api-Key": svc.key}, "POST",
                    {"guid": guid, "indexerId": int(indexer_id)})

    def arr_push(self, name: str, title: str, link: str) -> list:
        """Offer a release from outside the Arr's indexers; it decides, and grabs it if it's acceptable."""
        svc = getattr(self.cfg, name)
        status, data, _ = request(f"{svc.url}/api/v3/release/push", headers={"X-Api-Key": svc.key},
                                  method="POST", timeout=max(self.t, 60),
                                  body={"title": title, "downloadUrl": link, "protocol": "torrent",
                                        **({"magnetUrl": link} if link.startswith("magnet:") else {}),
                                        "publishDate": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        if not 200 <= status < 300:
            raise ServiceError(f"HTTP {status}")
        return data if isinstance(data, list) else [data] if isinstance(data, dict) else []

    def arr_download_clients(self, name: str) -> list:
        return self._arr(name, "/downloadclient") or []

    def radarr_set_profile(self, movie_id: int, profile_id: int):
        self._write(f"{self.cfg.radarr.url}/api/v3/movie/editor", {"X-Api-Key": self.cfg.radarr.key}, "PUT",
                    {"movieIds": [int(movie_id)], "qualityProfileId": int(profile_id)})

    def bazarr_search_missing(self, kind: str, arr_id: int):
        """Bazarr searches the providers before it answers, so this can take a while."""
        path, param = ("movies", "radarrid") if kind == "movie" else ("series", "seriesid")
        status, _, _ = request(f"{self.cfg.bazarr.url}/api/{path}?{param}={int(arr_id)}&action=search-missing",
                               headers={"X-API-KEY": self.cfg.bazarr.key}, method="PATCH",
                               timeout=max(self.t, 120))
        if not 200 <= status < 300:
            raise ServiceError(f"HTTP {status}")

    def seerr_retry(self, request_id: int) -> dict:
        status, data, _ = request(f"{self.cfg.seerr.url}/api/v1/request/{int(request_id)}/retry",
                                  headers={"X-Api-Key": self.cfg.seerr.key}, method="POST", body=b"",
                                  timeout=self.t)
        if not 200 <= status < 300:
            raise ServiceError(f"HTTP {status}")
        return data if isinstance(data, dict) else {}

    def seerr_delete_request(self, request_id: int):
        # DELETE /request/{id} only. Never /media/{id}/file, which deletes files.
        self._write(f"{self.cfg.seerr.url}/api/v1/request/{int(request_id)}",
                    {"X-Api-Key": self.cfg.seerr.key}, "DELETE")

    # --- Cleanuparr -----------------------------------------------------
    def cleanuparr_health(self) -> bool:
        status, _, _ = request(f"{self.cfg.cleanuparr.url}/health", timeout=self.t)
        return status == 200

    def cleanuparr_list(self, what: str, page_size: int = 50) -> dict:
        assert what in ("events", "strikes")
        return get_json(f"{self.cfg.cleanuparr.url}/api/{what}?pageSize={int(page_size)}",
                        headers={"X-Api-Key": self.cfg.cleanuparr.key}, timeout=self.t) or {}
