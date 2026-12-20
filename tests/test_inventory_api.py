from fastapi.testclient import TestClient


def upload(client: TestClient, text: str | bytes, name: str = "inventory.csv"):
    data = text.encode() if isinstance(text, str) else text
    return client.put("/api/inventory", files={"file": (name, data, "text/csv")})


def test_inventory_starts_empty(client: TestClient) -> None:
    assert client.get("/api/inventory").json() == {"threads": []}


def test_import_then_read_back(client: TestClient) -> None:
    r = upload(client, "dmc,quantity\n310,3\nBlanc,\n9999,1\n")
    assert r.status_code == 200
    body = r.json()
    assert body["threads"] == [
        {"dmc": "310", "name": "Black", "hex": "#000000", "quantity": 3.0},
        {"dmc": "blanc", "name": "White", "hex": "#FCFBF8", "quantity": None},
    ]
    assert body["problems"][0]["line"] == 4
    assert body["problems"][0]["skipped"] is True
    assert client.get("/api/inventory").json()["threads"] == body["threads"]


def test_import_replaces_previous_inventory(client: TestClient) -> None:
    upload(client, "310,1\n321,1\n")
    upload(client, "blanc,1\n")
    assert [t["dmc"] for t in client.get("/api/inventory").json()["threads"]] == ["blanc"]


def test_windows_1252_file_is_read(client: TestClient) -> None:
    r = upload(client, "dmc,quantity\n310,1\n# caf\xe9,1\n".encode("cp1252"))
    assert r.status_code == 200
    assert [t["dmc"] for t in r.json()["threads"]] == ["310"]


def test_too_large_file_is_refused(client: TestClient) -> None:
    r = upload(client, b"310,1\n" * 200_000)
    assert r.status_code == 413


def test_override_changes_inventory_colour(client: TestClient) -> None:
    upload(client, "310,1\n")
    r = client.put("/api/shades/310", json={"hex": "#1a1a1a"})
    assert r.status_code == 200
    assert r.json() == {
        "dmc": "310",
        "name": "Black",
        "hex": "#1A1A1A",
        "reference_hex": "#000000",
        "overridden": True,
    }
    assert client.get("/api/inventory").json()["threads"][0]["hex"] == "#1A1A1A"


def test_override_accepts_any_case_of_code(client: TestClient) -> None:
    assert client.put("/api/shades/BLANC", json={"hex": "#FFFFFF"}).json()["dmc"] == "blanc"


def test_reset_override(client: TestClient) -> None:
    client.put("/api/shades/310", json={"hex": "#1A1A1A"})
    r = client.delete("/api/shades/310/override")
    assert r.json()["hex"] == "#000000"
    assert r.json()["overridden"] is False


def test_override_unknown_code_is_404(client: TestClient) -> None:
    assert client.put("/api/shades/9999", json={"hex": "#000000"}).status_code == 404


def test_override_bad_hex_is_422(client: TestClient) -> None:
    assert client.put("/api/shades/310", json={"hex": "black"}).status_code == 422


def test_shades_lists_all_in_card_order(client: TestClient) -> None:
    shades = client.get("/api/shades").json()
    assert len(shades) == 454
    codes = [s["dmc"] for s in shades]
    assert codes.index("310") < codes.index("3865") < codes.index("blanc")


def test_settings_default_and_update(client: TestClient) -> None:
    assert client.get("/api/settings").json() == {"stitches_per_skein": 1600}
    assert client.put("/api/settings", json={"stitches_per_skein": 1400}).status_code == 200
    assert client.get("/api/settings").json() == {"stitches_per_skein": 1400}


def test_settings_out_of_range_is_422(client: TestClient) -> None:
    assert client.put("/api/settings", json={"stitches_per_skein": 0}).status_code == 422
