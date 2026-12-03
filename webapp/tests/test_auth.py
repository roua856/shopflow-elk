from conftest import login


def test_health_is_ok_with_fakes(client):
    body = client.get("/health").get_json()
    assert body["status"] == "ok" and body["checks"] == {"elasticsearch": "up", "mongodb": "up", "redis": "up"}


def test_health_reports_a_down_service_but_stays_200(client, es):
    es.up = False
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "degraded"
    assert resp.get_json()["checks"]["elasticsearch"] == "down"


def test_protected_route_requires_login(client):
    resp = client.get("/auth/me")
    assert resp.status_code == 401 and resp.get_json()["error"] == "unauthorized"


def test_login_creates_session_in_redis_and_cookie(app, client):
    resp = login(client, "devops")
    assert resp.get_json() == {"username": "devops", "role": "devops"}
    cookie = resp.headers["Set-Cookie"]
    assert "sid=" in cookie and "HttpOnly" in cookie
    sid = client.get_cookie("sid").value
    stored = app.extensions["shopflow"].redis.hgetall("session:" + sid)
    assert stored["role"] == "devops"
    assert client.get("/auth/me").get_json()["username"] == "devops"


def test_wrong_password_is_rejected(client):
    resp = client.post("/auth/login", json={"username": "analyst", "password": "nope"})
    assert resp.status_code == 401
    assert resp.get_json()["error"] == "invalid_credentials"


def test_password_is_hashed_in_mongodb(app):
    user = app.extensions["shopflow"].db.users.find_one({"username": "admin"})
    assert user["password_hash"].startswith("pbkdf2:sha256")
    assert "pw-test" not in user["password_hash"]


def test_logout_destroys_the_session(client):
    login(client)
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/auth/me").status_code == 401


def test_login_is_rate_limited(client):
    codes = [client.post("/auth/login", json={"username": "x", "password": "y"}).status_code
             for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


def test_api_is_rate_limited_per_user(app, client):
    app.config["RATE_LIMIT_PER_MIN"] = 3
    login(client)
    codes = [client.get("/auth/me").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


def test_seed_is_idempotent_and_inactive_user_cannot_login(app, client):
    from auth import seed_users
    db = app.extensions["shopflow"].db
    seed_users(db, "other")
    assert db.users.count_documents({}) == 3
    db.users.update_one({"username": "analyst"}, {"$set": {"is_active": False}})
    assert client.post("/auth/login", json={"username": "analyst", "password": "pw-test"}).status_code == 401


def test_role_hierarchy(app):
    from auth import ROLE_LEVEL
    assert ROLE_LEVEL["analyst"] < ROLE_LEVEL["devops"] < ROLE_LEVEL["admin"]


def test_unknown_route_returns_json_404(client):
    resp = client.get("/nope")
    assert resp.status_code == 404 and resp.get_json()["error"] == "not_found"
