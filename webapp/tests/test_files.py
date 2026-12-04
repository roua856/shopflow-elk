import io
import os

from conftest import GOOD_CSV


def upload(client, name, content):
    return client.post("/api/v1/files", data={"file": (io.BytesIO(content.encode()), name)},
                       content_type="multipart/form-data")


def test_files_api_requires_login(client):
    assert client.get("/api/v1/files").status_code == 401
    assert client.post("/api/v1/files").status_code == 401


def test_upload_validates_stages_and_previews(analyst, app):
    resp = upload(analyst, "orders.csv", GOOD_CSV)
    assert resp.status_code == 201
    body = resp.get_json()
    assert body["validation"]["valid_lines"] == 2 and body["validation"]["invalid_lines"] == 0
    assert len(body["preview"]) == 3                       # header + 2 lines
    fid = body["file"]["id"]
    assert body["file"]["status"] == "uploaded"
    staged = os.path.join(app.config["UPLOAD_DIR"], "_staging", fid + "__orders.csv")
    assert os.path.exists(staged)                          # waiting, Logstash does not see it
    assert not os.path.exists(os.path.join(app.config["UPLOAD_DIR"], "csv", fid + "__orders.csv"))


def test_confirm_moves_file_to_the_watched_folder(analyst, app):
    fid = upload(analyst, "orders.csv", GOOD_CSV).get_json()["file"]["id"]
    resp = analyst.post("/api/v1/files/%s/confirm" % fid)
    assert resp.status_code == 202 and resp.get_json()["file"]["status"] == "ingesting"
    watched = os.path.join(app.config["UPLOAD_DIR"], "csv", fid + "__orders.csv")
    assert os.path.exists(watched)
    assert not os.path.exists(os.path.join(app.config["UPLOAD_DIR"], "_staging", fid + "__orders.csv"))
    status = app.extensions["shopflow"].redis.hgetall("ingest:status:" + fid)
    assert status["status"] == "ingesting" and status["lines_expected"] == "2"
    assert analyst.post("/api/v1/files/%s/confirm" % fid).status_code == 409


def test_status_becomes_indexed_when_elasticsearch_has_all_lines(analyst, es):
    fid = upload(analyst, "orders.csv", GOOD_CSV).get_json()["file"]["id"]
    analyst.post("/api/v1/files/%s/confirm" % fid)
    es.counts = {"shopflow-logs-*": 1}
    assert analyst.get("/api/v1/files/" + fid).get_json()["file"]["status"] == "ingesting"
    es.counts = {"shopflow-logs-*": 2}
    file = analyst.get("/api/v1/files/" + fid).get_json()["file"]
    assert file["status"] == "indexed" and file["logs_count"] == 2
    assert file["ingestion"]["finished_at"] is not None


def test_status_counts_parsing_failures(analyst, es):
    fid = upload(analyst, "orders.csv", GOOD_CSV).get_json()["file"]["id"]
    analyst.post("/api/v1/files/%s/confirm" % fid)
    es.counts = {"shopflow-logs-*": 1, "shopflow-failures-*": 1}
    file = analyst.get("/api/v1/files/" + fid).get_json()["file"]
    assert file["status"] == "indexed" and file["error_count"] == 1


def test_status_fails_after_timeout(analyst, app, es):
    fid = upload(analyst, "orders.csv", GOOD_CSV).get_json()["file"]["id"]
    analyst.post("/api/v1/files/%s/confirm" % fid)
    app.config["INGEST_TIMEOUT_SECONDS"] = -1
    file = analyst.get("/api/v1/files/" + fid).get_json()["file"]
    assert file["status"] == "failed" and "Timeout" in file["error_message"]


def test_elasticsearch_error_keeps_old_status(analyst, es):
    fid = upload(analyst, "orders.csv", GOOD_CSV).get_json()["file"]["id"]
    analyst.post("/api/v1/files/%s/confirm" % fid)
    es.count = lambda **kw: (_ for _ in ()).throw(RuntimeError("down"))
    assert analyst.get("/api/v1/files/" + fid).get_json()["file"]["status"] == "ingesting"


def test_wrong_header_is_rejected(analyst):
    resp = upload(analyst, "bad.csv", "a,b,c\n1,2,3\n")
    assert resp.status_code == 422 and resp.get_json()["error"] == "validation_failed"


