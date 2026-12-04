"""API documentation: Swagger UI at /docs, the OpenAPI description at /openapi.json."""
import json
import os

from flask import Blueprint, Response, jsonify

bp = Blueprint("docs", __name__)
SPEC_FILE = os.path.join(os.path.dirname(__file__), "openapi.json")

PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>ShopFlow API</title>
  <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5.17.14/swagger-ui.css">
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="https://unpkg.com/swagger-ui-dist@5.17.14/swagger-ui-bundle.js"></script>
  <script>
    window.ui = SwaggerUIBundle({
      url: "/openapi.json",
      dom_id: "#swagger-ui",
      docExpansion: "list",
      tryItOutEnabled: true,
      persistAuthorization: true
    });
  </script>
</body>
</html>
"""


@bp.get("/openapi.json")
def openapi():
    with open(SPEC_FILE, encoding="utf-8") as handle:
        return jsonify(json.load(handle))


@bp.get("/docs")
def swagger_ui():
    return Response(PAGE, mimetype="text/html")
