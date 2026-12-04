"""Files: upload with validation and preview, confirmation, ingestion status, list (US-01 to US-05)."""
import os
import re
from datetime import datetime, timedelta

from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.utils import secure_filename

from auth import login_required
from extensions import ctx
from util import object_id, parse_date, to_json, utcnow
from validators import validate_upload

bp = Blueprint("files", __name__, url_prefix="/api/v1/files")
FORMATS = {"csv", "json", "txt"}
STAGING = "_staging"          # validated files wait here; Logstash does not watch this folder
SORTS = {"uploaded_at", "original_name", "size_bytes", "status"}


def _path(*parts):
    return os.path.join(current_app.config["UPLOAD_DIR"], *parts)


def _summary(result):
    return {k: result[k] for k in ("format", "total_lines", "valid_lines", "invalid_lines", "errors")}


def _error(status, code, message, **extra):
    return jsonify(error=code, message=message, **extra), status


def refresh_status(doc):
    """While a file is ingesting, count its documents in Elasticsearch and update the status."""
    if doc["status"] != "ingesting":
        return doc
    c, cfg = ctx(), current_app.config
    fid = str(doc["_id"])
    try:
        logs = c.es.count(index="shopflow-logs-*", query={"term": {"file_id": fid}})["count"]
        errs = c.es.count(index="shopflow-failures-*", query={"term": {"file_id": fid}})["count"]
    except Exception:
        return doc                                    # Elasticsearch busy: keep the old status
    done, expected = logs + errs, doc["lines_expected"]
    changes = {"logs_count": logs, "error_count": errs}
    started = doc["ingestion"]["started_at"]
    if done >= expected:
        changes["status"] = "indexed" if logs > 0 else "failed"
        if logs == 0:
            changes["error_message"] = "No line could be parsed"
    elif utcnow() - started > timedelta(seconds=cfg["INGEST_TIMEOUT_SECONDS"]):
        changes["status"] = "failed"
        changes["error_message"] = "Timeout: %d of %d lines indexed" % (done, expected)
    if "status" in changes:
        changes["ingestion.finished_at"] = utcnow()
    c.db.files.update_one({"_id": doc["_id"]}, {"$set": changes})
    c.redis.hset("ingest:status:%s" % fid, mapping={
        "status": changes.get("status", "ingesting"), "lines_expected": expected, "lines_indexed": done})
    c.redis.expire("ingest:status:%s" % fid, 86400)
    return c.db.files.find_one({"_id": doc["_id"]})


@bp.post("")
@login_required
def upload():
    """Step 1: validate the file and keep it in the staging folder. Nothing is indexed yet."""
    f = request.files.get("file")
    if not f or not f.filename:
        return _error(400, "no_file", "Send the file in the form field 'file'")
    name = secure_filename(f.filename)
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in FORMATS:
        return _error(422, "unsupported_format", "Allowed formats: csv, json, txt")
    try:
        text = f.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        return _error(422, "not_utf8", "The file must be UTF-8 text")
    result = validate_upload(ext, text)
    if not result["accepted"]:
        return _error(422, "validation_failed", result["reason"], validation=_summary(result))
    db = ctx().db
    doc = {"original_name": name, "format": ext, "size_bytes": len(text.encode("utf-8")),
           "uploaded_by": g.user["id"], "uploaded_at": utcnow(), "status": "uploaded",
           "logs_count": 0, "error_count": 0, "error_message": None,
           "ingestion": {"started_at": None, "finished_at": None},
           "lines_expected": result["lines_expected"]}
    doc["_id"] = db.files.insert_one(doc).inserted_id
    doc["stored_name"] = "%s__%s" % (doc["_id"], name)        # Logstash reads the id before "__"
    os.makedirs(_path(STAGING), exist_ok=True)
    with open(_path(STAGING, doc["stored_name"]), "w", encoding="utf-8", newline="") as out:
        out.write("\n".join(result["lines"]) + "\n")
    db.files.update_one({"_id": doc["_id"]}, {"$set": {"stored_name": doc["stored_name"]}})
    return jsonify(file=to_json(doc), validation=_summary(result), preview=result["preview"]), 201


