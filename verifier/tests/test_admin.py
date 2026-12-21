"""管理员接口：库存调整、订单流转、退款、库存流水、事件审计、报表。"""
from __future__ import annotations

import re

import pytest

from support import (
    HIDDEN_PASSWORD,
    admin_headers,
    create_order,
    login,
    pay,
)

pytestmark = pytest.mark.usefixtures("hidden_legacy_data")

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
EVENT_TYPES = {"order_created", "paid", "shipped", "completed", "cancelled", "refunded"}
ACTORS = {"member", "admin", "system"}


@pytest.fixture(scope="module")
def server(hidden_legacy, server_factory):
    return server_factory(hidden_legacy)


def _books(client) -> dict:
    return {b["id"]: b for b in client.get("/api/admin/books", headers=admin_headers()).json()["items"]}


def _events(client, order_id):
    resp = client.get(f"/api/admin/orders/{order_id}/events", headers=admin_headers())
    assert resp.status_code == 200, f"events {order_id}: {resp.status_code} {resp.text[:200]}"
    data = resp.json()
    assert data["order_id"] == order_id
    return data["events"]


def test_admin_orders_listing_and_filters(server, hidden_legacy_data):
    with server.client() as client:
        resp = client.get("/api/admin/orders?page_size=50", headers=admin_headers())
        assert resp.status_code == 200
        data = resp.json()
        expected = sorted(
            hidden_legacy_data["orders"], key=lambda o: (o["created_at"], o["id"]), reverse=True
        )
        assert data["total"] == 15 and data["pages"] == 1
        assert [o["id"] for o in data["items"]] == [o["id"] for o in expected]
        for got, raw in zip(data["items"], expected):
            member = next(m for m in hidden_legacy_data["members"] if m["id"] == raw["member_id"])
            item_count = sum(it["quantity"] for it in hidden_legacy_data["order_items"] if it["order_id"] == raw["id"])
            assert got["order_no"] == raw["order_no"]
            assert got["status"] == raw["status"]
            assert got["total_cents"] == raw["total_cents"]
            assert got["item_count"] == item_count
            assert got["member_email"] == member["email"]
            assert ISO_RE.match(got["created_at"])

        for status in ["paid", "shipped", "completed", "refunded", "cancelled", "pending_payment"]:
            resp = client.get(f"/api/admin/orders?status={status}&page_size=50", headers=admin_headers())
            assert resp.status_code == 200
            body = resp.json()
            want_ids = [o["id"] for o in expected if o["status"] == status]
            assert [o["id"] for o in body["items"]] == want_ids, f"status={status}"
            assert body["total"] == len(want_ids)
        bad = client.get("/api/admin/orders?status=nope", headers=admin_headers())
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "validation_error"

        page = client.get("/api/admin/orders?page=2&page_size=4", headers=admin_headers()).json()
        assert page["total"] == 15 and page["pages"] == 4 and len(page["items"]) == 4
        assert [o["id"] for o in page["items"]] == [o["id"] for o in expected[4:8]]


