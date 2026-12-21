"""新订单生命周期：定价、优惠券、下单、幂等、支付、取消、库存与积分联动。"""
from __future__ import annotations

import re

import pytest

from support import (
    ADMIN_TOKEN,
    HIDDEN_PASSWORD,
    DEFAULT_SHIPPING,
    admin_headers,
    add_to_cart,
    clear_cart,
    create_order,
    login,
    pay,
)

pytestmark = pytest.mark.usefixtures("hidden_legacy_data")

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


@pytest.fixture(scope="module")
def server(hidden_legacy, server_factory):
    return server_factory(hidden_legacy)


def _admin_books(client) -> dict:
    return {b["id"]: b for b in client.get("/api/admin/books", headers=admin_headers()).json()["items"]}


def _points(client) -> int:
    return client.get("/api/me").json()["member"]["points"]


def test_pricing_tier_discounts_and_half_up(server):
    # silver：1970×5%=98.5→99；1990×5%=99.5→100（half-up，非银行家舍入）
    with server.client() as client:
        login(client, "silver@hidden.test")
        resp = create_order(client, [(1, 1), (5, 1)], expect=201)
        order = resp.json()
        assert order["items"][0]["unit_price_cents"] == 1970
        assert order["items"][0]["line_discount_cents"] == 99
        assert order["items"][0]["line_total_cents"] == 1871
        assert order["items"][1]["line_discount_cents"] == 100
        assert order["items"][1]["line_total_cents"] == 1890
        assert order["subtotal_cents"] == 3761
        assert order["discount_cents"] == 0
        assert order["shipping_cents"] == 800
        assert order["total_cents"] == 4561
        assert order["order_no"] == f"SY{order['id']:06d}"
        assert order["status"] == "pending_payment"
        assert ISO_RE.match(order["created_at"]) and ISO_RE.match(order["reservation_expires_at"])
        assert order["paid_at"] is None
        # 预留到期 = 创建 + RESERVATION_TTL_SECONDS(1800)
        from datetime import datetime

        created = datetime.strptime(order["created_at"], "%Y-%m-%dT%H:%M:%SZ")
        expires = datetime.strptime(order["reservation_expires_at"], "%Y-%m-%dT%H:%M:%SZ")
        assert (expires - created).total_seconds() == 1800
        client.post(f"/api/orders/{order['id']}/cancel")

    # gold：1970×2=3940 → 10% = 394
    with server.client() as client:
        login(client, "gold@hidden.test")
        order = create_order(client, [(13, 2)], expect=201).json()
        assert order["items"][0]["line_discount_cents"] == 394
        assert order["subtotal_cents"] == 3546
        assert order["shipping_cents"] == 800
        assert order["total_cents"] == 4346
        client.post(f"/api/orders/{order['id']}/cancel")

    # gold 满 9900 免运费：9900×10%=990；3900×10%=390 → 12420
    with server.client() as client:
        login(client, "gold2@hidden.test")
        order = create_order(client, [(3, 1), (8, 1)], expect=201).json()
        assert order["subtotal_cents"] == 12420
        assert order["shipping_cents"] == 0
        assert order["total_cents"] == 12420
        client.post(f"/api/orders/{order['id']}/cancel")


