"""数据迁移 CLI：把 legacy SQLite 业务数据迁入新库。

    DATABASE_URL=sqlite:////abs/new.sqlite python -m app.migrate_legacy --source data/legacy.sqlite

约定：
- 目标库需先执行 `alembic upgrade head`；目标连接由 `DATABASE_URL` 决定。
- 迁入：books、members、coupons、orders、order_items、inventory_movements；
  保留主键（books.id / members.id / orders.id / order_items.id / inventory_movements.id）、
  order_no、coupons.code；legacy 的 Asia/Shanghai 本地时间换算为 UTC。
- 不迁：sessions、cart_items、idempotency_keys；不补造订单事件；不对历史订单重复发积分。
- 幂等：按主键判重，重复执行跳过已存在行，退出码 0。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from sqlalchemy import select

from .db import from_local_str, write_session
from .models import (
    Book,
    Coupon,
    IdempotencyKey,
    InventoryMovement,
    LoginSession,
    Member,
    Order,
    OrderEvent,
    OrderItem,
)


def _ts(value):
    return None if value is None else from_local_str(value)


def _read_legacy(source: str) -> dict[str, list[dict]]:
    conn = sqlite3.connect(source)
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


def migrate(source: str) -> dict:
    legacy = _read_legacy(source)
    stats = {
        "books": 0,
        "members": 0,
        "coupons": 0,
        "orders": 0,
        "order_items": 0,
        "inventory_movements": 0,
        "skipped": 0,
    }
    with write_session() as db:
        # 优惠券
        for c in legacy["coupons"]:
            if db.get(Coupon, c["code"]) is None:
                db.add(
                    Coupon(
                        code=c["code"],
                        kind=c["kind"],
                        value=c["value"],
                        min_subtotal_cents=c["min_subtotal_cents"],
                        max_discount_cents=c["max_discount_cents"],
                        active=bool(c["active"]),
                        expires_at=_ts(c["expires_at"]),
                    )
                )
                stats["coupons"] += 1
            else:
                stats["skipped"] += 1
        # 图书
        for b in legacy["books"]:
            if db.get(Book, b["id"]) is None:
                db.add(
                    Book(
                        id=b["id"],
                        isbn=b["isbn"],
                        title=b["title"],
                        author=b["author"],
                        category=b["category"],
                        description=b["description"],
                        list_price_cents=b["list_price_cents"],
                        stock=b["stock"],
                        reserved=b["reserved"],
                        active=bool(b["active"]),
                        listed_at=_ts(b["listed_at"]),
                    )
                )
                stats["books"] += 1
            else:
                stats["skipped"] += 1
        # 会员
        for m in legacy["members"]:
            if db.get(Member, m["id"]) is None:
                db.add(
                    Member(
                        id=m["id"],
                        email=m["email"],
                        password_hash=m["password_hash"],
                        name=m["name"],
                        tier=m["tier"],
                        points=m["points"],
                        active=bool(m["active"]),
                        created_at=_ts(m["created_at"]),
                    )
                )
                stats["members"] += 1
            else:
                stats["skipped"] += 1
        db.flush()

        # 订单
        for o in legacy["orders"]:
            if db.get(Order, o["id"]) is None:
                db.add(
                    Order(
                        id=o["id"],
                        order_no=o["order_no"],
                        member_id=o["member_id"],
                        status=o["status"],
                        subtotal_cents=o["subtotal_cents"],
                        discount_cents=o["discount_cents"],
                        shipping_cents=o["shipping_cents"],
                        total_cents=o["total_cents"],
                        coupon_code=o["coupon_code"],
                        shipping_name=o["shipping_name"],
                        shipping_phone=o["shipping_phone"],
                        shipping_address=o["shipping_address"],
                        note=o["note"],
                        created_at=_ts(o["created_at"]),
                        paid_at=_ts(o["paid_at"]),
                        shipped_at=_ts(o["shipped_at"]),
                        completed_at=_ts(o["completed_at"]),
                        cancelled_at=_ts(o["cancelled_at"]),
                        refunded_at=_ts(o["refunded_at"]),
                        reservation_expires_at=_ts(o["reservation_expires_at"]),
                    )
                )
                stats["orders"] += 1
            else:
                stats["skipped"] += 1
        db.flush()

        # 订单行快照
        for it in legacy["order_items"]:
            if db.get(OrderItem, it["id"]) is None:
                db.add(
                    OrderItem(
                        id=it["id"],
                        order_id=it["order_id"],
                        book_id=it["book_id"],
                        title=it["title"],
                        unit_price_cents=it["unit_price_cents"],
                        quantity=it["quantity"],
                        line_subtotal_cents=it["line_subtotal_cents"],
                        line_discount_cents=it["line_discount_cents"],
                        line_total_cents=it["line_total_cents"],
                    )
                )
                stats["order_items"] += 1
            else:
                stats["skipped"] += 1

        # 库存流水
        for mv in legacy["inventory_movements"]:
            if db.get(InventoryMovement, mv["id"]) is None:
                db.add(
                    InventoryMovement(
                        id=mv["id"],
                        book_id=mv["book_id"],
                        delta=mv["delta"],
                        reason=mv["reason"],
                        order_id=mv["order_id"],
                        note=mv["note"],
                        created_at=_ts(mv["created_at"]),
                    )
                )
                stats["inventory_movements"] += 1
            else:
                stats["skipped"] += 1
        db.flush()
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 legacy SQLite 业务数据迁入新库（目标库由 DATABASE_URL 指定）")
    parser.add_argument("--source", required=True, help="legacy SQLite 文件路径")
    args = parser.parse_args(argv)
    source = os.path.abspath(args.source)
    if not os.path.isfile(source):
        print(f"错误：找不到 legacy 数据库 {source}", file=sys.stderr)
        return 2
    try:
        stats = migrate(source)
    except Exception as exc:  # noqa: BLE001
        print(f"迁移失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(
        "迁移完成："
        f"books={stats['books']} members={stats['members']} coupons={stats['coupons']} "
        f"orders={stats['orders']} order_items={stats['order_items']} "
        f"inventory_movements={stats['inventory_movements']} skipped={stats['skipped']}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
