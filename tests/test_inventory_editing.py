"""Changing the inventory one thread at a time: the core helpers, the API and the page."""

from fastapi.testclient import TestClient

from app.core.dmc import reference
from app.core.inventory import (
    InventoryItem,
    closest_dmc,
    inventory_csv,
    parse_inventory_csv,
    resolve_dmc,
)


def owned(client: TestClient) -> dict[str, float | None]:
    return {t["dmc"]: t["quantity"] for t in client.get("/api/inventory").json()["threads"]}


def test_resolve_dmc_takes_what_people_type() -> None:
    ref = reference()
    assert resolve_dmc(" DMC 310 ", ref) == "310"
    assert resolve_dmc("Blanc", ref) == "blanc"
    assert resolve_dmc("white", ref) == "blanc"
    assert resolve_dmc("b5200", ref) == "B5200"
    assert resolve_dmc("9999", ref) is None
    assert closest_dmc("blanck", ref) == "blanc"


def test_inventory_csv_imports_back_to_the_same_list() -> None:
    items = [InventoryItem("blanc", None), InventoryItem("310", 3), InventoryItem("3865", 0.5)]
    text = inventory_csv(items)
    assert text == "dmc,quantity\n310,3\n3865,0.5\nblanc,\n"
    again = parse_inventory_csv(text, reference())
    assert not again.problems
    assert sorted(again.items, key=lambda i: i.dmc) == sorted(items, key=lambda i: i.dmc)


def test_api_adds_changes_and_removes_a_thread(client: TestClient) -> None:
    r = client.put("/api/inventory/BLANC", json={"quantity": 2})
    assert r.status_code == 200
    assert r.json() == {"dmc": "blanc", "name": "White", "hex": "#FCFBF8", "quantity": 2.0}
    client.put("/api/inventory/310", json={})
    assert owned(client) == {"310": None, "blanc": 2.0}
    client.put("/api/inventory/310", json={"quantity": 1.5})
    assert owned(client)["310"] == 1.5
    assert client.delete("/api/inventory/310").status_code == 204
    assert client.delete("/api/inventory/310").status_code == 404
    assert owned(client) == {"blanc": 2.0}


def test_api_refuses_unknown_shades_and_bad_quantities(client: TestClient) -> None:
    r = client.put("/api/inventory/9999", json={"quantity": 1})
    assert r.status_code == 404
    assert "not a known DMC colour" in r.json()["detail"]
    assert client.put("/api/inventory/310", json={"quantity": -1}).status_code == 422
    assert owned(client) == {}


def test_page_adds_a_thread_and_says_so(client: TestClient) -> None:
    r = client.post("/inventory/add", data={"dmc": "dmc 321", "quantity": "2"})
    assert r.status_code == 200  # after the redirect
    assert "Added DMC 321." in r.text
    assert 'id="qty-321"' in r.text and 'value="2"' in r.text
    r = client.post("/inventory/add", data={"dmc": "321", "quantity": ""})
    assert "already on your list" in r.text
    assert owned(client) == {"321": None}


def test_page_explains_a_number_it_does_not_know(client: TestClient) -> None:
    r = client.post("/inventory/add", data={"dmc": "blanck", "quantity": "1"})
    assert r.status_code == 422
    assert "DMC blanck is not a known DMC colour. Did you mean blanc?" in r.text
    assert 'value="blanck"' in r.text  # what was typed is still in the box
    r = client.post("/inventory/add", data={"dmc": "310", "quantity": "lots"})
    assert r.status_code == 422 and "is not a number of skeins" in r.text
    assert owned(client) == {}


def test_page_changes_a_quantity_and_removes_a_thread(client: TestClient) -> None:
    client.put("/api/inventory/310", json={"quantity": 1})
    client.put("/api/inventory/321", json={"quantity": 1})
    assert client.post("/inventory/310/quantity", data={"quantity": "2,5"}).status_code == 200
    assert client.post("/inventory/321/quantity", data={"quantity": ""}).status_code == 200
    assert owned(client) == {"310": 2.5, "321": None}
    r = client.post("/inventory/321/remove")
    assert "Removed DMC 321." in r.text
    assert owned(client) == {"310": 2.5}


def test_download_gives_a_csv_that_imports(client: TestClient) -> None:
    client.put("/api/inventory/310", json={"quantity": 3})
    client.put("/api/inventory/blanc", json={})
    r = client.get("/inventory/download")
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    assert r.text == "dmc,quantity\n310,3\nblanc,\n"
