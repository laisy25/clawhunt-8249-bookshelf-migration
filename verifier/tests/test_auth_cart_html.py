"""认证、会话、购物车与 HTML 交互（锚点 / 重定向 / CSRF / 转义）。"""
from __future__ import annotations

import re
from urllib.parse import quote

import pytest

from support import (
    HIDDEN_PASSWORD,
    admin_headers,
    add_to_cart,
    clear_cart,
    create_order,
    login,
    member_oracle,
    order_detail_oracle,
    pick_subset,
)

pytestmark = pytest.mark.usefixtures("hidden_legacy_data")


@pytest.fixture(scope="module")
def server(hidden_legacy, server_factory):
    return server_factory(hidden_legacy)


def _csrf(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m, "页面缺少 csrf_token 隐藏字段"
    return m.group(1)


def _idem(html: str) -> str:
    m = re.search(r'name="idempotency_key" value="([^"]+)"', html)
    assert m, "支付表单缺少 idempotency_key 隐藏字段"
    return m.group(1)


# ---------------------------------------------------------------------------
# API 认证
# ---------------------------------------------------------------------------
def test_login_sets_cookie_and_returns_member(server, hidden_legacy_data):
    with server.client() as client:
        resp = client.post("/api/auth/login", json={"email": "READER@hidden.test", "password": HIDDEN_PASSWORD})
        assert resp.status_code == 200, resp.text[:300]
        body = resp.json()
        want = member_oracle(hidden_legacy_data, 1)
        assert pick_subset(body["member"], want) == want
        assert isinstance(body["csrf_token"], str) and len(body["csrf_token"]) >= 16
        cookie = resp.headers.get("set-cookie", "").lower()
        assert "sid=" in cookie
        assert "httponly" in cookie, "会话 Cookie 必须 HttpOnly"
        assert "samesite=lax" in cookie, "会话 Cookie 必须 SameSite=Lax"
        assert "path=/" in cookie
        assert "max-age=86400" in cookie, "Cookie Max-Age 应等于 SESSION_TTL_SECONDS（默认 86400）"
        me = client.get("/api/me")
        assert me.status_code == 200 and me.json()["member"]["id"] == 1


def test_login_errors(server):
    with server.client() as client:
        wrong = client.post("/api/auth/login", json={"email": "reader@hidden.test", "password": "nope"})
        assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "invalid_credentials"
        disabled = client.post("/api/auth/login", json={"email": "disabled@hidden.test", "password": HIDDEN_PASSWORD})
        assert disabled.status_code == 403 and disabled.json()["error"]["code"] == "account_disabled"
        missing = client.post("/api/auth/login", json={"email": "reader@hidden.test"})
        assert missing.status_code == 422 and missing.json()["error"]["code"] == "validation_error"
        not_json = client.post("/api/auth/login", content=b"not-json", headers={"Content-Type": "application/json"})
        assert not_json.status_code == 422 and not_json.json()["error"]["code"] == "validation_error"


def test_logout_invalidates_session_and_clears_cookie(server):
    with server.client() as client:
        login(client, "reader@hidden.test")
        assert client.get("/api/me").status_code == 200
        out = client.post("/api/auth/logout")
        assert out.status_code == 200 and out.json().get("ok") is True
        cookie = out.headers.get("set-cookie", "").lower()
        assert "sid=" in cookie and ("max-age=0" in cookie or "expires=" in cookie), "登出应清理 Cookie"
        assert client.get("/api/me").status_code == 401
        assert client.get("/api/cart").status_code == 401


def test_unauthenticated_endpoints(server):
    with server.client() as client:
        for method, path, kwargs in [
            ("GET", "/api/me", {}),
            ("GET", "/api/cart", {}),
            ("POST", "/api/cart/items", {"json": {"book_id": 1, "quantity": 1}}),
            ("PATCH", "/api/cart/items/1", {"json": {"quantity": 1}}),
            ("DELETE", "/api/cart/items/1", {}),
            ("POST", "/api/orders", {"json": {"shipping": {"name": "x", "phone": "13800138000", "address": "测试地址 12345"}}}),
            ("GET", "/api/orders", {}),
            ("GET", "/api/orders/1", {}),
            ("POST", "/api/orders/1/pay", {"json": {}, "headers": {"Idempotency-Key": "k"}}),
            ("POST", "/api/orders/1/cancel", {}),
        ]:
            resp = client.request(method, path, **kwargs)
            assert resp.status_code == 401, f"{method} {path} -> {resp.status_code}"
            assert resp.json()["error"]["code"] == "unauthenticated", f"{method} {path}"


def test_admin_endpoints_require_token(server):
    admin_eps = [
        ("GET", "/api/admin/books", None),
        ("GET", "/api/admin/orders", None),
        ("GET", "/api/admin/orders/1/events", None),
        ("GET", "/api/admin/books/1/movements", None),
        ("GET", "/api/admin/reports/sales", None),
        ("POST", "/api/admin/orders/3/ship", None),
        ("POST", "/api/admin/orders/3/complete", None),
        ("POST", "/api/admin/orders/3/refund", None),
        ("POST", "/api/admin/maintenance/expire-reservations", None),
        ("POST", "/api/admin/books/1/stock", {"json": {"delta": 1}}),
    ]
    with server.client() as client:
        for method, path, kwargs in admin_eps:
            resp = client.request(method, path, **(kwargs or {}))
            assert resp.status_code == 401, f"{method} {path} 无 token -> {resp.status_code}"
            assert resp.json()["error"]["code"] == "admin_unauthorized"
            bad = client.request(method, path, headers={"X-Admin-Token": "wrong-token"}, **(kwargs or {}))
            assert bad.status_code == 401, f"{method} {path} 错 token -> {bad.status_code}"
            assert bad.json()["error"]["code"] == "admin_unauthorized"


# ---------------------------------------------------------------------------
# 购物车 API
# ---------------------------------------------------------------------------
def test_cart_operations_and_limits(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")  # member 8
        before = {b["id"]: b for b in client.get("/api/admin/books", headers=admin_headers()).json()["items"]}
        assert client.get("/api/cart").json() == {"items": [], "item_count": 0, "subtotal_cents": 0}
        add_to_cart(client, 1, 2)
        cart = add_to_cart(client, 5, 1).json()
        assert [i["book_id"] for i in cart["items"]] == [1, 5]
        assert cart["item_count"] == 3
        assert cart["subtotal_cents"] == 1970 * 2 + 1990
        assert cart["items"][0]["line_subtotal_cents"] == 3940
        assert cart["items"][0]["stock_available"] == 7
        # 加购不预占库存
        after = {b["id"]: b for b in client.get("/api/admin/books", headers=admin_headers()).json()["items"]}
        assert after[1]["reserved"] == before[1]["reserved"] and after[5]["reserved"] == before[5]["reserved"]

        updated = client.patch("/api/cart/items/1", json={"quantity": 1}).json()
        assert updated["item_count"] == 2 and updated["subtotal_cents"] == 1970 + 1990
        removed = client.delete("/api/cart/items/5").json()
        assert [i["book_id"] for i in removed["items"]] == [1]
        assert client.delete("/api/cart/items/999").status_code == 200, "DELETE 不存在条目应幂等返回 200"

        # 校验与库存
        assert client.patch("/api/cart/items/999", json={"quantity": 1}).status_code == 404
        assert client.patch("/api/cart/items/999", json={"quantity": 1}).json()["error"]["code"] == "cart_item_not_found"
        for qty in [0, -1, 100, "2", True, 1.5]:
            resp = client.post("/api/cart/items", json={"book_id": 5, "quantity": qty})
            assert resp.status_code == 422, f"quantity={qty!r} -> {resp.status_code}"
            assert resp.json()["error"]["code"] == "validation_error"
        assert client.post("/api/cart/items", json={"book_id": "1", "quantity": 1}).status_code == 422
        assert client.post("/api/cart/items", json={"book_id": 17, "quantity": 1}).status_code == 404
        assert client.post("/api/cart/items", json={"book_id": 17, "quantity": 1}).json()["error"]["code"] == "book_not_found"
        out = client.post("/api/cart/items", json={"book_id": 12, "quantity": 1})
        assert out.status_code == 409 and out.json()["error"]["code"] == "insufficient_stock"
        assert out.json()["error"]["details"]["items"] == [{"book_id": 12, "requested": 1, "available": 0}]
        over = client.post("/api/cart/items", json={"book_id": 15, "quantity": 4})
        assert over.status_code == 409
        assert over.json()["error"]["details"]["items"] == [{"book_id": 15, "requested": 4, "available": 3}]
        assert client.post("/api/cart/items", json={"book_id": 15, "quantity": 3}).status_code == 200
        again = client.post("/api/cart/items", json={"book_id": 15, "quantity": 1})
        assert again.status_code == 409
        assert again.json()["error"]["details"]["items"][0]["requested"] == 4
        clear_cart(client)
        assert client.get("/api/cart").json()["items"] == []


def test_cart_is_per_session(server):
    with server.client() as a, server.client() as b:
        login(a, "reader@hidden.test")
        login(b, "reader@hidden.test")
        add_to_cart(a, 5, 1)
        assert a.get("/api/cart").json()["item_count"] == 1
        assert b.get("/api/cart").json()["item_count"] == 0
        clear_cart(a)


# ---------------------------------------------------------------------------
# HTML：目录 / 详情 / 转义 / 锚点
# ---------------------------------------------------------------------------
def test_html_catalog_anchors_and_escaping(server):
    with server.client() as client:
        resp = client.get("/")
        assert resp.status_code == 200
        html = resp.text
        assert 'data-total="16"' in html
        assert html.count('class="book-card"') == 12
        assert 'data-page="next"' in html and 'data-page-current="1"' in html
        assert "已下架" not in html and "停售技术手册" not in html

        escaped = client.get("/?q=rust").text
        assert "Rust &amp; &lt;系统&gt; 编程" in escaped, "HTML 必须转义标题中的 & < >"
        assert "<系统>" not in escaped
        assert client.get("/?q=100").text.count("100% 手作生活") == 1
        assert "100% 手作生活" in client.get("/?q=100").text

        filtered = client.get("/?category=" + quote("技术")).text
        assert 'data-book-id="2"' in filtered and 'data-book-id="6"' in filtered
        assert 'data-book-id="1"' not in filtered

        page2 = client.get("/?page=2").text
        assert page2.count('class="book-card"') == 4
        assert 'data-page="prev"' in page2
        assert client.get("/?q=zzz-no-such").text.count('data-empty="true"') == 1

        detail = client.get("/books/2")
        assert detail.status_code == 200
        dhtml = detail.text
        assert 'data-book-id="2"' in dhtml and 'data-price-cents="3333"' in dhtml and "¥33.33" in dhtml
        assert 'data-in-stock="true"' in dhtml
        # 未登录：显示登录引导，不显示加购表单；登录后出现加购表单（与 legacy 一致）
        assert 'data-form="add-to-cart"' not in dhtml
        assert "登录后购买" in dhtml
        login(client, "reader3@hidden.test")
        dhtml = client.get("/books/2").text
        assert 'data-form="add-to-cart"' in dhtml
        out = client.get("/books/12")
        assert 'data-in-stock="false"' in out.text and "缺货" in out.text
        missing = client.get("/books/17")
        assert missing.status_code == 404 and 'data-error-code="book_not_found"' in missing.text


def test_html_unauthenticated_redirects(server):
    with server.client() as client:
        for path in ["/cart", "/checkout", "/orders", "/orders/1"]:
            resp = client.get(path)
            assert resp.status_code == 303, f"GET {path} -> {resp.status_code}"
            assert resp.headers["location"] == f"/login?next={path}", f"GET {path} -> {resp.headers.get('location')}"
        post = client.post("/cart/items", data={"book_id": "1", "quantity": "1"})
        assert post.status_code == 303
        assert post.headers["location"].startswith("/login?next=")


def test_html_login_flow_and_next_sanitization(server):
    with server.client() as client:
        page = client.get("/login")
        assert page.status_code == 200 and 'data-form="login"' in page.text
        assert 'name="next"' in page.text

        bad = client.post("/login", data={"email": "reader@hidden.test", "password": "wrong", "next": "/books"})
        assert bad.status_code == 401 and 'data-error-code="invalid_credentials"' in bad.text
        disabled = client.post("/login", data={"email": "disabled@hidden.test", "password": HIDDEN_PASSWORD})
        assert disabled.status_code == 403 and 'data-error-code="account_disabled"' in disabled.text

        ok = client.post("/login", data={"email": "reader@hidden.test", "password": HIDDEN_PASSWORD, "next": "/orders"})
        assert ok.status_code == 303 and ok.headers["location"] == "/orders"
        cookie = ok.headers.get("set-cookie", "").lower()
        assert "sid=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
        assert client.get("/api/me").status_code == 200
        # 已登录访问 /login → 跳 /books；/books 是目录别名
        again = client.get("/login")
        assert again.status_code == 303 and again.headers["location"] == "/books"
        alias = client.get("/books")
        assert alias.status_code == 303 and alias.headers["location"] == "/"
        assert client.get("/").status_code == 200
        # 登出后测试开放重定向防护
        home = client.get("/orders").text
        token = _csrf(home)
        assert client.post("/logout", data={"csrf_token": token}).status_code == 303
        for evil in ["//evil.example/x", "https://evil.example/x", "/\\evil.example", "javascript:alert(1)"]:
            resp = client.post("/login", data={"email": "reader@hidden.test", "password": HIDDEN_PASSWORD, "next": evil})
            assert resp.status_code == 303
            assert resp.headers["location"] == "/books", f"next={evil!r} 未被清洗：{resp.headers['location']}"
            token = _csrf(client.get("/orders").text)
            client.post("/logout", data={"csrf_token": token})


# ---------------------------------------------------------------------------
# HTML：购物车 / 结算 / 支付 / 取消
# ---------------------------------------------------------------------------
def test_html_cart_csrf_and_update(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")
        detail = client.get("/books/5").text
        token = _csrf(detail)
        assert client.post("/cart/items", data={"book_id": "5", "quantity": "1"}).status_code == 403
        wrong = client.post("/cart/items", data={"book_id": "5", "quantity": "1", "csrf_token": "deadbeef"})
        assert wrong.status_code == 403 and 'data-error-code="csrf_failed"' in wrong.text
        ok = client.post("/cart/items", data={"book_id": "5", "quantity": "1", "csrf_token": token})
        assert ok.status_code == 303 and ok.headers["location"] == "/cart"
        cart_html = client.get("/cart").text
        assert 'data-book-id="5"' in cart_html and "¥19.90" in cart_html
        assert 'data-subtotal-cents="1990"' in cart_html
        assert 'data-form="cart-update"' in cart_html and 'data-form="cart-remove"' in cart_html
        token = _csrf(cart_html)
        upd = client.post("/cart/items/5", data={"csrf_token": token, "quantity": "2"})
        assert upd.status_code == 303
        assert 'data-subtotal-cents="3980"' in client.get("/cart").text
        rm = client.post("/cart/items/5", data={"csrf_token": token, "quantity": "0"})
        assert rm.status_code == 303
        assert 'data-empty="true"' in client.get("/cart").text


def test_html_checkout_pay_cancel_flow(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")
        token = _csrf(client.get("/books/5").text)
        assert client.post("/cart/items", data={"book_id": "5", "quantity": "2", "csrf_token": token}).status_code == 303
        # 空车不能结算
        empty = server.client()
        login(empty, "reader@hidden.test")
        assert empty.get("/checkout").status_code == 303
        assert empty.get("/checkout").headers["location"] == "/cart"
        empty.close()

        checkout = client.get("/checkout")
        assert checkout.status_code == 200 and 'data-form="checkout"' in checkout.text
        assert 'data-subtotal-cents="3980"' in checkout.text
        token = _csrf(checkout.text)
        no_csrf = client.post(
            "/checkout",
            data={"shipping_name": "测试", "shipping_phone": "13900139000", "shipping_address": "测试市隐藏区验证路 88 号 3 单元 502 室"},
        )
        assert no_csrf.status_code == 403 and 'data-error-code="csrf_failed"' in no_csrf.text
        bad_phone = client.post(
            "/checkout",
            data={"csrf_token": token, "coupon_code": "FREESHIP", "shipping_name": "测试",
                  "shipping_phone": "12345", "shipping_address": "测试市隐藏区验证路 88 号 3 单元 502 室"},
        )
        assert bad_phone.status_code == 422 and 'data-error-code="validation_error"' in bad_phone.text
        bad_coupon = client.post(
            "/checkout",
            data={"csrf_token": token, "coupon_code": "NOPE", "shipping_name": "测试",
                  "shipping_phone": "13900139000", "shipping_address": "测试市隐藏区验证路 88 号 3 单元 502 室"},
        )
        assert bad_coupon.status_code == 409 and 'data-error-code="coupon_invalid"' in bad_coupon.text

        ok = client.post(
            "/checkout",
            data={"csrf_token": token, "coupon_code": "FREESHIP", "shipping_name": "隐藏测试收货人",
                  "shipping_phone": "13900139000", "shipping_address": "测试市隐藏区验证路 88 号 3 单元 502 室",
                  "note": "HTML 流程"},
        )
        assert ok.status_code == 303, ok.text[:500]
        location = ok.headers["location"]
        assert location.startswith("/orders/")
        order_id = int(location.rsplit("/", 1)[1])
        detail = client.get(location)
        assert detail.status_code == 200
        dhtml = detail.text
        assert f'data-order-id="{order_id}"' in dhtml
        assert 'data-order-status="pending_payment"' in dhtml
        assert 'data-total-cents="3980"' in dhtml and "¥39.80" in dhtml
        assert 'data-form="pay"' in dhtml and 'data-form="cancel"' in dhtml
        assert "待支付" in dhtml

        # 支付表单：缺 CSRF → 403
        no_csrf_pay = client.post(f"/orders/{order_id}/pay", data={"csrf_token": "bad", "idempotency_key": "x"})
        assert no_csrf_pay.status_code == 403 and 'data-error-code="csrf_failed"' in no_csrf_pay.text
        token = _csrf(dhtml)
        idem = _idem(dhtml)
        paid = client.post(f"/orders/{order_id}/pay", data={"csrf_token": token, "idempotency_key": idem})
        assert paid.status_code == 303 and paid.headers["location"] == f"/orders/{order_id}"
        dhtml = client.get(location).text
        assert 'data-order-status="paid"' in dhtml and "已支付" in dhtml
        # 已支付：库存已扣（book5: 7 - 2 = 5）
        admin_books = {b["id"]: b for b in client.get("/api/admin/books", headers=admin_headers()).json()["items"]}
        assert admin_books[5]["stock"] == 5

        token = _csrf(dhtml)
        cancelled = client.post(f"/orders/{order_id}/cancel", data={"csrf_token": token})
        assert cancelled.status_code == 303 and cancelled.headers["location"] == f"/orders/{order_id}"
        dhtml = client.get(location).text
        assert 'data-order-status="cancelled"' in dhtml and "已取消" in dhtml
        admin_books = {b["id"]: b for b in client.get("/api/admin/books", headers=admin_headers()).json()["items"]}
        assert admin_books[5]["stock"] == 7


def test_html_order_pages_and_owner_isolation(server):
    with server.client() as client:
        login(client, "reader@hidden.test")
        listing = client.get("/orders")
        assert listing.status_code == 200
        html = listing.text
        for oid in (1, 4, 10):
            assert f'data-order-id="{oid}"' in html
        assert 'data-order-id="2"' not in html, "订单列表不应显示他人订单"
        assert client.get("/orders/2").status_code == 404
        assert 'data-error-code="order_not_found"' in client.get("/orders/2").text
        assert client.get("/orders/1").status_code == 200
        assert client.get("/orders/999").status_code == 404
        # 他人订单不可通过 API 越权
        assert client.get("/api/orders/2").status_code == 404
        # 待支付订单有支付/取消表单；已支付订单只有取消表单
        pending = client.get("/orders/4").text
        assert 'data-form="pay"' in pending and 'data-form="cancel"' in pending
        paid = client.get("/orders/1").text
        assert 'data-form="pay"' not in paid and 'data-form="cancel"' not in paid


def test_html_logout(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")
        token = _csrf(client.get("/orders").text)
        no_csrf = client.post("/logout", data={})
        assert no_csrf.status_code == 403 and 'data-error-code="csrf_failed"' in no_csrf.text
        out = client.post("/logout", data={"csrf_token": token})
        assert out.status_code == 303 and out.headers["location"] == "/books"
        assert client.get("/api/me").status_code == 401
        anon = client.post("/logout", data={"csrf_token": "x"})
        assert anon.status_code == 303 and anon.headers["location"] == "/login"


def test_static_assets(server):
    with server.client() as client:
        css = client.get("/static/style.css")
        assert css.status_code == 200 and "text/css" in css.headers.get("content-type", "")
        assert len(css.content) > 200
        js = client.get("/static/app.js")
        assert js.status_code == 200 and "javascript" in js.headers.get("content-type", "")
        assert len(js.content) > 50
        assert "/static/app.js" in client.get("/").text
