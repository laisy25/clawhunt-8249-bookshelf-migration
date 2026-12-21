"""定价规则（legacy 实现，行为等价的唯一依据）。

金额全部为整数「分」。所有折扣按「四舍五入（half-up）」到分：
  percent_of(amount, pct) = floor((amount * pct + 50) / 100)
- 会员折扣：按行计算，line_discount = percent_of(unit_price * quantity, tier_pct)；
  regular 0%、silver 5%、gold 10%。
- 优惠券：在「会员折扣后的商品小计」subtotal 上计算。
  percent：percent_of(subtotal, value)，再受 max_discount_cents 封顶；
  fixed：min(value, subtotal)；free_shipping：不减商品金额，只免运费。
- 运费：会员折扣后小计 >= 9900 分免运费；否则 800 分；free_shipping 券免运费。
- total = subtotal - coupon_discount + shipping。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from .db import now_local, parse_local
from .errors import ApiError

TIER_PERCENT = {"regular": 0, "silver": 5, "gold": 10}
FREE_SHIPPING_THRESHOLD_CENTS = 9900
SHIPPING_FEE_CENTS = 800


def percent_of(amount_cents: int, percent: int) -> int:
    """整数 half-up 百分比：避免浮点与银行家舍入。"""
    return (amount_cents * percent + 50) // 100


def resolve_coupon(conn: sqlite3.Connection, raw_code: Any, subtotal_cents: int, now: Any = None) -> dict | None:
    """校验优惠券；无券返回 None；失败抛 ApiError（coupon_invalid / coupon_expired / coupon_min_subtotal）。"""
    if raw_code is None or raw_code == "":
        return None
    if not isinstance(raw_code, str):
        raise ApiError(422, "validation_error", "优惠码必须是字符串", {"field": "coupon_code"})
    code = raw_code.strip().upper()
    if not code:
        return None
    row = conn.execute("SELECT * FROM coupons WHERE code = ?", (code,)).fetchone()
    if row is None or not row["active"]:
        raise ApiError(409, "coupon_invalid", "优惠码无效", {"coupon_code": code})
    if row["expires_at"] is not None:
        if now is None:
            now = now_local()
        expires = parse_local(row["expires_at"])
        if now >= expires:
            raise ApiError(409, "coupon_expired", "优惠码已过期", {"coupon_code": code})
    if subtotal_cents < row["min_subtotal_cents"]:
        raise ApiError(
            409,
            "coupon_min_subtotal",
            "未达到优惠码最低使用金额",
            {"coupon_code": code, "min_subtotal_cents": row["min_subtotal_cents"], "subtotal_cents": subtotal_cents},
        )
    return dict(row)


def coupon_discount(coupon: dict | None, subtotal_cents: int) -> int:
    if coupon is None:
        return 0
    kind = coupon["kind"]
    if kind == "percent":
        value = percent_of(subtotal_cents, int(coupon["value"]))
        cap = coupon["max_discount_cents"]
        if cap is not None:
            value = min(value, int(cap))
        return max(0, min(value, subtotal_cents))
    if kind == "fixed":
        return max(0, min(int(coupon["value"]), subtotal_cents))
    return 0


def compute_amounts(member_tier: str, lines: list[dict], coupon: dict | None) -> dict:
    """lines: [{book_id, title, unit_price_cents, quantity}]；返回含行级金额的定价结果。"""
    tier_pct = TIER_PERCENT.get(member_tier, 0)
    priced_lines = []
    subtotal = 0
    for line in lines:
        unit_price = int(line["unit_price_cents"])
        qty = int(line["quantity"])
        line_subtotal = unit_price * qty
        line_discount = percent_of(line_subtotal, tier_pct)
        line_total = line_subtotal - line_discount
        subtotal += line_total
        priced_lines.append(
            {
                "book_id": line["book_id"],
                "title": line["title"],
                "unit_price_cents": unit_price,
                "quantity": qty,
                "line_subtotal_cents": line_subtotal,
                "line_discount_cents": line_discount,
                "line_total_cents": line_total,
            }
        )
    discount = coupon_discount(coupon, subtotal)
    if coupon is not None and coupon["kind"] == "free_shipping":
        shipping = 0
    elif subtotal >= FREE_SHIPPING_THRESHOLD_CENTS:
        shipping = 0
    else:
        shipping = SHIPPING_FEE_CENTS
    total = subtotal - discount + shipping
    return {
        "lines": priced_lines,
        "subtotal_cents": subtotal,
        "discount_cents": discount,
        "shipping_cents": shipping,
        "total_cents": total,
    }
