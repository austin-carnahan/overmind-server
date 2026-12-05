"""Container state and restarts through `sudo overmind-svc status|restart
<name>`. The sudoers file (sudoers.d/overmind-desk) allows exactly these
names, so these lists and that file must agree; the host's lists are the
ones that are enforced."""
import subprocess

STATUS_NAMES = ("jellyfin", "seerr", "sonarr", "radarr", "prowlarr", "bazarr", "gluetun", "transmission")
RESTART_NAMES = ("jellyfin", "seerr", "sonarr", "radarr", "prowlarr", "bazarr")


def restart(svc_path: str, name: str, timeout: float = 180.0) -> tuple:
    """(ok, last line of overmind-svc's output). overmind-svc waits up to 2 min for running/healthy."""
    if name not in RESTART_NAMES:
        raise ValueError(f"not a restartable container: {name}")
    try:
        out = subprocess.run(["sudo", "-n", svc_path, "restart", name], capture_output=True, text=True,
                             timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return False, "timed out"
    except OSError as exc:
        return False, type(exc).__name__
    lines = [l for l in (out.stdout + out.stderr).splitlines() if l.strip()]
    return out.returncode == 0, (lines[-1] if lines else "")


def container_state(svc_path: str, name: str, timeout: float = 20.0) -> str:
    """'running (healthy)', 'running', 'exited', ... or 'unknown'."""
    if name not in STATUS_NAMES:
        raise ValueError(f"not an allowed container: {name}")
    try:
        out = subprocess.run(["sudo", "-n", svc_path, "status", name], capture_output=True, text=True,
                             timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    for line in out.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0] == name:
            return parts[1].strip()
    return "unknown"
