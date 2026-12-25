import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from incident_agent import main

STATIC = Path(main.__file__).parent / "static"


@pytest.fixture
def client():
    return TestClient(main.app)


def test_the_page_and_its_files_are_served_with_a_strict_policy(client):
    expected = {"/dashboard": "text/html", "/dashboard/app.css": "text/css", "/dashboard/app.js": "text/javascript"}
    for path, media_type in expected.items():
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers["content-type"].startswith(media_type), path
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
    assert "script-src 'self'" in client.get("/dashboard").headers["content-security-policy"]


def test_the_page_uses_only_its_own_files(client):
    html = client.get("/dashboard").text
    sources = re.findall(r'(?:src|href)="([^"]+)"', html)
    assert sources and all(s.startswith("/dashboard/") for s in sources)
    assert "<script>" not in html and "style=" not in html


def test_the_script_never_builds_html_from_incident_text():
    script = (STATIC / "dashboard.js").read_text()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert forbidden not in script, forbidden


def test_the_script_sets_no_inline_styles():
    # The page's security policy blocks inline styles, so they would silently not apply.
    assert "style:" not in (STATIC / "dashboard.js").read_text()


def test_every_endpoint_the_script_calls_exists():
    script = (STATIC / "dashboard.js").read_text()
    called = set(re.findall(r'api\(\s*[`"](/[a-z]+(?:/[a-z]+)?)', script))
    routes = {r.path.split("/{")[0] for r in main.app.routes}
    assert called, "no api calls found"
    assert called <= routes, called - routes


def test_the_decision_buttons_send_the_fields_the_api_requires():
    script = (STATIC / "dashboard.js").read_text()
    assert "JSON.stringify({ decision, actor: name })" in script
    assert "/decision" in script and "method: \"POST\"" in script
