"""预留过期、并发下单不超卖、并发支付幂等（隔离的独立服务实例）。"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from support import (
    DEFAULT_SHIPPING,
    HIDDEN_PASSWORD,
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
def expiry_server(hidden_legacy, server_factory):
    return server_factory(hidden_legacy, ttl=2)


@pytest.fixture(scope="module")
def concurrency_server(hidden_legacy, server_factory):
    return server_factory(hidden_legacy)


def _books(client) -> dict:
    return {b["id"]: b for b in client.get("/api/admin/books", headers=admin_headers()).json()["items"]}


def _events(client, order_id):
    return client.get(f"/api/admin/orders/{order_id}/events", headers=admin_headers()).json()["events"]


# ---------------------------------------------------------------------------
# 预留过期（RESERVATION_TTL_SECONDS=2）
# ---------------------------------------------------------------------------
def test_pay_after_expiry_auto_cancels(expiry_server):
    with expiry_server.client() as client:
        login(client, "reader@hidden.test")
        before = _books(client)[5]
        order = create_order(client, [(5, 1)], expect=201).json()
        assert _books(client)[5]["reserved"] == before["reserved"] + 1
        time.sleep(2.6)
        resp = pay(client, order["id"], "exp-pay-key")
        assert resp.status_code == 409, resp.text[:300]
        body = resp.json()
        assert body["error"]["code"] == "reservation_expired"
        assert body["error"]["details"]["order_id"] == order["id"]
        detail = client.get(f"/api/orders/{order['id']}").json()
        assert detail["status"] == "cancelled" and ISO_RE.match(detail["cancelled_at"])
        after = _books(client)[5]
        assert after["stock"] == before["stock"] and after["reserved"] == before["reserved"]
        events = _events(client, order["id"])
        assert [e["type"] for e in events] == ["order_created", "cancelled"]
        assert events[-1]["actor"] == "system"
        assert events[-1]["from_status"] == "pending_payment" and events[-1]["to_status"] == "cancelled"
        assert events[-1]["detail"].get("reason") == "reservation_expired"
        # 已取消后再支付 → invalid_transition
        again = pay(client, order["id"], "exp-pay-key-2")
        assert again.status_code == 409 and again.json()["error"]["code"] == "invalid_transition"


def test_admin_expire_endpoint(expiry_server):
    with expiry_server.client() as client:
        login(client, "reader2@hidden.test")
        before = _books(client)[9]
        order = create_order(client, [(9, 2)], expect=201).json()
        assert _books(client)[9]["reserved"] == before["reserved"] + 2
        time.sleep(2.6)
        resp = client.post("/api/admin/maintenance/expire-reservations", headers=admin_headers())
        assert resp.status_code == 200
        body = resp.json()
        assert body["expired_order_ids"] == [order["id"]], body
        assert body["count"] == 1
        again = client.post("/api/admin/maintenance/expire-reservations", headers=admin_headers())
        assert again.json() == {"expired_order_ids": [], "count": 0}, "过期清理必须幂等"
        detail = client.get(f"/api/orders/{order['id']}").json()
        assert detail["status"] == "cancelled"
        after = _books(client)[9]
        assert after["stock"] == before["stock"] and after["reserved"] == before["reserved"]
        events = _events(client, order["id"])
        assert events[-1]["type"] == "cancelled" and events[-1]["actor"] == "system"
        assert events[-1]["detail"].get("reason") == "reservation_expired"


def test_expire_does_not_cancel_fresh_order(expiry_server):
    with expiry_server.client() as client:
        login(client, "reader3@hidden.test")
        order = create_order(client, [(5, 1)], expect=201).json()
        immediate = client.post("/api/admin/maintenance/expire-reservations", headers=admin_headers()).json()
        assert immediate["count"] == 0, "未到期的预留不应被清理"
        assert client.get(f"/api/orders/{order['id']}").json()["status"] == "pending_payment"
        time.sleep(2.6)
        later = client.post("/api/admin/maintenance/expire-reservations", headers=admin_headers()).json()
        assert order["id"] in later["expired_order_ids"]
        assert client.get(f"/api/orders/{order['id']}").json()["status"] == "cancelled"


# ---------------------------------------------------------------------------
# 并发下单：不超卖、不 5xx
# ---------------------------------------------------------------------------
def test_concurrent_checkout_does_not_oversell(concurrency_server):
    emails = [
        "reader@hidden.test", "silver@hidden.test", "gold@hidden.test",
        "reader2@hidden.test", "silver2@hidden.test", "gold2@hidden.test",
    ]
    clients = []
    try:
        for email in emails:
            c = concurrency_server.client()
            login(c, email, HIDDEN_PASSWORD)
            clear_cart(c)
            assert add_to_cart(c, 15, 1).status_code == 200, f"{email} 加购失败"
            clients.append(c)
        with concurrency_server.client() as observer:
            before = _books(observer)[15]
            assert before["stock"] == 3 and before["reserved"] == 0 and before["stock_available"] == 3
            moves_before = observer.get("/api/admin/books/15/movements", headers=admin_headers()).json()["items"]

        barrier = threading.Barrier(len(clients))

        def place(client):
            barrier.wait(timeout=15)
            resp = client.post("/api/orders", json={"shipping": DEFAULT_SHIPPING, "note": "并发下单"})
            return resp.status_code, resp.json() if resp.headers.get("content-type", "").startswith("application/json") else resp.text

        with ThreadPoolExecutor(max_workers=len(clients)) as pool:
            results = list(pool.map(place, clients))

        codes = [code for code, _ in results]
        assert all(code < 500 for code in codes), f"并发下单出现 5xx：{codes}"
        assert codes.count(201) == 3, f"应恰好 3 单成功（库存 3），实际：{codes}"
        assert codes.count(409) == 3, f"其余应为 409，实际：{codes}"
        for code, body in results:
            if code == 409:
                assert body["error"]["code"] == "insufficient_stock"
                assert body["error"]["details"]["items"][0]["book_id"] == 15
                assert body["error"]["details"]["items"][0]["available"] == 0

        with concurrency_server.client() as observer:
            after = _books(observer)[15]
            assert after["stock"] == 3 and after["reserved"] == 3 and after["stock_available"] == 0
            orders = observer.get("/api/admin/orders?status=pending_payment&page_size=50", headers=admin_headers()).json()
            pending_15 = [o for o in orders["items"] if o["id"] > 15]
            assert len(pending_15) == 3, f"应新增 3 张待支付订单，实际 {len(pending_15)}"
            movements = observer.get("/api/admin/books/15/movements", headers=admin_headers()).json()["items"]
            assert len(movements) == len(moves_before), "待支付订单不应产生库存流水"
            assert all(m["reason"] != "sale" for m in movements[len(moves_before):])
    finally:
        for c in clients:
            c.close()


# ---------------------------------------------------------------------------
# 并发支付：同 key 幂等、不同 key 只成功一次
# ---------------------------------------------------------------------------
def test_concurrent_pay_same_key_has_single_effect(concurrency_server):
    with concurrency_server.client() as setup:
        login(setup, "reader3@hidden.test")
        points_before = setup.get("/api/me").json()["member"]["points"]
        order = create_order(setup, [(5, 1)], expect=201).json()
        book_before = _books(setup)[5]
        key = "concurrent-same-key"

    clients = []
    try:
        for _ in range(4):
            c = concurrency_server.client()
            login(c, "reader3@hidden.test")
            clients.append(c)
        barrier = threading.Barrier(len(clients))

        def do_pay(client):
            barrier.wait(timeout=15)
            resp = client.post(f"/api/orders/{order['id']}/pay", json={}, headers={"Idempotency-Key": key})
            return resp.status_code, resp.json() if resp.status_code == 200 else resp.text

        with ThreadPoolExecutor(max_workers=len(clients)) as pool:
            results = list(pool.map(do_pay, clients))
        codes = [code for code, _ in results]
        assert all(code == 200 for code in codes), f"同 key 并发支付应全部 200（幂等重放），实际：{codes} {results}"
        paid_ats = {body["paid_at"] for _, body in results}
        assert len(paid_ats) == 1, f"同一订单 paid_at 应唯一：{paid_ats}"
        assert all(body["status"] == "paid" for _, body in results)

        with concurrency_server.client() as observer:
            login(observer, "reader3@hidden.test")
            book_after = _books(observer)[5]
            assert book_after["stock"] == book_before["stock"] - 1, "库存只应扣减一次"
            assert observer.get("/api/me").json()["member"]["points"] == points_before + order["total_cents"] // 100
            moves = observer.get("/api/admin/books/5/movements", headers=admin_headers()).json()["items"]
            sales = [m for m in moves if m["order_id"] == order["id"] and m["reason"] == "sale"]
            assert len(sales) == 1, f"sale 流水只应有一条：{sales}"
            events = _events(observer, order["id"])
            assert [e["type"] for e in events].count("paid") == 1, "paid 事件只应记录一次"
    finally:
        for c in clients:
            c.close()


def test_concurrent_pay_different_keys_only_one_wins(concurrency_server):
    with concurrency_server.client() as setup:
        login(setup, "reader3@hidden.test")
        points_before = setup.get("/api/me").json()["member"]["points"]
        order = create_order(setup, [(5, 1)], expect=201).json()
        book_before = _books(setup)[5]

    clients = []
    try:
        for _ in range(4):
            c = concurrency_server.client()
            login(c, "reader3@hidden.test")
            clients.append(c)
        barrier = threading.Barrier(len(clients))

        def do_pay(args):
            idx, client = args
            barrier.wait(timeout=15)
            resp = client.post(f"/api/orders/{order['id']}/pay", json={}, headers={"Idempotency-Key": f"diff-key-{idx}"})
            return resp.status_code, resp.json() if resp.headers.get("content-type", "").startswith("application/json") else resp.text

        with ThreadPoolExecutor(max_workers=len(clients)) as pool:
            results = list(pool.map(do_pay, list(enumerate(clients))))
        codes = [code for code, _ in results]
        assert all(code < 500 for code in codes), f"出现 5xx：{codes}"
        assert codes.count(200) == 1, f"不同 key 并发支付只应成功一次，实际：{codes}"
        assert codes.count(409) == 3, f"其余应为 409，实际：{codes}"
        for code, body in results:
            if code == 409:
                assert body["error"]["code"] == "invalid_transition"

        with concurrency_server.client() as observer:
            login(observer, "reader3@hidden.test")
            assert _books(observer)[5]["stock"] == book_before["stock"] - 1
            assert observer.get("/api/me").json()["member"]["points"] == points_before + order["total_cents"] // 100
            moves = observer.get("/api/admin/books/5/movements", headers=admin_headers()).json()["items"]
            sales = [m for m in moves if m["order_id"] == order["id"] and m["reason"] == "sale"]
            assert len(sales) == 1
    finally:
        for c in clients:
            c.close()
