"""隐藏 legacy 数据集生成器（verifier 专用，独立于候选代码与 workspace 种子脚本）。

- 自带一份与 legacy 等价的 DDL（不 import 候选的 legacy_app）；
- 固定 seed，逐字节可复现；
- 覆盖：下架书、缺货书、价格并列、标题含 `& < > %`、旧价快照、跨本地日/UTC 日的支付、
  退款与已支付取消、待支付预留、过期券/停用券/封顶券、停用会员、多等级会员。

用法（由测试调用）：build_hidden_fixture.build(path)
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
PASSWORD = "Hidden@2026"
PASSWORD_ITERATIONS = 60000
RESERVATION_TTL_SECONDS = 1800

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  isbn TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  author TEXT NOT NULL,
  category TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  list_price_cents INTEGER NOT NULL CHECK (list_price_cents > 0),
  stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
  reserved INTEGER NOT NULL DEFAULT 0 CHECK (reserved >= 0),
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  listed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  name TEXT NOT NULL,
  tier TEXT NOT NULL DEFAULT 'regular' CHECK (tier IN ('regular', 'silver', 'gold')),
  points INTEGER NOT NULL DEFAULT 0 CHECK (points >= 0),
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS coupons (
  code TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('percent', 'fixed', 'free_shipping')),
  value INTEGER NOT NULL DEFAULT 0,
  min_subtotal_cents INTEGER NOT NULL DEFAULT 0,
  max_discount_cents INTEGER,
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  expires_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  member_id INTEGER NOT NULL REFERENCES members(id),
  csrf_token TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cart_items (
  session_token TEXT NOT NULL REFERENCES sessions(token) ON DELETE CASCADE,
  book_id INTEGER NOT NULL REFERENCES books(id),
  quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 99),
  added_at TEXT NOT NULL,
  PRIMARY KEY (session_token, book_id)
);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_no TEXT NOT NULL UNIQUE,
  member_id INTEGER NOT NULL REFERENCES members(id),
  status TEXT NOT NULL CHECK (status IN ('pending_payment', 'paid', 'shipped', 'completed', 'cancelled', 'refunded')),
  subtotal_cents INTEGER NOT NULL,
  discount_cents INTEGER NOT NULL DEFAULT 0,
  shipping_cents INTEGER NOT NULL DEFAULT 0,
  total_cents INTEGER NOT NULL,
  coupon_code TEXT,
  shipping_name TEXT NOT NULL,
  shipping_phone TEXT NOT NULL,
  shipping_address TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  paid_at TEXT,
  shipped_at TEXT,
  completed_at TEXT,
  cancelled_at TEXT,
  refunded_at TEXT,
  reservation_expires_at TEXT
);
CREATE TABLE IF NOT EXISTS order_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  book_id INTEGER NOT NULL REFERENCES books(id),
  title TEXT NOT NULL,
  unit_price_cents INTEGER NOT NULL,
  quantity INTEGER NOT NULL CHECK (quantity > 0),
  line_subtotal_cents INTEGER NOT NULL,
  line_discount_cents INTEGER NOT NULL,
  line_total_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS inventory_movements (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  book_id INTEGER NOT NULL REFERENCES books(id),
  delta INTEGER NOT NULL,
  reason TEXT NOT NULL CHECK (reason IN ('sale', 'cancel', 'refund', 'adjust')),
  order_id INTEGER,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS idempotency_keys (
  key TEXT NOT NULL,
  member_id INTEGER NOT NULL,
  operation TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  order_id INTEGER,
  created_at TEXT NOT NULL,
  PRIMARY KEY (member_id, operation, key)
);
"""