def test_stock_adjust_and_validation(server):
    with server.client() as client:
        before = _books(client)
        # book5：stock 7, reserved 0
        resp = client.post("/api/admin/books/5/stock", json={"delta": 4, "note": "补货"}, headers=admin_headers())
        assert resp.status_code == 200
        body = resp.json()
        assert body["stock"] == 11 and body["reserved"] == 0 and body["stock_available"] == 11
        moves = client.get("/api/admin/books/5/movements", headers=admin_headers()).json()["items"]
        assert moves[-1]["delta"] == 4 and moves[-1]["reason"] == "adjust" and moves[-1]["note"] == "补货"
        assert moves[-1]["order_id"] is None and ISO_RE.match(moves[-1]["created_at"])

        resp = client.post("/api/admin/books/5/stock", json={"delta": -2}, headers=admin_headers())
        assert resp.status_code == 200 and resp.json()["stock"] == 9
        moves = client.get("/api/admin/books/5/movements", headers=admin_headers()).json()["items"]
        assert moves[-1]["delta"] == -2 and moves[-1]["note"] == ""

        for payload in [{"delta": 0}, {"delta": "3"}, {"delta": True}, {"delta": 10001}, {"delta": -10001}, {}, {"delta": 1, "note": "n" * 201}]:
            r = client.post("/api/admin/books/5/stock", json=payload, headers=admin_headers())
            assert r.status_code == 422, f"{payload} -> {r.status_code}"
            assert r.json()["error"]["code"] == "validation_error"
        assert client.post("/api/admin/books/999/stock", json={"delta": 1}, headers=admin_headers()).status_code == 404
        # book12：stock 0，不能调到负数
        r = client.post("/api/admin/books/12/stock", json={"delta": -1}, headers=admin_headers())
        assert r.status_code == 409 and r.json()["error"]["code"] == "stock_below_reserved"
        # book4：stock 3, reserved 1 → -3 会低于 reserved；-2 合法
        r = client.post("/api/admin/books/4/stock", json={"delta": -3}, headers=admin_headers())
        assert r.status_code == 409 and r.json()["error"]["code"] == "stock_below_reserved"
        assert r.json()["error"]["details"]["reserved"] == 1
        ok = client.post("/api/admin/books/4/stock", json={"delta": -2, "note": "盘亏"}, headers=admin_headers())
        assert ok.status_code == 200
        assert ok.json()["stock"] == 1 and ok.json()["reserved"] == 1 and ok.json()["stock_available"] == 0
        # 恢复库存，避免影响后续用例
        assert client.post("/api/admin/books/4/stock", json={"delta": 2}, headers=admin_headers()).status_code == 200
        assert client.post("/api/admin/books/5/stock", json={"delta": -2}, headers=admin_headers()).status_code == 200
        assert _books(client)[5]["stock"] == before[5]["stock"]


def test_ship_complete_refund_events_and_rollback(server):
    with server.client() as client:
        login(client, "silver@hidden.test")  # member 2，订单 6 shipped，total 9895，积分 218
        assert client.get("/api/me").json()["member"]["points"] == 218
        books_before = _books(client)
        assert _events(client, 6) == [], "迁移订单不应有补造事件"

        complete = client.post("/api/admin/orders/6/complete", headers=admin_headers())
        assert complete.status_code == 200, complete.text[:300]
        body = complete.json()
        assert body["status"] == "completed" and ISO_RE.match(body["completed_at"])
        assert body["member_email"] == "silver@hidden.test" and body["member_id"] == 2
        assert [e["type"] for e in _events(client, 6)] == ["completed"]

        refund = client.post("/api/admin/orders/6/refund", headers=admin_headers())
        assert refund.status_code == 200 and refund.json()["status"] == "refunded"
        assert ISO_RE.match(refund.json()["refunded_at"])
        events = _events(client, 6)
        assert [e["type"] for e in events] == ["completed", "refunded"]
        assert events[-1]["actor"] == "admin" and events[-1]["from_status"] == "completed" and events[-1]["to_status"] == "refunded"
        assert isinstance(events[-1]["detail"], dict) and ISO_RE.match(events[-1]["created_at"])

        books_after = _books(client)
        assert books_after[9]["stock"] == books_before[9]["stock"] + 1
        assert books_after[10]["stock"] == books_before[10]["stock"] + 1
        assert books_after[9]["reserved"] == books_before[9]["reserved"]
        moves9 = client.get("/api/admin/books/9/movements", headers=admin_headers()).json()["items"]
        assert moves9[-1]["delta"] == 1 and moves9[-1]["reason"] == "refund" and moves9[-1]["order_id"] == 6
        assert client.get("/api/me").json()["member"]["points"] == 218 - 98

        # 非法流转
        for path, expected_code in [
            ("/api/admin/orders/6/complete", "invalid_transition"),
            ("/api/admin/orders/6/ship", "invalid_transition"),
            ("/api/admin/orders/6/refund", "invalid_transition"),
            ("/api/admin/orders/3/refund", "invalid_transition"),   # paid 不能直接退款
            ("/api/admin/orders/4/ship", "invalid_transition"),     # pending 不能发货
            ("/api/admin/orders/4/complete", "invalid_transition"),
            ("/api/admin/orders/999/ship", "order_not_found"),
        ]:
            resp = client.post(path, headers=admin_headers())
            assert resp.status_code == 409 if expected_code == "invalid_transition" else 404, f"{path} -> {resp.status_code}"
            assert resp.json()["error"]["code"] == expected_code, f"{path} -> {resp.json()}"
            if expected_code == "invalid_transition":
                assert resp.json()["error"]["details"]["from_status"] in {"paid", "pending_payment", "completed", "refunded"}


