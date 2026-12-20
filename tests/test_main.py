from fastapi.testclient import TestClient


def test_health(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "dmc_shades": 454}


def test_home_page_renders_with_htmx(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    assert "Turn a photo into a cross stitch chart" in r.text
    assert "htmx-2.0.11.min.js" in r.text


def test_vendored_htmx_is_served(client: TestClient) -> None:
    r = client.get("/static/vendor/htmx-2.0.11.min.js")
    assert r.status_code == 200
    assert r.text.startswith("var htmx=")
