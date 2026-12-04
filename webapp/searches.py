"""Search history of the signed-in user (US-14)."""
from flask import Blueprint, g, jsonify

from auth import login_required
from extensions import ctx
from util import object_id, to_json

bp = Blueprint("searches", __name__, url_prefix="/api/v1/searches")
HISTORY_SIZE = 20


@bp.get("")
@login_required
def history():
    cur = ctx().db.searches.find({"user_id": g.user["id"]}).sort("executed_at", -1).limit(HISTORY_SIZE)
    return jsonify(items=[to_json(d) for d in cur])


@bp.delete("")
@login_required
def clear():
    deleted = ctx().db.searches.delete_many({"user_id": g.user["id"]}).deleted_count
    return jsonify(deleted=deleted)


@bp.delete("/<sid>")
@login_required
def delete_one(sid):
    res = ctx().db.searches.delete_one({"_id": object_id(sid), "user_id": g.user["id"]})
    if res.deleted_count == 0:
        return jsonify(error="not_found", message="Unknown search"), 404
    return "", 204
