"""Container state through `sudo overmind-svc status <name>`. The sudoers
line (sudoers.d/overmind-desk) allows exactly these names, so this list and
that file must agree; the host's list is the one that's enforced."""
import subprocess

STATUS_NAMES = ("jellyfin", "seerr", "sonarr", "radarr", "prowlarr", "bazarr", "gluetun", "transmission")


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
