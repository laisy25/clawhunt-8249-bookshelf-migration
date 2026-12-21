"""legacy Flask 应用的回归测试（行为参考）。

运行：cd workspace && python -m pytest tests -q
每个用例用独立的临时数据库（由 legacy_app.seed 生成），不会改动 data/legacy.sqlite。
"""
from __future__ import annotations

import os
import sys
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from legacy_app import create_app  # noqa: E402
from legacy_app.seed import build_database  # noqa: E402

ADMIN_TOKEN = "test-admin-token"
PASSWORD = "Shiye@2026"


@pytest.fixture()
def app(tmp_path, monkeypatch):
    db_file = tmp_path / "legacy.sqlite"
    build_database(str(db_file))
    monkeypatch.setenv("LEGACY_DB_PATH", str(db_file))
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("RESERVATION_TTL_SECONDS", "1800")
    application = create_app()
    application.config.update(TESTING=True)
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


def login(client, email="reader@example.test", password=PASSWORD):
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp


def add_to_cart(client, book_id, quantity=1):
    resp = client.post("/api/cart/items", json={"book_id": book_id, "quantity": quantity})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()


def clear_cart(client):
    cart = client.get("/api/cart").get_json()
    for item in cart.get("items", []):
        client.delete(f"/api/cart/items/{item['book_id']}")


def make_order(client, items, coupon_code=None, key=None, note=""):
    clear_cart(client)
    for book_id, quantity in items:
        add_to_cart(client, book_id, quantity)
    payload = {
        "coupon_code": coupon_code,
        "shipping": {"name": "测试收货人", "phone": "13800138000", "address": "上海市测试路 1 号 101 室"},
        "note": note,
    }
    headers = {"Idempotency-Key": key} if key else {}
    return client.post("/api/orders", json=payload, headers=headers)


def pay(client, order_id, key="pay-key-1"):
    return client.post(f"/api/orders/{order_id}/pay", json={}, headers={"Idempotency-Key": key})


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------
def test_catalog_filters_and_pagination(client):
    resp = client.get("/api/books?page_size=5&page=1")
    data = resp.get_json()
    assert resp.status_code == 200
    assert data["total"] == 22  # 24 本中 2 本下架
    assert data["pages"] == 5
    assert len(data["items"]) == 5
    assert all(item["in_stock"] is not None for item in data["items"])

    tech = client.get("/api/books?category=技术").get_json()
    assert tech["total"] == 4
    assert all(item["category"] == "技术" for item in tech["items"])

    search = client.get("/api/books?q=c%2B%2B").get_json()
    assert [item["id"] for item in search["items"]] == [7]
    assert search["items"][0]["title"] == "C++ & <算法> 入门"

    # 多词：每个词都要命中书名或作者
    multi = client.get("/api/books?q=算法 周明远").get_json()
    assert [item["id"] for item in multi["items"]] == [7]

    asc = client.get("/api/books?sort=price_asc&page_size=50").get_json()["items"]
    prices = [item["list_price_cents"] for item in asc]
    assert prices == sorted(prices)

    # 下架图书不出现
    all_ids = {item["id"] for item in client.get("/api/books?page_size=50").get_json()["items"]}
    assert 22 not in all_ids and 23 not in all_ids


def test_catalog_validation_and_detail(client):
    assert client.get("/api/books?page=0").status_code == 422
    assert client.get("/api/books?sort=bad").status_code == 422
    assert client.get("/api/books?page_size=51").status_code == 422
    assert client.get("/api/books/22").status_code == 404
    detail = client.get("/api/books/7").get_json()
    assert detail["title"] == "C++ & <算法> 入门"
    assert detail["stock_available"] == 14
    assert detail["in_stock"] is True


# ---------------------------------------------------------------------------
# 认证
# ---------------------------------------------------------------------------
def test_login_cookie_and_me(client):
    resp = login(client, "READER@example.test")
    cookie = resp.headers.get("Set-Cookie", "")
    assert "sid=" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert "Path=/" in cookie
    me = client.get("/api/me").get_json()["member"]
    assert me["email"] == "reader@example.test"
    assert me["tier"] == "regular"
    assert me["points"] == 243

    assert client.post("/api/auth/login", json={"email": "reader@example.test", "password": "wrong"}).status_code == 401
    disabled = client.post("/api/auth/login", json={"email": "inactive@example.test", "password": PASSWORD})
    assert disabled.status_code == 403
    assert disabled.get_json()["error"]["code"] == "account_disabled"


