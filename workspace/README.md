# 拾页书店 · 订单与库存系统（legacy Flask 单体）

这是迁移前的现有系统：Flask 3 + 原生 `sqlite3` + Jinja2 服务端模板 + 合成业务库。
**它当前的行为就是迁移后的验收基准**（细节以代码为准；`tests/` 只覆盖一部分）。

## 快速启动

```bash
cd workspace
python -m pip install -r requirements.txt
python scripts/seed_legacy.py --out data/legacy.sqlite   # 可选：重建合成数据库（仓库已带一份）
python run_legacy.py                                      # http://127.0.0.1:5000
```

环境变量：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `LEGACY_DB_PATH` | `data/legacy.sqlite` | legacy 数据库路径 |
| `ADMIN_TOKEN` | `dev-admin-token` | 管理员 `X-Admin-Token` |
| `RESERVATION_TTL_SECONDS` | `1800` | 待支付订单预留时长（秒） |
| `SESSION_TTL_SECONDS` | `86400` | 登录会话有效期（秒） |
| `PORT` / `HOST` | `5000` / `127.0.0.1` | `run_legacy.py` 监听地址 |

跑测试（每个用例使用独立临时库，不会改动 `data/legacy.sqlite`）：

```bash
cd workspace
python -m pytest tests -q
```

## 演示账号（全部为合成数据）

密码统一为 `Shiye@2026`：

| 邮箱 | 昵称 | 会员等级 |
| --- | --- | --- |
| `reader@example.test` | 林小满 | regular |
| `silver@example.test` | 周予安 | silver |
| `gold@example.test` | 陈知微 | gold |
| `reader2@example.test` | 赵一苇 | regular |
| `silver2@example.test` | 沈青禾 | silver |
| `inactive@example.test` | 停用账号 | regular（已停用） |

管理员接口用请求头 `X-Admin-Token: dev-admin-token`（或环境变量 `ADMIN_TOKEN` 的值）。

## 目录

```
legacy_app/
  __init__.py     应用工厂、模板过滤器、统一错误处理
  db.py           SQLite 连接、表结构 DDL、Asia/Shanghai 本地时间工具
  errors.py       ApiError
  auth.py         密码哈希（PBKDF2-HMAC-SHA256）、会话、CSRF、管理员鉴权、next 校验
  pricing.py      会员折扣、优惠券、运费、half-up 取整
  catalog.py      搜索/筛选/排序/分页
  cart.py         购物车（按会话存储，不预占库存）
  orders.py       下单、支付、取消、过期清理、状态流转、幂等
  admin.py        管理员图书/库存流水/销售报表
  api.py          /api/* JSON 接口
  web.py          HTML 页面
  seed.py         合成种子数据（24 本书、6 个会员、5 张券、10 张订单）
  templates/      Jinja2 模板
  static/         style.css、app.js
scripts/seed_legacy.py   生成 data/legacy.sqlite
data/legacy.sqlite       已生成好的合成业务库（含 24 本书、6 会员、5 券、10 订单、16 行订单明细、17 条库存流水）
tests/test_legacy.py     21 个回归用例（覆盖主要流程与部分边界）
run_legacy.py            启动脚本
```

## 业务规则要点（完整细节读代码）

- 金额全部为整数「分」；会员折扣按行计算（regular 0% / silver 5% / gold 10%），
  `percent_of(x, p) = (x * p + 50) // 100`（half-up）。
- 优惠券在会员折扣后的商品小计上计算；`WELCOME10`（10%，满 5000 分，封顶 3000 分）、
  `FREESHIP`（免运费）、`MINUS500`（减 500 分，满 3000 分）、`EXPIRED10`（已过期）、`OLD20`（已停用）。
- 运费：会员折扣后小计 ≥ 9900 分免运费，否则 800 分。
- 库存：`stock` 在库总数、`reserved` 待支付预占、可售 = `stock - reserved`。
  下单预占；支付时 `reserved -= qty` 且 `stock -= qty`；待支付取消/过期只释放预留；
  已支付取消与退款回补 `stock`。所有库存变化写 `inventory_movements`（`sale` / `cancel` / `refund` / `adjust`）。
- 订单状态机：`pending_payment → paid → shipped → completed`，`pending_payment/paid → cancelled`，
  `shipped/completed → refunded`。
- 支付幂等键必填；下单幂等键可选；同 key 不同请求体/不同订单 409。
- 时间在 legacy 中以 Asia/Shanghai 本地无时区字符串存储（`YYYY-MM-DD HH:MM:SS`）。
- 错误统一为 `{"error": {"code", "message", "details?"}}`；HTML 错误页带 `data-error-code`。
- 完整行为以 `legacy_app/` 代码为准（本 README 只是导览，不是规范）。

## 数据说明

`data/legacy.sqlite` 与 `legacy_app/seed.py` 生成的数据**全部为合成数据**：书名/作者为公开出版物信息，
会员、订单、地址、手机号、邮箱、ISBN 均为虚构占位（`.test` 域名、`1380000000x` 号段），
不含任何真实个人隐私、真实交易或生产数据。详见仓库根目录 `SOURCES.md` 与 `RIGHTS.md`。
