"""Settings from the environment (OVERMIND_DESK_*), loaded by systemd from
/etc/overmind-desk/env. Defaults are for overmind-01: every service on its
published port on loopback."""
import os
from dataclasses import dataclass, field


def _env(name: str, default: str = "") -> str:
    """An empty value counts as unset: the installer appends new settings as empty lines."""
    return os.environ.get(f"OVERMIND_DESK_{name}", "").strip() or default


@dataclass(frozen=True)
class Service:
    url: str
    key: str = ""


@dataclass(frozen=True)
class Config:
    jellyfin: Service
    seerr: Service
    sonarr: Service
    radarr: Service
    prowlarr: Service
    bazarr: Service
    cleanuparr: Service
    transmission_url: str
    transmission_user: str
    transmission_pass: str
    jellyfin_public_url: str
    seerr_public_url: str
    storage_paths: tuple
    state_dir: str
    svc: str
    calls_per_hour: int
    host: str
    port: int
    timeout_s: float
    missing: tuple = field(default=())
    # The pinned guide (guide.py); none of these are needed by the tools.
    maintainerr: Service = Service("http://127.0.0.1:6246")
    guide_webhook_url: str = ""
    guide_message_id: str = ""
    operator_id: str = ""
    admin_name: str = ""
    venmo: str = ""
    # Kerrigan's own Seerr account (desk_requests.py makes it): request_title files under it.
    seerr_user: str = "kerrigan@desk.invalid"

    @classmethod
    def from_env(cls) -> "Config":
        def svc(name, url):
            return Service(_env(f"{name}_URL", url).rstrip("/"), _env(f"{name}_KEY"))

        cfg = dict(
            jellyfin=svc("JELLYFIN", "http://127.0.0.1:8096"),
            seerr=svc("SEERR", "http://127.0.0.1:5055"),
            sonarr=svc("SONARR", "http://127.0.0.1:8989"),
            radarr=svc("RADARR", "http://127.0.0.1:7878"),
            prowlarr=svc("PROWLARR", "http://127.0.0.1:9696"),
            bazarr=svc("BAZARR", "http://127.0.0.1:6767"),
            cleanuparr=svc("CLEANUPARR", "http://127.0.0.1:11011"),
            transmission_url=_env("TRANSMISSION_URL", "http://127.0.0.1:9091/transmission/rpc"),
            transmission_user=_env("TRANSMISSION_USER"),
            transmission_pass=_env("TRANSMISSION_PASS"),
            jellyfin_public_url=_env("JELLYFIN_PUBLIC_URL").rstrip("/"),
            seerr_public_url=_env("SEERR_PUBLIC_URL").rstrip("/"),
            storage_paths=tuple(p for p in _env("STORAGE_PATHS", "/mnt/library:/mnt/downloads").split(":") if p),
            state_dir=_env("STATE_DIR", "/var/lib/overmind/desk"),
            svc=_env("SVC", "/usr/local/sbin/overmind-svc"),
            calls_per_hour=int(_env("CALLS_PER_HOUR", "200")),
            host=_env("HOST", "127.0.0.1"),
            port=int(_env("PORT", "8003")),
            timeout_s=float(_env("TIMEOUT_S", "20")),
            maintainerr=Service(_env("MAINTAINERR_URL", "http://127.0.0.1:6246").rstrip("/")),
            guide_webhook_url=_env("GUIDE_WEBHOOK_URL"),
            guide_message_id=_env("GUIDE_MESSAGE_ID"),
            operator_id=_env("OPERATOR_ID"),
            admin_name=_env("ADMIN_NAME"),
            venmo=_env("VENMO"),
            seerr_user=_env("SEERR_USER", "kerrigan@desk.invalid"),
        )
        missing = [f"{n.upper()}_KEY" for n in ("jellyfin", "seerr", "sonarr", "radarr", "prowlarr", "bazarr", "cleanuparr")
                   if not cfg[n].key]
        missing += [n for n in ("TRANSMISSION_USER", "TRANSMISSION_PASS", "JELLYFIN_PUBLIC_URL", "SEERR_PUBLIC_URL")
                    if not cfg[n.lower()]]
        return cls(**cfg, missing=tuple(missing))
