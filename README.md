# ClawHunt #8249 · 全栈 Coding 复杂任务（重构迁移）· 拾页书店订单与库存系统

> **一句话选题**：把一家独立书店的 Flask 3 + 原生 `sqlite3` + Jinja2 订单库存单体，**行为等价**地重构迁移到
> FastAPI + SQLAlchemy 2.0 + Alembic 分层架构，并完成历史业务数据迁移、UTC 时间统一与订单事件审计。
>
> **语言**：Python 3.11+（实测 3.14.0）｜**软件形态**：全栈 Web（服务端渲染 HTML + JSON API + SQLite + CLI）｜
> **应用领域**：图书零售 / 电商订单与库存中台｜**题目类型**：重构迁移（行为等价 + 数据迁移 + 回归保护）
>
> **交付仓库**：https://github.com/laisy25/clawhunt-8249-bookshelf-migration

## 1. 这道题是什么

客户要的是一道**完整的 benchmark 题**（不是做一个业务系统）。本仓库交付 5 部分 + 证据 + 来源授权：

| 交付物 | 位置 | 说明 |
| --- | --- | --- |
| 任务说明 | [`TASK.md`](TASK.md)（`workspace/TASK.md` 同文） | 发给解题模型的任务书：目标栈、入口/环境变量契约、行为等价范围、新增要求、HTML 锚点、判分方式 |
| 初始 workspace | [`workspace/`](workspace/) | 可独立启动的 legacy Flask 单体 + 合成业务库（24 书/6 会员/5 券/10 订单/17 流水）+ 21 个旧测试 + seed 脚本 + README |
| 参考解 | [`solution/`](solution/) | 完整可运行的新栈实现：FastAPI + SQLAlchemy 2.0 + Alembic（10 表）+ 数据迁移 CLI + 事件审计 + HTML 模板 |
| verifier | [`verifier/`](verifier/) | 隐藏判分器：独立 oracle + 隐藏数据集 + 87 个用例（10 模块加权 100 分）+ 变异复核 + 设计/复核记录 |
| 来源与授权 | [`SOURCES.md`](SOURCES.md)、[`RIGHTS.md`](RIGHTS.md)、[`LICENSE`](LICENSE) | 代码 MIT + 合成数据 CC0；依赖 BOM 与许可证；AI 训练/评测/改写授权；无真实数据/隐私/凭证 |
| 证据 | [`evidence/`](evidence/) | 参考解全过、初始态/空提交/不完整/规避实现失败、替代实现全过、5 个变异复核、legacy 回归、负例生成与复跑脚本、`run_all.py` 一键复跑、`SHA256SUMS.txt`、`env-freeze.txt` |
| 用例清单 | [`verifier/TEST-CASES.md`](verifier/TEST-CASES.md) | 87 个隐藏判分用例（按 10 模块）+ 21 个旧测试的逐项名称 |
| CI 配置 | [`.github/workflows/verify.yml`](.github/workflows/verify.yml) | Linux（ubuntu-latest / Python 3.12）复跑配置（**未实际触发**，供客户/复核方一键复现） |

**解题包边界**：发给解题模型的只有 `workspace/` + `TASK.md`；`solution/`、`verifier/`、`evidence/` 是出题方与判分方材料。

### 初始 workspace 清单（供第三方核对）

- 业务模块（8 个，`workspace/legacy_app/`）：`db.py`、`errors.py`、`auth.py`、`pricing.py`、`catalog.py`、`cart.py`、`orders.py`、`admin.py`
- 路由蓝图（2 个）：`api.py`（`/api/*`）、`web.py`（HTML）；应用工厂：`__init__.py`；种子数据：`seed.py`
- 模板（9 个，`workspace/legacy_app/templates/`）：`base.html`、`catalog.html`、`book.html`、`cart.html`、`checkout.html`、`orders.html`、`order.html`、`login.html`、`error.html`
- 静态资源（2 个）：`static/style.css`、`static/app.js`
- 旧测试（21 个，`workspace/tests/test_legacy.py`，`pytest` 收集 21 项）：目录/分页/校验、登录/登出、购物车、定价 half-up、优惠券、下单/幂等、支付/积分/流水、取消、过期、管理员流转、库存调整、销售报表、HTML 流程、开放重定向、越权、并发不超卖
- 数据与脚本：`workspace/data/legacy.sqlite`、`workspace/scripts/seed_legacy.py`、`workspace/run_legacy.py`、`workspace/requirements.txt`

## 2. 怎么跑（3 分钟上手）

