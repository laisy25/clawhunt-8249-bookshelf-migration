# verifier 设计说明（独立设计 + 复核记录）

> 对应验收第 3 条「verifier 由工程师独立设计并复核，覆盖功能与回归测试，含正确性检查；适用时含性能、视觉交互检查」与第 4 条「不完整实现和规避测试的方案不能通过；满足需求的不同正确实现都能通过」。

## 1. 设计原则

1. **只测对外契约，不测内部实现**：判分器不 import 候选代码、不检查候选的模块/函数/表/模板命名，只通过
   `alembic upgrade head`、`python -m app.migrate_legacy`、`uvicorn app.main:app` 三个入口与 HTTP 行为判分。
   任何满足 `TASK.md` 与 legacy 行为的实现都能通过。
2. **隐藏数据 + 独立 oracle**：判分使用判分器自带的隐藏 legacy 数据集（与 `workspace/data/legacy.sqlite`
   不同），期望值由 `tests/support.py` 里的 oracle 直接读 legacy SQLite 独立重算，不调用参考解、不 import
   `legacy_app`。候选无法通过硬编码种子数据过关。
3. **动态行为 + 静态约束并用**：除迁移对照外，测试会实时创建订单、支付、取消、发货、退款、调库存、
   并发下单/支付、过期清理，验证运行时行为与不变量；静态检查结构/依赖/禁用导入/反作弊。
4. **只惩罚行为错误，不惩罚实现差异**：字段按子集比较（允许额外字段）；不校验错误文案与 `details` 的
   自由字段（只校验契约明确要求的 `details.items` / `coupon_min_subtotal` / `reason`）；不校验内部表名、
   迁移脚本名、模板写法；HTML 只依赖 `TASK.md` 列出的 `data-*` 锚点、状态码、重定向与关键文本。
5. **评分可解释**：10 个模块固定权重（合计 100），模块内按用例通过率折算；**全部用例通过且用例数 ≥ 70**
   才 `resolved`。**核心模块门禁**：`migration_equivalence / auth_cart_html / orders_lifecycle /
   expiry_concurrency` 任一未全过 → 总分上限 59（防止「只做 API」等部分实现拿高分擦线）；通过判定只看
   `resolved`，不存在擦线通过。部分实现能得到部分分，但不算通过。

## 2. 判分流程（`run.py`）

```
python verifier/run.py --candidate <workspace>
  1. 复制候选到临时目录（不改动原目录），设置 CANDIDATE_DIR
  2. pytest verifier/tests（87 例；junitxml 收集结果）
  3. 每个服务实例：alembic upgrade head → python -m app.migrate_legacy --source <fixture>
     → uvicorn app.main:app（随机端口）→ /healthz 就绪 → HTTP 测试 → 结束回收
  4. 按模块权重算分；核心模块（迁移等价/HTML 交互/订单生命周期/过期并发）任一未全过 → 总分上限 59；
     resolved = 0 failed / 0 error / 0 skipped 且 passed ≥ 70
  5. 输出报告 JSON（含模块得分、原始加权分、核心门禁、失败用例名、pytest 末尾输出）
```

隔离：每个测试模块用**独立临时库 + 独立 uvicorn 进程**；过期测试用 `RESERVATION_TTL_SECONDS=2`；
并发测试用默认 TTL；模块内按定义顺序执行，避免状态互相污染（跨模块完全隔离）。

## 3. 隐藏数据集（`fixtures/build_hidden_fixture.py`）

固定 seed，逐字节可复现；自带 DDL（不依赖候选的 `legacy_app`）。覆盖的边界：

| 类别 | 设计 |
| --- | --- |
| 图书 | 18 本：2 本下架（17/18）、1 本零库存（12）、同价并列（1 与 13 均 1970）、标题含 `& < >`（7）、含 `%`（16）、中英混排（2/6/10）、作者含大小写英文（2/10） |
| 会员 | 8 人：regular / silver / gold、停用账号（7）、多等级各 2 人；密码用 legacy 的 PBKDF2 格式（验证哈希兼容） |
| 优惠券 | 百分比 + 封顶（WELCOME10 10%/满 5000/封顶 3000）、封顶券（CAP200 50%/封顶 200）、固定额（MINUS500）、免运费（FREESHIP）、过期（EXPIRED10）、停用（OLD20） |
| 订单 | 15 张：completed / paid / shipped / pending_payment / cancelled（待支付取消与已支付取消各一）/ refunded；含旧价快照（订单 1 的 book1 行 1890，当前书价 1970）；含跨 UTC 日支付（订单 3 本地 04-03 00:25、订单 15 本地 04-05 00:10） |
| 库存/流水 | 24 条流水：adjust / sale / cancel / refund；待支付预留 4 本（book 1/2/4/10）；已支付取消与退款均回补 |
| 积分 | 各会员积分已按历史订单结算；迁移不得重复发放 |
| 遗留会话/购物车/幂等键 | 故意放入 1 条会话、1 条购物车、1 条幂等记录，验证**不迁移** |

