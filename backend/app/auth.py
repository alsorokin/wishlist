import hashlib
import re
import secrets
import time
from collections import deque
from threading import Lock

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .database import LOCAL_PROFILE
from .models import Account, LoginSession, Profile
from .schemas import SessionInfo

router = APIRouter(prefix="/api")
hasher = PasswordHasher()
COOKIE = "__Host-checkpoint"
LIFETIME = 7 * 86400


class Credentials(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=512)


class LoginBudget:
    """Bound expensive password checks across this single-process server."""

    def __init__(self):
        self.lock = Lock()
        self.attempts = deque()
        self.dummy_hash = hasher.hash(secrets.token_urlsafe())

    def consume(self):
        with self.lock:
            now = time.monotonic()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 12:
                raise HTTPException(429, "Too many login attempts. Try again in a minute.")
            self.attempts.append(now)


def create_account(db, username, password, *, claim_local=False):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", username) or not 12 <= len(password) <= 512:
        raise ValueError("Use a 1-64 character username (letters, digits, _.-) and a 12-512 character password.")
    if claim_local:
        profile = db.get(Profile, LOCAL_PROFILE)
        if not profile or db.get(Account, LOCAL_PROFILE):
            raise ValueError("Local profile missing or already claimed.")
    else:
        profile = Profile()
        db.add(profile)
        db.flush()
    db.add(Account(profile_id=profile.id, username=username.lower(), password_hash=hasher.hash(password)))
    db.commit()


def session(request: Request):
    with Session(request.app.state.engine) as db:
        yield db


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def current_account(request: Request, db: Session = Depends(session)):
    token = request.cookies.get(COOKIE)
    if request.app.state.hosted and token:
        return db.scalar(select(Account).join(LoginSession).where(
            LoginSession.digest == digest(token), LoginSession.expires > time.time()
        ))


def profile(request: Request, db: Session = Depends(session), account=Depends(current_account)):
    if request.app.state.hosted and account is None:
        raise HTTPException(401, "Please sign in.")
    return db.get(Profile, account.profile_id if account else LOCAL_PROFILE)


@router.get("/session")
def status(request: Request, account=Depends(current_account)) -> SessionInfo:
    return {"hosted": request.app.state.hosted, "username": account.username if account else None}


@router.post("/login")
def login(data: Credentials, request: Request, response: Response, db: Session = Depends(session)):
    if not request.app.state.hosted:
        raise HTTPException(404, "Local mode.")
    budget = request.app.state.budget
    budget.consume()
    account = db.scalar(select(Account).where(Account.username == data.username.lower()))
    try:
        hasher.verify(account.password_hash if account else budget.dummy_hash, data.password)
    except VerifyMismatchError:
        raise HTTPException(401, "Invalid username or password.") from None
    if not account:
        raise HTTPException(401, "Invalid username or password.")
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.execute(delete(LoginSession).where(LoginSession.expires <= now))
    db.add(LoginSession(profile_id=account.profile_id, digest=digest(token), expires=now + LIFETIME))
    db.commit()
    response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="strict", max_age=LIFETIME)
    return {"username": account.username, "hosted": True}


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(session)):
    token = request.cookies.get(COOKIE)
    if token:
        db.execute(delete(LoginSession).where(LoginSession.digest == digest(token)))
        db.commit()
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
    return {"ok": True}