def test_ship_paid_order_then_refund(server):
    with server.client() as client:
        login(client, "gold@hidden.test")  # member 3，订单 3 paid，total 12220，积分 498
        books_before = _books(client)
        assert _events(client, 3) == []
        ship = client.post("/api/admin/orders/3/ship", headers=admin_headers())
        assert ship.status_code == 200
        assert ship.json()["status"] == "shipped" and ISO_RE.match(ship.json()["shipped_at"])
        assert [e["type"] for e in _events(client, 3)] == ["shipped"]
        refund = client.post("/api/admin/orders/3/refund", headers=admin_headers())
        assert refund.status_code == 200 and refund.json()["status"] == "refunded"
        assert [e["type"] for e in _events(client, 3)] == ["shipped", "refunded"]
        assert _books(client)[3]["stock"] == books_before[3]["stock"] + 1
        assert _books(client)[8]["stock"] == books_before[8]["stock"] + 1
        assert client.get("/api/me").json()["member"]["points"] == 498 - 122


def test_new_order_events_full_lifecycle(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")  # member 8
        order = create_order(client, [(5, 1)], expect=201).json()
        pay(client, order["id"], "events-pay-key", expect=200)
        assert client.post(f"/api/admin/orders/{order['id']}/ship", headers=admin_headers()).status_code == 200
        assert client.post(f"/api/admin/orders/{order['id']}/complete", headers=admin_headers()).status_code == 200
        events = _events(client, order["id"])
        assert [e["type"] for e in events] == ["order_created", "paid", "shipped", "completed"]
        assert [e["actor"] for e in events] == ["member", "member", "admin", "admin"]
        assert [(e["from_status"], e["to_status"]) for e in events] == [
            (None, "pending_payment"),
            ("pending_payment", "paid"),
            ("paid", "shipped"),
            ("shipped", "completed"),
        ]
        assert [e["id"] for e in events] == sorted(e["id"] for e in events)
        for event in events:
            assert event["type"] in EVENT_TYPES and event["actor"] in ACTORS
            assert isinstance(event["detail"], dict)
            assert ISO_RE.match(event["created_at"])
        # 完成后可退款，追加 refunded 事件并回补
        before = _books(client)[5]["stock"]
        refund = client.post(f"/api/admin/orders/{order['id']}/refund", headers=admin_headers())
        assert refund.status_code == 200
        assert _books(client)[5]["stock"] == before + 1
        events = _events(client, order["id"])
        assert events[-1]["type"] == "refunded" and events[-1]["from_status"] == "completed"


def test_migrated_orders_have_empty_events_and_404(server):
    with server.client() as client:
        # 订单 3、6 在本模块前序用例里已被流转；其余迁移订单仍应无任何事件
        for oid in (1, 2, 4, 5, 8, 10, 11, 12, 13, 14, 15):
            resp = client.get(f"/api/admin/orders/{oid}/events", headers=admin_headers())
            assert resp.status_code == 200
            assert resp.json() == {"order_id": oid, "events": []}, f"订单 {oid} 被补造了历史事件"
        missing = client.get("/api/admin/orders/999/events", headers=admin_headers())
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "order_not_found"


def test_expire_endpoint_noop_for_future_reservations(server):
    with server.client() as client:
        books_before = _books(client)
        resp = client.post("/api/admin/maintenance/expire-reservations", headers=admin_headers())
        assert resp.status_code == 200
        assert resp.json() == {"expired_order_ids": [], "count": 0}
        for oid in (4, 10, 11):
            assert client.get(f"/api/admin/orders/{oid}/events", headers=admin_headers()).json()["events"] == []
        books_after = _books(client)
        assert books_after[4]["reserved"] == books_before[4]["reserved"]
        assert books_after[10]["reserved"] == books_before[10]["reserved"]