# (isbn, title, author, category, description, price, initial_stock, active, listed_at)
BOOKS = [
    ("9789000000001", "旧时光书店", "沈知白", "文学", "一间旧书店的四季。", 1970, 10, 1, "2026-03-01 10:00:00"),
    ("9789000000002", "Clean Code 清洁代码", "Robert C. Martin", "技术", "可维护代码的实践。", 3333, 6, 1, "2026-03-02 10:00:00"),
    ("9789000000003", "帝国与海洋", "陆明远", "历史", "一部海洋贸易史。", 9900, 5, 1, "2026-03-03 10:00:00"),
    ("9789000000004", "森林里的小屋", "苏晚晴", "童书", "给孩子的自然故事。", 12900, 4, 1, "2026-03-04 10:00:00"),
    ("9789000000005", "春夜手记", "顾清和", "文学", "短篇随笔集。", 1990, 8, 1, "2026-03-05 10:00:00"),
    ("9789000000006", "算法之美", "Ada Lovelace", "技术", "从直觉到证明。", 5000, 7, 1, "2026-03-06 10:00:00"),
    ("9789000000007", "Rust & <系统> 编程", "张工", "生活", "系统编程入门。", 8900, 9, 1, "2026-03-07 10:00:00"),
    ("9789000000008", "月亮与六便士", "W. Somerset Maugham", "文学", "理想与生活。", 3900, 5, 1, "2026-03-08 10:00:00"),
    ("9789000000009", "丝绸之路", "何予安", "历史", "东西方交流史。", 5600, 6, 1, "2026-03-09 10:00:00"),
    ("9789000000010", "数据密集型应用", "Martin Kleppmann", "技术", "分布式系统设计。", 4500, 3, 1, "2026-03-10 10:00:00"),
    ("9789000000011", "雨天的信", "江照野", "文学", "书信体小说。", 2800, 11, 1, "2026-03-11 10:00:00"),
    ("9789000000012", "星空下的孩子", "温书言", "童书", "睡前故事集。", 3200, 0, 1, "2026-03-12 10:00:00"),
    ("9789000000013", "日常的诗学", "沈知白", "技术", "生活里的设计。", 1970, 7, 1, "2026-03-13 10:00:00"),
    ("9789000000014", "长河落日", "陆明远", "历史", "边塞与王朝。", 6800, 6, 1, "2026-03-14 10:00:00"),
    ("9789000000015", "远山与灯", "苏晚晴", "文学", "山城故事。", 12900, 3, 1, "2026-03-15 10:00:00"),
    ("9789000000016", "100% 手作生活", "生活编辑部", "生活", "手作与日常。", 4200, 5, 1, "2026-03-16 10:00:00"),
    ("9789000000017", "停售技术手册", "佚名", "技术", "已下架。", 7900, 5, 0, "2026-03-17 10:00:00"),
    ("9789000000018", "下架旧小说", "佚名", "文学", "已下架。", 3600, 7, 0, "2026-03-18 10:00:00"),
]

# (email, name, tier, base_points, active, created_at)
MEMBERS = [
    ("reader@hidden.test", "沈知白", "regular", 50, 1, "2026-02-01 09:00:00"),
    ("silver@hidden.test", "顾清和", "silver", 120, 1, "2026-02-02 09:00:00"),
    ("gold@hidden.test", "陆明远", "gold", 300, 1, "2026-02-03 09:00:00"),
    ("reader2@hidden.test", "苏晚晴", "regular", 10, 1, "2026-02-04 09:00:00"),
    ("silver2@hidden.test", "何予安", "silver", 0, 1, "2026-02-05 09:00:00"),
    ("gold2@hidden.test", "江照野", "gold", 0, 1, "2026-02-06 09:00:00"),
    ("disabled@hidden.test", "停用用户", "regular", 0, 0, "2026-02-07 09:00:00"),
    ("reader3@hidden.test", "温书言", "regular", 0, 1, "2026-02-08 09:00:00"),
]

# (code, kind, value, min_subtotal_cents, max_discount_cents, active, expires_at)
COUPONS = [
    ("WELCOME10", "percent", 10, 5000, 3000, 1, "2099-12-31 23:59:59"),
    ("FREESHIP", "free_shipping", 0, 0, None, 1, None),
    ("MINUS500", "fixed", 500, 3000, None, 1, None),
    ("CAP200", "percent", 50, 0, 200, 1, None),
    ("EXPIRED10", "percent", 10, 0, None, 1, "2020-01-01 00:00:00"),
    ("OLD20", "percent", 20, 0, None, 0, None),
]

