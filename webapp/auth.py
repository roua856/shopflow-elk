"""Authentication: login, logout, roles, Redis-backed sessions and rate limit (US-16, US-17)."""
import secrets
import time
from functools import wraps

from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import ctx
from util import iso, utcnow

bp = Blueprint("auth", __name__, url_prefix="/auth")
ROLE_LEVEL = {"analyst": 1, "devops": 2, "admin": 3}      # a higher role can do everything below it


def hash_password(password):
    return generate_password_hash(password, method="pbkdf2:sha256")


def seed_users(db, password):
    """Create one demo account per role if it does not exist yet (safe to run many times)."""
    for name, role in (("admin", "admin"), ("devops", "devops"), ("analyst", "analyst")):
        db.users.update_one(
            {"username": name},
            {"$setOnInsert": {
                "username": name, "email": "%s@shopflow.local" % name,
                "password_hash": hash_password(password), "role": role, "is_active": True,
                "created_at": utcnow(), "last_login": None,
                "settings": {"page_size": 50, "default_levels": [], "theme": "light"}}},
            upsert=True)


def load_session():
    """Runs before every request: finds the user of the session cookie in Redis."""
    g.user = None
    sid = request.cookies.get("sid")
    if not sid:
        return
    redis = ctx().redis
    data = redis.hgetall("session:%s" % sid)
    if data:
        g.user = {"id": data["user_id"], "username": data["username"], "role": data["role"]}
        redis.expire("session:%s" % sid, current_app.config["SESSION_TTL"])   # sliding expiry


def _count_request(key, limit):
    """INCR then EXPIRE: returns True when the limit of the current minute is exceeded."""
    redis = ctx().redis
    n = redis.incr(key)
    if n == 1:
        redis.expire(key, 60)
    return n > limit


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.user is None:
            return jsonify(error="unauthorized", message="Sign in first"), 401
        key = "ratelimit:%s:%d" % (g.user["id"], int(time.time() // 60))
        if _count_request(key, current_app.config["RATE_LIMIT_PER_MIN"]):
            return jsonify(error="rate_limited", message="Too many requests, retry in a minute"), 429
        return view(*args, **kwargs)
    return wrapper


def role_required(role):
    """Use below @login_required: @role_required("devops") allows devops and admin."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if ROLE_LEVEL.get(g.user["role"], 0) < ROLE_LEVEL[role]:
                return jsonify(error="forbidden", message="Requires role %s or higher" % role), 403
            return view(*args, **kwargs)
        return wrapper
    return decorator


@bp.post("/login")
def login():
    redis, db = ctx().redis, ctx().db
    ip_key = "ratelimit:login:%s:%d" % (request.remote_addr, int(time.time() // 60))
    if _count_request(ip_key, current_app.config["LOGIN_LIMIT_PER_MIN"]):
        return jsonify(error="too_many_attempts", message="Too many attempts, wait a minute"), 429
    body = request.get_json(silent=True) or {}
    user = db.users.find_one({"username": str(body.get("username", ""))})
    if (not user or not user.get("is_active", True)
            or not check_password_hash(user["password_hash"], str(body.get("password", "")))):
        return jsonify(error="invalid_credentials", message="Wrong username or password"), 401
    sid = secrets.token_urlsafe(32)
    redis.hset("session:%s" % sid, mapping={
        "user_id": str(user["_id"]), "username": user["username"],
        "role": user["role"], "login_at": iso(utcnow())})
    redis.expire("session:%s" % sid, current_app.config["SESSION_TTL"])
    db.users.update_one({"_id": user["_id"]}, {"$set": {"last_login": utcnow()}})
    resp = jsonify(username=user["username"], role=user["role"])
    resp.set_cookie("sid", sid, httponly=True, samesite="Lax",
                    secure=current_app.config["COOKIE_SECURE"],
                    max_age=current_app.config["SESSION_TTL"])
    return resp


@bp.post("/logout")
def logout():
    sid = request.cookies.get("sid")
    if sid:
        ctx().redis.delete("session:%s" % sid)
    resp = jsonify(message="Signed out")
    resp.delete_cookie("sid")
    return resp


@bp.get("/me")
@login_required
def me():
    return jsonify(**g.user)