def test_unsupported_extension_and_missing_file(analyst):
    assert upload(analyst, "data.xlsx", "x").status_code == 422
    assert analyst.post("/api/v1/files", data={}, content_type="multipart/form-data").status_code == 400


def test_non_utf8_is_rejected(analyst):
    resp = analyst.post("/api/v1/files", data={"file": (io.BytesIO(b"\xff\xfe\x00bad"), "x.txt")},
                        content_type="multipart/form-data")
    assert resp.status_code == 422 and resp.get_json()["error"] == "not_utf8"


def test_csv_reports_invalid_lines_but_accepts_valid_ones(analyst):
    content = GOOD_CSV + "not-a-date,INFO,web\n"
    body = upload(analyst, "mix.csv", content).get_json()
    assert body["validation"]["valid_lines"] == 2 and body["validation"]["invalid_lines"] == 1
    assert body["validation"]["errors"][0]["line"] == 4


def test_json_lines_and_json_array(analyst, app):
    lines = '{"timestamp":"2026-10-21T09:12:01Z","level":"INFO"}\n{"timestamp":"2026-10-21T09:12:09Z"}\n'
    assert upload(analyst, "e.json", lines).get_json()["validation"]["valid_lines"] == 2
    arr = '[{"timestamp":"2026-10-21T09:12:01Z"},{"timestamp":"2026-10-21T09:13:01Z"}]'
    body = upload(analyst, "a.json", arr).get_json()
    assert body["validation"]["valid_lines"] == 2
    fid = body["file"]["id"]
    staged = open(os.path.join(app.config["UPLOAD_DIR"], "_staging", fid + "__a.json")).read().splitlines()
    assert len(staged) == 2                                # the array became JSON Lines
    assert upload(analyst, "bad.json", "[1,2]").status_code == 422
    assert upload(analyst, "bad2.json", "[{oops").status_code == 422


def test_txt_lines(analyst):
    txt = ("2026-10-19T18:40:01Z [INFO] payment-api: Payment accepted order=ORD-3001\n"
           "this line is malformed\n")
    body = upload(analyst, "p.txt", txt).get_json()
    assert body["validation"]["valid_lines"] == 1 and body["validation"]["invalid_lines"] == 1
    assert upload(analyst, "none.txt", "nothing valid here\n").status_code == 422


def test_cancel_only_before_confirmation(analyst, app):
    fid = upload(analyst, "orders.csv", GOOD_CSV).get_json()["file"]["id"]
    assert analyst.delete("/api/v1/files/" + fid).status_code == 204
    assert analyst.get("/api/v1/files/" + fid).status_code == 404
    fid = upload(analyst, "orders.csv", GOOD_CSV).get_json()["file"]["id"]
    analyst.post("/api/v1/files/%s/confirm" % fid)
    assert analyst.delete("/api/v1/files/" + fid).status_code == 409


def test_preview_of_staged_and_confirmed_file(analyst):
    fid = upload(analyst, "orders.csv", GOOD_CSV).get_json()["file"]["id"]
    assert len(analyst.get("/api/v1/files/%s/preview" % fid).get_json()["lines"]) == 3
    analyst.post("/api/v1/files/%s/confirm" % fid)
    assert len(analyst.get("/api/v1/files/%s/preview" % fid).get_json()["lines"]) == 3
    assert analyst.get("/api/v1/files/zzz/preview").status_code == 404


def test_list_filters_sort_and_paging(analyst):
    upload(analyst, "orders.csv", GOOD_CSV)
    upload(analyst, "payments.csv", GOOD_CSV)
    body = analyst.get("/api/v1/files").get_json()
    assert body["total"] == 2 and len(body["items"]) == 2
    assert analyst.get("/api/v1/files?name=PAY").get_json()["total"] == 1
    assert analyst.get("/api/v1/files?status=indexed").get_json()["total"] == 0
    assert analyst.get("/api/v1/files?size=1&page=2").get_json()["items"][0]["original_name"] == "orders.csv"
    first = analyst.get("/api/v1/files?sort=original_name&order=asc").get_json()["items"][0]
    assert first["original_name"] == "orders.csv"
    assert analyst.get("/api/v1/files?sort=password").status_code == 400
    assert analyst.get("/api/v1/files?from=2020-01-01&to=2099-12-31").get_json()["total"] == 2
    assert analyst.get("/api/v1/files?from=2099-01-01").get_json()["total"] == 0
    assert analyst.get("/api/v1/files?page=x").status_code == 400