@bp.post("/<fid>/confirm")
@login_required
def confirm(fid):
    """Step 2: the user confirmed the preview. Move the file where Logstash watches."""
    db, redis = ctx().db, ctx().redis
    doc = db.files.find_one({"_id": object_id(fid)})
    if doc is None:
        return _error(404, "not_found", "Unknown file")
    if doc["status"] != "uploaded":
        return _error(409, "already_confirmed", "This file is already %s" % doc["status"])
    src = _path(STAGING, doc["stored_name"])
    dst = _path(doc["format"], doc["stored_name"])
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.replace(src, dst)                     # one atomic step: Logstash never sees half a file
    db.files.update_one({"_id": doc["_id"]}, {"$set": {
        "status": "ingesting", "ingestion.started_at": utcnow()}})
    redis.hset("ingest:status:%s" % fid, mapping={
        "status": "ingesting", "lines_expected": doc["lines_expected"], "lines_indexed": 0})
    redis.expire("ingest:status:%s" % fid, 86400)
    return jsonify(file=to_json(db.files.find_one({"_id": doc["_id"]}))), 202


@bp.delete("/<fid>")
@login_required
def cancel(fid):
    """Cancel an upload that was not confirmed yet."""
    db = ctx().db
    doc = db.files.find_one({"_id": object_id(fid)})
    if doc is None:
        return _error(404, "not_found", "Unknown file")
    if doc["status"] != "uploaded":
        return _error(409, "not_cancellable", "Only a file waiting for confirmation can be cancelled")
    try:
        os.remove(_path(STAGING, doc["stored_name"]))
    except FileNotFoundError:
        pass
    db.files.delete_one({"_id": doc["_id"]})
    return "", 204


@bp.get("/<fid>")
@login_required
def get_file(fid):
    doc = ctx().db.files.find_one({"_id": object_id(fid)})
    if doc is None:
        return _error(404, "not_found", "Unknown file")
    return jsonify(file=to_json(refresh_status(doc)))


@bp.get("/<fid>/preview")
@login_required
def preview(fid):
    doc = ctx().db.files.find_one({"_id": object_id(fid)})
    if doc is None:
        return _error(404, "not_found", "Unknown file")
    folder = STAGING if doc["status"] == "uploaded" else doc["format"]
    try:
        with open(_path(folder, doc["stored_name"]), encoding="utf-8") as fh:
            lines = [next(fh, "").rstrip("\n") for _ in range(10)]
    except FileNotFoundError:
        return _error(404, "file_missing", "The file is no longer on disk")
    return jsonify(lines=[ln for ln in lines if ln])


@bp.get("")
@login_required
def list_files():
    args = request.args
    query = {}
    if args.get("name"):
        query["original_name"] = {"$regex": re.escape(args["name"]), "$options": "i"}
    if args.get("status"):
        query["status"] = {"$in": args["status"].split(",")}
    dates = {}
    if args.get("from"):
        dates["$gte"] = _to_dt(parse_date(args["from"]))
    if args.get("to"):
        dates["$lt"] = _to_dt(parse_date(args["to"])) + timedelta(days=1 if len(args["to"]) == 10 else 0)
    if dates:
        query["uploaded_at"] = dates
    sort = args.get("sort", "uploaded_at")
    if sort not in SORTS:
        return _error(400, "bad_sort", "sort must be one of: " + ", ".join(sorted(SORTS)))
    direction = 1 if args.get("order", "desc") == "asc" else -1
    try:
        page = max(int(args.get("page", 1)), 1)
        size = min(max(int(args.get("size", 20)), 1), 100)
    except ValueError:
        return _error(400, "bad_paging", "page and size must be numbers")
    db = ctx().db
    total = db.files.count_documents(query)
    items = list(db.files.find(query).sort(sort, direction).skip((page - 1) * size).limit(size))
    items = [refresh_status(d) for d in items]
    return jsonify(total=total, page=page, size=size, items=[to_json(d) for d in items])


def _to_dt(text):
    return datetime.fromisoformat(text.split("||")[0].replace("Z", "+00:00")).replace(tzinfo=None)