环境：Python 3.11+（目标平台跨平台；本机在 **Windows 11 + Python 3.14.0** 实测，Linux/macOS 未实测）；
依赖见 `workspace/requirements.txt`（旧系统）与 `solution/requirements.txt`（新栈）。公开包：
`fastapi 0.141.1`、`uvicorn 0.34.0`、`SQLAlchemy 2.1.9`、`alembic 1.20.1`、`Jinja2 3.1.6`、`pydantic 2.13.5`、
`tzdata 2025.3`、`httpx 0.28.1`、`pytest 9.2.0`；旧系统另需 `Flask 3.1.3`。**不需要 Docker、云账号或任何外部服务**。

**判分环境要求**：Python 3.11+；pip 公共源（安装上述公开包后全程离线，运行时不联网）；`zoneinfo` 为标准库，
时区数据由 `tzdata` 提供（Windows 上必需，已固定 `tzdata==2025.3`）；路径统一用 `pathlib`，Windows 反斜杠在
`DATABASE_URL` 中转为 POSIX 斜杠；判分器给每个服务随机端口与独立临时库，不依赖固定端口/路径。
本机验证环境快照见 `evidence/env-freeze.txt`；关键交付物哈希见 `evidence/SHA256SUMS.txt`（40 项）。

```bash
# 0) 安装依赖（一次性）
python -m pip install fastapi==0.141.1 uvicorn==0.34.0 SQLAlchemy==2.1.9 alembic==1.20.1 \
  Jinja2==3.1.6 pydantic==2.13.5 httpx==0.28.1 pytest==9.2.0 Flask==3.1.3

# 1) 旧系统可独立启动（初始 workspace）
cd workspace && python -m pytest tests -q          # 21 passed（旧系统回归）
python run_legacy.py                               # http://127.0.0.1:5000

# 2) 参考解：迁移 + 启动 + 判分（在仓库根目录）
cd ..
python verifier/run.py --candidate solution        # 期望：87 passed / 100.00 / RESOLVED（约 2 分钟，实测 118–136s）
python verifier/run.py --candidate workspace       # 初始态：3.64 / NOT RESOLVED
python evidence/run_negative.py                    # 初始/空提交/不完整/规避实现 四个负例（均不通过）
python verifier/run_mutants.py                     # 5 个变异体：5/5 被 verifier 捕获
python evidence/make_alt_candidate.py && \
  python verifier/run.py --candidate evidence/candidates/alt-implementation   # 替代实现：100.00 / RESOLVED
python evidence/run_all.py                         # 一键复跑全部证据（约 25 分钟；写 run-all-summary.json + SHA256SUMS.txt）

# 3) 手工跑参考解（可选）
cd solution
export DATABASE_URL="sqlite:///$(pwd)/data/store.sqlite"
python -m alembic upgrade head
python -m app.migrate_legacy --source data/legacy.sqlite
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000   # / 与 /healthz
```

> 判分器会把候选目录复制到临时目录再跑（不改动候选）；每个测试模块使用独立临时 SQLite 库与独立 uvicorn 进程
> （随机端口）；跑完自动回收。`--report` 可输出 JSON 报告，`--keep` 保留临时副本。

## 3. 题目设计（为什么是「重构迁移」而不是机械改名）

legacy 系统是一个真实形态的单体：`pricing / catalog / cart / orders / auth / admin / api / web` 8 个模块、
9 个 Jinja2 模板、21 个旧测试、一份 24 本书的业务库。**旧代码与旧测试是行为唯一依据**，而旧测试只覆盖约一半行为。
迁移必须同时做到：

1. **框架迁移**：Flask → FastAPI（`uvicorn app.main:app`），单体路由拆成分层；配置走环境变量。
2. **数据访问迁移**：原生 `sqlite3` → SQLAlchemy 2.0 + Alembic（`alembic upgrade head` 空库建表；
   应用运行时不得直接 `import sqlite3`）。
3. **行为等价（核心难度）**：
   - 定价：会员折扣按行 half-up（`(x*p+50)//100`）、优惠券封顶/门槛/过期/免运费、运费阈值、行快照；
   - 库存四账：`stock` / `reserved` / 库存流水 / 会员积分，下单预占、支付扣减、待支付取消释放、已支付取消与退款回补；
   - 订单状态机与非法流转 409；幂等键（下单可选 / 支付必填；同 key 重放 200、不同 body/订单 409、失败不占 key、跨会员独立）；
   - 搜索/排序/分页 tie-break、`%`/`_` 字面量、大小写与多词；错误信封与错误码；
   - HTML：303 PRG、CSRF、Cookie 属性、`next` 开放重定向清洗、`data-*` 测试锚点、转义、登录跳转与越权 404。
4. **数据迁移（第二个难度高峰）**：`python -m app.migrate_legacy --source <legacy.sqlite>` 把 6 类业务表迁入新库：
   保留主键/`order_no`/行快照/金额/库存预留/积分/流水；Asia/Shanghai 本地时间 → UTC；
   **不迁**会话/购物车/幂等键；**不补造**历史事件；**不重复发积分**；重复执行幂等。
