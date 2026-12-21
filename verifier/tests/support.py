"""verifier 公共设施：候选应用启动、HTTP 客户端、独立 oracle（不 import 候选代码）。"""
from __future__ import annotations

import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

HERE = Path(__file__).resolve().parent          # verifier/tests
VERIFIER = HERE.parent
REPO = VERIFIER.parent
FIXTURES = VERIFIER / "fixtures"

ADMIN_TOKEN = "test-admin-token-8249"
HIDDEN_PASSWORD = "Hidden@2026"
SEED_PASSWORD = "Shiye@2026"
TZ = ZoneInfo("Asia/Shanghai")


def candidate_dir() -> Path:
    env = os.environ.get("CANDIDATE_DIR")
    if env:
        return Path(env).resolve()
    return (REPO / "solution").resolve()


def sqlite_url(path) -> str:
    """Windows 路径统一转 POSIX 斜杠，避免 sqlite:///C:\\... 解析歧义。"""
    return "sqlite:///" + Path(path).resolve().as_posix()


def free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def run_cmd(args, cwd, env, timeout=180):
    return subprocess.run(
        args, cwd=str(cwd), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


class Server:
    """把候选 workspace 的数据库准备好，启动 `uvicorn app.main:app`，提供 HTTP 客户端。"""

    def __init__(self, legacy_db, *, candidate=None, ttl=1800, session_ttl=86400, admin_token=ADMIN_TOKEN):
        self.candidate = Path(candidate or candidate_dir())
        self.legacy_db = str(legacy_db)
        self.tmpdir = tempfile.mkdtemp(prefix="verify-8249-")
        self.db_path = os.path.join(self.tmpdir, "target.sqlite")
        self.env = {
            **os.environ,
            "DATABASE_URL": sqlite_url(self.db_path),
            "ADMIN_TOKEN": admin_token,
            "RESERVATION_TTL_SECONDS": str(ttl),
            "SESSION_TTL_SECONDS": str(session_ttl),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.proc = None
        self.port = None
        self.base_url = None

    # -- 准备数据库 ------------------------------------------------------
    def prepare(self) -> None:
        alembic = run_cmd([sys.executable, "-m", "alembic", "upgrade", "head"], self.candidate, self.env)
        if alembic.returncode != 0:
            raise RuntimeError(
                "alembic upgrade head 失败（候选缺少 Alembic 配置/迁移，或迁移脚本报错）：\n"
                + (alembic.stdout or "")[-1500:] + (alembic.stderr or "")[-2500:]
            )
        migrate = run_cmd(
            [sys.executable, "-m", "app.migrate_legacy", "--source", self.legacy_db],
            self.candidate, self.env,
        )
        if migrate.returncode != 0:
            raise RuntimeError(
                "python -m app.migrate_legacy 失败：\n"
                + (migrate.stdout or "")[-1500:] + (migrate.stderr or "")[-2500:]
            )

    # -- 启动/停止 -------------------------------------------------------
    def start(self) -> "Server":
        self.prepare()
        self.port = free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(self.port), "--log-level", "warning"],
            cwd=str(self.candidate), env=self.env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 45
        last_err: Exception | None = None
        while time.time() < deadline:
            if self.proc.poll() is not None:
                out = self.proc.stdout.read().decode("utf-8", "replace") if self.proc.stdout else ""
                raise RuntimeError(f"uvicorn 启动失败（exit {self.proc.returncode}）：\n{out[-3000:]}")
            try:
                resp = httpx.get(self.base_url + "/healthz", timeout=1.0, trust_env=False)
                if resp.status_code == 200:
                    return self
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            time.sleep(0.2)
        out = ""
        try:
            self.proc.terminate()
            out = self.proc.stdout.read().decode("utf-8", "replace") if self.proc.stdout else ""
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError(f"应用未在 45 秒内通过 /healthz 就绪：{last_err}\n{out[-3000:]}")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except Exception:  # noqa: BLE001
                self.proc.kill()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def client(self, **kwargs) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=20.0, follow_redirects=False, trust_env=False, **kwargs)


# ---------------------------------------------------------------------------
# HTTP 小工具
# ---------------------------------------------------------------------------
def admin_headers() -> dict:
    return {"X-Admin-Token": ADMIN_TOKEN}


def login(client: httpx.Client, email: str, password: str = HIDDEN_PASSWORD, *, expect: int = 200):
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == expect, f"login {email} -> {resp.status_code}: {resp.text[:300]}"
    return resp