def test_logout_invalidates_session(client):
    login(client)
    assert client.get("/api/me").status_code == 200
    out = client.post("/api/auth/logout")
    assert out.status_code == 200
    assert client.get("/api/me").status_code == 401


# ---------------------------------------------------------------------------
# 购物车
# ---------------------------------------------------------------------------
def test_cart_operations(client):
    login(client)
    assert client.get("/api/cart").get_json()["item_count"] == 0
    add_to_cart(client, 1, 2)
    cart = add_to_cart(client, 5, 1)
    assert cart["item_count"] == 3
    assert [i["book_id"] for i in cart["items"]] == [1, 5]
    assert cart["subtotal_cents"] == 5900 * 2 + 3200

    updated = client.patch("/api/cart/items/1", json={"quantity": 1}).get_json()
    assert updated["item_count"] == 2
    assert updated["subtotal_cents"] == 5900 + 3200

    removed = client.delete("/api/cart/items/5").get_json()
    assert [i["book_id"] for i in removed["items"]] == [1]

    # 缺货图书（book 21 库存 0）
    resp = client.post("/api/cart/items", json={"book_id": 21, "quantity": 1})
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "insufficient_stock"
    assert resp.get_json()["error"]["details"]["items"][0]["available"] == 0


def test_cart_requires_login(client):
    assert client.get("/api/cart").status_code == 401
    assert client.post("/api/cart/items", json={"book_id": 1, "quantity": 1}).status_code == 401


# ---------------------------------------------------------------------------
# 定价
# ---------------------------------------------------------------------------
def test_pricing_tier_half_up_and_coupon_cap(client):
    # gold 会员：book 13（1970 分）× 2 → 3940 × 10% = 394；book 12（1980）× 1 → 198
    login(client, "gold@example.test")
    resp = make_order(client, [(12, 1), (13, 2)], coupon_code="WELCOME10")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    order = resp.get_json()
    assert order["subtotal_cents"] == 1782 + 3546  # 5328
    assert order["discount_cents"] == 533  # 5328 × 10% = 532.8 → 533（half-up）
    assert order["shipping_cents"] == 800
    assert order["total_cents"] == 5328 - 533 + 800
    line13 = [it for it in order["items"] if it["book_id"] == 13][0]
    assert line13["line_discount_cents"] == 394

    # silver：1970 分 × 5% = 98.5 → 99（half-up，而非银行家舍入的 98）
    login(client, "silver@example.test")
    resp = make_order(client, [(13, 1)])
    order = resp.get_json()
    assert order["items"][0]["line_discount_cents"] == 99
    assert order["subtotal_cents"] == 1970 - 99
    assert order["shipping_cents"] == 800
    assert order["total_cents"] == 1970 - 99 + 800


def test_coupon_errors_and_free_shipping(client):
    login(client, "reader@example.test")
    bad = make_order(client, [(12, 1)], coupon_code="NOPE")
    assert bad.status_code == 409 and bad.get_json()["error"]["code"] == "coupon_invalid"
    expired = make_order(client, [(12, 1)], coupon_code="EXPIRED10")
    assert expired.status_code == 409 and expired.get_json()["error"]["code"] == "coupon_expired"
    # WELCOME10 门槛 5000；book 12 只有 1980
    low = make_order(client, [(12, 1)], coupon_code="WELCOME10")
    assert low.status_code == 409 and low.get_json()["error"]["code"] == "coupon_min_subtotal"
    assert low.get_json()["error"]["details"]["min_subtotal_cents"] == 5000

    # FREESHIP：小计 1980 < 9900，但免运费
    free = make_order(client, [(12, 1)], coupon_code="FREESHIP")
    assert free.status_code == 201
    assert free.get_json()["shipping_cents"] == 0
    assert free.get_json()["total_cents"] == 1980