5. **新增要求**：`/healthz` 真实探测数据库；`GET /api/admin/orders/{id}/events` 订单事件审计
   （`order_created/paid/shipped/completed/cancelled/refunded`；过期取消 `actor=system`、`detail.reason=reservation_expired`）。
6. **并发正确性**：6 个并发下单抢 3 本库存，恰好 3 单成功、0 个 5xx、不超卖；同 key 并发支付只生效一次；
   不同 key 并发支付仅 1 次成功。

**难度目标（强模型通过率不高、轻量模型通过率很低）**：隐藏判分 87 例 / 10 模块；隐藏数据集与 seed 不同；
错一个 half-up、漏一个时区换算、把旧价快照按当前价重算、漏写过期事件、幂等只做一半、并发不串行化，都会失败。
依据见第 6 节与 `verifier/DESIGN.md`；**未做多模型实测**（由客户复评）。

## 4. verifier 与评分

- **独立 oracle**：`verifier/tests/support.py` 直接读 legacy SQLite，独立重算目录/订单/流水/会员/报表期望值；
  **不 import 候选代码、不 import `legacy_app`**。
- **隐藏数据集**：`verifier/fixtures/build_hidden_fixture.py` 固定 seed 生成（18 书/8 会员/6 券/15 订单/24 流水），
  覆盖下架、缺货、同价并列、标题含 `& < > %`、旧价快照、跨 UTC 日支付、退款、已支付取消、长期预留、停用会员/券。
- **判分**：`python verifier/run.py --candidate <dir>`；10 模块权重（structural 10、migration_equivalence 22、
  seed_migration 4、catalog 8、auth_cart_html 14、orders_lifecycle 14、admin 10、expiry_concurrency 8、
  audit_health 6、performance 4）；**0 failed / 0 error / 0 skipped 且用例数 ≥ 70 才 RESOLVED**。
  **核心模块门禁**：`migration_equivalence / auth_cart_html / orders_lifecycle / expiry_concurrency`
  任一未全过 → 总分上限 59（防止「只做 API」等部分实现拿高分擦线）；通过判定只看 `resolved`，不存在擦线通过。
- **不误杀**：只测对外契约；字段按 oracle 子集比较（允许额外字段）；不校验错误文案、内部表/模块/模板命名、
  事件 `detail` 内容（过期 `reason` 除外）；HTML 只依赖 `TASK.md` 列出的 `data-*` 锚点、状态码、`Location` 与关键文本
  （逐条 HTML 交互断言清单见 `verifier/DESIGN.md` 第 5 节；87 个用例名清单见 `verifier/TEST-CASES.md`）。
  **替代实现实跑**：`evidence/candidates/alt-implementation` 换掉了全部模块名、10 张表名、4 个模板名、HTML class、
  错误文案，并多返回额外字段、去掉页面 `<script>` 引用，仍 **87/87、100.00、RESOLVED**（`evidence/alt-pass.txt`、
  `alt-report.json`），坐实「不同正确实现都能通过」。
- **防作弊**：静态扫描 `app/` 的 Flask / `legacy_app` / 运行时 `sqlite3` 导入、依赖清单、隐藏常量与 legacy 源哈希；
  隐藏数据集 + 动态新建订单/支付/退款/调库存 + 重复迁移幂等 + 迁移订单事件必须为空。
- **性能与交互**：目录/搜索 P95 < 250ms、支付 P95 < 800ms、管理/健康检查 P95 < 300/150ms；12 并发读全 200；
  HTML 用真实表单流程 + DOM 锚点覆盖（**无浏览器像素级视觉检查**，如实说明）。

## 5. 实跑证据（`evidence/`）

| 场景 | 结果 | 证据 |
| --- | --- | --- |
| 参考解 `solution/` | **87/87，100.00 分，RESOLVED**（126.3s；多次实测 118–136s） | `reference-pass.txt`、`reference-report.json`、`tests.txt` |
| 初始态 `workspace/`（未迁移） | 3.64 分，NOT RESOLVED（4 passed / 7 failed / 76 errors） | `initial-fail.txt`、`initial-fail-report.json` |
| 空提交（空目录） | 2.73 分，NOT RESOLVED（3 passed / 8 failed / 76 errors） | `empty-fail.txt`、`empty-fail-report.json` |
| 不完整实现（只做 API，无 HTML） | **59.00 分**（原始加权 92.53，核心模块门禁封顶），NOT RESOLVED（79 passed / 8 failed；HTML 模块 7/15） | `partial-fail.txt`、`partial-fail-report.json` |
| 规避实现（包装旧 Flask + 空迁移 + 假 healthz） | 15.26 分，NOT RESOLVED | `wrapper-cheat-fail.txt`、`wrapper-cheat-fail-report.json` |
| 替代正确实现（换模块/表/模板/class/文案 + 额外字段） | **87/87，100.00 分，RESOLVED**（117.7s） | `alt-pass.txt`、`alt-report.json` |
| 变异复核（5 类典型缺陷） | 5/5 被 verifier 捕获（均 NOT RESOLVED；门禁后 59.00） | `mutants.txt`、`mutants-report.json` |
| 旧系统回归 | 21 passed | `legacy-tests.txt` |
| 隐藏数据集可复现 | 固定 seed，无随机数 | `build_hidden_fixture.py` |

