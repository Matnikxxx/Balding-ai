"""Accounts, sessions, CSRF, rate limits and permission decorators. All checks are server-side."""
from __future__ import annotations

import hashlib
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from functools import wraps

from flask import Blueprint, abort, current_app, g, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from .models import PasswordReset, ReferralClick, User, aware, db, now

bp = Blueprint("auth", __name__)
FRESH_AUTH_SECONDS = 10 * 60
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
USER_RE = re.compile(r"^[A-Za-z0-9_]{3,32}$")
DUMMY_HASH = generate_password_hash("timing-equaliser")

# shortcut: in-memory rate limits reset on restart and are per process; use Redis or the proxy when scaled out
LIMITS = {"login": (10, 300), "register": (5, 3600), "forgot": (5, 3600), "upload": (80, 600), "reauth": (10, 300),
          "order": (20, 3600), "proof": (10, 3600)}


def deny(msg: str, code: int, **extra):
    resp = jsonify(error=msg, **extra)
    resp.status_code = code
    abort(resp)


def rate_limit(bucket: str):
    n, window = LIMITS[bucket]
    hits = current_app.extensions.setdefault("rate_hits", defaultdict(deque))  # per app: id() can be reused
    q, t = hits[(request.remote_addr, bucket, session.get("uid"))], time.monotonic()
    while q and q[0] < t - window:
        q.popleft()
    if len(q) >= n:
        deny("Too many attempts. Please wait a few minutes and try again.", 429)
    q.append(t)


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf():
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/"):
        sent = request.headers.get("X-CSRF-Token", "")
        if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
            deny("Your session expired. Refresh the page and try again.", 403)


def load_user():
    g.user = None
    uid = session.get("uid")
    if uid:
        u = db.session.get(User, uid)
        if u and session.get("sv") == u.session_version:
            g.user = u
        else:  # password changed/reset elsewhere: drop the login, keep the CSRF token
            for k in ("uid", "sv", "reauth_at"):
                session.pop(k, None)


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not g.user:
            deny("Please log in.", 401)
        return f(*a, **k)
    return w


def owner_required(fresh: bool = False):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            if not g.user:
                deny("Please log in.", 401)
            if not g.user.is_owner:
                deny("Not allowed.", 403)
            if fresh and time.time() - session.get("reauth_at", 0) > FRESH_AUTH_SECONDS:
                deny("Confirm your password to continue.", 401, reauth=True)
            return f(*a, **k)
        return w
    return deco


def _start_session(u: User):
    session.clear()
    session.permanent = True
    session["uid"], session["sv"] = u.id, u.session_version
    session["csrf"] = secrets.token_urlsafe(32)
    session["reauth_at"] = time.time()


def new_ref_code():
    while True:
        c = secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")[:8]
        if not User.query.filter_by(ref_code=c).first():
            return c


def public_user(u: User) -> dict:
    return {"id": u.id, "username": u.username, "email": u.email, "credits": u.credits, "is_owner": u.is_owner,
            "unlimited_until": aware(u.unlimited_until).isoformat() if u.unlimited_until else None,
            "unlimited_active": u.unlimited_active(), "scans_free": u.scans_free(), "ref_code": u.ref_code,
            "mtf_enabled": u.mtf_enabled,
            "joined": aware(u.created_at).isoformat()}


# ------------------------------------------------------------------ routes

@bp.get("/api/me")
def me():
    return jsonify(user=public_user(g.user) if g.user else None, csrf=csrf_token())