# ---------------------------------------------------------------------------
# 下单 / 幂等 / 支付 / 取消
# ---------------------------------------------------------------------------
def test_create_order_reserves_and_clears_cart(client):
    login(client)
    resp = make_order(client, [(1, 1)], key="order-key-1")
    assert resp.status_code == 201
    order = resp.get_json()
    assert order["order_no"] == f"SY{order['id']:06d}"
    assert order["status"] == "pending_payment"
    assert order["reservation_expires_at"] is not None
    assert client.get("/api/cart").get_json()["item_count"] == 0
    book = client.get("/api/books/1").get_json()
    assert book["stock_available"] == 10  # 初始 12 - 种子订单已售 1 - 本次预留 1

    # 同 key 同 body 重放 → 200 且同一订单
    replay = make_order(client, [], key="order-key-1")
    assert replay.status_code == 200
    assert replay.get_json()["id"] == order["id"]

    # 同 key 不同 body → 409
    conflict = client.post(
        "/api/orders",
        json={"shipping": {"name": "别人", "phone": "13900139000", "address": "北京市另一条路 9 号 202 室"}},
        headers={"Idempotency-Key": "order-key-1"},
    )
    assert conflict.status_code == 409
    assert conflict.get_json()["error"]["code"] == "idempotency_key_reused"


def test_pay_order_updates_stock_movements_points_and_idempotency(client):
    login(client)
    order = make_order(client, [(1, 1)]).get_json()
    resp = pay(client, order["id"], key="pay-1")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    paid = resp.get_json()
    assert paid["status"] == "paid" and paid["paid_at"] is not None

    # 幂等重放
    replay = pay(client, order["id"], key="pay-1")
    assert replay.status_code == 200
    assert replay.get_json()["paid_at"] == paid["paid_at"]

    # 同 key 另一订单 → 409
    other = make_order(client, [(5, 1)]).get_json()
    reused = pay(client, other["id"], key="pay-1")
    assert reused.status_code == 409
    assert reused.get_json()["error"]["code"] == "idempotency_key_reused"

    book = client.get("/api/books/1").get_json()
    assert book["stock_available"] == 10  # 初始 12 - 种子订单 1 - 本单已售 1，未预留
    me = client.get("/api/me").get_json()["member"]
    assert me["points"] == 243 + order["total_cents"] // 100

    admin = {"X-Admin-Token": ADMIN_TOKEN}
    moves = client.get("/api/admin/books/1/movements", headers=admin).get_json()["items"]
    assert moves[-1]["delta"] == -1 and moves[-1]["reason"] == "sale" and moves[-1]["order_id"] == order["id"]

    # 重复支付（不同 key）→ 409 invalid_transition
    again = pay(client, order["id"], key="pay-2")
    assert again.status_code == 409 and again.get_json()["error"]["code"] == "invalid_transition"


def test_pay_requires_idempotency_key(client):
    login(client)
    order = make_order(client, [(5, 1)]).get_json()
    missing = client.post(f"/api/orders/{order['id']}/pay", json={})
    assert missing.status_code == 400 and missing.get_json()["error"]["code"] == "idempotency_key_required"
    too_long = client.post(
        f"/api/orders/{order['id']}/pay", json={}, headers={"Idempotency-Key": "x" * 65}
    )
    assert too_long.status_code == 400 and too_long.get_json()["error"]["code"] == "invalid_idempotency_key"


def test_cancel_pending_and_paid_orders(client):
    login(client)
    pending = make_order(client, [(5, 1)]).get_json()
    cancelled = client.post(f"/api/orders/{pending['id']}/cancel").get_json()
    assert cancelled["status"] == "cancelled" and cancelled["cancelled_at"] is not None
    assert client.get("/api/books/5").get_json()["stock_available"] == 8  # 初始 10 - 种子订单已售 2

    paid_order = make_order(client, [(1, 1)]).get_json()
    pay(client, paid_order["id"], key="pay-cancel-1")
    assert client.get("/api/books/1").get_json()["stock_available"] == 10
    after = client.post(f"/api/orders/{paid_order['id']}/cancel").get_json()
    assert after["status"] == "cancelled"
    assert client.get("/api/books/1").get_json()["stock_available"] == 11
    admin = {"X-Admin-Token": ADMIN_TOKEN}
    moves = client.get("/api/admin/books/1/movements", headers=admin).get_json()["items"]
    assert moves[-1]["delta"] == 1 and moves[-1]["reason"] == "cancel"
    # 积分回滚
    assert client.get("/api/me").get_json()["member"]["points"] == 243

    # 已取消订单不能再取消
    again = client.post(f"/api/orders/{paid_order['id']}/cancel")
    assert again.status_code == 409 and again.get_json()["error"]["code"] == "invalid_transition"


