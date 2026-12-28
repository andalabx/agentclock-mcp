#!/usr/bin/env python3
"""AgentClock HTTP MCP server. Public, no token, no API key.

Runs the AgentClock tools over streamable HTTP on 127.0.0.1:8799 and serves a
landing page at the root. Deployed behind a Cloudflare tunnel at
agentclock.andalabx.com. Time is a public good; there is no authentication.
"""
import os, time, json, ipaddress
from collections import deque

from . import clock as ac
from . import usage_log
from .mcp_server import mcp

from starlette.responses import HTMLResponse, FileResponse, RedirectResponse, PlainTextResponse, JSONResponse
from starlette.routing import Route
from starlette.middleware.base import BaseHTTPMiddleware
from mcp.server.transport_security import TransportSecuritySettings

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.environ.get("AGENTCLOCK_ROOT") or (
    PKG_ROOT if os.path.isdir(os.path.join(PKG_ROOT, "web")) else os.getcwd()
)
WEB_DIR = os.path.join(ROOT, "web")
LANDING_FILE = os.path.join(WEB_DIR, "LANDING.html")
PRIVACY_FILE = os.path.join(ROOT, "docs", "PRIVACY.md")
LICENSE_FILE = os.path.join(ROOT, "LICENSE")
HOST = os.environ.get("AGENTCLOCK_HOST", "127.0.0.1")
try:
    PORT = int(os.environ.get("AGENTCLOCK_PORT", "8799"))
except ValueError:
    PORT = 8799


def _client_ip(request):
    """Return the caller IP, trusting proxy headers only from a local tunnel."""
    peer = request.client.host if request.client else ""
    if peer in ("127.0.0.1", "::1"):
        cf = request.headers.get("cf-connecting-ip", "").strip()
        if cf:
            try:
                ipaddress.ip_address(cf)
                return cf
            except ValueError:
                pass
        xff = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if xff:
            try:
                ipaddress.ip_address(xff)
                return xff
            except ValueError:
                pass
    return peer


async def _read_json_limited(request, limit=2048):
    body = b""
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                return None
    except Exception:
        return {}
    if not body:
        return {}
    try:
        return json.loads(body)
    except Exception:
        return {}


async def landing(request):
    """Public, responsive, formatted landing page served at the root."""
    try:
        with open(LANDING_FILE, encoding="utf-8") as f:
            html = f.read()
    except OSError:
        html = "<!doctype html><meta charset=utf-8><pre>AgentClock is currently unavailable.</pre>"
    return HTMLResponse(html)


