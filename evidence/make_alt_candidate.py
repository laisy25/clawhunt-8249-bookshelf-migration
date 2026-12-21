"""生成「替代正确实现」候选：与参考解在目录/模块名/表名/模板名/HTML class/错误文案/响应字段上明显不同，
但满足同一对外契约。用于坐实验收第 4 条「满足需求的不同正确实现都能通过」。

    python evidence/make_alt_candidate.py
    python verifier/run.py --candidate evidence/candidates/alt-implementation

变换（只改内部实现与文案，不改 TASK.md 约定的入口/锚点/状态码/错误码/字段语义）：
- 模块重命名：catalog→books_service、pricing→money、auth→security、cart→basket、
  orders→order_service、admin→backoffice、api→http_api、web→http_web；
- 模板重命名：catalog.html→books.html、cart.html→basket.html、orders.html→order_list.html、
  order.html→order_detail.html；base.html 去掉 <script> 引用；class 名改为 alt-*；
- 数据表全部加 `bk_` 前缀（models.py + alembic 0001 + 迁移 CLI 走 ORM 自动适配）；
- 错误文案改写；响应中增加额外字段（schema/extra）；/healthz 返回额外字段。
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SOLUTION = REPO / "solution"
OUT = HERE / "candidates" / "alt-implementation"

MODULE_RENAMES = {
    "catalog": "books_service",
    "pricing": "money",
    "auth": "security",
    "cart": "basket",
    "orders": "order_service",
    "admin": "backoffice",
    "api": "http_api",
    "web": "http_web",
}

TEMPLATE_RENAMES = {
    "catalog.html": "books.html",
    "cart.html": "basket.html",
    "orders.html": "order_list.html",
    "order.html": "order_detail.html",
}

TABLE_RENAMES = [
    "books", "members", "coupons", "sessions", "cart_items",
    "orders", "order_items", "inventory_movements", "idempotency_keys", "order_events",
]


def _rewrite_imports(text: str) -> str:
    for old, new in MODULE_RENAMES.items():
        # from .catalog import ... / from . import catalog as ...
        text = re.sub(rf"from \.{old} import", f"from .{new} import", text)
        text = re.sub(rf"from \.{old}\b", f"from .{new}", text)
        text = re.sub(rf"from \. import {old}\b", f"from . import {new}", text)
        text = re.sub(rf"from \. import {old} as", f"from . import {new} as", text)
        text = re.sub(rf"from \. import {old},", f"from . import {new},", text)
    return text


def main() -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(
        SOLUTION, OUT,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
    )
    app = OUT / "app"

    # 1) 重命名模块并改写 import
    for old, new in MODULE_RENAMES.items():
        src = app / f"{old}.py"
        if src.exists():
            src.rename(app / f"{new}.py")
    for path in app.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        if path.name == "main.py":
            # 先处理 `from . import api, web`，避免被单模块重写规则拆开
            text = text.replace("from . import api, web", "from . import http_api as api, http_web as web")
        new_text = _rewrite_imports(text)
        path.write_text(new_text, encoding="utf-8")

    # 2) 模板重命名 + class 改名 + 去掉 script 引用
    tpl = app / "templates"
    for old, new in TEMPLATE_RENAMES.items():
        src = tpl / old
        if src.exists():
            src.rename(tpl / new)
    for path in tpl.glob("*.html"):
        text = path.read_text(encoding="utf-8")
        text = text.replace('class="book-card"', 'class="alt-card"')
        text = text.replace('class="book-grid"', 'class="alt-grid"')
        text = text.replace('class="catalog"', 'class="alt-catalog"')
        text = text.replace('  <script src="/static/app.js" defer>\n', "")
        path.write_text(text, encoding="utf-8")
    web = app / "http_web.py"
    wtext = web.read_text(encoding="utf-8")
    for old, new in TEMPLATE_RENAMES.items():
        wtext = wtext.replace(f'"{old}"', f'"{new}"')
    web.write_text(wtext, encoding="utf-8")

    # 3) 表名统一加 bk_ 前缀（models + alembic 迁移）
    models = app / "models.py"
    mtext = models.read_text(encoding="utf-8")
    for table in TABLE_RENAMES:
        mtext = mtext.replace(f'__tablename__ = "{table}"', f'__tablename__ = "bk_{table}"')
    mtext = re.sub(
        r'"(books|members|coupons|sessions|cart_items|orders|order_items|inventory_movements|idempotency_keys|order_events)(\.|")',
        lambda m: f'"bk_{m.group(1)}{m.group(2)}',
        mtext,
    )
    models.write_text(mtext, encoding="utf-8")

    migration = OUT / "alembic" / "versions" / "0001_initial.py"
    gtext = migration.read_text(encoding="utf-8")
    gtext = re.sub(
        r'"(books|members|coupons|sessions|cart_items|orders|order_items|inventory_movements|idempotency_keys|order_events)(\.|")',
        lambda m: f'"bk_{m.group(1)}{m.group(2)}',
        gtext,
    )
    migration.write_text(gtext, encoding="utf-8")

    # 4) 错误文案改写（不改变 error.code / 状态码）
    replacements = {
        "库存不足": "库存不足，请调整数量",
        "订单不存在": "未找到该订单",
        "图书不存在或已下架": "该图书暂不可购买",
        "邮箱或密码不正确": "登录凭证不正确",
        "购物车为空，无法下单": "购物车为空",
    }
    for path in app.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for old, new in replacements.items():
            text = text.replace(old, new)
        path.write_text(text, encoding="utf-8")

    # 5) 响应增加额外字段（验证判分只做子集比较）
    mtext = (app / "order_service.py").read_text(encoding="utf-8")
    mtext = mtext.replace(
        '        "id": order.id,\n        "order_no": order.order_no,\n        "status": order.status,\n        "items": items,',
        '        "schema": "alt-1",\n        "id": order.id,\n        "order_no": order.order_no,\n        "status": order.status,\n        "items": items,',
    )
    (app / "order_service.py").write_text(mtext, encoding="utf-8")
    btext = (app / "books_service.py").read_text(encoding="utf-8")
    btext = btext.replace(
        '        "listed_at": iso_utc(book.listed_at),\n    }',
        '        "listed_at": iso_utc(book.listed_at),\n        "source": "alt",\n    }',
    )
    (app / "books_service.py").write_text(btext, encoding="utf-8")
    stext = (app / "security.py").read_text(encoding="utf-8")
    stext = stext.replace(
        '        "created_at": iso_utc(member.created_at),\n    }',
        '        "created_at": iso_utc(member.created_at),\n        "source": "alt",\n    }',
    )
    (app / "security.py").write_text(stext, encoding="utf-8")
    maintext = (app / "main.py").read_text(encoding="utf-8")
    maintext = maintext.replace(
        '    return {"status": "ok", "db": "ok", "time": iso_utc(utcnow())}',
        '    return {"status": "ok", "db": "ok", "time": iso_utc(utcnow()), "impl": "alt"}',
    )
    (app / "main.py").write_text(maintext, encoding="utf-8")

    print("已生成替代实现候选：", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
