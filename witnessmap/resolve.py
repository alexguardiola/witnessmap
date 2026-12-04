"""Turn what code and configs mention (a URL host, a container name) into an element id."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

URL_RE = re.compile(r"https?://[^\s'\"`<>)\]}]+")
LLM_PATH = re.compile(r"(?:^|/)(?:chat/completions|completions|embeddings|api/chat|api/generate|v1/messages)/?$")


class Resolver:
    """Lookup order: the endpoints table, then service and container names, then external domain suffixes."""

    def __init__(self, endpoints: dict[str, str] | None = None):
        self.endpoints: dict[str, str] = {k.lower(): v for k, v in (endpoints or {}).items()}
        self.names: dict[str, str] = {}
        self.domains: dict[str, str] = {}

    def add_name(self, name: str, element_id: str) -> None:
        self.names.setdefault(name.lower(), element_id)

    def add_domain(self, domain: str, element_id: str) -> None:
        self.domains[domain.lower().lstrip(".")] = element_id

    def host(self, hostport: str) -> str | None:
        hostport = hostport.lower()
        if hostport in self.endpoints:
            return self.endpoints[hostport]
        host = hostport.rsplit(":", 1)[0] if re.search(r":\d+$", hostport) else hostport
        if host in self.endpoints:
            return self.endpoints[host]
        if host in self.names:
            return self.names[host]
        for domain, element_id in sorted(self.domains.items(), key=lambda kv: -len(kv[0])):
            if host == domain or host.endswith("." + domain):
                return element_id
        return None

    def url(self, url: str) -> tuple[str | None, str]:
        """(element id or None, host[:port]) for a URL. Only host and port are ever kept, never the path."""
        try:
            parts = urlsplit(url)
            hostport = parts.hostname or ""
            if parts.port:
                hostport = f"{hostport}:{parts.port}"
        except ValueError:
            # A port built at runtime (`${PORT}`), out of range, or a broken IPv6 literal: keep the host only.
            hostport = re.sub(r"^[a-z]+://", "", url, flags=re.I).split("/", 1)[0].split(":", 1)[0].strip("[]")
            return None, hostport
        return self.host(hostport) if hostport else None, hostport

    def container(self, name: str) -> str | None:
        return self.names.get(name.lower())


def urls_in(text: str) -> list[str]:
    return URL_RE.findall(text)


def is_model_call(url: str, target_tags) -> bool:
    """A model API path on an element tagged `llm`; a health check on the same host stays a plain call."""
    return bool(LLM_PATH.search(urlsplit(url).path.lower())) and "llm" in target_tags