# (book_id, delta, note, created_at)
ADJUSTMENTS = [
    (7, 3, "期初盘点", "2026-03-20 09:00:00"),
    (13, -2, "样书出库", "2026-03-21 10:00:00"),
]

# 订单定义：
#   id, member_id, status, created_at, paid_at, shipped_at, completed_at, cancelled_at, refunded_at,
#   coupon_code, items[(book_id, quantity, [snapshot_unit_price])], note
# snapshot_unit_price 省略时取图书当前 list_price_cents；给出时模拟“下单后调价”，订单行保留旧价。
ORDERS = [
    (1, 1, "completed", "2026-04-01 09:00:00", "2026-04-01 09:01:00", "2026-04-02 10:00:00", "2026-04-04 18:00:00", None, None,
     None, [(1, 2, 1890), (5, 1, None)], "旧价快照订单"),
    (2, 2, "refunded", "2026-04-02 23:50:00", "2026-04-02 23:55:00", "2026-04-03 09:00:00", None, None, "2026-04-05 11:00:00",
     "WELCOME10", [(2, 2, None), (6, 1, None)], "退款订单"),
    (3, 3, "paid", "2026-04-03 00:20:00", "2026-04-03 00:25:00", None, None, None, None,
     "CAP200", [(3, 1, None), (8, 1, None)], "跨 UTC 日订单"),
    (4, 1, "pending_payment", "2026-04-04 10:00:00", None, None, None, None, None,
     None, [(4, 1, None)], "待支付（长期有效）"),
    (5, 4, "cancelled", "2026-04-05 08:00:00", None, None, None, "2026-04-05 08:05:00", None,
     None, [(7, 1, None)], "待支付取消"),
    (6, 2, "shipped", "2026-04-06 23:40:00", "2026-04-06 23:45:00", "2026-04-07 09:00:00", None, None, None,
     "MINUS500", [(9, 1, None), (10, 1, None)], "已发货订单"),
    (7, 3, "completed", "2026-04-08 12:00:00", "2026-04-08 12:01:00", "2026-04-09 09:00:00", "2026-04-11 20:00:00", None, None,
     None, [(11, 2, None), (13, 1, None)], "已完成订单"),
    (8, 4, "refunded", "2026-04-09 22:30:00", "2026-04-09 22:35:00", "2026-04-10 08:00:00", None, None, "2026-04-12 09:30:00",
     None, [(14, 1, None), (15, 1, None)], "已退款订单"),
    (9, 5, "paid", "2026-04-10 09:00:00", "2026-04-10 09:05:00", None, None, None, None,
     None, [(16, 1, None)], "已支付订单"),
    (10, 1, "pending_payment", "2026-04-11 09:00:00", None, None, None, None, None,
     None, [(1, 1, None), (2, 1, None)], "待支付（长期有效）"),
    (11, 8, "pending_payment", "2026-04-12 09:00:00", None, None, None, None, None,
     None, [(10, 1, None)], "待支付（长期有效）"),
    (12, 5, "cancelled", "2026-04-07 15:00:00", "2026-04-07 15:01:00", None, None, "2026-04-07 15:30:00", None,
     None, [(6, 1, None)], "已支付后取消"),
    (13, 6, "completed", "2026-04-02 10:00:00", "2026-04-02 10:01:00", "2026-04-03 09:00:00", "2026-04-06 10:00:00", None, None,
     None, [(4, 1, None)], "已完成订单"),
    (14, 8, "paid", "2026-04-03 23:30:00", "2026-04-03 23:35:00", None, None, None, None,
     None, [(16, 1, None)], "本地日 04-03"),
    (15, 6, "paid", "2026-04-04 23:50:00", "2026-04-05 00:10:00", None, None, None, None,
     None, [(11, 1, None)], "跨日支付"),
]

# 购物车/会话/幂等键：迁移时不应被带入新库
LEGACY_SESSIONS = [
    ("deadbeef" * 4, 1, "cafebabe" * 4, "2026-04-12 08:00:00", "2099-01-01 00:00:00"),
]
LEGACY_CART = [("deadbeef" * 4, 5, 2, "2026-04-12 08:05:00")]
LEGACY_IDEMPOTENCY = [
    ("legacy-pay-key", 1, "pay_order", "a" * 64, 1, "2026-04-01 09:01:00"),
]

