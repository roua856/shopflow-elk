"""The API documentation must exist and must describe exactly the routes the application has."""
import re


def documented_routes(spec):
    return {(path, verb.upper()) for path, item in spec["paths"].items() for verb in item}


def real_routes(app):
    skip = {"/", "/docs", "/openapi.json", "/static/<path:filename>"}
    found = set()
    for rule in app.url_map.iter_rules():
        if rule.rule in skip:
            continue
        for verb in rule.methods - {"HEAD", "OPTIONS"}:
            found.add((re.sub(r"<(\w+)>", r"{\1}", rule.rule), verb))
    return found


def test_swagger_page_is_served(client):
    resp = client.get("/docs")
    assert resp.status_code == 200
    assert b"swagger-ui" in resp.data


def test_openapi_json_is_valid(client):
    spec = client.get("/openapi.json").get_json()
    assert spec["openapi"].startswith("3.")
    assert spec["info"]["title"] == "ShopFlow API"


def test_documentation_matches_the_real_routes(client, app):
    spec = client.get("/openapi.json").get_json()
    assert documented_routes(spec) == real_routes(app)


def test_docs_need_no_login(client):
    assert client.get("/openapi.json").status_code == 200
