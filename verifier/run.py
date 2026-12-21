#!/usr/bin/env python3
"""ClawHunt #8249 隐藏 verifier 运行器。

用法：
    python verifier/run.py --candidate workspace            # 判分（默认 --candidate solution 自检）
    python verifier/run.py --candidate workspace --report out.json
    python verifier/run.py --candidate workspace --keep     # 保留临时副本便于排查

行为：
1. 把候选 workspace 复制到临时目录（不改动原目录），设置 CANDIDATE_DIR；
2. 运行 verifier/tests（pytest + junitxml）；测试会自行执行 alembic + migrate_legacy、启动 uvicorn、
   用隐藏数据集与独立 oracle 做功能/回归/迁移/并发/性能检查；
3. 按模块权重计算 0–100 分；**全部用例通过且用例数达标**才 resolved；
   核心模块（迁移等价 / HTML 交互 / 订单生命周期 / 过期并发）任一未全过时，总分上限 59（防止部分实现擦线）；
4. 退出码：0 = resolved，1 = 未通过，2 = 运行器自身错误。

模块权重（合计 100）：
    structural 10 | migration_equivalence 22 | seed_migration 4 | catalog 8 |
    auth_cart_html 14 | orders_lifecycle 14 | admin 10 | expiry_concurrency 8 |
    audit_health 6 | performance 4
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
TESTS_DIR = HERE / "tests"

MODULE_WEIGHTS = {
    "test_structural": 10,
    "test_migration_equivalence": 22,
    "test_seed_migration": 4,
    "test_catalog": 8,
    "test_auth_cart_html": 14,
    "test_orders_lifecycle": 14,
    "test_admin": 10,
    "test_expiry_concurrency": 8,
    "test_audit_health": 6,
    "test_performance": 4,
}
# 核心模块门禁：迁移等价、HTML 交互、订单生命周期、过期/并发 任一模块未全过 → 总分上限 59（不及格），
# 避免“只做 API / 漏掉核心行为”的部分实现拿到高分擦线；通过判定仍只看 resolved（87/87 全过）。
CORE_MODULES = ("test_migration_equivalence", "test_auth_cart_html", "test_orders_lifecycle", "test_expiry_concurrency")
CORE_GATE_CAP = 59.0
MIN_TESTS = 70
IGNORE = shutil.ignore_patterns(
    ".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv",
    "*.pyc", "*.pyo", "*.sqlite-wal", "*.sqlite-shm", ".mypy_cache", ".ruff_cache",
)


def _module_of(classname: str, name: str) -> str | None:
    text = f"{classname}.{name}"
    for key in MODULE_WEIGHTS:
        if key in text:
            return key
    return None


def _parse_junit(path: Path):
    stats = {key: {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "total": 0} for key in MODULE_WEIGHTS}
    unknown: list[str] = []
    failed_tests: list[str] = []
    passed = failed = errors = skipped = 0
    if not path.is_file():
        return stats, 0, 0, 0, 0, unknown, failed_tests
    tree = ET.parse(path)
    root = tree.getroot()
    for case in root.iter("testcase"):
        module = _module_of(case.get("classname", ""), case.get("name", ""))
        node = f"{case.get('classname', '')}::{case.get('name', '')}"
        if module is None:
            unknown.append(node)
            module = "_unknown_"
            stats.setdefault(module, {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "total": 0})
        bucket = stats[module]
        bucket["total"] += 1
        if case.find("failure") is not None:
            bucket["failed"] += 1
            failed += 1
            failed_tests.append(node)
        elif case.find("error") is not None:
            bucket["errors"] += 1
            errors += 1
            failed_tests.append(node)
        elif case.find("skipped") is not None:
            bucket["skipped"] += 1
            skipped += 1
        else:
            bucket["passed"] += 1
            passed += 1
    return stats, passed, failed, errors, skipped, unknown, failed_tests


def _run_pytest(candidate: Path, junit: Path, timeout: int) -> tuple[subprocess.CompletedProcess, float]:
    env = {
        **os.environ,
        "CANDIDATE_DIR": str(candidate),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    cmd = [
        sys.executable, "-m", "pytest", "tests", "-q",
        "-p", "no:randomly", "-p", "no:cacheprovider", "-p", "no:asyncio",
        "-o", "junit_family=xunit2",
        "--junitxml", str(junit),
    ]
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd, cwd=str(HERE), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        proc = subprocess.CompletedProcess(cmd, 124, exc.stdout or "", (exc.stderr or "") + f"\n[TIMEOUT after {timeout}s]")
    return proc, time.perf_counter() - t0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClawHunt #8249 隐藏 verifier")
    parser.add_argument("--candidate", default=str(REPO / "solution"), help="候选 workspace 目录（默认 solution/）")
    parser.add_argument("--report", default=None, help="把 JSON 报告写到该路径")
    parser.add_argument("--keep", action="store_true", help="保留候选临时副本（排查用）")
    parser.add_argument("--timeout", type=int, default=900, help="pytest 超时秒数（默认 900）")
    args = parser.parse_args(argv)

    candidate_src = Path(args.candidate).resolve()
    if not candidate_src.is_dir():
        print(f"❌ 候选目录不存在：{candidate_src}", file=sys.stderr)
        return 2

    tmp_root = Path(tempfile.mkdtemp(prefix="verify-8249-run-"))
    candidate_copy = tmp_root / "candidate"
    junit = tmp_root / "junit.xml"
    started = time.time()
    print(f"=== ClawHunt #8249 verifier ===")
    print(f"候选目录：{candidate_src}")
    print(f"临时副本：{candidate_copy}")
    shutil.copytree(candidate_src, candidate_copy, ignore=IGNORE)

    proc, duration = _run_pytest(candidate_copy, junit, args.timeout)
    stats, passed, failed, errors, skipped, unknown, failed_tests = _parse_junit(junit)

    weighted = 0.0
    module_rows = []
    for key, weight in MODULE_WEIGHTS.items():
        b = stats.get(key, {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "total": 0})
        total = b["total"]
        ratio = (b["passed"] / total) if total else 0.0
        weighted += weight * ratio
        module_rows.append((key, b, weight, ratio))
    raw_score = round(weighted, 2)
    core_failures = {
        key: stats.get(key, {}).get("failed", 0) + stats.get(key, {}).get("errors", 0) + stats.get(key, {}).get("skipped", 0)
        for key in CORE_MODULES
    }
    core_complete = all(v == 0 for v in core_failures.values())
    score = raw_score if core_complete else min(raw_score, CORE_GATE_CAP)
    total_tests = passed + failed + errors + skipped
    resolved = (failed == 0 and errors == 0 and skipped == 0 and passed >= MIN_TESTS and total_tests > 0)

    print("\n模块得分：")
    print(f"  {'模块':<26}{'通过/总数':<14}{'权重':<6}{'得分':<8}")
    for key, b, weight, ratio in module_rows:
        print(f"  {key:<26}{b['passed']}/{b['total']:<12}{weight:<6}{weight * ratio:>6.1f}")
    if unknown:
        print(f"  ⚠ 未归入权重模块的用例 {len(unknown)} 条（不影响 resolved 判定，但请检查）")
    print(f"\n用例：{passed} passed, {failed} failed, {errors} errors, {skipped} skipped（共 {total_tests}，最低要求 {MIN_TESTS}）")
    print(f"耗时：{duration:.1f}s")
    if core_complete:
        print(f"核心模块门禁：通过（migration_equivalence / auth_cart_html / orders_lifecycle / expiry_concurrency 全过）")
    else:
        failed_core = {k: v for k, v in core_failures.items() if v}
        print(f"核心模块门禁：未通过 {failed_core} → 总分上限 {CORE_GATE_CAP}（原始加权分 {raw_score}）")
    print(f"得分：{score:.2f} / 100（原始加权 {raw_score:.2f}）")
    print(f"结论：{'✅ RESOLVED（全部用例通过）' if resolved else '❌ NOT RESOLVED'}")
    print("判定规则：通过 = resolved（全部用例通过，无 failed/error/skipped）；部分分与核心门禁仅供参考，不存在擦线通过。")

    tail = "\n".join((proc.stdout or "").strip().splitlines()[-25:])
    if tail:
        print("\n--- pytest 输出（末尾）---")
        print(tail)
    if proc.returncode not in (0, 1):
        err_tail = "\n".join((proc.stderr or "").strip().splitlines()[-15:])
        if err_tail:
            print("\n--- pytest stderr（末尾）---")
            print(err_tail)

    report = {
        "task_id": 8249,
        "candidate": str(candidate_src),
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "duration_s": round(duration, 1),
        "score": score,
        "raw_score": raw_score,
        "core_complete": core_complete,
        "core_gate_cap": CORE_GATE_CAP,
        "gated": (not core_complete),
        "resolved": resolved,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "skipped": skipped,
        "min_tests": MIN_TESTS,
        "pass_rule": "resolved = 全部用例通过（failed=0, errors=0, skipped=0, passed>=70）；核心模块未全过时总分上限 59",
        "pytest_exit": proc.returncode,
        "modules": {
            key: {
                "weight": weight,
                "passed": stats[key]["passed"],
                "total": stats[key]["total"],
                "score": round(weight * (stats[key]["passed"] / stats[key]["total"]), 2) if stats[key]["total"] else 0.0,
            }
            for key, weight in MODULE_WEIGHTS.items()
        },
        "unknown_tests": unknown,
        "failed_tests": failed_tests,
        "pytest_tail": tail,
    }
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告已写入：{args.report}")

    if args.keep:
        print(f"保留临时副本：{candidate_copy}")
    else:
        shutil.rmtree(tmp_root, ignore_errors=True)
    return 0 if resolved else 1


if __name__ == "__main__":
    raise SystemExit(main())
