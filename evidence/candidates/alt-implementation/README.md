# 拾页书店 · 订单与库存系统（参考解：FastAPI + SQLAlchemy 2.0 + Alembic）

本目录是 `TASK.md` 的**参考解**：在 `workspace/` 的 legacy Flask 单体上完成重构迁移与数据迁移。
`legacy_app/` 与 `data/legacy.sqlite` 保留作对照与迁移源（原样未改）。

## 快速启动

```bash
cd solution
python -m pip install -r requirements.txt
export DATABASE_URL="sqlite:///$(pwd)/data/store.sqlite"   # 或相对路径 sqlite:///data/store.sqlite
python -m alembic upgrade head
python -m app.migrate_legacy --source data/legacy.sqlite
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# 打开 http://127.0.0.1:8000/ ；健康检查 http://127.0.0.1:8000/healthz
```

Windows PowerShell：

```powershell
cd solution
$env:DATABASE_URL = "sqlite:///data/store.sqlite"
python -m alembic upgrade head
python -m app.migrate_legacy --source data/legacy.sqlite
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

环境变量：`DATABASE_URL`（默认 `sqlite:///data/store.sqlite`）、`ADMIN_TOKEN`（默认 `dev-admin-token`）、
`RESERVATION_TTL_SECONDS`（默认 1800）、`SESSION_TTL_SECONDS`（默认 86400）。
演示账号同 `workspace/README.md`（`reader@example.test` 等，密码 `Shiye@2026`，合成数据）。

## 迁移要点

- **框架**：Flask → FastAPI；路由/服务/数据访问/模板分层；`app/main.py` 暴露 `FastAPI` 实例。
- **数据访问**：原生 `sqlite3` → SQLAlchemy 2.0（`app/models.py`、`app/db.py`）；写事务用
  `BEGIN IMMEDIATE` 串行化（`write_session()`），并发下单不超卖、不 5xx。
- **表结构**：`alembic/versions/0001_initial.py` 建 10 张表（含 `order_events` 审计、`idempotency_keys`）。
- **数据迁移**：`python -m app.migrate_legacy --source <legacy.sqlite>`，保留主键/`order_no`/行快照/金额/
  库存预留/积分/流水；Asia/Shanghai 本地时间 → UTC；不迁会话/购物车/幂等键；不补造历史事件；
  重复执行幂等（按主键跳过）。
- **时间**：库内 UTC；API 输出 `YYYY-MM-DDTHH:MM:SSZ`；销售报表按 Asia/Shanghai 自然日分组。
- **新增**：`GET /healthz`；`GET /api/admin/orders/{id}/events`（`order_created`/`paid`/`shipped`/
  `completed`/`cancelled`/`refunded`；过期取消为 `cancelled` + `actor=system` + `detail.reason=reservation_expired`）。
- **行为等价**：定价 half-up、优惠券封顶/门槛/过期、库存预留与回补、订单状态机、幂等键、错误信封、
  HTML 锚点/CSRF/303 重定向/`next` 清洗/转义、分页/搜索/排序 tie-break 均与 legacy 一致。

## 目录

```
app/
  main.py            FastAPI 入口：异常处理、/healthz、静态资源、路由挂载
  config.py          环境变量
  db.py              引擎、Session、write_session(BEGIN IMMEDIATE)、UTC 时间工具
  models.py          SQLAlchemy 2.0 模型（books/members/coupons/sessions/cart_items/orders/
                     order_items/inventory_movements/idempotency_keys/order_events）
  errors.py          ApiError + 错误信封
  auth.py            PBKDF2 校验、会话、CSRF、管理员鉴权、next 清洗
  pricing.py         会员折扣/优惠券/运费/half-up
  catalog.py         搜索/筛选/排序/分页
  cart.py            购物车
  orders.py          下单/支付/取消/过期/流转/幂等/事件
  admin.py           库存调整/流水/销售报表
  api.py             /api/* 与 /api/admin/*
  web.py             HTML 页面（Jinja2）
  migrate_legacy.py  数据迁移 CLI
  templates/ static/ 与 legacy 同锚点的模板与静态资源
alembic.ini / alembic/   迁移配置与 0001_initial
tests/test_legacy.py     旧系统回归测试（保留，验证 legacy 仍可跑）
```

## 自检

```bash
# 在仓库根目录
python verifier/run.py --candidate solution
```