def test_expired_reservation_auto_cancels_on_pay(app, client):
    app.config["TESTING"] = True
    # 重新以 TTL=0 启动一个应用：下单即过期
    os.environ["RESERVATION_TTL_SECONDS"] = "0"
    try:
        app2 = create_app()
        c2 = app2.test_client()
        login(c2)
        order = make_order(c2, [(5, 1)]).get_json()
        resp = pay(c2, order["id"], key="pay-expired-1")
        assert resp.status_code == 409
        assert resp.get_json()["error"]["code"] == "reservation_expired"
        detail = c2.get(f"/api/orders/{order['id']}").get_json()
        assert detail["status"] == "cancelled"
        assert c2.get("/api/books/5").get_json()["stock_available"] == 8
    finally:
        os.environ["RESERVATION_TTL_SECONDS"] = "1800"


def test_admin_expire_reservations_endpoint(client):
    admin = {"X-Admin-Token": ADMIN_TOKEN}
    # 种子数据里订单 4、10 的预留已过期
    resp = client.post("/api/admin/maintenance/expire-reservations", headers=admin)
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["expired_order_ids"] == [4, 10]
    assert data["count"] == 2
    again = client.post("/api/admin/maintenance/expire-reservations", headers=admin).get_json()
    assert again["count"] == 0
    assert client.get("/api/books/4").get_json()["stock_available"] == 5


# ---------------------------------------------------------------------------
# 管理员
# ---------------------------------------------------------------------------
def test_admin_auth_and_order_transitions(client):
    assert client.get("/api/admin/books").status_code == 401
    assert client.get("/api/admin/books", headers={"X-Admin-Token": "wrong"}).status_code == 401
    admin = {"X-Admin-Token": ADMIN_TOKEN}

    # 订单 3：paid → shipped → completed
    ship = client.post("/api/admin/orders/3/ship", headers=admin)
    assert ship.status_code == 200 and ship.get_json()["status"] == "shipped"
    assert ship.get_json()["member_email"] == "gold@example.test"
    complete = client.post("/api/admin/orders/3/complete", headers=admin)
    assert complete.status_code == 200 and complete.get_json()["status"] == "completed"
    # 订单 7 为 paid，不能直接退款 → 409
    bad = client.post("/api/admin/orders/7/refund", headers=admin)
    assert bad.status_code == 409 and bad.get_json()["error"]["code"] == "invalid_transition"

    # 订单 6：shipped → refunded，库存回补并记流水
    before = client.get("/api/books/11").get_json()["stock_available"]
    refund = client.post("/api/admin/orders/6/refund", headers=admin)
    assert refund.status_code == 200 and refund.get_json()["status"] == "refunded"
    assert client.get("/api/books/11").get_json()["stock_available"] == before + 1
    moves = client.get("/api/admin/books/11/movements", headers=admin).get_json()["items"]
    assert moves[-1]["reason"] == "refund" and moves[-1]["delta"] == 1

    # 非法流转：待支付订单不能发货
    assert client.post("/api/admin/orders/4/ship", headers=admin).status_code == 409


def test_admin_stock_adjust_and_movements(client):
    admin = {"X-Admin-Token": ADMIN_TOKEN}
    books = client.get("/api/admin/books", headers=admin).get_json()["items"]
    assert len(books) == 24
    assert {b["id"] for b in books if not b["active"]} == {22, 23}

    # book 4：stock 5、reserved 1；-5 会低于 reserved → 409
    below = client.post("/api/admin/books/4/stock", json={"delta": -5, "note": "盘亏"}, headers=admin)
    assert below.status_code == 409 and below.get_json()["error"]["code"] == "stock_below_reserved"
    ok = client.post("/api/admin/books/4/stock", json={"delta": 3, "note": "补货"}, headers=admin)
    assert ok.status_code == 200 and ok.get_json()["stock"] == 8
    moves = client.get("/api/admin/books/4/movements", headers=admin).get_json()["items"]
    assert moves[-1]["delta"] == 3 and moves[-1]["reason"] == "adjust" and moves[-1]["note"] == "补货"
    assert client.post("/api/admin/books/4/stock", json={"delta": 0}, headers=admin).status_code == 422
    assert client.post("/api/admin/books/9999/stock", json={"delta": 1}, headers=admin).status_code == 404


