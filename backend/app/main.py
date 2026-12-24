import logging
from contextlib import asynccontextmanager
from threading import Event, Thread
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import api, auth, prices
from .database import ROOT
from .models import Account, Profile


def sync_prices(engine, stop):
    while not stop.wait(300):
        try:
            with Session(engine) as db:
                users = db.execute(select(Profile.id, Profile.country).join(Account)
                                   .where(Profile.auto_sync.is_(True))).all()
            for profile_id, country in users:
                if stop.is_set():
                    return
                with Session(engine) as db:
                    prices.refresh(db, profile_id, country, stale=21600)
        except Exception:
            logging.exception("Background price refresh failed")


def create_app(engine, *, origin=None, port=8000, dist=None):
    if origin:
        parsed = urlsplit(origin)
        if not parsed.hostname or parsed.username is not None or origin != f"https://{parsed.netloc}":
            raise ValueError("Set CHECKPOINT_ORIGIN to an HTTPS origin without a trailing slash.")
        hosts = {parsed.netloc}
        origins = {origin}
    else:
        hosts = {f"{host}:{p}" for host in ("localhost", "127.0.0.1") for p in (port, 5173)}
        origins = {f"http://{host}" for host in hosts}
        with Session(engine) as db:
            if db.scalar(select(Account.profile_id).limit(1)) is not None:
                raise ValueError("Accounts exist. Set CHECKPOINT_ORIGIN to run in hosted mode.")

    @asynccontextmanager
    async def lifespan(app):
        stop = Event()
        if origin:
            Thread(target=sync_prices, args=(engine, stop), daemon=True).start()
        try:
            yield
        finally:
            stop.set()
            engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine = engine
    app.state.hosted = bool(origin)
    if origin:
        app.state.budget = auth.LoginBudget()

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        headers = request.headers
        source = headers.get("origin")
        if (headers.get("host") not in hosts or (source is not None and source not in origins)
                or (origin and request.method not in ("GET", "HEAD") and not source)
                or headers.get("sec-fetch-site") == "cross-site" and request.url.path.startswith("/api/")):
            return JSONResponse({"error": "Invalid origin."}, 403)
        if request.method == "POST":
            limit = 1024 * 1024 if request.url.path in ("/api/import", "/api/library/import") else 65536
            length = headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 9 or not 0 < int(length) <= limit:
                return JSONResponse({"error": "Invalid request size."}, 400)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse({"error": exc.detail}, exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request, exc):
        return JSONResponse({"error": "Invalid request. Check the supplied values."}, 400)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"error": str(exc)}, 400)

    @app.exception_handler(IntegrityError)
    async def conflict(request, exc):
        return JSONResponse({"error": "This listing or store is already linked."}, 409)

    app.include_router(auth.router)
    app.include_router(api.router)
    directory = dist or ROOT / "frontend/dist"
    if directory.is_dir():
        app.mount("/", StaticFiles(directory=directory, html=True))
    return app
