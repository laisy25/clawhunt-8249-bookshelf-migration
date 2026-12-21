"""用仓库自带的合成业务库（seed）做一次完整迁移与对照，证明“初始 workspace 的业务数据”可用。"""
from __future__ import annotations

import pytest

from support import (
    HIDDEN_PASSWORD,
    SEED_PASSWORD,
    admin_headers,
    catalog_oracle,
    legacy_iso,
    login,
    member_oracle,
    movements_oracle,
    order_detail_oracle,
    pick_subset,
    sales_oracle,
)

pytestmark = pytest.mark.usefixtures("seed_legacy_data")


@pytest.fixture(scope="module")
def server(seed_legacy, server_factory):
    return server_factory(seed_legacy)


def test_seed_books_and_stock_match_legacy(server, seed_legacy_data):
    with server.client() as client:
        resp = client.get("/api/admin/books", headers=admin_headers())
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 24
    for got, raw in zip(items, seed_legacy_data["books"]):
        want = {
            "id": raw["id"],
            "isbn": raw["isbn"],
            "title": raw["title"],
            "author": raw["author"],
            "category": raw["category"],
            "list_price_cents": raw["list_price_cents"],
            "stock": raw["stock"],
            "reserved": raw["reserved"],
            "stock_available": raw["stock"] - raw["reserved"],
            "active": bool(raw["active"]),
            "listed_at": legacy_iso(raw["listed_at"]),
        }
        assert pick_subset(got, want) == want, f"seed book {raw['id']} 不一致"


def test_seed_catalog_matches_oracle(server, seed_legacy_data):
    with server.client() as client:
        for query in ["", "?category=技术", "?q=算法", "?q=Clean", "?sort=price_asc", "?sort=title&page_size=50"]:
            resp = client.get("/api/books" + query)
            assert resp.status_code == 200
            got = resp.json()
            if query.startswith("?category=技术"):
                want = catalog_oracle(seed_legacy_data, category="技术", page_size=50)
            elif query.startswith("?q=算法"):
                want = catalog_oracle(seed_legacy_data, q="算法")
            elif query.startswith("?q=Clean"):
                want = catalog_oracle(seed_legacy_data, q="Clean")
            elif query.startswith("?sort=price_asc"):
                want = catalog_oracle(seed_legacy_data, sort="price_asc")
            elif query.startswith("?sort=title"):
                want = catalog_oracle(seed_legacy_data, sort="title", page_size=50)
            else:
                want = catalog_oracle(seed_legacy_data)
            assert got["total"] == want["total"]
            assert [b["id"] for b in got["items"]] == [b["id"] for b in want["items"]]
            for g, w in zip(got["items"], want["items"]):
                assert pick_subset(g, w) == w


def test_seed_orders_and_movements_match_legacy(server, seed_legacy_data):
    for order in seed_legacy_data["orders"]:
        member = next(m for m in seed_legacy_data["members"] if m["id"] == order["member_id"])
        with server.client() as client:
            login(client, member["email"], SEED_PASSWORD)
            resp = client.get(f"/api/orders/{order['id']}")
            assert resp.status_code == 200, f"seed order {order['id']}: {resp.status_code} {resp.text[:200]}"
            want = order_detail_oracle(seed_legacy_data, order["id"])
            assert pick_subset(resp.json(), want) == want, f"seed order {order['id']} 不一致"
    with server.client() as client:
        for book in seed_legacy_data["books"]:
            resp = client.get(f"/api/admin/books/{book['id']}/movements", headers=admin_headers())
            assert resp.status_code == 200
            got = resp.json()["items"]
            want = movements_oracle(seed_legacy_data, book["id"])
            assert len(got) == len(want), f"seed book {book['id']} 流水条数不一致"
            for g, w in zip(got, want):
                assert pick_subset(g, w) == w


def test_seed_members_login_and_points(server, seed_legacy_data):
    for member in seed_legacy_data["members"]:
        with server.client() as client:
            if not member["active"]:
                resp = client.post("/api/auth/login", json={"email": member["email"], "password": SEED_PASSWORD})
                assert resp.status_code == 403
                continue
            login(client, member["email"], SEED_PASSWORD)
            got = client.get("/api/me").json()["member"]
            want = member_oracle(seed_legacy_data, member["id"])
            assert pick_subset(got, want) == want


def test_seed_sales_report_matches_oracle(server, seed_legacy_data):
    with server.client() as client:
        resp = client.get("/api/admin/reports/sales?from=2026-02-20&to=2026-03-09", headers=admin_headers())
    assert resp.status_code == 200
    got = resp.json()
    want = sales_oracle(seed_legacy_data, "2026-02-20", "2026-03-09")
    assert got["rows"] == want["rows"]
    assert got["totals"] == want["totals"]
    rows = {r["date"]: r for r in got["rows"]}
    assert rows["2026-03-01"]["paid_orders"] == 1 and rows["2026-03-01"]["gross_cents"] == 12610
    assert rows["2026-03-02"]["paid_orders"] == 1 and rows["2026-03-02"]["gross_cents"] == 6128
    assert rows["2026-02-25"]["refunds_cents"] == 10735
