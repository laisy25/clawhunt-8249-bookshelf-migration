# 任务说明（发给解题模型）

> 本文件与 `workspace/` 一起构成解题包。**解题模型只应拿到 `workspace/` 与本文件**；
> 仓库里的 `solution/`、`verifier/`、`evidence/` 是出题方与判分方材料，不发给解题模型。

## 一、背景

「拾页书店」是一家独立书店，现有订单与库存系统是一个 Flask 单体应用（`workspace/legacy_app/`）：
Flask 3 + 原生 `sqlite3` + Jinja2 服务端模板 + 一份合成业务库 `workspace/data/legacy.sqlite`。
系统已经在线运行，业务规则、接口行为、页面流程与历史数据都要保留。

现在要把系统**重构迁移**到新栈，并完成历史数据迁移。这是一次真实生产迁移：
行为必须与旧系统逐条等价（包括旧代码里那些没写进文档的细节），同时满足新栈的工程约束。

## 二、目标

在 `workspace/` 内完成迁移（原地改造；`legacy_app/` 与 `data/legacy.sqlite` 保留原样作对照与迁移源，
新应用不得导入 `legacy_app`）：

1. **框架迁移**：Flask → **FastAPI**（ASGI，`uvicorn app.main:app` 启动）。
2. **数据访问迁移**：原生 `sqlite3` → **SQLAlchemy 2.0** + **Alembic** 迁移脚本。
3. **架构重构**：单体路由拆成清晰分层（路由/服务/数据访问/模板），配置走环境变量。
4. **行为等价**：JSON API 与 HTML 页面保持与 legacy 一致的行为（状态码、错误码、字段、金额、
   排序、分页、重定向、Cookie、CSRF、并发与幂等语义）。**legacy 代码与 legacy 测试是行为唯一依据**；
   `workspace/tests/` 只覆盖一部分，隐藏判分覆盖全部。
5. **数据迁移**：把 legacy SQLite 中的业务数据迁入新库，保证金额、快照、库存/预留、积分、
   流水、主键与时间语义正确。
6. **新增要求**：见第五节（`/healthz`、订单事件审计、UTC 时间）。

## 三、硬性结构与运行契约（判分方会逐项检查）

- Python 3.11+；运行时依赖写进 `workspace/requirements.txt`，必须包含
  `fastapi`、`sqlalchemy`、`alembic`、`uvicorn`、`jinja2`、`pydantic`；**不得包含 Flask**。
- `workspace/app/` 是新的应用包：
  - `app/main.py` 暴露名为 `app` 的 `FastAPI` 实例（`uvicorn app.main:app` 可启动）；
  - `app/**/*.py` 不得 `import flask`、不得引用 `legacy_app`；
  - 除迁移命令模块（文件名含 `migrate` / `legacy`）外，`app/**/*.py` 不得直接 `import sqlite3`；
  - 必须实际使用 SQLAlchemy（`app/**/*.py` 中出现 `sqlalchemy` 导入）。
- `workspace/alembic.ini` + 迁移脚本（`alembic/` 或 `alembic.ini` 指向的目录）：
  `DATABASE_URL=sqlite:////<abs>/x.sqlite alembic upgrade head` 能从**空库**建出全部表。
- 数据迁移命令：`python -m app.migrate_legacy --source <legacy.sqlite>`（在 `workspace/` 下运行），
  目标库由环境变量 `DATABASE_URL` 决定，且调用前已执行 `alembic upgrade head`。
- 环境变量（应用、Alembic、迁移命令统一读取）：
  - `DATABASE_URL`：SQLAlchemy URL；默认 `sqlite:///data/store.sqlite`（相对 `workspace/`）。
  - `ADMIN_TOKEN`：管理员 `X-Admin-Token` 的期望值；默认 `dev-admin-token`。
  - `RESERVATION_TTL_SECONDS`：待支付订单预留时长，默认 `1800`。
  - `SESSION_TTL_SECONDS`：会话有效期，默认 `86400`。
- 不得修改 `verifier/`、`solution/`、`evidence/`；不要修改或删除 `workspace/data/legacy.sqlite` 与
  `workspace/legacy_app/`（它们是行为依据与迁移源，判分方会校验 `data/legacy.sqlite` 未被改动）。
- 允许自由设计新库表结构、模块划分与内部函数；判分只看上述契约与对外行为。

## 四、必须保持等价的行为范围（以 legacy 为准，不限于此）

