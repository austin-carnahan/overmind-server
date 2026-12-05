"""Reach a public Funnel address the way people outside the house do.

On the server itself, MagicDNS answers the host's ts.net name with its
tailnet address, which would skip Funnel entirely. So the name is resolved
through public DNS (Cloudflare's DNS-over-HTTPS) and the HTTPS connection
goes to that public address, with the real name for SNI and certificate
checks. That exercises Funnel's relays end to end."""
import http.client
import socket
import ssl
import urllib.parse

from .http import ServiceError, get_json

DOH = "https://cloudflare-dns.com/dns-query"


def resolve_public(host: str, timeout: float = 10.0) -> str:
    data = get_json(f"{DOH}?name={urllib.parse.quote(host)}&type=A",
                    headers={"Accept": "application/dns-json"}, timeout=timeout) or {}
    for answer in data.get("Answer", []):
        if answer.get("type") == 1:
            return answer["data"]
    raise ServiceError("no public DNS answer")


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, ip, port, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def probe_public(url: str, path: str, timeout: float = 15.0) -> int:
    """HTTP status from GET url+path over the public route, or raise ServiceError."""
    parts = urllib.parse.urlsplit(url)
    host, port = parts.hostname, parts.port or 443
    ip = resolve_public(host, timeout)
    conn = _PinnedHTTPS(host, ip, port, timeout)
    try:
        conn.request("GET", (parts.path.rstrip("/") + path) or "/", headers={"User-Agent": "overmind-desk"})
        return conn.getresponse().status
    except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
        raise ServiceError(f"public route failed ({type(exc).__name__})") from None
    finally:
        conn.close()
