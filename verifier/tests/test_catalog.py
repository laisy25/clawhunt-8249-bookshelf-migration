"""目录 / 搜索 / 排序 / 分页 / 校验：与独立 oracle 对照（只读）。"""
from __future__ import annotations

import pytest

from support import catalog_oracle, book_detail_oracle, pick_subset

pytestmark = pytest.mark.usefixtures("hidden_legacy_data")


@pytest.fixture(scope="module")
def server(hidden_legacy, server_factory):
    return server_factory(hidden_legacy)


def _get(client, path):
    resp = client.get(path)
    assert resp.status_code == 200, f"GET {path} -> {resp.status_code}: {resp.text[:300]}"
    return resp.json()


def _assert_matches_oracle(actual, expected):
    assert actual["page"] == expected["page"]
    assert actual["page_size"] == expected["page_size"]
    assert actual["total"] == expected["total"]
    assert actual["pages"] == expected["pages"]
    assert len(actual["items"]) == len(expected["items"])
    for got, want in zip(actual["items"], expected["items"]):
        assert pick_subset(got, want) == want, f"条目不一致：{got} vs {want}"


def test_default_catalog_matches_oracle(server, hidden_legacy_data):
    with server.client() as client:
        actual = _get(client, "/api/books")
    expected = catalog_oracle(hidden_legacy_data)
    _assert_matches_oracle(actual, expected)
    assert expected["total"] == 16  # 18 本中 2 本下架
    assert actual["items"][0]["id"] == 16  # newest: 2026-03-16 上架


def test_pagination_matches_oracle(server, hidden_legacy_data):
    with server.client() as client:
        for page, size in [(1, 5), (2, 5), (4, 5), (99, 5), (1, 50), (3, 7)]:
            actual = _get(client, f"/api/books?page={page}&page_size={size}")
            expected = catalog_oracle(hidden_legacy_data, page=page, page_size=size)
            _assert_matches_oracle(actual, expected)
        out_of_range = _get(client, "/api/books?page=99")
        assert out_of_range["items"] == [] and out_of_range["pages"] == 2  # 16 本 / 默认 12 本每页


def test_category_filter_matches_oracle(server, hidden_legacy_data):
    with server.client() as client:
        for category in ["技术", "文学", "历史", "童书", "生活", "不存在"]:
            from urllib.parse import quote

            actual = _get(client, f"/api/books?category={quote(category)}&page_size=50")
            expected = catalog_oracle(hidden_legacy_data, category=category, page_size=50)
            _assert_matches_oracle(actual, expected)
        empty = _get(client, "/api/books?category=%E4%B8%8D%E5%AD%98%E5%9C%A8")
        assert empty["total"] == 0 and empty["pages"] == 0 and empty["items"] == []


def test_search_matches_oracle(server, hidden_legacy_data):
    from urllib.parse import quote

    queries = ["clean", "CLEAN", "martin", "Martin Kleppmann", "算法", "rust 系统", "100%", "100_", "%", "_", "  clean  ", "maugham", "不存在"]
    with server.client() as client:
        for q in queries:
            actual = _get(client, f"/api/books?q={quote(q)}&page_size=50")
            expected = catalog_oracle(hidden_legacy_data, q=q, page_size=50)
            _assert_matches_oracle(actual, expected)
            if q == "100%":
                assert [b["id"] for b in actual["items"]] == [16], "% 应按字面量匹配"
            if q == "100_":
                assert actual["items"] == [], "_ 应按字面量匹配"
            if q == "rust 系统":
                assert [b["id"] for b in actual["items"]] == [7], "多词需全部命中（书名或作者）"


def test_sorting_and_tiebreak_match_oracle(server, hidden_legacy_data):
    with server.client() as client:
        for sort in ["newest", "price_asc", "price_desc", "title"]:
            actual = _get(client, f"/api/books?sort={sort}&page_size=50")
            expected = catalog_oracle(hidden_legacy_data, sort=sort, page_size=50)
            _assert_matches_oracle(actual, expected)
            assert [b["id"] for b in actual["items"]] == [b["id"] for b in expected["items"]]
        asc = [b["id"] for b in _get(client, "/api/books?sort=price_asc&page_size=50")["items"]]
        assert asc.index(1) < asc.index(13), "同价 1970：price_asc 按 id 升序"
        desc = [b["id"] for b in _get(client, "/api/books?sort=price_desc&page_size=50")["items"]]
        assert desc.index(1) < desc.index(13), "同价 1970：price_desc 也按 id 升序"
        title = [b["title"] for b in _get(client, "/api/books?sort=title&page_size=50")["items"]]
        assert title == sorted(title), "title 排序应按 Unicode 码点升序"


def test_book_detail_matches_oracle(server, hidden_legacy_data):
    with server.client() as client:
        for book_id in [1, 2, 7, 12, 15, 16]:
            resp = client.get(f"/api/books/{book_id}")
            assert resp.status_code == 200
            want = book_detail_oracle(hidden_legacy_data, book_id)
            assert pick_subset(resp.json(), want) == want
        # 下架 / 不存在 / 非数字 id
        for path, code in [("/api/books/17", "book_not_found"), ("/api/books/18", "book_not_found"),
                           ("/api/books/999", "book_not_found"), ("/api/books/abc", "not_found")]:
            resp = client.get(path)
            assert resp.status_code == 404, f"{path} -> {resp.status_code}"
            assert resp.json()["error"]["code"] == code, f"{path} -> {resp.json()}"


def test_validation_errors(server):
    with server.client() as client:
        cases = [
            "/api/books?page=0",
            "/api/books?page=-1",
            "/api/books?page=abc",
            "/api/books?page=1.5",
            "/api/books?page_size=0",
            "/api/books?page_size=51",
            "/api/books?page_size=abc",
            "/api/books?sort=popular",
        ]
        for path in cases:
            resp = client.get(path)
            assert resp.status_code == 422, f"{path} -> {resp.status_code}: {resp.text[:200]}"
            body = resp.json()
            assert body["error"]["code"] == "validation_error"
            assert isinstance(body["error"]["message"], str) and body["error"]["message"]
        # 未知路由 / 方法不允许
        r404 = client.get("/api/does-not-exist")
        assert r404.status_code == 404 and r404.json()["error"]["code"] == "not_found"
        r405 = client.put("/api/books")
        assert r405.status_code == 405 and r405.json()["error"]["code"] == "method_not_allowed"
