"""性能与并发读检查：目录/订单/管理接口延迟预算 + 并发读不 5xx。"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from support import admin_headers, create_order, login, pay

pytestmark = pytest.mark.usefixtures("hidden_legacy_data")


@pytest.fixture(scope="module")
def server(hidden_legacy, server_factory):
    return server_factory(hidden_legacy)


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    idx = max(0, min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1)))))
    return ordered[idx]


def _timed(client, method: str, path: str, **kwargs):
    t0 = time.perf_counter()
    resp = client.request(method, path, **kwargs)
    elapsed = (time.perf_counter() - t0) * 1000.0
    return resp, elapsed


def test_catalog_latency_budget(server):
    with server.client() as client:
        for _ in range(5):
            assert client.get("/api/books?page_size=12").status_code == 200
        samples = []
        for _ in range(30):
            resp, elapsed = _timed(client, "GET", "/api/books?page_size=12&sort=newest")
            assert resp.status_code == 200
            samples.append(elapsed)
        p95 = _p95(samples)
        assert p95 < 250.0, f"目录接口 P95 延迟 {p95:.1f} ms 超过 250 ms 预算"

        search_samples = []
        for _ in range(20):
            resp, elapsed = _timed(client, "GET", "/api/books?q=%E7%AE%97%E6%B3%95&page_size=12")
            assert resp.status_code == 200
            search_samples.append(elapsed)
        assert _p95(search_samples) < 250.0, "搜索接口 P95 超过 250 ms 预算"


def test_concurrent_reads_are_stable(server):
    with server.client() as client:
        def one(_):
            resp = client.get("/api/books?page_size=12")
            return resp.status_code

        with ThreadPoolExecutor(max_workers=12) as pool:
            codes = list(pool.map(one, range(36)))
        assert all(c == 200 for c in codes), f"并发读出现非 200：{codes}"


def test_order_create_and_pay_latency_budget(server):
    with server.client() as client:
        login(client, "reader3@hidden.test")
        samples = []
        for i in range(5):
            order_resp = create_order(client, [(5, 1)])
            assert order_resp.status_code == 201, order_resp.text[:300]
            order = order_resp.json()
            t0 = time.perf_counter()
            resp = client.post(
                f"/api/orders/{order['id']}/pay", json={}, headers={"Idempotency-Key": f"perf-pay-{i}"}
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            assert resp.status_code == 200, resp.text[:300]
            samples.append(elapsed)
            # 取消已支付订单，恢复库存/积分，避免影响其它用例
            assert client.post(f"/api/orders/{order['id']}/cancel").status_code == 200
        p95 = _p95(samples)
        assert p95 < 800.0, f"支付接口 P95 延迟 {p95:.1f} ms 超过 800 ms 预算"


def test_admin_and_health_latency_budget(server):
    with server.client() as client:
        for _ in range(3):
            assert client.get("/healthz").status_code == 200
        samples = []
        for _ in range(10):
            resp, elapsed = _timed(client, "GET", "/healthz")
            assert resp.status_code == 200
            samples.append(elapsed)
        assert _p95(samples) < 150.0, "healthz P95 超过 150 ms 预算"

        samples = []
        for _ in range(10):
            resp, elapsed = _timed(client, "GET", "/api/admin/books", headers=admin_headers())
            assert resp.status_code == 200
            samples.append(elapsed)
        assert _p95(samples) < 300.0, "管理员图书列表 P95 超过 300 ms 预算"

        samples = []
        for _ in range(10):
            resp, elapsed = _timed(
                client, "GET", "/api/admin/reports/sales?from=2026-04-01&to=2026-04-12", headers=admin_headers()
            )
            assert resp.status_code == 200
            samples.append(elapsed)
        assert _p95(samples) < 300.0, "销售报表 P95 超过 300 ms 预算"
