"""Connections to MongoDB, Redis and Elasticsearch, created once per application."""
from types import SimpleNamespace

import redis as redis_lib
from elasticsearch import Elasticsearch
from flask import current_app
from pymongo import MongoClient


def init_clients(cfg, db=None, redis=None, es=None):
    """Create the clients. Tests pass fakes through the optional arguments."""
    if db is None:
        db = MongoClient(cfg["MONGO_URI"], serverSelectionTimeoutMS=3000)[cfg["MONGO_DB"]]
    if redis is None:
        redis = redis_lib.Redis.from_url(cfg["REDIS_URL"], decode_responses=True)
    if es is None:
        es = Elasticsearch(cfg["ES_HOST"], request_timeout=10)
    return SimpleNamespace(db=db, redis=redis, es=es)


def ctx():
    """The clients of the running application: ctx().db, ctx().redis, ctx().es."""
    return current_app.extensions["shopflow"]


def ctx_db(app):
    """The MongoDB database of an application (used at start-up, outside a request)."""
    return app.extensions["shopflow"].db