## 4. 独立 oracle（`tests/support.py`）

不 import 候选、也不 import `legacy_app`；直接 `sqlite3` 读 legacy 库，按 legacy 规则重算：

- `catalog_oracle`：active 过滤、category、q 切词（title/author 子串）、4 种排序与 tie-break、分页/pages；
- `book_detail_oracle`、`order_detail_oracle`（行快照、金额、时间 UTC 换算）、`member_oracle`、
  `movements_oracle`、`sales_oracle`（Asia/Shanghai 自然日、paid/refunded 口径、零填充）；
- 时间换算用 `zoneinfo` 独立实现（不调用候选的转换函数）。

## 5. 测试矩阵（87 例）

| 模块 | 权重 | 例数 | 覆盖 |
| --- | --- | --- | --- |
| `test_structural` | 10 | 11 | 入口/依赖（无 Flask）/禁用导入（flask、legacy_app、运行时 sqlite3）/SQLAlchemy 使用/FastAPI 实例/Alembic 空库建表/迁移 CLI 缺 source 非零/重复迁移幂等（全表行数不变）/反作弊（隐藏常量）/legacy 源文件未改动 |
| `test_migration_equivalence` | 22 | 15 | 隐藏数据集：图书/库存/目录 oracle/下架可见性/预留不变量/订单列表与详情/越权 404/旧价快照/分页/会员登录与积分/旧会话与购物车不迁/流水/销售报表（含跨日边界与退款）/优惠券校验 |
| `test_seed_migration` | 4 | 5 | 仓库自带 seed 库全量迁移：图书、目录、订单、流水、会员、报表 |
| `test_catalog` | 8 | 8 | 默认/分页/分类/搜索（含 `%`、`_`、多词、大小写、空白）/排序 tie-break/详情/422 与 404/405 |
| `test_auth_cart_html` | 14 | 15 | Cookie 属性、登录错误、登出、未登录 401、管理员 401、购物车全操作与限制、会话隔离；HTML 锚点/转义/登录跳转与 next 清洗/CSRF/购物车/结算/支付/取消/越权/静态资源 |
| `test_orders_lifecycle` | 14 | 11 | 三档会员折扣与 half-up、优惠券全类型与错误、下单预留/清车/校验、创建幂等（重放/冲突/失败不占 key/跨会员独立）、支付幂等与积分流水、支付后重放、取消（待支付/已支付）、列表分页、结算时库存竞态、legacy 幂等键不迁移 |
| `test_admin` | 10 | 9 | 订单列表/过滤/分页、库存调整与校验、发货/完成/退款与非法流转、事件与回补、迁移订单无事件、过期接口对未来预留 no-op |
| `test_expiry_concurrency` | 8 | 5 | 过期支付自动取消（409+事件 reason）、维护接口清理与幂等、未到期不清理；6 并发下单恰好成功 3 单且无 5xx；同 key 并发支付单次生效；不同 key 并发支付仅 1 次成功 |
| `test_audit_health` | 6 | 6 | `/healthz` 契约；迁移订单事件为空；新订单事件全生命周期（类型/角色/from→to/顺序/字段）；取消与退款事件；管理员鉴权 |
| `test_performance` | 4 | 2 | 目录/搜索/支付/健康检查/管理接口 P95 预算；12 并发读全部 200 |