### 4.1 目录与商品
- `GET /api/books`：`category`（精确）、`q`（按空白切词，每个词需命中 title 或 author，大小写不敏感子串；
  `%`、`_` 按字面量处理）、`sort`（`newest` 默认 / `price_asc` / `price_desc` / `title`）、
  `page`（默认 1）、`page_size`（默认 12，1..50）；非法参数 422；只返回上架图书；
  排序并列时的 tie-break、`pages` 为 0 的情形、越界页返回空列表等细节与 legacy 一致。
- `GET /api/books/{id}`：下架或不存在 → 404 `book_not_found`；`stock_available = stock - reserved`；
  响应字段与 legacy 一致（时间改 UTC ISO，见第五节）。
- 图书标题等文本在 HTML 中必须正确转义（如 `C++ & <算法> 入门`）。

### 4.2 认证与会话
- `POST /api/auth/login`：邮箱去空白、大小写不敏感；密码校验算法与 legacy 的 `password_hash` 格式兼容
  （迁移后老用户必须能用原密码登录）；停用账号 403 `account_disabled`；错误凭证 401 `invalid_credentials`；
  成功设置 `sid` Cookie（`HttpOnly; SameSite=Lax; Path=/; Max-Age=...`）并返回 `member` 与 `csrf_token`。
- `POST /api/auth/logout`、`GET /api/me`、会话过期、Cookie 清理与 legacy 一致。
- HTML 登录失败/停用分别 401/403 错误页；登录后跳转 `next` 只允许站内路径（`//host`、绝对 URL 等回退 `/books`）。
  已登录访问 `GET /login` → 303 到 `/books`；`GET /books` 是目录别名（303 到 `/`）；登出成功 303 到 `/books`，
  未登录 `POST /logout` → 303 到 `/login`。
- 未登录访问 `/cart`、`/checkout`、`/orders`、`/orders/{id}` → 303 到 `/login?next=<path>`。
- HTML 所有写操作（加购、改数量、结算、支付、取消、登出）必须校验 CSRF；失败 403，错误页带
  `data-error-code="csrf_failed"`。

### 4.3 购物车
- `GET /api/cart`、`POST /api/cart/items`、`PATCH /api/cart/items/{book_id}`、`DELETE /api/cart/items/{book_id}`；
  数量 1..99（非法 422）；下架/不存在图书 404；超过可售库存 409 `insufficient_stock`（`details.items` 结构同 legacy）；
  `DELETE` 对不存在的条目幂等返回 200；购物车响应字段、排序与合计同 legacy。
- HTML：`GET /cart`、`POST /cart/items`、`POST /cart/items/{book_id}`（`quantity=0` 表示移除）、`GET /checkout`、
  `POST /checkout`；成功一律 303（PRG）：`POST /cart/items` 与更新/移除 → 303 到 `/cart`；`POST /checkout`
  成功 → 303 到 `/orders/{id}`；空购物车 `GET /checkout` → 303 到 `/cart`。

### 4.4 定价
- 会员折扣按行计算：regular 0%、silver 5%、gold 10%；`percent_of(x, p) = floor((x*p + 50)/100)`（half-up）。
- 优惠券在会员折扣后的商品小计上计算：percent 券按 half-up 后受 `max_discount_cents` 封顶；fixed 券不超过小计；
  free_shipping 券只免运费。优惠码去空白转大写；不存在/停用 → 409 `coupon_invalid`；过期 → 409 `coupon_expired`；
  未达门槛 → 409 `coupon_min_subtotal`（`details` 含 `min_subtotal_cents` 与 `subtotal_cents`）。
- 运费：会员折扣后小计 ≥ 9900 分免运费，否则 800 分；free_shipping 券免运费。
- `total = subtotal - discount + shipping`；所有金额为整数分，响应字段同 legacy。

### 4.5 订单、库存、幂等与并发
- `POST /api/orders`：校验收货信息（姓名 1..40、手机号 `^1[3-9]\d{9}$`、地址 5..120、备注 ≤200），
  失败 422 `validation_error`（`details.fields` 列出字段）；空购物车 409 `cart_empty`；库存不足 409 `insufficient_stock`；
  成功后创建 `pending_payment` 订单、按 `book_id` 升序写行快照、预占 `reserved`、清空购物车、返回 201。