## 6. 难度设计（为什么强模型通过率不高、轻量模型很低）

1. **隐藏断言密度高**：87 例覆盖约 30 类行为点；旧测试只覆盖其中约一半，其余必须从 legacy 代码里读出来
   （half-up 按行、券封顶/门槛、运费阈值、预占/回补、积分、幂等哈希、时区、`next` 清洗、错误码、tie-break）。
2. **行为等价 + 数据迁移 + 新要求三线并行**：任何一线漏掉都拿不到 RESOLVED；只做 API 不做 HTML 也失败
   （原始加权 92.53，核心模块门禁后 59.00）。
3. **迁移陷阱**：旧价快照（订单 1 的 book1 行 1890 vs 当前价 1970）、跨 UTC 日支付（本地 00:20 支付属于前一天 UTC）、
   已支付后取消的订单仍计入 gross、预留/积分不重复、会话/购物车/幂等键不迁、历史事件不补造、重复迁移幂等。
4. **并发正确性**：SQLite 下必须 `BEGIN IMMEDIATE` 或等效串行化，否则 6 并发抢 3 本会超卖或 5xx。
5. **变异复核**：向参考解注入 5 类典型缺陷（取整向下、快照按现价重算、幂等不校验请求体、时区不换算、漏写过期事件），
   **5/5 被 verifier 捕获**（详见 `evidence/mutants.txt`）；说明断言不是「摆设」。
6. **负例**：初始态 3.64、空提交 2.73、只做 API 59.00（门禁）、包装 Flask 规避 15.26；全部 NOT RESOLVED。

**如实说明**：未做多模型实测；难度依据是断言数量/陷阱清单/变异与负例复核。建议客户用强模型（如前沿通用模型）
与轻量模型各跑一轮：强模型预计能完成大部分 API 与迁移但易在行为细节/并发/HTML 上失分；轻量模型预计在迁移、
幂等、时区与并发上大量失败。

**多模型复评口径（可复现）**：把 `workspace/` + `TASK.md` 交给待测模型，要求其原地完成迁移并把结果目录交回；
判分方运行 `python verifier/run.py --candidate <模型产物目录> --report evidence/model-<name>.json`，记录 `score`、
`resolved` 与失败模块；`resolved=true` 记为通过，建议强/轻量模型各跑 3 次取通过率。本仓库不代跑模型、不预填通过率数字。

## 7. 来源与授权

全部代码原创（MIT）；全部数据合成（CC0）；无真实生产数据、有效凭证、个人隐私或第三方素材；依赖均为开源包
（MIT/BSD-3-Clause，清单与许可证见 `SOURCES.md`）。**明确允许用于 AI 模型训练、评测与改写加工**。
详见 [`SOURCES.md`](SOURCES.md)、[`RIGHTS.md`](RIGHTS.md)、[`LICENSE`](LICENSE)。

## 8. 已知限制（如实）

- 未做浏览器像素级视觉回归（环境未装浏览器；HTML 以真实表单流程 + DOM 锚点/文本/状态码检查覆盖）；
- 性能阈值是本地宽松预算（防明显退化），不是严格 SLA；
- 并发为单进程 uvicorn + SQLite（题目设定），未测多 worker/多机；
- 只在 Windows 11 + Python 3.14.0 实跑；Linux/macOS 未实测（路径/依赖已按跨平台处理）；
- 未做多模型实测（由客户复评）；隐藏数据集中的书名/作者/ISBN 全虚构，seed 中少量真实书名仅作事实性书目列举
  （可按 `SOURCES.md` 第 1 节替换）；
- 仓库提供 GitHub Actions 配置（`.github/workflows/verify.yml`）用于 Linux 复跑，但**未在 GitHub 上实际触发过**；
  Linux/macOS 实跑由客户/CI 完成（本机仅 Windows 11 实测）。

## 9. 仓库结构

```
TASK.md                  任务说明（发给解题模型）
workspace/               初始 workspace（legacy Flask 单体 + 业务库 + 旧测试 + seed）
solution/                参考解（FastAPI + SQLAlchemy 2.0 + Alembic + 迁移 CLI + 模板）
verifier/                隐藏判分器（run.py / tests / fixtures / run_mutants.py / DESIGN.md）
evidence/                实跑证据 + 负例候选与复跑脚本
SOURCES.md RIGHTS.md LICENSE   来源、授权与合规
```