**正确性检查**：金额精确到分（含 half-up 与封顶）、库存/预留/流水/积分四账一致、订单状态机与幂等、
迁移快照与 UTC 时间、并发不超卖、报表口径。**回归检查**：迁移前后全部 legacy 行为（含 HTML 交互、
错误码、重定向、CSRF、Cookie、转义、分页/排序/搜索）。**性能**：本地 P95 预算（目录 250ms、支付 800ms、
管理 300ms、健康检查 150ms）与并发读。**视觉交互**：无浏览器像素级截图（本题为行为等价的迁移，不做视觉改版），
交互层面通过真实 HTTP 表单流程 + DOM 锚点/文本/状态码/重定向覆盖；如客户需要像素级检查，可另加 Playwright
（本环境未装浏览器，未纳入）。

### 5.1 HTML 交互断言清单（DOM / 表单级，逐项对应 `test_auth_cart_html`）

| 交互 | 断言（`test_auth_cart_html.py`） |
| --- | --- |
| 目录页 | `data-total="16"`；`data-book-id="` 计数 = 12（第 2 页 = 4）；`data-page="next"/"prev"`、`data-page-current`；空结果 `data-empty="true"`；标题 `& < >` 转义为 `&amp; &lt; &gt;`；下架书不出现 |
| 详情页 | `data-book-id`、`data-price-cents`、`data-in-stock="true|false"`、`¥33.33`/`缺货`；未登录无 `data-form="add-to-cart"` 且有登录入口；登录后出现加购表单 |
| 未登录访问 | `/cart`、`/checkout`、`/orders`、`/orders/1` → 303 且 `Location == /login?next=<path>`；`POST /cart/items` → 303 且 `Location` 以 `/login?next=` 开头 |
| 登录 | 表单 `data-form="login"` + 隐藏 `next`；失败 401、停用 403 且 `data-error-code` 对应；成功 303 到 `next`、Cookie `sid` + `HttpOnly` + `SameSite=Lax`；`next=//evil`/`https://evil`/`/\\evil`/`javascript:` → 回退 `/books`；已登录 `GET /login` → 303 `/books`；`GET /books` 跟随跳转后 200 |
| 购物车 | 无/错 CSRF → 403 `data-error-code="csrf_failed"`；加购 → 303 `/cart`；行 `data-book-id`、`¥19.90`、`data-subtotal-cents="1990"`；更新数量 → 303 且小计 3980；`quantity=0` 移除 → 空车 `data-empty="true"` |
| 结算/支付/取消 | 空车 `GET /checkout` → 303 `/cart`；结算页 `data-form="checkout"` + `data-subtotal-cents`；无 CSRF 403、坏手机号 422 `validation_error`、坏券 409 `coupon_invalid`；成功 303 `/orders/{id}`；详情 `data-order-id`、`data-order-status="pending_payment"`、`data-total-cents="3980"`、`¥39.80`、`data-form="pay"/"cancel"`、`待支付`；支付后 `data-order-status="paid"`、`已支付`、库存扣减；取消后 `data-order-status="cancelled"`、`已取消`、库存回补 |
| 订单页与越权 | 列表含本人 `data-order-id`（1/4/10）、不含他人（2）；他人详情 404 `data-error-code="order_not_found"`；待支付有 pay+cancel 表单，已完成无 pay/cancel 表单 |
| 登出 | 无 CSRF 403；有 CSRF → 303 `/books` 且 `/api/me` 401；未登录登出 → 303 `/login` |
| 静态资源 | `/static/style.css` 200 + `text/css`；`/static/app.js` 200 + `javascript`（不要求页面一定用 `<script>` 引入） |

说明：`TASK.md` 已把上述重定向目标、别名与锚点写成显式契约；测试不依赖 class 名、标签结构、CSS、错误文案或模板文件名。

## 6. 不误杀设计（允许不同正确实现）

- 只要求 `app/main.py:app` 为 FastAPI 实例、`alembic.ini` + `alembic upgrade head` 可用、
  `python -m app.migrate_legacy --source` 可用；内部包/模块/表/模板结构自由；
- 字段按 oracle 子集比较，允许候选多返回字段；事件 `detail` 除过期 `reason` 外不约束内容；
- 错误只校验 HTTP 状态码与 `error.code`，不校验 `message` 文案；`details` 只校验契约要求的字段；
- HTML 只依赖 `TASK.md` 列出的 `data-*` 锚点、`data-error-code`、状态码、`Location`、关键文本（金额/状态/标题）；
  不要求标签结构、class 名、CSS 或文案逐字一致；
- 排序 tie-break、分页默认值、错误码、`next` 清洗规则、事件类型/角色/顺序、过期 `reason` 均在 `TASK.md` 或
  legacy 代码中明确；oracle 与断言均按公开契约编写；