def clear_cart(client: httpx.Client) -> None:
    resp = client.get("/api/cart")
    if resp.status_code != 200:
        return
    for item in resp.json().get("items", []):
        client.delete(f"/api/cart/items/{item['book_id']}")


def add_to_cart(client: httpx.Client, book_id: int, quantity: int = 1):
    return client.post("/api/cart/items", json={"book_id": book_id, "quantity": quantity})


DEFAULT_SHIPPING = {
    "name": "隐藏测试收货人",
    "phone": "13900139000",
    "address": "测试市隐藏区验证路 88 号 3 单元 502 室",
}


def create_order(client: httpx.Client, items, *, coupon=None, key=None, shipping=None, note="", expect=None):
    clear_cart(client)
    for book_id, quantity in items:
        resp = add_to_cart(client, book_id, quantity)
        assert resp.status_code == 200, f"加购失败 book={book_id}: {resp.status_code} {resp.text[:200]}"
    payload = {
        "coupon_code": coupon,
        "shipping": shipping or dict(DEFAULT_SHIPPING),
        "note": note,
    }
    headers = {"Idempotency-Key": key} if key else {}
    resp = client.post("/api/orders", json=payload, headers=headers)
    if expect is not None:
        assert resp.status_code == expect, f"下单期望 {expect} 实际 {resp.status_code}: {resp.text[:300]}"
    return resp


def pay(client: httpx.Client, order_id: int, key: str, *, body=None, expect=None):
    resp = client.post(f"/api/orders/{order_id}/pay", json=body if body is not None else {}, headers={"Idempotency-Key": key})
    if expect is not None:
        assert resp.status_code == expect, f"支付期望 {expect} 实际 {resp.status_code}: {resp.text[:300]}"
    return resp


# ---------------------------------------------------------------------------
# 独立 oracle：直接读 legacy SQLite，按 legacy 规则重算期望值（不 import 候选代码）
# ---------------------------------------------------------------------------
def load_legacy(path) -> dict:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        def rows(table: str) -> list[dict]:
            return [dict(r) for r in conn.execute(f"SELECT * FROM {table}").fetchall()]

        return {
            "books": rows("books"),
            "members": rows("members"),
            "coupons": rows("coupons"),
            "orders": rows("orders"),
            "order_items": rows("order_items"),
            "inventory_movements": rows("inventory_movements"),
        }
    finally:
        conn.close()