def test_coupon_pricing_and_errors(server):
    with server.client() as client:
        login(client, "silver@hidden.test")

        def attempt(coupon):
            return create_order(client, [(1, 1), (5, 1)], coupon=coupon)

        r = attempt("WELCOME10")
        assert r.status_code == 409 and r.json()["error"]["code"] == "coupon_min_subtotal"
        assert r.json()["error"]["details"] == {"coupon_code": "WELCOME10", "min_subtotal_cents": 5000, "subtotal_cents": 3761}
        r = attempt("EXPIRED10")
        assert r.status_code == 409 and r.json()["error"]["code"] == "coupon_expired"
        r = attempt("OLD20")
        assert r.status_code == 409 and r.json()["error"]["code"] == "coupon_invalid"
        r = attempt("NO_SUCH")
        assert r.status_code == 409 and r.json()["error"]["code"] == "coupon_invalid"

        cap = attempt("CAP200")
        assert cap.status_code == 201, cap.text[:300]
        assert cap.json()["discount_cents"] == 200  # 50% = 1880.5→1881，封顶 200
        assert cap.json()["total_cents"] == 3761 - 200 + 800
        client.post(f"/api/orders/{cap.json()['id']}/cancel")

        fixed = attempt("MINUS500")
        assert fixed.status_code == 201
        assert fixed.json()["discount_cents"] == 500
        assert fixed.json()["total_cents"] == 3761 - 500 + 800
        client.post(f"/api/orders/{fixed.json()['id']}/cancel")

        free = attempt("FREESHIP")
        assert free.status_code == 201
        assert free.json()["discount_cents"] == 0 and free.json()["shipping_cents"] == 0
        assert free.json()["total_cents"] == 3761
        client.post(f"/api/orders/{free.json()['id']}/cancel")

        # 优惠码去空白、转大写
        loose = attempt("  freeship  ")
        assert loose.status_code == 201 and loose.json()["coupon_code"] == "FREESHIP"
        assert loose.json()["shipping_cents"] == 0
        client.post(f"/api/orders/{loose.json()['id']}/cancel")

        # WELCOME10 成功路径：silver 买 9900 + 3900 → 13110，10% = 1311
        welcome = create_order(client, [(3, 1), (8, 1)], coupon="WELCOME10", expect=201).json()
        assert welcome["subtotal_cents"] == 13110
        assert welcome["discount_cents"] == 1311
        assert welcome["shipping_cents"] == 0
        assert welcome["total_cents"] == 11799
        assert welcome["coupon_code"] == "WELCOME10"
        client.post(f"/api/orders/{welcome['id']}/cancel")