LONG_FUTURE = "2099-12-31 23:59:59"


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def hash_password(password: str, salt: bytes) -> str:
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS, dklen=32)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def percent_of(amount: int, pct: int) -> int:
    return (amount * pct + 50) // 100


def compute_amounts(tier: str, lines: list[dict], coupon: dict | None) -> dict:
    """独立定价 oracle（与 legacy 规则等价，但实现独立）。"""
    tier_pct = {"regular": 0, "silver": 5, "gold": 10}[tier]
    out_lines = []
    subtotal = 0
    for line in lines:
        line_subtotal = line["unit_price_cents"] * line["quantity"]
        line_discount = percent_of(line_subtotal, tier_pct)
        line_total = line_subtotal - line_discount
        subtotal += line_total
        out_lines.append({**line, "line_subtotal_cents": line_subtotal,
                          "line_discount_cents": line_discount, "line_total_cents": line_total})
    discount = 0
    if coupon is not None:
        if coupon["kind"] == "percent":
            discount = percent_of(subtotal, coupon["value"])
            if coupon["max_discount_cents"] is not None:
                discount = min(discount, coupon["max_discount_cents"])
            discount = max(0, min(discount, subtotal))
        elif coupon["kind"] == "fixed":
            discount = max(0, min(coupon["value"], subtotal))
    if coupon is not None and coupon["kind"] == "free_shipping":
        shipping = 0
    elif subtotal >= 9900:
        shipping = 0
    else:
        shipping = 800
    return {"lines": out_lines, "subtotal_cents": subtotal, "discount_cents": discount,
            "shipping_cents": shipping, "total_cents": subtotal - discount + shipping}