def legacy_iso(local_str):
    """legacy 本地时间字符串 → UTC ISO（YYYY-MM-DDTHH:MM:SSZ）。"""
    if local_str is None:
        return None
    local = datetime.strptime(local_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
    return local.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")


def legacy_local_date(local_str: str) -> str:
    return local_str[:10]


def catalog_oracle(legacy: dict, *, category: str = "", q: str = "", sort: str = "newest",
                   page: int = 1, page_size: int = 12) -> dict:
    books = [b for b in legacy["books"] if b["active"]]
    if category:
        books = [b for b in books if b["category"] == category]
    tokens = [t.lower() for t in q.split()]
    for tok in tokens:
        books = [b for b in books if tok in b["title"].lower() or tok in b["author"].lower()]
    if sort == "newest":
        books.sort(key=lambda b: (b["listed_at"], b["id"]), reverse=True)
    elif sort == "price_asc":
        books.sort(key=lambda b: (b["list_price_cents"], b["id"]))
    elif sort == "price_desc":
        books.sort(key=lambda b: (-b["list_price_cents"], b["id"]))
    elif sort == "title":
        books.sort(key=lambda b: (b["title"], b["id"]))
    total = len(books)
    pages = (total + page_size - 1) // page_size if total else 0
    chunk = books[(page - 1) * page_size: page * page_size]
    items = [
        {
            "id": b["id"],
            "isbn": b["isbn"],
            "title": b["title"],
            "author": b["author"],
            "category": b["category"],
            "list_price_cents": b["list_price_cents"],
            "stock_available": max(0, b["stock"] - b["reserved"]),
            "in_stock": max(0, b["stock"] - b["reserved"]) > 0,
            "listed_at": legacy_iso(b["listed_at"]),
        }
        for b in chunk
    ]
    return {"items": items, "page": page, "page_size": page_size, "total": total, "pages": pages}


def book_detail_oracle(legacy: dict, book_id: int) -> dict | None:
    book = next((b for b in legacy["books"] if b["id"] == book_id), None)
    if book is None or not book["active"]:
        return None
    available = max(0, book["stock"] - book["reserved"])
    return {
        "id": book["id"],
        "isbn": book["isbn"],
        "title": book["title"],
        "author": book["author"],
        "category": book["category"],
        "description": book["description"],
        "list_price_cents": book["list_price_cents"],
        "stock_available": available,
        "in_stock": available > 0,
        "listed_at": legacy_iso(book["listed_at"]),
    }


def order_detail_oracle(legacy: dict, order_id: int) -> dict:
    order = next(o for o in legacy["orders"] if o["id"] == order_id)
    items = sorted(
        [it for it in legacy["order_items"] if it["order_id"] == order_id],
        key=lambda it: (it["book_id"], it["id"]),
    )
    return {
        "id": order["id"],
        "order_no": order["order_no"],
        "status": order["status"],
        "items": [
            {
                "book_id": it["book_id"],
                "title": it["title"],
                "unit_price_cents": it["unit_price_cents"],
                "quantity": it["quantity"],
                "line_subtotal_cents": it["line_subtotal_cents"],
                "line_discount_cents": it["line_discount_cents"],
                "line_total_cents": it["line_total_cents"],
            }
            for it in items
        ],
        "subtotal_cents": order["subtotal_cents"],
        "discount_cents": order["discount_cents"],
        "shipping_cents": order["shipping_cents"],
        "total_cents": order["total_cents"],
        "coupon_code": order["coupon_code"],
        "shipping": {
            "name": order["shipping_name"],
            "phone": order["shipping_phone"],
            "address": order["shipping_address"],
        },
        "note": order["note"],
        "created_at": legacy_iso(order["created_at"]),
        "paid_at": legacy_iso(order["paid_at"]),
        "shipped_at": legacy_iso(order["shipped_at"]),
        "completed_at": legacy_iso(order["completed_at"]),
        "cancelled_at": legacy_iso(order["cancelled_at"]),
        "refunded_at": legacy_iso(order["refunded_at"]),
        "reservation_expires_at": legacy_iso(order["reservation_expires_at"]),
    }


def member_oracle(legacy: dict, member_id: int) -> dict:
    m = next(x for x in legacy["members"] if x["id"] == member_id)
    return {
        "id": m["id"],
        "email": m["email"],
        "name": m["name"],
        "tier": m["tier"],
        "points": m["points"],
        "created_at": legacy_iso(m["created_at"]),
    }


def movements_oracle(legacy: dict, book_id: int) -> list[dict]:
    rows = sorted([m for m in legacy["inventory_movements"] if m["book_id"] == book_id], key=lambda m: m["id"])
    return [
        {
            "book_id": m["book_id"],
            "delta": m["delta"],
            "reason": m["reason"],
            "order_id": m["order_id"],
            "note": m["note"],
            "created_at": legacy_iso(m["created_at"]),
        }
        for m in rows
    ]


def sales_oracle(legacy: dict, start: str, end: str) -> dict:
    d0 = date.fromisoformat(start)
    d1 = date.fromisoformat(end)
    buckets: dict[str, dict] = {}
    cur = d0
    while cur <= d1:
        buckets[cur.isoformat()] = {"paid_orders": 0, "gross_cents": 0, "refunds_cents": 0}
        cur += timedelta(days=1)
    for o in legacy["orders"]:
        if o["paid_at"]:
            day = legacy_local_date(o["paid_at"])
            if day in buckets:
                buckets[day]["paid_orders"] += 1
                buckets[day]["gross_cents"] += o["total_cents"]
        if o["refunded_at"]:
            day = legacy_local_date(o["refunded_at"])
            if day in buckets:
                buckets[day]["refunds_cents"] += o["total_cents"]
    rows = []
    totals = {"paid_orders": 0, "gross_cents": 0, "refunds_cents": 0, "net_cents": 0}
    for day in sorted(buckets):
        b = buckets[day]
        rows.append({"date": day, **b, "net_cents": b["gross_cents"] - b["refunds_cents"]})
        totals["paid_orders"] += b["paid_orders"]
        totals["gross_cents"] += b["gross_cents"]
        totals["refunds_cents"] += b["refunds_cents"]
    totals["net_cents"] = totals["gross_cents"] - totals["refunds_cents"]
    return {"from": start, "to": end, "rows": rows, "totals": totals}


def pick_subset(actual: dict, expected: dict) -> dict:
    """只比较 expected 里出现的字段（允许候选多返回字段）。"""
    return {k: actual.get(k) for k in expected}
