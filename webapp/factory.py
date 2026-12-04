"""ShopFlow web application factory (create_app). app.py uses it, tests use it with fake clients."""
import logging

from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException

import extensions
from auth import bp as auth_bp, load_session, seed_users
from config import load_config
from docs import bp as docs_bp
from files import bp as files_bp
from health import bp as health_bp
from logs import bp as logs_bp
from searches import bp as searches_bp

log = logging.getLogger("shopflow")


def create_app(overrides=None, db=None, redis=None, es=None):
    """Build the application. Tests pass fake clients and settings through the arguments."""
    app = Flask(__name__)
    app.config.update(load_config())
    app.config.update(overrides or {})
    app.extensions["shopflow"] = extensions.init_clients(app.config, db, redis, es)

    app.before_request(load_session)
    blueprints = [auth_bp, health_bp]
    blueprints += [files_bp]
    blueprints += [logs_bp, searches_bp]
    blueprints += [docs_bp]      # Swagger UI at /docs
    for blueprint in blueprints:
        app.register_blueprint(blueprint)

    @app.errorhandler(HTTPException)
    def json_error(err):
        """Every error is answered in JSON, like the rest of the API."""
        return jsonify(error=err.name.lower().replace(" ", "_"), message=err.description), err.code

    @app.get("/")
    def index():
        return jsonify(service="shopflow-webapp", docs="/docs")

    prepare_database(app)
    return app


def prepare_database(app):
    """Indexes and demo accounts. A failure must not stop the application from starting."""
    db = extensions.ctx_db(app)
    try:
        db.users.create_index("username", unique=True)
        db.users.create_index("email", unique=True)
        db.files.create_index([("uploaded_at", -1)])
        db.files.create_index("status")
        db.searches.create_index([("user_id", 1), ("executed_at", -1)])
        seed_users(db, app.config["SEED_PASSWORD"])
    except Exception as exc:                  # MongoDB not ready: the healthcheck will show it
        log.warning("Database preparation skipped: %s", exc)

