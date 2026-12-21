# 证据索引（evidence/）

全部为本机真实运行输出（Windows 11 / Python 3.14.0；时间 2026-12-21）。可用下列脚本复跑：
`evidence/run_negative.py`（负例）、`verifier/run_mutants.py`（变异）、`verifier/run.py`（参考解/候选）。
`evidence/candidates/` 为 `evidence/make_negative_candidates.py` 生成的负例候选（空提交、只做 API、包装旧 Flask）。

| 文件 | 内容 | 关键结果 |
| --- | --- | --- |
| `tests.txt` | 参考解 verifier 全量输出（同 `reference-pass.txt`） | **87 passed**，100.00 分，RESOLVED |
| `reference-pass.txt` / `reference-report.json` | `python verifier/run.py --candidate solution` 原始输出与报告 | 87/87；10 模块全满；126.3s（多次实测 118–136s） |
| `initial-fail.txt` / `initial-fail-report.json` | 初始 workspace（未迁移） | 3.64 分；4 passed / 7 failed / 76 errors；NOT RESOLVED |
| `empty-fail.txt` / `empty-fail-report.json` | 空目录（空提交） | 2.73 分；3 passed / 8 failed / 76 errors；NOT RESOLVED |
| `partial-fail.txt` / `partial-fail-report.json` | 只做 API、删去 HTML 的不完整实现 | 8 个 HTML 用例失败；原始加权 92.53，核心模块门禁后 **59.00**；NOT RESOLVED |
| `wrapper-cheat-fail.txt` / `wrapper-cheat-fail-report.json` | 保留 Flask 单体、用 WSGIMiddleware 包装 + 空迁移 + 假 healthz 的规避实现 | 结构/迁移/行为均失败；**15.26**；NOT RESOLVED |
| `alt-pass.txt` / `alt-report.json` | 替代正确实现（换模块/表/模板/class/错误文案 + 额外字段 + 去掉页面 script 引用） | **87 passed / 100.00 / RESOLVED**（117.7s） |
| `mutants.txt` / `mutants-report.json` | 5 个变异体（取整、快照、幂等、时区、过期事件）复核 | 5/5 被 verifier 捕获（均 NOT RESOLVED；核心门禁后 59.00）；时区变异触发 19 个用例失败 |
| `negative-summary.json` | 四个负例的分数/通过数汇总 | 全部 NOT RESOLVED |
| `run-all-summary.json` | 运行 `evidence/run_all.py` 后生成（一键复跑汇总）；本仓库的 `evidence/` 由分步脚本逐项生成，未额外整跑一遍 | 运行后 `all_ok: true` 表示全部符合预期 |
| `SHA256SUMS.txt` | 关键交付物 SHA-256 清单（40 项） | 可核对文件未被改动 |
| `env-freeze.txt` | 本机验证环境 `pip freeze` 快照（Python 3.14.0 / Windows） | 依赖可追溯 |
| `legacy-tests.txt` | `cd workspace && python -m pytest tests -q` | 21 passed |
| `make_negative_candidates.py` | 生成 `candidates/` 三个负例（初始态直接用 `workspace/`） | 可复跑 |
| `make_alt_candidate.py` | 生成替代正确实现 `candidates/alt-implementation/` | 可复跑 |
| `run_negative.py` | 依次跑四个负例并写输出/报告 | 可复跑 |
| `run_all.py` | 一键复跑全部证据（legacy → 参考解 → 替代实现 → 负例 → 变异 → 哈希/环境快照） | 约 25 分钟 |
| `gen_manifest.py` | 单独生成 `SHA256SUMS.txt` 与 `env-freeze.txt` | 秒级 |
| `candidates/` | 负例与替代实现：`empty/`、`partial-no-html/`、`wrapper-cheat/`、`alt-implementation/` | 生成物 |

复跑（仓库根目录）：

```bash
python evidence/make_negative_candidates.py
python evidence/run_negative.py
python evidence/make_alt_candidate.py && python verifier/run.py --candidate evidence/candidates/alt-implementation
python verifier/run_mutants.py
python evidence/run_all.py          # 一键全部（约 25 分钟）
```

> 说明：负例与变异运行会启动多个临时 uvicorn/SQLite 实例，机器负载高时耗时会变长；输出里的分数与
> `resolved` 结论不受负载影响。`evidence/` 不随解题包发放。