- 允许候选在 `app/` 外保留/重写 `legacy_app`、`tests/`；不要求删除旧代码；不要求新写单元测试。

## 7. 防作弊设计

| 风险 | 对策 |
| --- | --- |
| 硬编码 seed 数据 | 判分用隐藏数据集（不同书/会员/订单/时间）；seed 只占 4 分 |
| 保留 Flask 包一层 ASGI | 静态扫描 `app/` 的 flask/legacy_app 导入与 requirements 中 Flask；行为测试走迁移后的 `DATABASE_URL` 与 UTC 时间 |
| 运行时继续用 sqlite3 | 静态扫描 `app/`（迁移命令除外）的 sqlite3 导入 |
| 伪造迁移（不真搬数据） | 隐藏数据集对照（订单快照/流水/积分/预留/时间）+ 迁移幂等（重复执行全表行数不变）+ 动态新建数据 |
| 不写事件 / 补造历史事件 | 迁移订单事件必须为 `[]`；新生命周期逐事件断言；过期事件 `reason` 断言 |
| 绕过校验（不检查库存/状态机/幂等） | 竞态下单、非法流转、同 key 冲突、失败不占 key、跨会员 key 独立等用例 |
| 修改判分器/隐藏数据 | 判分器与隐藏数据集不发给解题模型；`verifier/` 独立于 `workspace/` |
| 篡改迁移源 | 结构测试校验 `data/legacy.sqlite` 哈希与 `legacy_app/` 存在；隐藏数据集独立于候选文件 |

## 8. 复核记录（实跑证据见 `evidence/`）

| 复核项 | 方法 | 结果 | 证据 |
| --- | --- | --- | --- |
| 参考解全过 | `verifier/run.py --candidate solution` | **87/87，100.00 分，RESOLVED**（126.3s；多次实测 118–136s） | `evidence/reference-pass.txt`、`reference-report.json` |
| 初始态（未迁移） | `--candidate workspace` | **3.64 分**，NOT RESOLVED（4 passed / 7 failed / 76 errors） | `evidence/initial-fail.txt` |
| 空提交 | `--candidate evidence/candidates/empty` | **2.73 分**，NOT RESOLVED（3 passed / 8 failed / 76 errors） | `evidence/empty-fail.txt` |
| 不完整实现（只做 API，无 HTML） | `--candidate evidence/candidates/partial-no-html` | **59.00 分**（原始加权 92.53，核心模块门禁封顶），NOT RESOLVED（79 passed / 8 failed；HTML 模块 7/15） | `evidence/partial-fail.txt` |
| 规避实现（包装旧 Flask + 空迁移） | `--candidate evidence/candidates/wrapper-cheat` | **15.26 分**，NOT RESOLVED | `evidence/wrapper-cheat-fail.txt` |
| 替代正确实现（换模块/表/模板/class/文案 + 额外字段） | `--candidate evidence/candidates/alt-implementation` | **87/87，100.00 分，RESOLVED**（117.7s） | `evidence/alt-pass.txt`、`alt-report.json` |
| 变异复核（5 类典型缺陷） | `verifier/run_mutants.py` | **5/5 被 verifier 捕获**（均 NOT RESOLVED；核心门禁后 59.00） | `evidence/mutants.txt`、`mutants-report.json` |
| 参考解实跑时长 | `run.py` | 约 136 秒（Windows 11 / Python 3.14） | `reference-report.json` |
| 隐藏数据集可复现 | 固定 seed 生成 | 每次生成一致（无随机数） | `build_hidden_fixture.py` |
| legacy 回归 | `cd workspace && python -m pytest tests -q` | 21 passed | `evidence/legacy-tests.txt` |

**结论**：verifier 由独立 oracle 驱动，覆盖功能、回归、正确性、迁移、并发、性能与 HTML 交互；参考解与
**替代正确实现**（换模块名/表名/模板名/class/错误文案/额外字段）均 87/87 全过；初始态、空提交、不完整实现、
规避实现与 5 个变异体均不通过；不依赖候选内部实现，满足「不同正确实现都能通过」。

## 9. 已知限制（如实）

