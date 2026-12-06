"""Scrub everything a tool returns, as the last step before the agent sees
it: keys, addresses, internal host names, links and filesystem paths. The
public Funnel addresses are an exception, so she can tell people where to
go, and so are Rotten Tomatoes and IMDb title pages, the links she posts with
recommendations. Applied to every string in a result, recursively."""
import re

_HEX_KEY = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?::\d+)?\b")
_IPV6 = re.compile(r"\b(?:[0-9a-fA-F]{1,4}:){3,7}[0-9a-fA-F]{1,4}\b")
# Public review pages, by exact shape: a title page and nothing else on those sites.
_REVIEW_URL = re.compile(r"https://www\.rottentomatoes\.com/(?:m|tv)/[A-Za-z0-9_-]+(?:/s\d{2})?"
                         r"|https://www\.imdb\.com/title/tt\d{6,10}/?")
_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s'\"<>)]+", re.I)
_HOST = re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.(?:ts\.net|home\.arpa|local|lan|internal)\b"
                   r"|\bovermind-\d+\b|\bgluetun\b|\blocalhost\b|\bhost\.docker\.internal\b", re.I)
# A path keeps going across a space while the next word still contains a slash
# ("/mnt/library/movies/Dune (2021)/Dune.mkv").
_SEG = r"(?:[^\s'\"<>]|\s(?=[^\s'\"<>]*/))*"
_PATH = re.compile(r"(?<![\w:/.])/(?:mnt|downloads|config|data|var|opt|srv|tv|movies|media|home|etc|tmp)\b" + _SEG
                   + r"|(?<![\w:/.])/[^\s/'\"<>:]+/" + _SEG)


class Redactor:
    def __init__(self, allowed_urls=()):
        self.allowed = [u for u in allowed_urls if u]

    def text(self, s: str) -> str:
        keep = {}
        for i, url in enumerate(self.allowed):
            if url in s:
                token = f"\x00{i}\x00"
                keep[token] = url
                s = s.replace(url, token)

        def hold(m):
            token = f"\x00r{len(keep)}\x00"
            keep[token] = m.group(0)
            return token
        s = _REVIEW_URL.sub(hold, s)
        s = _URL.sub("[link]", s)
        s = _HEX_KEY.sub("[key]", s)
        s = _IPV4.sub("[address]", s)
        s = _IPV6.sub("[address]", s)
        s = _HOST.sub("[server]", s)
        s = _PATH.sub("[path]", s)
        for token, url in keep.items():
            s = s.replace(token, url)
        return s

    def __call__(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {k: self(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self(v) for v in value]
        return value
