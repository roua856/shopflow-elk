"""Small helpers shared by all modules."""
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from flask import abort


def utcnow():
    """Current UTC time as a naive datetime (MongoDB stores UTC without timezone)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def to_json(value):
    """Make a MongoDB document JSON-friendly: _id becomes id, ObjectId and dates become strings."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            out["id" if k == "_id" else k] = to_json(v)
        return out
    if isinstance(value, list):
        return [to_json(v) for v in value]
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return iso(value)
    return value


def object_id(text):
    """Convert a string to ObjectId or answer 404."""
    try:
        return ObjectId(text)
    except (InvalidId, TypeError):
        abort(404, description="Not found")


def parse_date(text, end=False):
    """Accept YYYY-MM-DD or a full ISO date-time; return a value Elasticsearch understands."""
    text = text.strip()
    try:
        if len(text) == 10:
            datetime.strptime(text, "%Y-%m-%d")
            return text + "||/d"          # whole day: rounds to the start (gte) or the end (lte)
        datetime.fromisoformat(text.replace("Z", "+00:00"))
        return text
    except ValueError:
        abort(400, description="Invalid date: %s (use YYYY-MM-DD or ISO 8601)" % text)
