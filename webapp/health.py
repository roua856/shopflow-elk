"""GET /health: status of the application and of the four services it depends on."""
import urllib.request

from flask import Blueprint, current_app, jsonify

from extensions import ctx

bp = Blueprint("health", __name__)


def _logstash_up(url):
    urllib.request.urlopen(url, timeout=2).read()


@bp.get("/health")
def health():
    c = ctx()
    checks = {}

    def check(name, fn):
        try:
            fn()
            checks[name] = "up"
        except Exception:                        # any error means the service is down
            checks[name] = "down"

    def es_ping():
        if not c.es.ping():
            raise RuntimeError("no answer")

    check("elasticsearch", es_ping)
    check("mongodb", lambda: c.db.command("ping"))
    check("redis", lambda: c.redis.ping())
    url = current_app.config.get("LOGSTASH_URL")
    if url:
        check("logstash", lambda: _logstash_up(url))
    status = "ok" if all(v == "up" for v in checks.values()) else "degraded"
    # always HTTP 200: the Docker healthcheck tests that the application itself is alive
    return jsonify(status=status, service="shopflow-webapp", checks=checks)
