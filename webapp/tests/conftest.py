"""Test setup: the application runs with fake MongoDB, Redis and Elasticsearch (no containers needed)."""
import os
import sys

import fakeredis
import mongomock
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from factory import create_app  # noqa: E402


class FakeES:
    """Minimal Elasticsearch stand-in that records the calls and returns canned answers."""

    def __init__(self):
        self.calls, self.hits, self.counts, self.up = [], [], {}, True

    def ping(self):
        return self.up

    def search(self, **kwargs):
        self.calls.append(kwargs)
        offset, size = kwargs.get("from_", 0), kwargs.get("size", 10)
        window = self.hits[offset:offset + size]
        return {"hits": {"total": {"value": len(self.hits)},
                         "hits": [{"_id": h["id"], "_source": {k: v for k, v in h.items() if k != "id"}}
                                  for h in window]}}

    def count(self, **kwargs):
        index = kwargs["index"]
        return {"count": self.counts.get(index, 0)}


@pytest.fixture
def es():
    return FakeES()


@pytest.fixture
def app(es, tmp_path):
    return create_app(
        {"TESTING": True, "UPLOAD_DIR": str(tmp_path), "LOGSTASH_URL": None,
         "SEED_PASSWORD": "pw-test", "RATE_LIMIT_PER_MIN": 100, "LOGIN_LIMIT_PER_MIN": 5},
        db=mongomock.MongoClient()["shopflow"],
        redis=fakeredis.FakeStrictRedis(decode_responses=True), es=es)


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, user="analyst", password="pw-test"):
    resp = client.post("/auth/login", json={"username": user, "password": password})
    assert resp.status_code == 200, resp.get_json()
    return resp


@pytest.fixture
def analyst(client):
    login(client, "analyst")
    return client


CSV_HEADER = ("timestamp,level,service,event,message,order_id,user_id,session_id,product_id,"
              "amount,payment_method,response_ms,client_ip")
GOOD_CSV = CSV_HEADER + (
    "\n2026-10-20T14:02:11Z,INFO,payment-api,PAYMENT_SUCCESS,Payment accepted,ORD-1,U-1,S-1,P-1,89.90,card,310,41.226.10.5"
    "\n2026-10-20T14:02:15Z,ERROR,payment-api,PAYMENT_TIMEOUT,Gateway timeout,ORD-2,U-2,S-2,P-2,89.90,card,5000,41.226.10.6\n")