@bp.post("/api/auth/register")
def register():
    rate_limit("register")
    b = request.get_json(silent=True) or {}
    email = str(b.get("email", "")).strip().lower()
    username = str(b.get("username", "")).strip()
    pw = str(b.get("password", ""))
    if not EMAIL_RE.match(email) or len(email) > 254:
        return jsonify(error="Enter a valid email address."), 400
    if not USER_RE.match(username):
        return jsonify(error="Username: 3–32 letters, numbers or _."), 400
    if len(pw) < 10 or len(pw) > 200:
        return jsonify(error="Password must be at least 10 characters."), 400
    if User.query.filter((User.email == email) | (User.username.ilike(username))).first():
        return jsonify(error="That email or username is already registered."), 409
    ref = None
    code = str(b.get("ref", "") or "")[:16]
    if code:
        ref = User.query.filter_by(ref_code=code).first()
    u = User(email=email, username=username, password_hash=generate_password_hash(pw), credits=0,
             ref_code=new_ref_code(), referred_by_id=ref.id if ref else None)  # new customers start at exactly 0
    db.session.add(u)
    db.session.commit()
    _start_session(u)
    return jsonify(user=public_user(u), csrf=session["csrf"]), 201


@bp.post("/api/auth/login")
def login():
    rate_limit("login")
    b = request.get_json(silent=True) or {}
    ident = str(b.get("login", "")).strip()
    u = User.query.filter((User.email == ident.lower()) | (User.username.ilike(ident))).first()
    ok = check_password_hash(u.password_hash if u else DUMMY_HASH, str(b.get("password", "")))
    if not (u and ok):
        return jsonify(error="Email/username or password is incorrect."), 401
    _start_session(u)
    return jsonify(user=public_user(u), csrf=session["csrf"])


@bp.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify(ok=True, csrf=csrf_token())


@bp.post("/api/auth/reauth")
@login_required
def reauth():
    rate_limit("reauth")
    b = request.get_json(silent=True) or {}
    if not check_password_hash(g.user.password_hash, str(b.get("password", ""))):
        return jsonify(error="Password is incorrect."), 401
    session["reauth_at"] = time.time()
    return jsonify(ok=True)


@bp.post("/api/auth/password")
@login_required
def change_password():
    b = request.get_json(silent=True) or {}
    if not check_password_hash(g.user.password_hash, str(b.get("current", ""))):
        return jsonify(error="Current password is incorrect."), 401
    pw = str(b.get("new", ""))
    if len(pw) < 10:
        return jsonify(error="Password must be at least 10 characters."), 400
    g.user.password_hash = generate_password_hash(pw)
    g.user.session_version += 1  # other devices are logged out
    db.session.commit()
    _start_session(g.user)
    return jsonify(ok=True, csrf=session["csrf"])


def make_reset_token(u: User) -> str:
    token = secrets.token_urlsafe(32)
    db.session.add(PasswordReset(user_id=u.id, token_hash=hashlib.sha256(token.encode()).hexdigest(),
                                 expires_at=now() + timedelta(minutes=30)))
    return token


@bp.post("/api/auth/forgot")
def forgot():
    rate_limit("forgot")
    b = request.get_json(silent=True) or {}
    u = User.query.filter_by(email=str(b.get("email", "")).strip().lower()).first()
    out = {"message": "If that email is registered, a reset link has been prepared. "
                      "Email delivery is not connected yet: contact the owner to receive your link."}
    if u:
        token = make_reset_token(u)
        db.session.commit()
        if current_app.config.get("DEMO_RESET_LINKS"):  # fictional demo only; never enabled in production
            out["demo_reset_link"] = f"/#reset={token}"
    return jsonify(out)


@bp.post("/api/auth/reset")
def reset():
    rate_limit("forgot")
    b = request.get_json(silent=True) or {}
    h = hashlib.sha256(str(b.get("token", "")).encode()).hexdigest()
    r = PasswordReset.query.filter_by(token_hash=h).first()
    if not r or r.used_at or aware(r.expires_at) < now():
        return jsonify(error="This reset link is invalid or has expired."), 400
    pw = str(b.get("password", ""))
    if len(pw) < 10:
        return jsonify(error="Password must be at least 10 characters."), 400
    u = db.session.get(User, r.user_id)
    u.password_hash = generate_password_hash(pw)
    u.session_version += 1
    r.used_at = now()
    db.session.commit()
    return jsonify(ok=True)


@bp.post("/api/ref/<code>/click")
def ref_click(code):
    if User.query.filter_by(ref_code=code[:16]).first():
        db.session.add(ReferralClick(ref_code=code[:16]))
        db.session.commit()
    return jsonify(ok=True)