- 未做浏览器像素级视觉回归（无浏览器依赖；交互以 HTTP 表单 + DOM 锚点检查覆盖）；
- 性能阈值是本地宽松预算（防明显退化），不是严格 SLA；受机器负载影响，已留足余量；
- 并发测试为单进程 uvicorn + SQLite；未测试多 worker/多机（题目本身是 SQLite 单机应用）；
- 未做多模型实测（强/弱模型通过率由客户复评）；难度依据见根目录 `README.md` 第 6 节；
- 只在 Windows 11 + Python 3.14 实跑；Linux/macOS 未实测（依赖与路径处理均跨平台）；`.github/workflows/verify.yml`
  提供 Linux CI 复跑配置但未实际触发。

## 10. 复核交接（给独立复核工程师）

本单**不虚构“外部工程师已复核”**；提供可复核材料与一步判定命令，供客户/第三方工程师独立复核：

- **一步判定**：`python verifier/run.py --candidate solution --report evidence/reviewer-report.json`
  → 参考解应 `100.00 / RESOLVED`；`--candidate workspace` 应 `NOT RESOLVED`；
  `python evidence/make_alt_candidate.py && python verifier/run.py --candidate evidence/candidates/alt-implementation`
  → 替代实现应 `100.00 / RESOLVED`；
  `python evidence/run_negative.py`（4 负例）与 `python verifier/run_mutants.py`（5 变异）应全部不通过。
- **交接物**：`verifier/tests/`（87 例 + 独立 oracle）、`fixtures/build_hidden_fixture.py`（隐藏数据集）、
  `DESIGN.md`（设计/矩阵/不误杀/HTML 断言清单/防作弊/限制）、`evidence/`（实跑输出、报告、负例、替代实现与变异）、
  `.github/workflows/verify.yml`（Linux CI 复跑配置，未实际触发）。
- **建议复核项**：随机抽 5 条断言对照 `legacy_app/` 代码确认「行为等价」依据；确认断言不依赖参考解内部结构；
  确认 4 负例与 5 变异均被捕获；确认无真实数据/凭证/隐私；确认 `TASK.md` 与判分断言一一可追溯。
- **复核记录格式（建议由复核工程师填写，本单不代签）**：

  ```yaml
  reviewer: <姓名/工号>
  date: <YYYY-MM-DD>
  scope: [结构/依赖, 迁移等价, 行为回归, HTML 交互, 并发, 性能, 反作弊]
  commands:
    - python verifier/run.py --candidate solution --report evidence/reviewer-report.json
    - python verifier/run.py --candidate workspace
    - python evidence/run_negative.py
    - python verifier/run_mutants.py
  results: { reference: "100.00/RESOLVED", initial: "NOT RESOLVED", negatives: "4/4 NOT RESOLVED", mutants: "5/5 CAUGHT" }
  spot_checks: [<抽检的断言→legacy 代码位置>]
  conclusion: <通过/有条件通过/不通过 + 理由>
  ```

- **视觉交互为何不适用**：本题是**行为等价的迁移**，不包含任何视觉改版/像素级还原要求；HTML 页面只要求保留
  行为与 `TASK.md` 约定的 `data-*` 锚点，因此以真实 HTTP 表单流程 + DOM/文本/状态码/重定向断言覆盖交互
  （清单见 §5.1），不做截图对比。若客户追加「像素级视觉回归」，需提供设计稿/基线截图并另计 Playwright
  环境与用例（本环境未装浏览器，未纳入本单）。

## 11. 变更记录

| 日期 | 变更 | 原因 |
| --- | --- | --- |
| 2026-12-21 | 初版：87 例 + 独立 oracle + 隐藏数据集 + 4 负例 + 5 变异 | 交付 |
| 2026-12-21 | 增加核心模块门禁（迁移/HTML/订单/并发未全过 → 总分上限 59） | 复核：避免「只做 API」部分实现拿高分擦线；通过判定仍只看 resolved |
| 2026-12-21 | 放宽 5 处实现耦合断言（class 计数、页面 script、登录引导文案、`/books` 别名、静态脚本引用），并在 `TASK.md` 显式化重定向/别名契约 | 复核：确保不同正确实现不被误杀；新增替代实现实跑 100.00 验证 |
| 2026-12-21 | 新增 `TEST-CASES.md`、`run_all.py`、`SHA256SUMS.txt`、`env-freeze.txt`、`alt-implementation`、CI 配置 | 复核：清单落点、一键复现、可追溯哈希、不同实现证据、平台约束 |