def build(path: str) -> str:
    """生成隐藏 legacy 数据库并返回路径。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)

    for idx, (isbn, title, author, category, desc, price, stock, active, listed_at) in enumerate(BOOKS, start=1):
        conn.execute(
            "INSERT INTO books (id, isbn, title, author, category, description, list_price_cents, stock, reserved, active, listed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (idx, isbn, title, author, category, desc, price, stock, active, listed_at),
        )
    for idx, (email, name, tier, points, active, created_at) in enumerate(MEMBERS, start=1):
        salt = hashlib.sha256(f"hidden-salt-{idx}".encode()).digest()[:16]
        conn.execute(
            "INSERT INTO members (id, email, password_hash, name, tier, points, active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (idx, email, hash_password(PASSWORD, salt), name, tier, points, active, created_at),
        )
    for code, kind, value, min_sub, max_disc, active, expires in COUPONS:
        conn.execute(
            "INSERT INTO coupons (code, kind, value, min_subtotal_cents, max_discount_cents, active, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (code, kind, value, min_sub, max_disc, active, expires),
        )

    books = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM books").fetchall()}
    members = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM members").fetchall()}

    def move_stock(book_id: int, delta: int, reason: str, order_id, note: str, at: str) -> None:
        conn.execute("UPDATE books SET stock = stock + ? WHERE id = ?", (delta, book_id))
        conn.execute(
            "INSERT INTO inventory_movements (book_id, delta, reason, order_id, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (book_id, delta, reason, order_id, note, at),
        )
        books[book_id]["stock"] += delta

    for book_id, delta, note, at in ADJUSTMENTS:
        move_stock(book_id, delta, "adjust", None, note, at)

    for (oid, member_id, status, created_at, paid_at, shipped_at, completed_at, cancelled_at, refunded_at,
         coupon_code, items, note) in ORDERS:
        member = members[member_id]
        lines = []
        for entry in items:
            bid, qty = entry[0], entry[1]
            snapshot = entry[2] if len(entry) > 2 and entry[2] is not None else books[bid]["list_price_cents"]
            lines.append({"book_id": bid, "title": books[bid]["title"], "unit_price_cents": snapshot, "quantity": qty})
        coupon = None
        if coupon_code:
            coupon = dict(conn.execute("SELECT * FROM coupons WHERE code = ?", (coupon_code,)).fetchone())
        amounts = compute_amounts(member["tier"], lines, coupon)
        created = _parse(created_at)
        expires = LONG_FUTURE if status == "pending_payment" else None
        conn.execute(
            "INSERT INTO orders (id, order_no, member_id, status, subtotal_cents, discount_cents, shipping_cents, total_cents, "
            "coupon_code, shipping_name, shipping_phone, shipping_address, note, created_at, paid_at, shipped_at, completed_at, "
            "cancelled_at, refunded_at, reservation_expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                oid, f"SY{oid:06d}", member_id, status, amounts["subtotal_cents"], amounts["discount_cents"],
                amounts["shipping_cents"], amounts["total_cents"], coupon_code,
                f"收货人{member_id}", f"1390000{member_id:04d}", f"测试市隐藏区第 {oid} 号路 {member_id} 号楼 101 室",
                note, created_at, paid_at, shipped_at, completed_at, cancelled_at, refunded_at, expires,
            ),
        )
        for line in amounts["lines"]:
            conn.execute(
                "INSERT INTO order_items (order_id, book_id, title, unit_price_cents, quantity, line_subtotal_cents, "
                "line_discount_cents, line_total_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (oid, line["book_id"], line["title"], line["unit_price_cents"], line["quantity"],
                 line["line_subtotal_cents"], line["line_discount_cents"], line["line_total_cents"]),
            )
        if status == "pending_payment":
            for line in lines:
                conn.execute("UPDATE books SET reserved = reserved + ? WHERE id = ?", (line["quantity"], line["book_id"]))
                books[line["book_id"]]["reserved"] += line["quantity"]
        elif status in ("paid", "shipped", "completed", "refunded"):
            for line in lines:
                move_stock(line["book_id"], -line["quantity"], "sale", oid, "", paid_at)
            gain = amounts["total_cents"] // 100
            conn.execute("UPDATE members SET points = points + ? WHERE id = ?", (gain, member_id))
            members[member_id]["points"] += gain
            if status == "refunded":
                for line in lines:
                    move_stock(line["book_id"], line["quantity"], "refund", oid, "", refunded_at)
                conn.execute("UPDATE members SET points = MAX(0, points - ?) WHERE id = ?", (gain, member_id))
                members[member_id]["points"] = max(0, members[member_id]["points"] - gain)
        elif status == "cancelled":
            if paid_at:
                # 已支付后取消：先售出再回补
                for line in lines:
                    move_stock(line["book_id"], -line["quantity"], "sale", oid, "", paid_at)
                gain = amounts["total_cents"] // 100
                conn.execute("UPDATE members SET points = points + ? WHERE id = ?", (gain, member_id))
                members[member_id]["points"] += gain
                for line in lines:
                    move_stock(line["book_id"], line["quantity"], "cancel", oid, "", cancelled_at)
                conn.execute("UPDATE members SET points = MAX(0, points - ?) WHERE id = ?", (gain, member_id))
                members[member_id]["points"] = max(0, members[member_id]["points"] - gain)

    for token, member_id, csrf, created_at, expires_at in LEGACY_SESSIONS:
        conn.execute(
            "INSERT INTO sessions (token, member_id, csrf_token, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
            (token, member_id, csrf, created_at, expires_at),
        )
    for token, book_id, quantity, added_at in LEGACY_CART:
        conn.execute(
            "INSERT INTO cart_items (session_token, book_id, quantity, added_at) VALUES (?, ?, ?, ?)",
            (token, book_id, quantity, added_at),
        )
    for key, member_id, operation, request_hash, order_id, created_at in LEGACY_IDEMPOTENCY:
        conn.execute(
            "INSERT INTO idempotency_keys (key, member_id, operation, request_hash, order_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (key, member_id, operation, request_hash, order_id, created_at),
        )
    conn.commit()
    conn.close()
    return path


if __name__ == "__main__":  # pragma: no cover
    import sys

    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "hidden-legacy.sqlite")
    print(build(out))