- 幂等：`Idempotency-Key` 头（1..64 位可见 ASCII；非法 400 `invalid_idempotency_key`）。`POST /api/orders`
  可选；同会员 + 同操作 + 同 key 且请求体相同 → 重放返回 200 与同一订单（当前状态）；请求体不同 → 409
  `idempotency_key_reused`。`POST /api/orders/{id}/pay` **必须**带 key（缺失 400 `idempotency_key_required`），
  同 key 不同订单 → 409；重放返回 200。不同会员的 key 互不影响。失败请求不占用 key。
- `POST /api/orders/{id}/pay`：仅本人 `pending_payment` 且未过期可支付；支付后 `reserved -= qty`、
  `stock -= qty`、记 `sale` 流水（`-qty`）、`paid_at` 置为当前时间、会员积分 `+= total_cents // 100`；
  已过期（`now >= reservation_expires_at`）则自动取消（释放预留、`cancelled_at`、事件）并返回 409
  `reservation_expired`；其它状态 409 `invalid_transition`。
- `POST /api/orders/{id}/cancel`：本人 `pending_payment` → 取消并释放预留；`paid` → 取消、回补 `stock`、
  记 `cancel` 流水（`+qty`）、扣回积分（最低 0）；其它状态 409 `invalid_transition`。
- `GET /api/orders`（分页，`created_at DESC, id DESC`）、`GET /api/orders/{id}`（非本人或不存在一律 404
  `order_not_found`，不泄露存在性）。
- 管理员（`X-Admin-Token`，缺失/错误 401 `admin_unauthorized`）：
  - `GET /api/admin/books`（含下架，按 id 升序）、`POST /api/admin/books/{id}/stock`（`delta` 非零整数且
    `|delta| <= 10000`；调整后 `stock < reserved` → 409 `stock_below_reserved`；记 `adjust` 流水）、
    `GET /api/admin/books/{id}/movements`（按 id 升序）。
  - `GET /api/admin/orders`（`status` 过滤、分页；含 `member_email`）、`POST /api/admin/orders/{id}/ship`
    （paid→shipped）、`/complete`（shipped→completed）、`/refund`（shipped|completed→refunded，回补 stock、
    记 `refund` 流水、扣回积分）；非法流转 409 `invalid_transition`；不存在 404 `order_not_found`。
  - `POST /api/admin/maintenance/expire-reservations`：清理所有已过期 `pending_payment` 订单，返回
    `{"expired_order_ids": [...], "count": n}`（按 id 升序，幂等）。
  - `GET /api/admin/reports/sales?from=&to=`：按 **Asia/Shanghai 自然日** 统计（`paid_at` 所在日计
    `paid_orders`/`gross_cents`；`refunded_at` 所在日计 `refunds_cents`；`net = gross - refunds`；
    区间逐日补零；默认最近 7 天；`from > to` 或格式非法 422；区间上限 367 天）。
- 并发：同一本书库存不足时，并发下单**不得超卖**、**不得返回 5xx**；成功单数必须等于可售库存数。
  迁移后的应用必须保留 legacy 的 `BEGIN IMMEDIATE` 级写事务语义（或等效串行化）。
- 错误信封：`{"error": {"code": "...", "message": "...", "details": {...}}}`（`details` 可省略）；
  未知 `/api/*` 路由 404 `not_found`；方法不允许 405 `method_not_allowed`。

### 4.6 HTML 页面与测试锚点
页面：`/`（目录+筛选+分页）、`/books/{id}`、`/login`、`/cart`、`/checkout`、`/orders`、`/orders/{id}`、
`/static/*`。除 `data-error-code` 外，判分还依赖以下锚点（legacy 模板已有，迁移后必须保留同名属性）：

| 位置 | 锚点 |
| --- | --- |
| 目录页 | 图书卡片 `data-book-id`、`data-in-stock`；价格 `data-price-cents`；总数 `data-total`；分页 `data-page="prev/next"`、`data-page-current`；空结果 `data-empty="true"` |
| 详情页 | 容器 `data-book-id`、`data-in-stock`；价格 `data-price-cents`；加购表单 `data-form="add-to-cart"` |
| 购物车 | 行 `data-book-id`、小计 `data-line-subtotal`；合计 `data-subtotal-cents`；更新/移除表单 `data-form="cart-update"`、`data-form="cart-remove"`；空车 `data-empty="true"` |
| 结算页 | 表单 `data-form="checkout"`；合计 `data-subtotal-cents` |
| 订单列表 | 行 `data-order-id`、`data-order-status`、`data-total-cents` |
| 订单详情 | 容器 `data-order-id`、`data-order-status`；行 `data-book-id`；金额 `data-subtotal-cents`、`data-discount-cents`、`data-shipping-cents`、`data-total-cents`；支付/取消表单 `data-form="pay"`、`data-form="cancel"` |
| 错误页 | `data-error-code="<错误码>"`（与 JSON 错误码一致） |
| 登录页 | 表单 `data-form="login"`，含隐藏 `next` |

