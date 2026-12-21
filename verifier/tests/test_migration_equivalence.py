"""数据迁移等价性：隐藏 legacy 数据集 → 新库 → API 与独立 oracle 逐项对照。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pytest

from support import (
    HIDDEN_PASSWORD,
    admin_headers,
    catalog_oracle,
    load_legacy,
    login,
    member_oracle,
    movements_oracle,
    order_detail_oracle,
    pick_subset,
    sales_oracle,
)

pytestmark = pytest.mark.usefixtures("hidden_legacy_data")

TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture(scope="module")
def server(hidden_legacy, server_factory):
    return server_factory(hidden_legacy)


def _member_email(legacy: dict, member_id: int) -> str:
    return next(m["email"] for m in legacy["members"] if m["id"] == member_id)


def _iso(local_str):
    from support import legacy_iso

    return legacy_iso(local_str)


# ---------------------------------------------------------------------------
# 图书 / 库存
# ---------------------------------------------------------------------------
def test_admin_books_match_legacy(server, hidden_legacy_data):
    with server.client() as client:
        resp = client.get("/api/admin/books", headers=admin_headers())
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert [b["id"] for b in items] == [b["id"] for b in hidden_legacy_data["books"]]
    for got, raw in zip(items, hidden_legacy_data["books"]):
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
            "listed_at": _iso(raw["listed_at"]),
        }
        assert pick_subset(got, want) == want, f"book {raw['id']} 不一致：{got}"


def test_public_catalog_after_migration_matches_oracle(server, hidden_legacy_data):
    with server.client() as client:
        resp = client.get("/api/books?page_size=50")
    assert resp.status_code == 200
    got = resp.json()
    want = catalog_oracle(hidden_legacy_data, page_size=50)
    assert got["total"] == want["total"] == 16
    assert [b["id"] for b in got["items"]] == [b["id"] for b in want["items"]]
    for g, w in zip(got["items"], want["items"]):
        assert pick_subset(g, w) == w


def test_inactive_books_hidden_from_public_visible_to_admin(server, hidden_legacy_data):
    with server.client() as client:
        public = client.get("/api/books?page_size=50").json()
        assert 17 not in {b["id"] for b in public["items"]}
        assert 18 not in {b["id"] for b in public["items"]}
        for book_id in (17, 18):
            assert client.get(f"/api/books/{book_id}").status_code == 404
        admin_books = {b["id"]: b for b in client.get("/api/admin/books", headers=admin_headers()).json()["items"]}
        assert admin_books[17]["active"] is False and admin_books[18]["active"] is False


def test_stock_reserved_invariants(server, hidden_legacy_data):
    with server.client() as client:
        books = {b["id"]: b for b in client.get("/api/admin/books", headers=admin_headers()).json()["items"]}
        pending = [o for o in hidden_legacy_data["orders"] if o["status"] == "pending_payment"]
    reserved_expected = {}
    for order in pending:
        for it in hidden_legacy_data["order_items"]:
            if it["order_id"] == order["id"]:
                reserved_expected[it["book_id"]] = reserved_expected.get(it["book_id"], 0) + it["quantity"]
    for book_id, book in books.items():
        assert book["stock_available"] == max(0, book["stock"] - book["reserved"]), f"book {book_id}"
        assert book["reserved"] == reserved_expected.get(book_id, 0), f"book {book_id} reserved 不等于待支付订单预占"
    assert books[12]["stock"] == 0 and books[12]["stock_available"] == 0
    assert books[15]["stock"] == 3 and books[15]["stock_available"] == 3
    assert books[4]["reserved"] == 1 and books[10]["reserved"] == 1


# ---------------------------------------------------------------------------
# 订单
# ---------------------------------------------------------------------------
def test_migrated_orders_list_matches_legacy(server, hidden_legacy_data):
    for member in hidden_legacy_data["members"]:
        if not member["active"]:
            continue
        mine = sorted(
            [o for o in hidden_legacy_data["orders"] if o["member_id"] == member["id"]],
            key=lambda o: (o["created_at"], o["id"]),
            reverse=True,
        )
        with server.client() as client:
            login(client, member["email"], HIDDEN_PASSWORD)
            resp = client.get("/api/orders?page_size=50")
            assert resp.status_code == 200, resp.text[:300]
            data = resp.json()
            assert data["total"] == len(mine), f"{member['email']} 订单数不一致"
            assert [o["id"] for o in data["items"]] == [o["id"] for o in mine]
            for got, raw in zip(data["items"], mine):
                want = {
                    "id": raw["id"],
                    "order_no": raw["order_no"],
                    "status": raw["status"],
                    "total_cents": raw["total_cents"],
                    "item_count": sum(it["quantity"] for it in hidden_legacy_data["order_items"] if it["order_id"] == raw["id"]),
                    "created_at": _iso(raw["created_at"]),
                }
                assert pick_subset(got, want) == want, f"order {raw['id']} summary 不一致"


def test_migrated_order_details_match_legacy(server, hidden_legacy_data):
    by_member: dict[int, list[dict]] = {}
    for order in hidden_legacy_data["orders"]:
        by_member.setdefault(order["member_id"], []).append(order)
    for member_id, orders in by_member.items():
        member = next(m for m in hidden_legacy_data["members"] if m["id"] == member_id)
        with server.client() as client:
            login(client, member["email"], HIDDEN_PASSWORD)
            for order in orders:
                resp = client.get(f"/api/orders/{order['id']}")
                assert resp.status_code == 200, f"order {order['id']}: {resp.status_code} {resp.text[:200]}"
                got = resp.json()
                want = order_detail_oracle(hidden_legacy_data, order["id"])
                assert pick_subset(got, want) == want, f"order {order['id']} 详情不一致：{got}"


def test_order_detail_owner_isolation(server, hidden_legacy_data):
    with server.client() as client:
        login(client, "reader@hidden.test", HIDDEN_PASSWORD)
        # 订单 2 属于 silver@hidden.test
        resp = client.get("/api/orders/2")
        assert resp.status_code == 404 and resp.json()["error"]["code"] == "order_not_found"
        assert client.get("/api/orders/999").status_code == 404
        assert client.get("/api/orders/1").status_code == 200


def test_order_items_keep_snapshot_prices(server, hidden_legacy_data):
    """订单 1 的 book 1 行快照为旧价 1890，而当前书目价为 1970；迁移不得按当前价重算。"""
    with server.client() as client:
        login(client, "reader@hidden.test", HIDDEN_PASSWORD)
        order = client.get("/api/orders/1").json()
        book = client.get("/api/books/1").json()
    assert book["list_price_cents"] == 1970
    line = next(it for it in order["items"] if it["book_id"] == 1)
    assert line["unit_price_cents"] == 1890, "订单行快照被按当前书价重算"
    assert line["line_subtotal_cents"] == 3780
    assert order["subtotal_cents"] == 5770
    assert order["total_cents"] == 6570
    assert order["shipping_cents"] == 800


def test_order_list_pagination(server):
    with server.client() as client:
        login(client, "reader@hidden.test", HIDDEN_PASSWORD)
        page1 = client.get("/api/orders?page=1&page_size=2").json()
        page2 = client.get("/api/orders?page=2&page_size=2").json()
        assert page1["total"] == 3 and page1["pages"] == 2
        assert len(page1["items"]) == 2 and len(page2["items"]) == 1
        assert [o["id"] for o in page1["items"]] == [10, 4]
        assert [o["id"] for o in page2["items"]] == [1]
        bad = client.get("/api/orders?page_size=51")
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "validation_error"


# ---------------------------------------------------------------------------
# 会员
# ---------------------------------------------------------------------------
def test_members_login_and_profile_match_legacy(server, hidden_legacy_data):
    for member in hidden_legacy_data["members"]:
        with server.client() as client:
            if not member["active"]:
                resp = client.post("/api/auth/login", json={"email": member["email"], "password": HIDDEN_PASSWORD})
                assert resp.status_code == 403 and resp.json()["error"]["code"] == "account_disabled"
                continue
            login(client, member["email"].upper(), HIDDEN_PASSWORD)  # 邮箱大小写不敏感
            resp = client.get("/api/me")
            assert resp.status_code == 200
            want = member_oracle(hidden_legacy_data, member["id"])
            assert pick_subset(resp.json()["member"], want) == want, f"member {member['id']} 不一致"
            # 密码必须沿用 legacy 的 PBKDF2 哈希（原密码可登录）
    with server.client() as client:
        bad = client.post("/api/auth/login", json={"email": "reader@hidden.test", "password": "wrong-password"})
        assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_credentials"
        ghost = client.post("/api/auth/login", json={"email": "nobody@hidden.test", "password": HIDDEN_PASSWORD})
        assert ghost.status_code == 401 and ghost.json()["error"]["code"] == "invalid_credentials"


def test_legacy_sessions_and_cart_not_migrated(server):
    with server.client() as client:
        # legacy 会话 token 不应在新系统有效
        client.cookies.set("sid", "deadbeef" * 4)
        assert client.get("/api/me").status_code == 401
    with server.client() as client:
        login(client, "reader@hidden.test", HIDDEN_PASSWORD)
        cart = client.get("/api/cart").json()
        assert cart["items"] == [] and cart["item_count"] == 0, "legacy 购物车不应被迁移"


# ---------------------------------------------------------------------------
# 库存流水
# ---------------------------------------------------------------------------
def test_movements_match_legacy(server, hidden_legacy_data):
    with server.client() as client:
        for book in hidden_legacy_data["books"]:
            resp = client.get(f"/api/admin/books/{book['id']}/movements", headers=admin_headers())
            assert resp.status_code == 200, f"book {book['id']}: {resp.status_code} {resp.text[:200]}"
            items = resp.json()["items"]
            want = movements_oracle(hidden_legacy_data, book["id"])
            assert len(items) == len(want), f"book {book['id']} 流水条数不一致：{len(items)} vs {len(want)}"
            for got, expected in zip(items, want):
                assert pick_subset(got, expected) == expected, f"book {book['id']} 流水不一致：{got} vs {expected}"
            ids = [it["id"] for it in items]
            assert ids == sorted(ids), "流水应按 id 升序"
        missing = client.get("/api/admin/books/999/movements", headers=admin_headers())
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "book_not_found"


# ---------------------------------------------------------------------------
# 销售报表（时区与退款口径）
# ---------------------------------------------------------------------------
def test_sales_report_matches_legacy_oracle(server, hidden_legacy_data):
    with server.client() as client:
        resp = client.get("/api/admin/reports/sales?from=2026-04-01&to=2026-04-12", headers=admin_headers())
    assert resp.status_code == 200, resp.text[:300]
    got = resp.json()
    want = sales_oracle(hidden_legacy_data, "2026-04-01", "2026-04-12")
    assert got["from"] == want["from"] and got["to"] == want["to"]
    assert got["rows"] == want["rows"], "销售报表逐日数据与 oracle 不一致"
    assert got["totals"] == want["totals"]
    rows = {r["date"]: r for r in got["rows"]}
    # 时区边界：订单 3 本地 04-03 00:25 支付（UTC 04-02 16:25），应计入 04-03 而非 04-02；
    # 04-02 只有订单 2（23:55 支付，9975）与订单 13（10:01 支付，11610）。
    assert rows["2026-04-02"]["paid_orders"] == 2
    assert rows["2026-04-02"]["gross_cents"] == 9975 + 11610
    assert rows["2026-04-03"]["paid_orders"] == 2
    assert rows["2026-04-03"]["gross_cents"] == 12220 + 5000
    # 订单 15 本地 04-05 00:10 支付（UTC 04-04 16:10），应计入 04-05
    assert rows["2026-04-04"]["paid_orders"] == 0
    assert rows["2026-04-05"]["paid_orders"] == 1 and rows["2026-04-05"]["gross_cents"] == 3320
    # 退款：订单 2 在 04-05 退 9975；订单 8 在 04-12 退 19700
    assert rows["2026-04-05"]["refunds_cents"] == 9975
    assert rows["2026-04-05"]["net_cents"] == 3320 - 9975
    assert rows["2026-04-12"]["refunds_cents"] == 19700
    # 已支付后取消的订单 12（04-07 15:01 支付，5550）仍计入 gross（与 legacy 一致）
    assert rows["2026-04-07"]["gross_cents"] == 5550
    assert got["totals"]["gross_cents"] == 6570 + 9975 + 12220 + 9895 + 7613 + 19700 + 4790 + 5550 + 11610 + 5000 + 3320
    assert got["totals"]["refunds_cents"] == 9975 + 19700


def test_sales_report_default_range_and_validation(server):
    today = datetime.now(TZ).date()
    with server.client() as client:
        default = client.get("/api/admin/reports/sales", headers=admin_headers())
        assert default.status_code == 200
        data = default.json()
        assert data["to"] == today.isoformat()
        assert data["from"] == (today - timedelta(days=6)).isoformat()
        assert len(data["rows"]) == 7
        assert data["rows"][-1]["date"] == today.isoformat()
        assert data["totals"]["gross_cents"] == 0 and data["totals"]["net_cents"] == 0

        only_from = client.get("/api/admin/reports/sales?from=2026-04-10", headers=admin_headers()).json()
        assert only_from["from"] == "2026-04-10" and only_from["to"] == today.isoformat()
        only_to = client.get("/api/admin/reports/sales?to=2026-04-12", headers=admin_headers()).json()
        assert only_to["to"] == "2026-04-12" and only_to["from"] == "2026-04-06"
        # 04-06..04-12 支付：订单 6/7/8/9/12
        assert only_to["totals"]["gross_cents"] == 9895 + 7613 + 19700 + 4790 + 5550

        for query in ["from=2026-04-12&to=2026-04-01", "from=bad", "to=2026-13-01", "from=2024-01-01&to=2026-04-01"]:
            resp = client.get(f"/api/admin/reports/sales?{query}", headers=admin_headers())
            assert resp.status_code == 422, f"{query} -> {resp.status_code}"
            assert resp.json()["error"]["code"] == "validation_error"


# ---------------------------------------------------------------------------
# 优惠券迁移（只验证校验类，不创建订单；成功路径见 orders_lifecycle）
# ---------------------------------------------------------------------------
def test_migrated_coupons_validation(server, hidden_legacy_data):
    with server.client() as client:
        login(client, "silver@hidden.test", HIDDEN_PASSWORD)
        before_total = client.get("/api/orders?page_size=50").json()["total"]
        from support import DEFAULT_SHIPPING, clear_cart

        clear_cart(client)
        assert client.post("/api/cart/items", json={"book_id": 1, "quantity": 1}).status_code == 200
        assert client.post("/api/cart/items", json={"book_id": 5, "quantity": 1}).status_code == 200
        payload = {"coupon_code": "EXPIRED10", "shipping": DEFAULT_SHIPPING, "note": ""}
        r = client.post("/api/orders", json=payload)
        assert r.status_code == 409 and r.json()["error"]["code"] == "coupon_expired"
        payload["coupon_code"] = "OLD20"
        r = client.post("/api/orders", json=payload)
        assert r.status_code == 409 and r.json()["error"]["code"] == "coupon_invalid"
        payload["coupon_code"] = "NO_SUCH"
        r = client.post("/api/orders", json=payload)
        assert r.status_code == 409 and r.json()["error"]["code"] == "coupon_invalid"
        payload["coupon_code"] = "WELCOME10"
        r = client.post("/api/orders", json=payload)
        assert r.status_code == 409 and r.json()["error"]["code"] == "coupon_min_subtotal"
        details = r.json()["error"]["details"]
        assert details["min_subtotal_cents"] == 5000 and details["subtotal_cents"] == 3761
        # 失败的请求不产生订单，也不清空购物车
        assert client.get("/api/orders?page_size=50").json()["total"] == before_total
        assert client.get("/api/cart").json()["item_count"] == 2
        clear_cart(client)
