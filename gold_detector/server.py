"""Gold Detector web server: JSON API + static single-page UI.

Run:  python -m gold_detector.server
Env:  GD_HOST (default 127.0.0.1), GD_PORT (default 8000),
      GD_BASIC_AUTH="user:password" to require a login (optional).

Run exactly one process: the background poller lives in this process and is
shared by every browser, so do not start multiple workers.
"""

from __future__ import annotations

import base64
import binascii
import os
import secrets
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Literal, Optional

from fastapi import Depends, FastAPI, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, api
from .config import ASSETS, BYBIT_INR_PER_USDT_EXAMPLE, DELTA_INR_PER_USD
from .engine.fees import PRESETS
from .help_text import H
from .poller import Poller

WEB = Path(__file__).resolve().parent / "web"
_poller: Optional[Poller] = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _poller
    _poller = Poller(ASSETS)
    yield
    _poller.stop()


app = FastAPI(title="Gold Detector", version=__version__, lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
# ~60 KB of JSON per second per open browser shrinks to a few KB.
app.add_middleware(GZipMiddleware, minimum_size=1000)

_AUTH = os.environ.get("GD_BASIC_AUTH", "")
_HSTS = os.environ.get("GD_HSTS", "0") == "1"  # only with a publicly trusted certificate
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def _authorized(request: Request) -> bool:
    if not _AUTH:
        return True
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return False
    try:
        given = base64.b64decode(header[6:], validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return False
    return secrets.compare_digest(given.encode(), _AUTH.encode())


@app.middleware("http")
async def security(request: Request, call_next):
    if request.url.path != "/healthz" and not _authorized(request):
        return Response("Authentication required", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="Gold Detector"'})
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Frame-Options"] = "DENY"
    if _HSTS and request.url.scheme == "https":
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith("/static/") and "cache-control" not in resp.headers:
        # Revalidate on every load (cheap 304), so updates show without a hard refresh.
        resp.headers["Cache-Control"] = "no-cache"
    return resp


def poller() -> Poller:
    assert _poller is not None, "poller not started"
    return _poller


# ---------------------------------------------------------------- parameters
def scan_params(
    asset: Literal["ALL", "BTC", "ETH", "XAUT"] = "ALL",
    expiry: str = Query("all", pattern=r"^(all|\d{4}-\d{2}-\d{2})$"),
    type: Literal["both", "CALL", "PUT"] = "both",
    sort: Literal["diff", "pct", "net", "expiry"] = "diff",
    min_diff: float = Query(0, ge=0, le=1e9),
    min_pct: float = Query(0, ge=0, le=1e9),
    min_price: float = Query(0, ge=0, le=1e9),
    dir: Literal["both", "delta_long", "bybit_long"] = "both",
    max_age: float = Query(15, ge=1, le=600),
    show_stale: bool = False,
    hide_calls: bool = False,
    d_rate: float = Query(0.01, ge=0, le=5),
    d_cap: float = Query(3.5, ge=0, le=100),
    b_rate: float = Query(0.03, ge=0, le=5),
    b_cap: float = Query(7, ge=0, le=100),
    gst: float = Query(18, ge=0, le=100),
) -> api.ScanParams:
    return api.ScanParams(
        assets=ASSETS if asset == "ALL" else (asset,), expiry=expiry,
        types=("CALL", "PUT") if type == "both" else (type,), sort=sort,
        min_diff=Decimal(str(min_diff)), min_pct=Decimal(str(min_pct)),
        min_price=Decimal(str(min_price)), directions=api.DIRECTIONS[dir], max_age=max_age,
        show_stale=show_stale, hide_calls=hide_calls,
        fees=api.fee_rules(d_rate, d_cap, b_rate, b_cap, gst))


def _ready() -> Optional[JSONResponse]:
    # 200 (not 503) while catalogs load, so browsers do not log a failed request.
    if not poller().wait_ready(0.01):
        return JSONResponse({"loading": True})
    return None


# ---------------------------------------------------------------- routes
@app.get("/healthz")
def healthz():
    return {"ok": True, "version": __version__}


@app.get("/api/meta")
def meta():
    presets = {name: {v: {"rate": float(r.rate * 100), "cap": float(r.cap * 100), "gst": float(r.gst * 100)}
                      for v, r in rules.items()} for name, rules in PRESETS.items()}
    return {"version": __version__, "help": H, "presets": presets, "assets": list(ASSETS),
            "defaults": {"fx_delta": float(DELTA_INR_PER_USD), "fx_bybit": float(BYBIT_INR_PER_USDT_EXAMPLE)}}


@app.get("/api/scan")
def scan(p: api.ScanParams = Depends(scan_params)):
    return _ready() or api.scan_payload(poller().snapshot(), p)


@app.get("/api/worksheet")
def worksheet(
    p: api.ScanParams = Depends(scan_params),
    id: str = Query(..., min_length=3, max_length=200, pattern=r"^[A-Za-z0-9_\-|]+$"),
    target: Optional[float] = Query(None, ge=0, le=1e6),
    mode: Literal["underlying", "inr"] = "underlying",
    center: Literal["strike", "index"] = "strike",
    shocks: str = Query("-20,-10,-5,-3,-1,1,3,5,10,20", max_length=200, pattern=r"^[0-9.,\-+ ]*$"),
    fx_delta: float = Query(float(DELTA_INR_PER_USD), ge=1, le=500),
    fx_bybit: float = Query(float(BYBIT_INR_PER_USDT_EXAMPLE), ge=1, le=500),
):
    return _ready() or api.worksheet_payload(
        poller(), poller().snapshot(), p, id, target, mode, center, shocks,
        Decimal(str(fx_delta)), Decimal(str(fx_bybit)))


@app.get("/api/health")
def health(p: api.ScanParams = Depends(scan_params)):
    return _ready() or api.health_payload(poller().snapshot(), p)


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    # Browsers that ignore <link rel="icon"> still get the lightning-bolt icon.
    return FileResponse(WEB / "favicon.svg", media_type="image/svg+xml",
                        headers={"Cache-Control": "public, max-age=86400"})


app.mount("/static", StaticFiles(directory=WEB), name="static")


class SecretPrefix:
    """Serve the whole app only under /<token>/ (a random, unguessable URL path).

    Every other path returns 404, so scanners that find the host see nothing.
    /healthz stays open for the installer's local health check.
    """

    def __init__(self, inner, token: str):
        self.inner = inner
        self.prefix = "/" + token

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.inner(scope, receive, send)
        path = scope.get("path", "")
        if path == "/healthz":
            return await self.inner(scope, receive, send)
        if secrets.compare_digest(path.encode(), self.prefix.encode()):
            return await self._send(send, 308, b"", [(b"location", (self.prefix + "/").encode())])
        if path.startswith(self.prefix + "/"):
            rest = path[len(self.prefix):]
            scope = dict(scope, path=rest, raw_path=rest.encode())
            return await self.inner(scope, receive, send)
        return await self._send(send, 404, b"Not found", [(b"content-type", b"text/plain")])

    @staticmethod
    async def _send(send, status, body, headers):
        await send({"type": "http.response.start", "status": status,
                    "headers": headers + [(b"content-length", str(len(body)).encode()),
                                          (b"referrer-policy", b"no-referrer")]})
        await send({"type": "http.response.body", "body": body})


def asgi_app():
    token = os.environ.get("GD_URL_TOKEN", "").strip().strip("/")
    if token:
        if not all(c.isalnum() or c in "-_" for c in token) or len(token) < 16:
            raise SystemExit("GD_URL_TOKEN must be at least 16 letters, digits, '-' or '_'")
        return SecretPrefix(app, token)
    return app


def main() -> None:
    import uvicorn

    host = os.environ.get("GD_HOST", "127.0.0.1")
    port = int(os.environ.get("GD_PORT", "8000"))
    cert = os.environ.get("GD_SSL_CERT", "").strip()
    key = os.environ.get("GD_SSL_KEY", "").strip()
    tls = {"ssl_certfile": cert, "ssl_keyfile": key} if cert and key else {}
    uvicorn.run(asgi_app(), host=host, port=port, workers=1, proxy_headers=True,
                log_level=os.environ.get("GD_LOG_LEVEL", "info"), **tls)


if __name__ == "__main__":
    main()
