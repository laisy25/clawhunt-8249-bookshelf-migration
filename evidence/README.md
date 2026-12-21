# 证据索引（evidence/）

全部为本机真实运行输出（Windows 11 / Python 3.14.0；时间 2026-12-21）。可用下列脚本复跑：
`evidence/run_negative.py`（负例）、`verifier/run_mutants.py`（变异）、`verifier/run.py`（参考解/候选）。
`evidence/candidates/` 为 `evidence/make_negative_candidates.py` 生成的负例候选（空提交、只做 API、包装旧 Flask）。

| 文件 | 内容 | 关键结果 |
| --- | --- | --- |
| `tests.txt` | 参考解 verifier 全量输出（同 `reference-pass.txt`） | **87 passed**，100.00 分，RESOLVED |
| `reference-pass.txt` / `reference-report.json` | `python verifier/run.py --candidate solution` 原始输出与报告 | 87/87；10 模块全满；136.3s |
| `initial-fail.txt` / `initial-fail-report.json` | 初始 workspace（未迁移） | 3.64 分；4 passed / 7 failed / 76 errors；NOT RESOLVED |
| `empty-fail.txt` / `empty-fail-report.json` | 空目录（空提交） | 2.73 分；3 passed / 8 failed / 76 errors；NOT RESOLVED |
| `partial-fail.txt` / `partial-fail-report.json` | 只做 API、删去 HTML 的不完整实现 | 8 个 HTML 用例失败；NOT RESOLVED |
| `wrapper-cheat-fail.txt` / `wrapper-cheat-fail-report.json` | 保留 Flask 单体、用 WSGIMiddleware 包装 + 空迁移 + 假 healthz 的规避实现 | 结构/迁移/行为均失败；NOT RESOLVED |
| `mutants.txt` / `mutants-report.json` | 5 个变异体（取整、快照、幂等、时区、过期事件）复核 | 5/5 被 verifier 捕获（均 NOT RESOLVED） |
| `negative-summary.json` | 四个负例的分数/通过数汇总 | 全部 NOT RESOLVED |
| `legacy-tests.txt` | `cd workspace && python -m pytest tests -q` | 21 passed |
| `make_negative_candidates.py` | 生成 `candidates/` 三个负例（初始态直接用 `workspace/`） | 可复跑 |
| `run_negative.py` | 依次跑四个负例并写输出/报告 | 可复跑 |
| `candidates/` | 负例候选：`empty/`、`partial-no-html/`、`wrapper-cheat/` | 生成物 |

复跑（仓库根目录）：

```bash
python evidence/make_negative_candidates.py
python evidence/run_negative.py
python verifier/run_mutants.py
```

> 说明：负例与变异运行会启动多个临时 uvicorn/SQLite 实例，机器负载高时耗时会变长；输出里的分数与
> `resolved` 结论不受负载影响。`evidence/` 不随解题包发放。
