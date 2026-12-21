"""拾页书店 · 合成种子数据（全部为虚构内容，不含任何真实个人或交易数据）。

用法：
    python scripts/seed_legacy.py --out data/legacy.sqlite
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta

from .auth import hash_password
from .db import SCHEMA, TZ, fmt_local
from .pricing import compute_amounts, percent_of

DEMO_PASSWORD = "Shiye@2026"

# (isbn, title, author, category, description, list_price_cents, initial_stock, active, listed_at)
BOOKS = [
    ("9780000000001", "夜航西飞", "柏瑞尔·马卡姆", "文学", "一位女飞行员在非洲的回忆录。", 5900, 12, 1, "2026-01-05 10:00:00"),
    ("9780000000002", "百年孤独", "加西亚·马尔克斯", "文学", "布恩迪亚家族七代人的传奇。", 6800, 8, 1, "2026-01-08 10:00:00"),
    ("9780000000003", "人类简史", "尤瓦尔·赫拉利", "历史", "从认知革命到科学革命。", 7800, 6, 1, "2026-01-10 10:00:00"),
    ("9780000000004", "小王子", "安托万·德·圣埃克苏佩里", "童书", "献给所有曾经是孩子的大人。", 5200, 5, 1, "2026-01-12 10:00:00"),
    ("9780000000005", "围城", "钱锺书", "文学", "一部关于婚姻与人生的讽刺小说。", 3200, 10, 1, "2026-01-15 10:00:00"),
    ("9780000000006", "万历十五年", "黄仁宇", "历史", "从一个年份看明代政治与人心。", 4200, 7, 1, "2026-01-18 10:00:00"),
    ("9780000000007", "C++ & <算法> 入门", "周明远", "技术", "面向初学者的算法与 C++ 实践。", 8900, 9, 1, "2026-01-20 10:00:00"),
    ("9780000000008", "算法导论", "Thomas H. Cormen", "技术", "经典算法教材。", 4500, 6, 1, "2026-01-22 10:00:00"),
    ("9780000000009", "月亮与六便士", "毛姆", "文学", "一个证券经纪人抛下一切去画画。", 3900, 8, 1, "2026-01-25 10:00:00"),
    ("9780000000010", "枪炮、病菌与钢铁", "贾雷德·戴蒙德", "历史", "人类社会命运的地理成因。", 5600, 5, 1, "2026-01-28 10:00:00"),
    ("9780000000011", "深入理解计算机系统", "Randal E. Bryant", "技术", "程序员视角的系统课程。", 9900, 4, 1, "2026-02-01 10:00:00"),
    ("9780000000012", "活着", "余华", "文学", "一个人和他命运之间的友情。", 1980, 9, 1, "2026-02-03 10:00:00"),
    ("9780000000013", "平凡的世界", "路遥", "文学", "普通人在时代中的奋斗。", 1970, 7, 1, "2026-02-05 10:00:00"),
    ("9780000000014", "设计数据密集型应用", "Martin Kleppmann", "技术", "分布式数据系统设计。", 12900, 3, 1, "2026-02-08 10:00:00"),
    ("9780000000015", "追风筝的人", "卡勒德·胡赛尼", "文学", "关于友谊、背叛与救赎。", 3333, 5, 1, "2026-02-10 10:00:00"),
    ("9780000000016", "解忧杂货店", "东野圭吾", "文学", "一间能回信的杂货店。", 6800, 6, 1, "2026-02-12 10:00:00"),
    ("9780000000017", "窗边的小豆豆", "黑柳彻子", "童书", "巴学园里的童年。", 4500, 8, 1, "2026-02-14 10:00:00"),
    ("9780000000018", "乡土中国", "费孝通", "历史", "中国基层社会的结构。", 2800, 10, 1, "2026-02-16 10:00:00"),
    ("9780000000019", "沉默的大多数", "王小波", "文学", "杂文集。", 4600, 4, 1, "2026-02-18 10:00:00"),
    ("9780000000020", "时间简史", "史蒂芬·霍金", "历史", "从大爆炸到黑洞。", 6100, 6, 1, "2026-02-20 10:00:00"),
    ("9780000000021", "断货之书", "佚名", "生活", "用于演示缺货状态。", 3600, 0, 1, "2026-02-21 10:00:00"),
    ("9780000000022", "已下架旧书", "佚名", "生活", "已下架，仅管理员可见。", 2600, 5, 0, "2026-01-02 10:00:00"),
    ("9780000000023", "停售样本", "佚名", "技术", "已下架，仅管理员可见。", 7900, 7, 0, "2026-01-03 10:00:00"),
    ("9780000000024", "深夜食堂", "安倍夜郎", "生活", "深夜小馆里的人情故事。", 3800, 11, 1, "2026-02-24 10:00:00"),
]

# (email, name, tier, base_points, active, created_at)
MEMBERS = [
    ("reader@example.test", "林小满", "regular", 120, 1, "2025-12-01 10:00:00"),
    ("silver@example.test", "周予安", "silver", 80, 1, "2025-12-03 10:00:00"),
    ("gold@example.test", "陈知微", "gold", 260, 1, "2025-12-05 10:00:00"),
    ("reader2@example.test", "赵一苇", "regular", 40, 1, "2025-12-08 10:00:00"),
    ("inactive@example.test", "停用账号", "regular", 0, 0, "2025-12-10 10:00:00"),
    ("silver2@example.test", "沈青禾", "silver", 150, 1, "2026-01-15 10:00:00"),
]

# (code, kind, value, min_subtotal_cents, max_discount_cents, active, expires_at)
COUPONS = [
    ("WELCOME10", "percent", 10, 5000, 3000, 1, "2099-12-31 23:59:59"),
    ("FREESHIP", "free_shipping", 0, 0, None, 1, None),
    ("MINUS500", "fixed", 500, 3000, None, 1, None),
    ("EXPIRED10", "percent", 10, 0, None, 1, "2020-01-01 00:00:00"),
    ("OLD20", "percent", 20, 0, None, 0, None),
]

# 手工盘点调整：(book_id, delta, note, created_at)
ADJUSTMENTS = [
    (7, 5, "期初盘点调整", "2026-02-18 09:00:00"),
    (14, -1, "样书出库", "2026-03-04 16:00:00"),
]

# 订单（金额由定价函数计算，保证与业务规则一致）：
#   id, member_id, status, created_at, paid_at, shipped_at, completed_at, cancelled_at, refunded_at,
#   coupon_code, items[(book_id, quantity)], shipping_name/phone/address, note
ORDERS = [
    (1, 1, "completed", "2026-02-20 10:15:00", "2026-02-20 10:16:00", "2026-02-21 09:00:00", "2026-02-24 18:30:00", None, None,
     None, [(1, 1), (5, 2)], "林小满", "13800000001", "上海市杨浦区大学路 100 号 3 号楼 502", ""),
    (2, 2, "refunded", "2026-02-22 14:00:00", "2026-02-22 14:05:00", "2026-02-23 10:00:00", None, None, "2026-02-25 11:00:00",
     None, [(2, 1), (8, 1)], "周予安", "13800000002", "北京市海淀区中关村大街 27 号 8 层", "到货后申请退款"),
    (3, 3, "paid", "2026-02-26 09:00:00", "2026-02-26 09:02:00", None, None, None, None,
     "WELCOME10", [(3, 1), (10, 1)], "陈知微", "13800000003", "杭州市西湖区文三路 90 号 2 单元 601", ""),
    (4, 1, "pending_payment", "2026-02-27 20:00:00", None, None, None, None, None,
     None, [(4, 1)], "林小满", "13800000001", "上海市杨浦区大学路 100 号 3 号楼 502", ""),
    (5, 4, "cancelled", "2026-02-28 11:00:00", None, None, None, "2026-02-28 11:10:00", None,
     None, [(6, 1)], "赵一苇", "13800000004", "成都市武侯区科华北路 62 号 1 栋 1203", "下错单了"),
    (6, 2, "shipped", "2026-03-01 23:40:00", "2026-03-01 23:45:00", "2026-03-02 09:00:00", None, None, None,
     "MINUS500", [(9, 1), (11, 1)], "周予安", "13800000002", "北京市海淀区中关村大街 27 号 8 层", ""),
    (7, 3, "paid", "2026-03-02 00:20:00", "2026-03-02 00:21:00", None, None, None, None,
     None, [(12, 1), (13, 2)], "陈知微", "13800000003", "杭州市西湖区文三路 90 号 2 单元 601", ""),
    (8, 4, "completed", "2026-03-05 13:00:00", "2026-03-05 13:01:00", "2026-03-06 09:30:00", "2026-03-08 20:00:00", None, None,
     None, [(14, 1)], "赵一苇", "13800000004", "成都市武侯区科华北路 62 号 1 栋 1203", ""),
    (9, 2, "refunded", "2026-03-07 22:40:00", "2026-03-07 22:41:00", "2026-03-08 08:00:00", None, None, "2026-03-09 10:00:00",
     None, [(15, 1)], "周予安", "13800000002", "北京市海淀区中关村大街 27 号 8 层", "重复下单，已退款"),
    (10, 1, "pending_payment", "2026-03-08 09:00:00", None, None, None, None, None,
     None, [(16, 1), (17, 1)], "林小满", "13800000001", "上海市杨浦区大学路 100 号 3 号楼 502", ""),
]

RESERVATION_TTL_SECONDS = 1800


def _parse_ts(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)


def build_database(path: str, *, password: str = DEMO_PASSWORD) -> dict:
    """生成一份完整、自洽的 legacy 数据库；返回统计信息。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    pw_hash = hash_password(password)

    for isbn, title, author, category, desc, price, stock, active, listed_at in BOOKS:
        conn.execute(
            "INSERT INTO books (isbn, title, author, category, description, list_price_cents, stock, reserved, active, listed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (isbn, title, author, category, desc, price, stock, active, listed_at),
        )
    for email, name, tier, points, active, created_at in MEMBERS:
        conn.execute(
            "INSERT INTO members (email, password_hash, name, tier, points, active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (email, pw_hash, name, tier, points, active, created_at),
        )
    for code, kind, value, min_sub, max_disc, active, expires in COUPONS:
        conn.execute(
            "INSERT INTO coupons (code, kind, value, min_subtotal_cents, max_discount_cents, active, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (code, kind, value, min_sub, max_disc, active, expires),
        )

    books = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM books").fetchall()}
    members = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM members").fetchall()}

    def apply_adjust(book_id: int, delta: int, note: str, at: str) -> None:
        conn.execute("UPDATE books SET stock = stock + ? WHERE id = ?", (delta, book_id))
        conn.execute(
            "INSERT INTO inventory_movements (book_id, delta, reason, order_id, note, created_at) VALUES (?, ?, 'adjust', NULL, ?, ?)",
            (book_id, delta, note, at),
        )
        books[book_id]["stock"] += delta

    def apply_stock(book_id: int, delta: int, reason: str, order_id: int, at: str, note: str = "") -> None:
        conn.execute("UPDATE books SET stock = stock + ? WHERE id = ?", (delta, book_id))
        conn.execute(
            "INSERT INTO inventory_movements (book_id, delta, reason, order_id, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (book_id, delta, reason, order_id, note, at),
        )
        books[book_id]["stock"] += delta

    def apply_reserved(book_id: int, delta: int) -> None:
        conn.execute("UPDATE books SET reserved = reserved + ? WHERE id = ?", (delta, book_id))
        books[book_id]["reserved"] += delta

    for book_id, delta, note, at in ADJUSTMENTS:
        apply_adjust(book_id, delta, note, at)

    for (oid, member_id, status, created_at, paid_at, shipped_at, completed_at, cancelled_at, refunded_at,
         coupon_code, items, sname, sphone, saddr, note) in ORDERS:
        member = members[member_id]
        lines = [
            {"book_id": bid, "title": books[bid]["title"], "unit_price_cents": books[bid]["list_price_cents"], "quantity": qty}
            for bid, qty in items
        ]
        coupon_row = None
        if coupon_code:
            coupon_row = dict(conn.execute("SELECT * FROM coupons WHERE code = ?", (coupon_code,)).fetchone())
        amounts = compute_amounts(member["tier"], lines, coupon_row)
        created = _parse_ts(created_at)
        expires = fmt_local(created + timedelta(seconds=RESERVATION_TTL_SECONDS))
        conn.execute(
            "INSERT INTO orders (id, order_no, member_id, status, subtotal_cents, discount_cents, shipping_cents, total_cents, "
            "coupon_code, shipping_name, shipping_phone, shipping_address, note, created_at, paid_at, shipped_at, completed_at, "
            "cancelled_at, refunded_at, reservation_expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                oid, f"SY{oid:06d}", member_id, status, amounts["subtotal_cents"], amounts["discount_cents"],
                amounts["shipping_cents"], amounts["total_cents"], coupon_code, sname, sphone, saddr, note,
                created_at, paid_at, shipped_at, completed_at, cancelled_at, refunded_at,
                expires if status == "pending_payment" else None,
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
            for bid, qty in items:
                apply_reserved(bid, qty)
        elif status in ("paid", "shipped", "completed", "refunded"):
            for bid, qty in items:
                apply_stock(bid, -qty, "sale", oid, paid_at)
            conn.execute("UPDATE members SET points = points + ? WHERE id = ?", (amounts["total_cents"] // 100, member_id))
            members[member_id]["points"] += amounts["total_cents"] // 100
            if status == "refunded":
                for bid, qty in items:
                    apply_stock(bid, qty, "refund", oid, refunded_at)
                conn.execute(
                    "UPDATE members SET points = MAX(0, points - ?) WHERE id = ?",
                    (amounts["total_cents"] // 100, member_id),
                )
                members[member_id]["points"] = max(0, members[member_id]["points"] - amounts["total_cents"] // 100)

    conn.commit()
    stats = {
        "books": conn.execute("SELECT COUNT(*) AS n FROM books").fetchone()["n"],
        "members": conn.execute("SELECT COUNT(*) AS n FROM members").fetchone()["n"],
        "coupons": conn.execute("SELECT COUNT(*) AS n FROM coupons").fetchone()["n"],
        "orders": conn.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"],
        "order_items": conn.execute("SELECT COUNT(*) AS n FROM order_items").fetchone()["n"],
        "movements": conn.execute("SELECT COUNT(*) AS n FROM inventory_movements").fetchone()["n"],
    }
    conn.close()
    return stats


if __name__ == "__main__":  # pragma: no cover
    import argparse

    parser = argparse.ArgumentParser(description="生成拾页书店 legacy 合成数据库")
    parser.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "legacy.sqlite"))
    args = parser.parse_args()
    print(build_database(args.out))