def test_create_order_reserves_clears_cart_and_validates(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")  # member 8
        before = _admin_books(client)[5]
        assert before["stock"] == 7 and before["reserved"] == 0
        add_to_cart(client, 5, 2)
        order = client.post(
            "/api/orders",
            json={"coupon_code": None, "shipping": DEFAULT_SHIPPING, "note": "尽快发货"},
        )
        assert order.status_code == 201, order.text[:300]
        order = order.json()
        assert order["note"] == "尽快发货"
        assert order["shipping"] == DEFAULT_SHIPPING
        assert order["items"] == [
            {
                "book_id": 5,
                "title": "春夜手记",
                "unit_price_cents": 1990,
                "quantity": 2,
                "line_subtotal_cents": 3980,
                "line_discount_cents": 0,
                "line_total_cents": 3980,
            }
        ]
        assert order["subtotal_cents"] == 3980 and order["shipping_cents"] == 800 and order["total_cents"] == 4780
        assert client.get("/api/cart").json()["items"] == []
        after = _admin_books(client)[5]
        assert after["stock"] == 7 and after["reserved"] == 2 and after["stock_available"] == 5

        # 参数校验（不依赖购物车）
        cases = [
            ({}, ["shipping"]),
            ({"shipping": {"name": "张三", "phone": "12345", "address": "测试市隐藏区验证路 88 号 3 单元 502 室"}}, ["shipping.phone"]),
            ({"shipping": {"name": "x" * 41, "phone": "13900139000", "address": "测试市隐藏区验证路 88 号 3 单元 502 室"}}, ["shipping.name"]),
            ({"shipping": {"name": "张三", "phone": "13900139000", "address": "太短"}}, ["shipping.address"]),
            ({"shipping": DEFAULT_SHIPPING, "note": "n" * 201}, ["note"]),
            ({"shipping": DEFAULT_SHIPPING, "coupon_code": 123}, ["coupon_code"]),
        ]
        for payload, fields in cases:
            resp = client.post("/api/orders", json=payload)
            assert resp.status_code == 422, f"{payload} -> {resp.status_code}"
            body = resp.json()
            assert body["error"]["code"] == "validation_error"
            assert sorted(body["error"]["details"]["fields"]) == sorted(fields), body
        assert client.post("/api/orders", json=[1, 2]).status_code == 422
        malformed = client.post("/api/orders", content=b"{not-json", headers={"Content-Type": "application/json"})
        assert malformed.status_code == 422 and malformed.json()["error"]["code"] == "validation_error"
        # 空购物车（先清空）
        client.post(f"/api/orders/{order['id']}/cancel")
        clear_cart(client)
        empty = client.post("/api/orders", json={"shipping": DEFAULT_SHIPPING, "note": ""})
        assert empty.status_code == 409 and empty.json()["error"]["code"] == "cart_empty"


def test_create_order_idempotency(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")
        body = {"coupon_code": None, "shipping": DEFAULT_SHIPPING, "note": ""}
        first = create_order(client, [(5, 1)], key="create-key-1")
        assert first.status_code == 201, first.text[:300]
        order = first.json()
        # 同 key 同 body → 200 同一订单（此时购物车为空也应命中重放）
        replay = client.post("/api/orders", json=body, headers={"Idempotency-Key": "create-key-1"})
        assert replay.status_code == 200, replay.text[:300]
        assert replay.json()["id"] == order["id"]
        # 同 key 不同 body → 409
        conflict = client.post(
            "/api/orders",
            json={**body, "note": "换了备注"},
            headers={"Idempotency-Key": "create-key-1"},
        )
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "idempotency_key_reused"
        # 非法 key
        bad = client.post("/api/orders", json=body, headers={"Idempotency-Key": "x" * 65})
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_idempotency_key"
        bad2 = client.post("/api/orders", json=body, headers={"Idempotency-Key": "has space"})
        assert bad2.status_code == 400 and bad2.json()["error"]["code"] == "invalid_idempotency_key"

        # 失败请求不占用 key：先空车失败，再加购重试成功
        clear_cart(client)
        failed = client.post("/api/orders", json=body, headers={"Idempotency-Key": "create-key-2"})
        assert failed.status_code == 409 and failed.json()["error"]["code"] == "cart_empty"
        add_to_cart(client, 5, 1)
        retried = client.post("/api/orders", json=body, headers={"Idempotency-Key": "create-key-2"})
        assert retried.status_code == 201, retried.text[:300]
        assert retried.json()["id"] != order["id"]

        # 不同会员可用同一个 key，互不影响
        with server.client() as other:
            login(other, "reader2@hidden.test")
            clear_cart(other)
            add_to_cart(other, 5, 1)
            resp = other.post("/api/orders", json=body, headers={"Idempotency-Key": "create-key-1"})
            assert resp.status_code == 201, resp.text[:300]
            assert resp.json()["id"] != order["id"]
            other.post(f"/api/orders/{resp.json()['id']}/cancel")

        client.post(f"/api/orders/{order['id']}/cancel")
        client.post(f"/api/orders/{retried.json()['id']}/cancel")


def test_pay_updates_stock_movements_points_and_idempotency(server):
    with server.client() as client:
        login(client, "gold2@hidden.test")  # member 6
        before_points = _points(client)
        before_book = _admin_books(client)[5]
        order = create_order(client, [(5, 1)], expect=201).json()
        assert order["total_cents"] == 2591  # 1990 - 199 + 800
        resp = pay(client, order["id"], "pay-key-1", expect=200)
        paid = resp.json()
        assert paid["status"] == "paid" and ISO_RE.match(paid["paid_at"])
        assert paid["reservation_expires_at"] is not None

        book = _admin_books(client)[5]
        assert book["stock"] == before_book["stock"] - 1
        assert book["reserved"] == before_book["reserved"]
        assert book["stock_available"] == before_book["stock_available"] - 1
        assert _points(client) == before_points + order["total_cents"] // 100
        moves = client.get("/api/admin/books/5/movements", headers=admin_headers()).json()["items"]
        assert moves[-1]["delta"] == -1 and moves[-1]["reason"] == "sale" and moves[-1]["order_id"] == order["id"]

        # 幂等重放：同 key 同 body（空 body）→ 200 且 paid_at 不变
        replay = pay(client, order["id"], "pay-key-1", expect=200)
        assert replay.json()["paid_at"] == paid["paid_at"]
        no_body = client.post(f"/api/orders/{order['id']}/pay", headers={"Idempotency-Key": "pay-key-1"})
        assert no_body.status_code == 200 and no_body.json()["paid_at"] == paid["paid_at"]
        # 同 key 不同 body → 409
        diff_body = pay(client, order["id"], "pay-key-1", body={"payment_method": "mock"})
        assert diff_body.status_code == 409 and diff_body.json()["error"]["code"] == "idempotency_key_reused"
        # 不同 key 再次支付 → 409 invalid_transition
        again = pay(client, order["id"], "pay-key-2")
        assert again.status_code == 409 and again.json()["error"]["code"] == "invalid_transition"
        assert again.json()["error"]["details"]["from_status"] == "paid"
        # 缺 key / 非法 key
        missing = client.post(f"/api/orders/{order['id']}/pay", json={})
        assert missing.status_code == 400 and missing.json()["error"]["code"] == "idempotency_key_required"
        bad_key = client.post(f"/api/orders/{order['id']}/pay", json={}, headers={"Idempotency-Key": "k" * 65})
        assert bad_key.status_code == 400 and bad_key.json()["error"]["code"] == "invalid_idempotency_key"

        # 他人订单 / 不存在订单
        with server.client() as other:
            login(other, "reader@hidden.test")
            other_pay = pay(other, order["id"], "other-key")
            assert other_pay.status_code == 404 and other_pay.json()["error"]["code"] == "order_not_found"
            assert pay(other, 999, "other-key").status_code == 404
        # 已支付订单再取消，恢复库存与积分
        client.post(f"/api/orders/{order['id']}/cancel")


def test_pay_replay_after_ship_returns_current_state(server):
    with server.client() as client:
        login(client, "gold2@hidden.test")
        order = create_order(client, [(5, 1)], expect=201).json()
        paid = pay(client, order["id"], "pay-ship-key", expect=200).json()
        ship = client.post(f"/api/admin/orders/{order['id']}/ship", headers=admin_headers())
        assert ship.status_code == 200 and ship.json()["status"] == "shipped"
        replay = pay(client, order["id"], "pay-ship-key")
        assert replay.status_code == 200
        assert replay.json()["id"] == order["id"] and replay.json()["status"] == "shipped"
        assert replay.json()["paid_at"] == paid["paid_at"]
        # 清理：退款回补库存/积分
        refund = client.post(f"/api/admin/orders/{order['id']}/refund", headers=admin_headers())
        assert refund.status_code == 200 and refund.json()["status"] == "refunded"


def test_cancel_pending_releases_reservation(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")
        before = _admin_books(client)[5]
        order = create_order(client, [(5, 2)], expect=201).json()
        mid = _admin_books(client)[5]
        assert mid["reserved"] == before["reserved"] + 2
        cancelled = client.post(f"/api/orders/{order['id']}/cancel")
        assert cancelled.status_code == 200
        body = cancelled.json()
        assert body["status"] == "cancelled" and ISO_RE.match(body["cancelled_at"])
        after = _admin_books(client)[5]
        assert after["stock"] == before["stock"] and after["reserved"] == before["reserved"]
        again = client.post(f"/api/orders/{order['id']}/cancel")
        assert again.status_code == 409 and again.json()["error"]["code"] == "invalid_transition"
        events = client.get(f"/api/admin/orders/{order['id']}/events", headers=admin_headers()).json()["events"]
        assert [e["type"] for e in events] == ["order_created", "cancelled"]
        assert [e["actor"] for e in events] == ["member", "member"]


def test_cancel_paid_restocks_and_rolls_back_points(server):
    with server.client() as client:
        login(client, "gold2@hidden.test")
        before_points = _points(client)
        before_book = _admin_books(client)[5]
        order = create_order(client, [(5, 1)], expect=201).json()
        pay(client, order["id"], "pay-cancel-key", expect=200)
        assert _points(client) == before_points + order["total_cents"] // 100
        assert _admin_books(client)[5]["stock"] == before_book["stock"] - 1
        cancelled = client.post(f"/api/orders/{order['id']}/cancel")
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
        after = _admin_books(client)[5]
        assert after["stock"] == before_book["stock"] and after["reserved"] == before_book["reserved"]
        assert _points(client) == before_points
        moves = client.get("/api/admin/books/5/movements", headers=admin_headers()).json()["items"]
        assert moves[-1]["delta"] == 1 and moves[-1]["reason"] == "cancel" and moves[-1]["order_id"] == order["id"]
        events = client.get(f"/api/admin/orders/{order['id']}/events", headers=admin_headers()).json()["events"]
        assert [e["type"] for e in events] == ["order_created", "paid", "cancelled"]
        assert events[-1]["from_status"] == "paid" and events[-1]["to_status"] == "cancelled"


def test_order_list_pagination_for_new_orders(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")  # member 8，原有 2 单（11、14），本模块前序用例可能新增
        base = client.get("/api/orders?page_size=50").json()
        base_total = base["total"]
        base_ids = [o["id"] for o in base["items"]]
        assert base_total >= 2 and {14, 11}.issubset(set(base_ids))
        first = create_order(client, [(5, 1)], expect=201).json()
        second = create_order(client, [(6, 1)], expect=201).json()
        total_after = base_total + 2
        page1 = client.get("/api/orders?page=1&page_size=2").json()
        assert page1["total"] == total_after
        assert page1["pages"] == (total_after + 1) // 2
        assert [o["id"] for o in page1["items"]] == [second["id"], first["id"]]
        page2 = client.get("/api/orders?page=2&page_size=2").json()
        assert [o["id"] for o in page2["items"]] == base_ids[:2]
        assert client.get("/api/orders?page=0").status_code == 422
        for oid in (first["id"], second["id"]):
            client.post(f"/api/orders/{oid}/cancel")


def test_insufficient_stock_at_checkout_race(server):
    """加购后库存被他人占用：结算时必须重新校验，失败不落单、不改预留；释放后可重试。"""
    with server.client() as buyer, server.client() as other:
        login(buyer, "reader3@hidden.test")
        login(other, "reader2@hidden.test")
        clear_cart(buyer)
        orders_before = buyer.get("/api/orders?page_size=50").json()["total"]
        assert add_to_cart(buyer, 15, 3).status_code == 200  # book15 可售 3
        other_order = create_order(other, [(15, 1)], expect=201).json()
        resp = buyer.post("/api/orders", json={"shipping": DEFAULT_SHIPPING, "note": ""})
        assert resp.status_code == 409, resp.text[:300]
        body = resp.json()
        assert body["error"]["code"] == "insufficient_stock"
        assert body["error"]["details"]["items"] == [{"book_id": 15, "requested": 3, "available": 2}]
        assert buyer.get("/api/cart").json()["item_count"] == 3, "失败后购物车应保持原样"
        assert buyer.get("/api/orders?page_size=50").json()["total"] == orders_before, "失败不应产生订单"
        books = _admin_books(buyer)
        assert books[15]["reserved"] == 1 and books[15]["stock_available"] == 2

        other.post(f"/api/orders/{other_order['id']}/cancel")
        retry = buyer.post("/api/orders", json={"shipping": DEFAULT_SHIPPING, "note": ""})
        assert retry.status_code == 201, retry.text[:300]
        books = _admin_books(buyer)
        assert books[15]["reserved"] == 3 and books[15]["stock_available"] == 0
        buyer.post(f"/api/orders/{retry.json()['id']}/cancel")


def test_legacy_idempotency_key_not_migrated(server):
    """legacy 的 idempotency_keys 不应迁移：同 key 可用于新支付，且历史订单不会补造事件。"""
    with server.client() as client:
        login(client, "reader@hidden.test")
        before_points = _points(client)
        # 订单 4 是迁移来的待支付订单（预留到 2099）；legacy 里存在 pay_order 记录 key=legacy-pay-key
        resp = pay(client, 4, "legacy-pay-key")
        assert resp.status_code == 200, f"legacy 幂等键被错误迁移/占用：{resp.status_code} {resp.text[:300]}"
        body = resp.json()
        assert body["status"] == "paid" and ISO_RE.match(body["paid_at"])
        assert _points(client) == before_points + 129  # 12900 // 100
        books = _admin_books(client)
        assert books[4]["stock"] == 2 and books[4]["reserved"] == 0
        # 迁移订单无历史事件，仅新增 paid 事件
        events = client.get("/api/admin/orders/4/events", headers=admin_headers()).json()["events"]
        assert [e["type"] for e in events] == ["paid"]
        assert events[0]["actor"] == "member" and events[0]["from_status"] == "pending_payment"
