"""Thin read-only clients for the services the desk looks at. Each returns
plain Python data; wording for people happens in tools.py, and redaction in
server.py. Nothing here changes a service (fixes arrive in Stage 3)."""
import base64
import urllib.parse

from .config import Config
from .http import ServiceError, get_json, request

# Seerr's enums (seerr-api.yml, 3.5.x)
MEDIA_STATUS = {1: "unknown", 2: "pending", 3: "processing", 4: "partly available", 5: "available",
                6: "blocklisted", 7: "deleted"}
REQUEST_STATUS = {1: "waiting for approval", 2: "approved", 3: "declined", 4: "failed", 5: "completed"}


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

    def jellyfin_search(self, title: str) -> list:
        q = urllib.parse.urlencode({"searchTerm": title, "IncludeItemTypes": "Movie,Series",
                                    "Recursive": "true", "Limit": "5", "Fields": "ProductionYear"})
        data = get_json(f"{self.cfg.jellyfin.url}/Items?{q}", headers=self._jf_headers(), timeout=self.t) or {}
        return data.get("Items", [])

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
        return self._arr(name, "/health", version) or []

    def radarr_movies(self) -> list:
        return self._arr("radarr", "/movie") or []

    def sonarr_series(self) -> list:
        return self._arr("sonarr", "/series") or []

    def queue(self, name: str) -> list:
        extra = "&includeMovie=true" if name == "radarr" else "&includeSeries=true&includeEpisode=true"
        data = self._arr(name, f"/queue?pageSize=100{extra}") or {}
        return data.get("records", [])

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

    def bazarr_badges(self) -> dict:
        return get_json(f"{self.cfg.bazarr.url}/api/badges",
                        headers={"X-API-KEY": self.cfg.bazarr.key}, timeout=self.t) or {}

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

    # --- Cleanuparr -----------------------------------------------------
    def cleanuparr_health(self) -> bool:
        status, _, _ = request(f"{self.cfg.cleanuparr.url}/health", timeout=self.t)
        return status == 200

    def cleanuparr_list(self, what: str, page_size: int = 50) -> dict:
        assert what in ("events", "strikes")
        return get_json(f"{self.cfg.cleanuparr.url}/api/{what}?pageSize={int(page_size)}",
                        headers={"X-Api-Key": self.cfg.cleanuparr.key}, timeout=self.t) or {}