def test_sales_report_by_local_day_and_refunds(client):
    admin = {"X-Admin-Token": ADMIN_TOKEN}
    report = client.get("/api/admin/reports/sales?from=2026-02-20&to=2026-03-09", headers=admin).get_json()
    rows = {row["date"]: row for row in report["rows"]}
    assert len(report["rows"]) == 18  # 2026-02-20 .. 2026-03-09 逐日补零
    # 2026-03-01：订单 6 在 23:45 支付（本地日 03-01）
    assert rows["2026-03-01"]["paid_orders"] == 1
    assert rows["2026-03-01"]["gross_cents"] == 12610
    # 2026-03-02：订单 7 在 00:21 支付（本地日 03-02；UTC 仍是 03-01，不能被算到 03-01）
    assert rows["2026-03-02"]["paid_orders"] == 1
    assert rows["2026-03-02"]["gross_cents"] == 6128
    # 退款：订单 2 在 02-25 退 10735，订单 9 在 03-09 退 3966
    assert rows["2026-02-25"]["refunds_cents"] == 10735
    assert rows["2026-02-25"]["net_cents"] == -10735
    assert rows["2026-03-09"]["refunds_cents"] == 3966
    assert report["totals"]["gross_cents"] == 12300 + 10735 + 10854 + 12610 + 6128 + 12900 + 3966
    assert report["totals"]["refunds_cents"] == 10735 + 3966
    assert client.get("/api/admin/reports/sales?from=2026-03-09&to=2026-03-01", headers=admin).status_code == 422
    assert client.get("/api/admin/reports/sales?from=bad", headers=admin).status_code == 422


# ---------------------------------------------------------------------------
# HTML 页面
# ---------------------------------------------------------------------------
def test_html_flow_login_cart_checkout_pay(client):
    assert client.get("/cart").status_code == 303
    assert client.get("/cart").headers["Location"] == "/login?next=/cart"
    page = client.get("/?q=夜航").get_data(as_text=True)
    assert 'data-book-id="1"' in page and "夜航西飞" in page
    escaped = client.get("/?q=C%2B%2B").get_data(as_text=True)
    assert "C++ &amp; &lt;算法&gt; 入门" in escaped  # 书名被正确转义
    assert "已下架旧书" not in client.get("/?q=已下架").get_data(as_text=True)

    # 登录（表单）→ 303 回 next
    resp = client.post("/login", data={"email": "reader@example.test", "password": PASSWORD, "next": "/cart"})
    assert resp.status_code == 303 and resp.headers["Location"] == "/cart"
    cart_page = client.get("/cart").get_data(as_text=True)
    assert "购物车是空的" in cart_page
    csrf = client.get("/login").headers.get("Location")  # 已登录时 /login 会跳走
    assert csrf == "/books"

    # 从图书详情页拿 csrf 并加购
    detail = client.get("/books/1").get_data(as_text=True)
    token = detail.split('name="csrf_token" value="')[1].split('"')[0]
    resp = client.post("/cart/items", data={"csrf_token": token, "book_id": "1", "quantity": "2"})
    assert resp.status_code == 303 and resp.headers["Location"] == "/cart"
    cart_page = client.get("/cart").get_data(as_text=True)
    assert 'data-book-id="1"' in cart_page and "¥118.00" in cart_page

    # 无 CSRF → 403
    bad = client.post("/cart/items", data={"book_id": "5", "quantity": "1"})
    assert bad.status_code == 403 and 'data-error-code="csrf_failed"' in bad.get_data(as_text=True)

    # 结算 → 303 到订单详情
    checkout = client.get("/checkout").get_data(as_text=True)
    token = checkout.split('name="csrf_token" value="')[1].split('"')[0]
    resp = client.post(
        "/checkout",
        data={
            "csrf_token": token,
            "coupon_code": "FREESHIP",
            "shipping_name": "林小满",
            "shipping_phone": "13800000001",
            "shipping_address": "上海市杨浦区大学路 100 号 3 号楼 502",
            "note": "工作日送达",
        },
    )
    assert resp.status_code == 303, resp.get_data(as_text=True)
    order_url = resp.headers["Location"]
    assert order_url.startswith("/orders/")
    order_id = int(order_url.rsplit("/", 1)[1])
    order_page = client.get(order_url).get_data(as_text=True)
    assert 'data-order-status="pending_payment"' in order_page
    assert "待支付" in order_page
    assert "¥118.00" in order_page

    # 支付（表单）
    token = order_page.split('name="csrf_token" value="')[1].split('"')[0]
    pay_key = order_page.split('name="idempotency_key" value="')[1].split('"')[0]
    resp = client.post(f"/orders/{order_id}/pay", data={"csrf_token": token, "idempotency_key": pay_key})
    assert resp.status_code == 303 and resp.headers["Location"] == f"/orders/{order_id}"
    order_page = client.get(f"/orders/{order_id}").get_data(as_text=True)
    assert 'data-order-status="paid"' in order_page
    assert "已支付" in order_page

    # 他人订单不可见
    other = client.get("/orders/1")
    assert other.status_code == 200  # 订单 1 属于 reader@example.test（当前登录用户）


