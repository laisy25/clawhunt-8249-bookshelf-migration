# verifier · 判分器使用说明

隐藏判分器：**87 个用例**，10 个模块加权（合计 100 分）。**全部通过且用例数 ≥ 70 才 `resolved`**；
核心模块（迁移等价 / HTML 交互 / 订单生命周期 / 过期并发）任一未全过时总分上限 59（防止部分实现擦线）。
详细设计与复核记录见 [`DESIGN.md`](DESIGN.md)。

## 运行

环境：Python 3.11+（实测 3.14.0），依赖见仓库根 `README.md`（fastapi / uvicorn / sqlalchemy / alembic / jinja2 / pydantic / httpx / pytest）。

```bash
# 在仓库根目录
python verifier/run.py --candidate solution        # 自检：参考解 → 应 100.00 / RESOLVED
python verifier/run.py --candidate workspace       # 初始态 → 应 NOT RESOLVED
python verifier/run.py --candidate <候选目录> --report out.json
```

- `--candidate`：待判分的 workspace（含 `app/`、`alembic.ini`、`requirements.txt`、`legacy_app/`、`data/legacy.sqlite`）。
- `--report`：把 JSON 报告写到文件（模块得分、失败用例、pytest 末尾输出）。
- `--keep`：保留临时副本（排查用）；`--timeout`：pytest 超时（默认 900s）。
- 退出码：`0` = RESOLVED；`1` = 未通过；`2` = 运行器错误。

判分器会把候选目录复制到临时目录再跑（不改动候选）；每个测试模块使用独立临时数据库与独立 uvicorn 进程
（随机端口）；跑完自动回收进程与临时目录。

## 结构

```
verifier/
  run.py                      判分入口（复制候选 → pytest → 加权计分 → 报告）
  run_mutants.py              变异复核（向参考解注入 5 类缺陷，确认 verifier 捕获）
  README.md / DESIGN.md       使用说明 / 独立设计与复核记录
  tests/
    conftest.py               夹具：隐藏数据集、候选服务工厂
    support.py                候选服务启动、HTTP 工具、独立 oracle（读 legacy 重算期望值）
    test_structural.py        结构/依赖/禁用导入/Alembic/迁移 CLI/反作弊
    test_migration_equivalence.py  隐藏数据集迁移等价性（15 例）
    test_seed_migration.py    仓库 seed 库迁移（5 例）
    test_catalog.py           目录/搜索/排序/分页/校验（8 例）
    test_auth_cart_html.py    认证/会话/购物车/HTML 交互（15 例）
    test_orders_lifecycle.py  定价/优惠券/下单/幂等/支付/取消/竞态（11 例）
    test_admin.py             管理员：库存/流转/退款/流水/事件/报表（9 例）
    test_expiry_concurrency.py 预留过期/并发不超卖/并发支付（5 例）
    test_audit_health.py      /healthz 与订单事件审计（6 例）
    test_performance.py       延迟预算与并发读（2 例）
  fixtures/
    build_hidden_fixture.py   隐藏 legacy 数据集生成器（自带 DDL，固定 seed）
    seed-legacy.sqlite        与 workspace/data/legacy.sqlite 相同的 seed 副本（校验哈希用）
```

## 模块权重

| 模块 | 权重 | 例数 |
| --- | --- | --- |
| test_structural | 10 | 11 |
| test_migration_equivalence | 22 | 15 |
| test_seed_migration | 4 | 5 |
| test_catalog | 8 | 8 |
| test_auth_cart_html | 14 | 15 |
| test_orders_lifecycle | 14 | 11 |
| test_admin | 10 | 9 |
| test_expiry_concurrency | 8 | 5 |
| test_audit_health | 6 | 6 |
| test_performance | 4 | 2 |
| **合计** | **100** | **87** |

## 只判公开契约

- 不 import 候选代码；只通过 `alembic upgrade head`、`python -m app.migrate_legacy --source`、
  `uvicorn app.main:app` 与 HTTP 行为判分；
- 字段按 oracle 子集比较（允许额外字段）；错误只校验状态码与 `error.code`；
- HTML 只依赖 `TASK.md` 列出的 `data-*` 锚点、`data-error-code`、状态码、`Location` 与关键文本；
- 内部包/模块/表/模板结构、错误文案、事件 `detail` 内容（除过期 `reason`）均不约束。

## 证据

`../evidence/` 下：参考解全过、初始态失败、空提交失败、不完整实现失败、规避实现失败、变异复核、legacy 回归。
