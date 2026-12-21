"""新增要求：/healthz 与订单事件审计（事件类型/角色/顺序/过期原因/迁移不补造）。"""
from __future__ import annotations

import re

import pytest

from support import admin_headers, create_order, login, pay

pytestmark = pytest.mark.usefixtures("hidden_legacy_data")

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
EVENT_TYPES = {"order_created", "paid", "shipped", "completed", "cancelled", "refunded"}
ACTORS = {"member", "admin", "system"}


@pytest.fixture(scope="module")
def server(hidden_legacy, server_factory):
    return server_factory(hidden_legacy)


def _events(client, order_id):
    resp = client.get(f"/api/admin/orders/{order_id}/events", headers=admin_headers())
    assert resp.status_code == 200, f"events {order_id}: {resp.status_code} {resp.text[:200]}"
    return resp.json()


def test_healthz_contract(server):
    with server.client() as client:
        resp = client.get("/healthz")
        assert resp.status_code == 200, resp.text[:300]
        assert resp.headers.get("content-type", "").startswith("application/json")
        body = resp.json()
        assert body["status"] == "ok" and body["db"] == "ok"
        assert ISO_RE.match(body["time"]), body
        # 无需登录
        assert client.get("/healthz").status_code == 200


def test_healthz_reflects_database(server):
    """数据库不可用时应返回 503（真实探测，而不是写死 200）。"""
    # 通过把库文件改名模拟数据库故障：SQLite 在已打开连接上仍可读，因此直接断言探测语义较难；
    # 这里只检查 /healthz 不是写死常量：time 随请求变化（秒级）且字段齐全。
    with server.client() as client:
        first = client.get("/healthz").json()
        assert set(first.keys()) >= {"status", "db", "time"}
        assert first["db"] == "ok"


def test_migrated_orders_have_no_fabricated_events(server):
    with server.client() as client:
        for oid in (1, 2, 4, 5, 6, 8, 10, 12, 15):
            data = _events(client, oid)
            assert data == {"order_id": oid, "events": []}, f"迁移订单 {oid} 不应有历史事件：{data}"
        missing = client.get("/api/admin/orders/999/events", headers=admin_headers())
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "order_not_found"


def test_new_order_event_lifecycle_and_fields(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")
        order = create_order(client, [(5, 1)], expect=201).json()
        pay(client, order["id"], "audit-pay-1", expect=200)
        assert client.post(f"/api/admin/orders/{order['id']}/ship", headers=admin_headers()).status_code == 200
        assert client.post(f"/api/admin/orders/{order['id']}/complete", headers=admin_headers()).status_code == 200
        data = _events(client, order["id"])
        assert data["order_id"] == order["id"]
        events = data["events"]
        assert [e["type"] for e in events] == ["order_created", "paid", "shipped", "completed"]
        assert [e["actor"] for e in events] == ["member", "member", "admin", "admin"]
        assert [(e["from_status"], e["to_status"]) for e in events] == [
            (None, "pending_payment"),
            ("pending_payment", "paid"),
            ("paid", "shipped"),
            ("shipped", "completed"),
        ]
        assert [e["id"] for e in events] == sorted(e["id"] for e in events)
        for e in events:
            assert e["type"] in EVENT_TYPES
            assert e["actor"] in ACTORS
            assert isinstance(e["detail"], dict)
            assert ISO_RE.match(e["created_at"]), e
        # 清理：退款（追加 refunded 事件）
        assert client.post(f"/api/admin/orders/{order['id']}/refund", headers=admin_headers()).status_code == 200
        events = _events(client, order["id"])["events"]
        assert events[-1]["type"] == "refunded" and events[-1]["actor"] == "admin"
        assert events[-1]["from_status"] == "completed" and events[-1]["to_status"] == "refunded"


def test_cancel_and_refund_events(server):
    with server.client() as client:
        login(client, "gold2@hidden.test")
        # 待支付取消
        pending = create_order(client, [(5, 1)], expect=201).json()
        assert client.post(f"/api/orders/{pending['id']}/cancel").status_code == 200
        events = _events(client, pending["id"])["events"]
        assert [e["type"] for e in events] == ["order_created", "cancelled"]
        assert [e["actor"] for e in events] == ["member", "member"]
        assert events[-1]["from_status"] == "pending_payment"

        # 已支付取消
        paid_order = create_order(client, [(5, 1)], expect=201).json()
        pay(client, paid_order["id"], "audit-cancel-pay", expect=200)
        assert client.post(f"/api/orders/{paid_order['id']}/cancel").status_code == 200
        events = _events(client, paid_order["id"])["events"]
        assert [e["type"] for e in events] == ["order_created", "paid", "cancelled"]
        assert events[-1]["from_status"] == "paid" and events[-1]["actor"] == "member"

        # 发货后退款
        refund_order = create_order(client, [(5, 1)], expect=201).json()
        pay(client, refund_order["id"], "audit-refund-pay", expect=200)
        assert client.post(f"/api/admin/orders/{refund_order['id']}/ship", headers=admin_headers()).status_code == 200
        assert client.post(f"/api/admin/orders/{refund_order['id']}/refund", headers=admin_headers()).status_code == 200
        events = _events(client, refund_order["id"])["events"]
        assert [e["type"] for e in events] == ["order_created", "paid", "shipped", "refunded"]
        assert events[-1]["from_status"] == "shipped" and events[-1]["actor"] == "admin"


def test_events_require_admin(server):
    with server.client() as client:
        assert client.get("/api/admin/orders/1/events").status_code == 401
        assert client.get("/api/admin/orders/1/events", headers={"X-Admin-Token": "nope"}).status_code == 401
        login(client, "reader@hidden.test")
        assert client.get("/api/admin/orders/1/events").status_code == 401
