"""定价规则（参考解，与 legacy 行为等价）。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from .db import utcnow
from .errors import ApiError
from .models import Coupon

TIER_PERCENT = {"regular": 0, "silver": 5, "gold": 10}
FREE_SHIPPING_THRESHOLD_CENTS = 9900
SHIPPING_FEE_CENTS = 800


def percent_of(amount_cents: int, percent: int) -> int:
    return (amount_cents * percent + 50) // 100


def resolve_coupon(db: Session, raw_code, subtotal_cents: int) -> Coupon | None:
    if raw_code is None or raw_code == "":
        return None
    if not isinstance(raw_code, str):
        raise ApiError(422, "validation_error", "优惠码必须是字符串", {"field": "coupon_code"})
    code = raw_code.strip().upper()
    if not code:
        return None
    coupon = db.get(Coupon, code)
    if coupon is None or not coupon.active:
        raise ApiError(409, "coupon_invalid", "优惠码无效", {"coupon_code": code})
    if coupon.expires_at is not None and utcnow() >= coupon.expires_at:
        raise ApiError(409, "coupon_expired", "优惠码已过期", {"coupon_code": code})
    if subtotal_cents < coupon.min_subtotal_cents:
        raise ApiError(
            409,
            "coupon_min_subtotal",
            "未达到优惠码最低使用金额",
            {
                "coupon_code": code,
                "min_subtotal_cents": coupon.min_subtotal_cents,
                "subtotal_cents": subtotal_cents,
            },
        )
    return coupon


def coupon_discount(coupon: Coupon | None, subtotal_cents: int) -> int:
    if coupon is None:
        return 0
    if coupon.kind == "percent":
        value = percent_of(subtotal_cents, int(coupon.value))
        if coupon.max_discount_cents is not None:
            value = min(value, int(coupon.max_discount_cents))
        return max(0, min(value, subtotal_cents))
    if coupon.kind == "fixed":
        return max(0, min(int(coupon.value), subtotal_cents))
    return 0


def compute_amounts(member_tier: str, lines: list[dict], coupon: Coupon | None) -> dict:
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
    if coupon is not None and coupon.kind == "free_shipping":
        shipping = 0
    elif subtotal >= FREE_SHIPPING_THRESHOLD_CENTS:
        shipping = 0
    else:
        shipping = SHIPPING_FEE_CENTS
    return {
        "lines": priced_lines,
        "subtotal_cents": subtotal,
        "discount_cents": discount,
        "shipping_cents": shipping,
        "total_cents": subtotal - discount + shipping,
    }
