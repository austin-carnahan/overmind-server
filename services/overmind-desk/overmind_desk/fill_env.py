"""Fill empty values in /etc/overmind-desk/env from where they already live on
the host, so nobody copies keys by hand. Only empty OVERMIND_DESK_* values
are filled; a value that's set is never changed. Prints names, never values.
Run as root by install-overmind-desk.

  python -m overmind_desk.fill_env /etc/overmind-desk/env [--jellyfin-key-file F] [--root /]"""
import argparse
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

P = "OVERMIND_DESK_"


def _xml_key(root: Path, svc: str):
    try:
        return ET.parse(root / f"var/lib/overmind/{svc}/config/config.xml").getroot().findtext("ApiKey")
    except (OSError, ET.ParseError):
        return None


def _webhook(root: Path):
    """The media channel's webhook, which posted the pinned start-here post (disk-check uses it too)."""
    try:
        text = (root / "var/lib/overmind/disk-check/discord.env").read_text()
    except OSError:
        return None
    m = re.search(r"^DISCORD_WEBHOOK_URL=['\"]?(https://\S+?)['\"]?\s*$", text, re.M)
    return m.group(1) if m else None


def _seerr_key(root: Path):
    try:
        return json.loads((root / "var/lib/overmind/seerr/config/settings.json").read_text())["main"]["apiKey"]
    except (OSError, ValueError, KeyError):
        return None


def _bazarr_key(root: Path):
    try:
        text = (root / "var/lib/overmind/bazarr/config/config/config.yaml").read_text()
    except OSError:
        return None
    m = re.search(r"^auth:\s*\n(?:[ \t]+.*\n)*?[ \t]+apikey:\s*['\"]?([A-Za-z0-9]+)", text, re.M)
    return m.group(1) if m else None


def _cleanuparr_key(root: Path):
    db = root / "var/lib/overmind/cleanuparr/config/users.db"
    if not db.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        row = con.execute("select api_key from users where api_key is not null and api_key != '' limit 1").fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None


def _transmission(root: Path):
    out = {}
    try:
        for line in (root / "opt/overmind/services/transmission/.env").read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return out.get("USER"), out.get("PASS")


def funnel_urls(serve_status: dict) -> dict:
    """{'8096': url, '5055': url} for Funnel-enabled routes proxying to those local ports."""
    urls = {}
    allow = serve_status.get("AllowFunnel") or {}
    for hostport, web in (serve_status.get("Web") or {}).items():
        if not allow.get(hostport):
            continue
        target = ((web.get("Handlers") or {}).get("/") or {}).get("Proxy", "")
        m = re.search(r":(\d+)/?$", target)
        if not m:
            continue
        host, _, port = hostport.rpartition(":")
        urls[m.group(1)] = f"https://{host}" if port == "443" else f"https://{host}:{port}"
    return urls


def _tailscale_status():
    try:
        out = subprocess.run(["tailscale", "serve", "status", "--json"], capture_output=True, text=True,
                             timeout=20, check=True)
        return json.loads(out.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def sources(root: Path, jellyfin_key_file: str | None, serve_status: dict | None) -> dict:
    user, password = _transmission(root)
    funnel = funnel_urls(serve_status if serve_status is not None else _tailscale_status())
    jf = None
    if jellyfin_key_file and Path(jellyfin_key_file).exists():
        jf = Path(jellyfin_key_file).read_text().strip() or None
    return {
        "JELLYFIN_KEY": jf,
        "SEERR_KEY": _seerr_key(root),
        "SONARR_KEY": _xml_key(root, "sonarr"),
        "RADARR_KEY": _xml_key(root, "radarr"),
        "PROWLARR_KEY": _xml_key(root, "prowlarr"),
        "BAZARR_KEY": _bazarr_key(root),
        "CLEANUPARR_KEY": _cleanuparr_key(root),
        "TRANSMISSION_USER": user,
        "TRANSMISSION_PASS": password,
        "GUIDE_WEBHOOK_URL": _webhook(root),
        "JELLYFIN_PUBLIC_URL": funnel.get("8096"),
        "SEERR_PUBLIC_URL": funnel.get("5055"),
    }


def fill(env_path: str, found: dict) -> tuple:
    path = Path(env_path)
    lines = path.read_text().splitlines()
    filled, still_empty = [], []
    for i, line in enumerate(lines):
        m = re.match(rf"^({P}[A-Z_]+)=(.*)$", line)
        if not m:
            continue
        name, value = m.group(1), m.group(2).strip()
        if value:
            continue
        new = found.get(name[len(P):])
        if new:
            if "\n" in new or "\r" in new:
                raise ValueError(f"{name}: value has a line break; not writing it")
            lines[i] = f"{name}={new}"
            filled.append(name)
        else:
            still_empty.append(name)
    if filled:
        st = path.stat()
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".env.")
        with os.fdopen(fd, "w") as f:
            f.write("\n".join(lines) + "\n")
        os.chmod(tmp, st.st_mode & 0o7777)
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
        os.replace(tmp, path)
    return filled, still_empty


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("env")
    ap.add_argument("--jellyfin-key-file")
    ap.add_argument("--root", default="/")
    args = ap.parse_args()
    filled, empty = fill(args.env, sources(Path(args.root), args.jellyfin_key_file, None))
    print("filled: " + (", ".join(filled) or "nothing"))
    if empty:
        print("still empty: " + ", ".join(empty))


if __name__ == "__main__":
    main()