def test_html_login_next_sanitized_and_errors(client):
    # 开放重定向防护：//evil 与绝对 URL 都回退到 /books
    resp = client.post("/login", data={"email": "reader@example.test", "password": PASSWORD, "next": "//evil.example/x"})
    assert resp.status_code == 303 and resp.headers["Location"] == "/books"
    client.post("/api/auth/logout")
    resp = client.post("/login", data={"email": "reader@example.test", "password": PASSWORD, "next": "/orders"})
    assert resp.headers["Location"] == "/orders"

    # 登录失败 → 401 错误页
    client.post("/api/auth/logout")
    bad = client.post("/login", data={"email": "reader@example.test", "password": "nope", "next": "/books"})
    assert bad.status_code == 401 and 'data-error-code="invalid_credentials"' in bad.get_data(as_text=True)

    # 未登录访问订单详情 → 303 登录
    resp = client.get("/orders/1")
    assert resp.status_code == 303 and resp.headers["Location"] == "/login?next=/orders/1"


def test_html_other_member_order_is_404(client):
    login(client, "silver@example.test")
    resp = client.get("/orders/1")  # 订单 1 属于 reader@example.test
    assert resp.status_code == 404 and 'data-error-code="order_not_found"' in resp.get_data(as_text=True)
    assert client.get("/api/orders/1").status_code == 404


# ---------------------------------------------------------------------------
# 并发：不得超卖
# ---------------------------------------------------------------------------
def test_concurrent_orders_do_not_oversell(app):
    """book 11 库存 3（种子中已售 1，初始 4）：6 个会话并发各买 1 本，只能成功 3 单。"""
    clients = []
    for _ in range(6):
        c = app.test_client()
        login(c, "silver2@example.test")
        add_to_cart(c, 11, 1)
        clients.append(c)

    results = []
    lock = threading.Lock()

    def place(c):
        resp = c.post(
            "/api/orders",
            json={
                "shipping": {"name": "并发测试", "phone": "13800138000", "address": "上海市并发路 6 号 606 室"},
                "note": "",
            },
        )
        with lock:
            results.append(resp.status_code)

    threads = [threading.Thread(target=place, args=(c,)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count(201) == 3, results
    assert results.count(409) == 3, results
    admin = {"X-Admin-Token": ADMIN_TOKEN}
    books = {b["id"]: b for b in client_books(app)}
    assert books[11]["stock"] == 3 and books[11]["reserved"] == 3
    assert books[11]["stock_available"] == 0


def client_books(app):
    c = app.test_client()
    return c.get("/api/admin/books", headers={"X-Admin-Token": ADMIN_TOKEN}).get_json()["items"]