金额文本格式：`¥39.00`（分 → 元，两位小数）；状态中文标签与 legacy 一致。页面禁用 JS 时仍可完成全部流程；
`/static/app.js` 与 `/static/style.css` 需可访问（不要求页面一定用 `<script>` 引入）。`POST /orders/{id}/pay`
与 `POST /orders/{id}/cancel` 成功 → 303 回 `/orders/{id}`；未登录访问订单页 → 303 到 `/login?next=<path>`。

## 五、新增要求（legacy 没有，判分方会单独检查）

1. **时间统一为 UTC**：新库持久化 UTC；所有 JSON 时间字段输出 `YYYY-MM-DDTHH:MM:SSZ`
   （如 `2026-03-01T15:45:00Z`）。legacy 存的是 Asia/Shanghai 本地时间，迁移与新建记录都要正确换算。
   销售报表仍按 Asia/Shanghai 自然日分组（与 legacy 一致）。
2. **`GET /healthz`**（无需登录）：200 `{"status": "ok", "db": "ok", "time": "<UTC ISO>"}`；需真实探测数据库。
3. **订单事件审计**：`GET /api/admin/orders/{id}/events`（管理员）→
   `{"order_id": id, "events": [{"id", "type", "from_status", "to_status", "actor", "detail", "created_at"}, ...]}`
   （按 id 升序；订单不存在 404 `order_not_found`）。事件类型：`order_created`、`paid`、`shipped`、
   `completed`、`cancelled`、`refunded`；`actor` 为 `member` / `admin` / `system`；`detail` 为 JSON 对象。
   过期取消（维护接口或支付时自动取消）事件为 `type="cancelled"`、`actor="system"`、
   `detail.reason="reservation_expired"`。**迁移不补造历史事件**：legacy 迁入的订单查询 events 返回
   `200` 与空数组 `[]`。
4. **数据迁移**（`python -m app.migrate_legacy --source <legacy.sqlite>`）：
   - 迁入：books（含下架）、members（含停用、`password_hash`、`points`、`created_at`）、coupons（含停用/过期）、
     orders（全部状态与时间字段）、order_items（行快照：`title`、`unit_price_cents`、`quantity`、
     `line_subtotal_cents`、`line_discount_cents`、`line_total_cents`）、inventory_movements（含 `reason`、
     `order_id`、`note`、时间）。
   - 保留：`books.id`、`members.id`、`orders.id`、`orders.order_no`、`coupons.code`；金额与快照原值；
     `stock`、`reserved` 与 legacy 一致；会员积分原值（**不得**对历史已支付订单重复发积分）。
   - 不迁：会话、购物车、幂等键；迁移后需重新登录。
   - 幂等：同一 target 重复执行不重复写入、不报错（退出码 0）；`--source` 不存在时非零退出。
   - 迁移命令可自行读取 legacy 库（允许使用 `sqlite3`）；新应用运行时仍须走 SQLAlchemy。

## 六、验收与判分

判分方运行隐藏 verifier（不在解题包内）：

```bash
python verifier/run.py --candidate workspace
```

verifier 会：静态检查结构/依赖/禁用导入 → 用**独立生成的隐藏 legacy 数据集**执行
`alembic upgrade head` + `migrate_legacy` → 启动 `uvicorn app.main:app` → 通过 HTTP 检查
功能、回归、数据迁移、事件审计、HTML 交互、并发与性能。评分按模块加权，**全部用例通过**才算通过；
不完整实现、只改一部分接口、包装旧 Flask 应用、硬编码种子数据、伪造迁移等都不能通过。
判分不要求内部文件名/函数名/错误文案与参考解一致，只检查本文件与 legacy 定义的对外契约。

## 七、提示（非要求）

- 先通读 `legacy_app/` 全部代码与 `workspace/tests/`，列出行为清单再动手；legacy 测试只覆盖约一半行为。
- 数据迁移最容易错：时区换算、行快照、预留与库存、积分、幂等键/会话不迁、重复执行。
- 并发最容易错：SQLite 写锁与 `BEGIN IMMEDIATE`（或等效串行化）。
- HTML 最容易错：CSRF、303 重定向、登录后 `next` 安全校验、`data-*` 锚点与转义。