async def privacy(request):
    try:
        with open(PRIVACY_FILE, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = "Privacy notice unavailable."
    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")


async def license_page(request):
    try:
        with open(LICENSE_FILE, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = "License unavailable."
    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")


SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://agentclock.andalabx.com/</loc></url>
</urlset>
"""
ROBOTS = """User-agent: *
Allow: /
Sitemap: https://agentclock.andalabx.com/sitemap.xml
"""


async def sitemap(request):
    return PlainTextResponse(SITEMAP, media_type="application/xml")


async def robots(request):
    return PlainTextResponse(ROBOTS, media_type="text/plain")


class McpRateLimit(BaseHTTPMiddleware):
    """Per-IP sliding-window limit for every route, including blocked probes."""
    WINDOW = 60.0
    LIMITS = {"/mcp": 120, "/track": 30}
    DEFAULT_LIMIT = 300
    MAX_KEYS = 10000

    def __init__(self, app):
        super().__init__(app)
        self.hits = {}

    async def dispatch(self, request, call_next):
        path = request.url.path
        limit = self.LIMITS.get(path, self.DEFAULT_LIMIT)
        ip = _client_ip(request) or "unknown"
        now = time.monotonic()
        q = self.hits.get(ip)
        if q is None:
            q = deque()
            self.hits[ip] = q
        while q and q[0] <= now - self.WINDOW:
            q.popleft()
        if len(q) >= limit:
            return JSONResponse({"error": "rate limit exceeded"}, status_code=429,
                                headers={"Retry-After": "60"})
        q.append(now)
        if len(self.hits) > self.MAX_KEYS:
            cutoff = now - self.WINDOW
            for k in list(self.hits):
                dq = self.hits[k]
                while dq and dq[0] <= cutoff:
                    dq.popleft()
                if not dq:
                    del self.hits[k]
            if len(self.hits) > self.MAX_KEYS:
                for k in list(self.hits)[: len(self.hits) - self.MAX_KEYS]:
                    del self.hits[k]
        return await call_next(request)


class ProbeBlock(BaseHTTPMiddleware):
    """Reject paths the site does not serve before they reach analytics.

    The site is a single landing page plus a few assets and the MCP endpoint.
    Bots probe for dotfiles, WP paths, APIs and admin panels; returning 404 here
    keeps those requests out of the page-view funnel and off the app routes.
    """

    ALLOWED_GET = {"/", "/index.txt", "/favicon.png", "/favicon.ico", "/og.png",
                   "/og-v2.png", "/logo.png", "/logo.svg", "/sitemap.xml",
                   "/robots.txt", "/mcp",
                   "/privacy", "/license", "/PRIVACY.md", "/LICENSE"}
    ALLOWED_POST = {"/mcp", "/track"}

    def record(self, request):
        usage_log.append_blocked({
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ip": usage_log.hash_ip(_client_ip(request)),
            "method": request.method,
            "path": request.url.path[:200],
            "ua": request.headers.get("user-agent", "")[:200],
        })

    async def dispatch(self, request, call_next):
        path = request.url.path
        method = request.method
        allowed = ((path in self.ALLOWED_GET and method in ("GET", "HEAD"))
                   or (path == "/mcp" and method in ("GET", "POST", "DELETE", "OPTIONS"))
                   or (path in self.ALLOWED_POST and method == "POST"))
        if not allowed:
            self.record(request)
            return PlainTextResponse("Not Found", status_code=404)
        return await call_next(request)


class HttpsRedirect(BaseHTTPMiddleware):
    """Send HTTP callers to the canonical HTTPS URL."""
    async def dispatch(self, request, call_next):
        proto = request.headers.get("x-forwarded-proto", "https")
        if proto == "http":
            return RedirectResponse(
                "https://agentclock.andalabx.com" + request.url.path,
                status_code=301,
            )
        return await call_next(request)


class ClientIP(BaseHTTPMiddleware):
    """Tag each request with caller IP and source, and log public page views.

    Tool calls are logged by log_use inside the tools. This middleware logs the
    landing page and asset views so we have a full funnel: view -> copy -> call.
    """
    async def dispatch(self, request, call_next):
        ip = _client_ip(request)
        ref = request.headers.get("referer", "")
        src = usage_log.source_of(ref)
        usage_log.set_client(ip)
        usage_log.set_source(src)
        usage_log.set_session(request.headers.get("mcp-session-id", ""))
        path = request.url.path
        if request.method == "GET" and path in ("/", "/index.txt"):
            usage_log.log_event("page_view", path=path,
                                referrer=usage_log.clean_referrer(ref),
                                ua=request.headers.get("user-agent", "")[:300])
        return await call_next(request)


async def track(request):
    """Record a copy-button click sent from the landing page."""
    data = await _read_json_limited(request)
    if data is None:
        return JSONResponse({"error": "payload too large"}, status_code=413)
    usage_log.log_event("copy_click", target=str(data.get("target", ""))[:40])
    return JSONResponse({"ok": True})


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response


SEC = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=["agentclock.andalabx.com", f"127.0.0.1:{PORT}", f"localhost:{PORT}"],
)


def main():
    import uvicorn
    usage_log.prune_logs()
    app = mcp.streamable_http_app(streamable_http_path="/mcp", host="127.0.0.1",
                                  transport_security=SEC)
    app.add_middleware(ClientIP)
    app.add_middleware(HttpsRedirect)
    app.add_middleware(ProbeBlock)
    app.add_middleware(McpRateLimit)  # last added is outermost; limits probes before logging
    app.add_middleware(SecurityHeaders)
    # Public landing page at the root. Registered first; /mcp keeps its route.
    app.router.routes.insert(0, Route("/", landing, methods=["GET"]))
    app.router.routes.insert(1, Route("/index.txt", landing, methods=["GET"]))
    app.router.routes.insert(2, Route("/favicon.png", lambda r: FileResponse(
        os.path.join(WEB_DIR, "favicon.png"), media_type="image/png"), methods=["GET"]))
    app.router.routes.insert(3, Route("/og.png", lambda r: FileResponse(
        os.path.join(WEB_DIR, "og.png"), media_type="image/png"), methods=["GET"]))
    app.router.routes.insert(4, Route("/og-v2.png", lambda r: FileResponse(
        os.path.join(WEB_DIR, "og-v2.png"), media_type="image/png"), methods=["GET"]))
    app.router.routes.insert(5, Route("/sitemap.xml", sitemap, methods=["GET"]))
    app.router.routes.insert(6, Route("/robots.txt", robots, methods=["GET"]))
    app.router.routes.insert(7, Route("/track", track, methods=["POST"]))
    app.router.routes.insert(8, Route("/privacy", privacy, methods=["GET"]))
    app.router.routes.insert(9, Route("/license", license_page, methods=["GET"]))
    app.router.routes.insert(10, Route("/PRIVACY.md", privacy, methods=["GET"]))
    app.router.routes.insert(11, Route("/LICENSE", license_page, methods=["GET"]))
    app.router.routes.insert(12, Route("/logo.png", lambda r: FileResponse(
        os.path.join(WEB_DIR, "logo.png"), media_type="image/png"), methods=["GET"]))
    app.router.routes.insert(13, Route("/logo.svg", lambda r: FileResponse(
        os.path.join(WEB_DIR, "logo.svg"), media_type="image/svg+xml"), methods=["GET"]))
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
