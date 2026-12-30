"""Validate and canonicalize service origins before credentials are selected."""

from ipaddress import ip_address

import httpx
from pydantic import HttpUrl

DEFAULT_LLM = "https://api.openai.com/v1"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
CANVAS_HINT = "请填写学校 Canvas 的公网 HTTPS 根地址，不含子路径、账号、查询参数或片段"
LLM_HINT = "请填写有效的 HTTPS 服务地址，仅本机回环地址可用 HTTP"


def _parse(value: str, hint: str) -> httpx.URL:
    value = value.strip()
    if (
        not value.lower().startswith(("http://", "https://"))
        or value.split("://", 1)[1].startswith("/")
        or "@" in value.split("://", 1)[1].split("/", 1)[0]
        or any(c in "\\?#" or c.isspace() or ord(c) < 32 for c in value)
    ):
        raise ValueError(hint)
    try:
        url = httpx.URL(str(HttpUrl(value)))
    except (ValueError, httpx.InvalidURL):
        raise ValueError(hint) from None
    if not url.host or url.userinfo or url.port == 0:
        raise ValueError(hint)
    return url


def origin(url: httpx.URL) -> str:
    return f"{url.scheme}://{url.netloc.decode('ascii')}"


def public_host(host: str) -> bool:
    host = host.rstrip(".").lower()
    try:
        addr = ip_address(host)
    except ValueError:
        return "." in host and not host.endswith((".localhost", ".local", ".internal", ".lan"))
    return addr.is_global and not addr.is_multicast


def validate_canvas_url(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    url = _parse(value, CANVAS_HINT)
    if (
        url.scheme != "https"
        or "/" in value.strip().rstrip("/").split("://", 1)[1]
        or not public_host(url.host)
    ):
        raise ValueError(CANVAS_HINT)
    return origin(url)


def validate_llm_base_url(value: str | None) -> httpx.URL:
    url = _parse(value or DEFAULT_LLM, LLM_HINT)
    if url.scheme != "https" and url.host not in LOOPBACK:
        raise ValueError(LLM_HINT)
    return url
