#!/usr/bin/env python3
"""一键复跑全部证据（约 25 分钟，取决于机器负载）。

    python evidence/run_all.py

依次执行：
  1. 旧系统回归（workspace/tests，21 例）
  2. 参考解（solution → 期望 87 passed / 100.00 / RESOLVED）
  3. 替代实现（make_alt_candidate + alt-implementation → 期望 87 passed / 100.00 / RESOLVED）
  4. 四个负例（初始态 / 空提交 / 只做 API / 包装 Flask → 期望全部 NOT RESOLVED）
  5. 五个变异体（期望 5/5 被捕获）
最后写入 evidence/run-all-summary.json 与 evidence/SHA256SUMS.txt（关键交付物哈希）。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EVIDENCE = REPO / "evidence"
VERIFIER = REPO / "verifier"


def _run(args, cwd=REPO, timeout=1800):
    t0 = time.time()
    proc = subprocess.run(
        [sys.executable, *args], cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )
    return proc, time.time() - t0


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    summary: dict = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "steps": []}

    # 1) legacy tests
    proc, dur = _run(["-m", "pytest", "tests", "-q", "-p", "no:randomly", "-p", "no:cacheprovider"], cwd=REPO / "workspace")
    (EVIDENCE / "legacy-tests.txt").write_text((proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
    summary["steps"].append({"step": "legacy-tests", "exit": proc.returncode, "seconds": round(dur, 1),
                             "passed": "21 passed" in (proc.stdout or "")})
    print(f"[1/5] legacy tests exit={proc.returncode} ({dur:.0f}s)", flush=True)

    # 2) reference
    proc, dur = _run(["verifier/run.py", "--candidate", "solution", "--report", "evidence/reference-report.json"])
    (EVIDENCE / "reference-pass.txt").write_text((proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
    (EVIDENCE / "tests.txt").write_text((proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
    ref = _json(EVIDENCE / "reference-report.json")
    summary["steps"].append({"step": "reference", "exit": proc.returncode, "seconds": round(dur, 1),
                             "score": ref.get("score"), "resolved": ref.get("resolved")})
    print(f"[2/5] reference exit={proc.returncode} score={ref.get('score')} resolved={ref.get('resolved')} ({dur:.0f}s)", flush=True)

    # 3) alternate implementation
    proc, _ = _run(["evidence/make_alt_candidate.py"])
    alt = {"exit": proc.returncode}
    if proc.returncode == 0:
        proc, dur = _run(["verifier/run.py", "--candidate", "evidence/candidates/alt-implementation",
                          "--report", "evidence/alt-report.json"])
        (EVIDENCE / "alt-pass.txt").write_text((proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
        data = _json(EVIDENCE / "alt-report.json")
        alt.update({"exit": proc.returncode, "seconds": round(dur, 1), "score": data.get("score"), "resolved": data.get("resolved")})
    summary["steps"].append({"step": "alt-implementation", **alt})
    print(f"[3/5] alt exit={alt.get('exit')} score={alt.get('score')} resolved={alt.get('resolved')}", flush=True)

    # 4) negative candidates
    proc, _ = _run(["evidence/make_negative_candidates.py"])
    proc, dur = _run(["evidence/run_negative.py"], timeout=3600)
    (EVIDENCE / "negative-run.log").write_text((proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
    neg = _json(EVIDENCE / "negative-summary.json")
    summary["steps"].append({"step": "negative", "exit": proc.returncode, "seconds": round(dur, 1),
                             "cases": [{"name": x.get("name"), "score": x.get("score"), "resolved": x.get("resolved")} for x in neg]})
    print(f"[4/5] negative exit={proc.returncode} ({dur:.0f}s)", flush=True)

    # 5) mutants
    proc, dur = _run(["verifier/run_mutants.py"], timeout=3600)
    (EVIDENCE / "mutants-run.log").write_text((proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
    mutants = _json(EVIDENCE / "mutants-report.json")
    summary["steps"].append({"step": "mutants", "exit": proc.returncode, "seconds": round(dur, 1),
                             "caught": sum(1 for m in mutants if m.get("resolved") is False and m.get("exit_code") != 0),
                             "total": len(mutants)})
    print(f"[5/5] mutants exit={proc.returncode} caught={summary['steps'][-1]['caught']}/{summary['steps'][-1]['total']} ({dur:.0f}s)", flush=True)

    # manifest
    targets = [
        "TASK.md", "README.md", "SOURCES.md", "RIGHTS.md", "LICENSE",
        "workspace/data/legacy.sqlite", "verifier/fixtures/seed-legacy.sqlite",
        "verifier/run.py", "verifier/run_mutants.py", "verifier/DESIGN.md", "verifier/TEST-CASES.md",
        "evidence/reference-report.json", "evidence/alt-report.json",
        "evidence/negative-summary.json", "evidence/mutants-report.json",
    ]
    targets += [str(p.relative_to(REPO)).replace("\\", "/") for p in sorted((REPO / "verifier" / "tests").glob("test_*.py"))]
    targets += [str(p.relative_to(REPO)).replace("\\", "/") for p in sorted((REPO / "solution" / "app").glob("*.py"))]
    lines = []
    for rel in targets:
        path = REPO / rel
        if path.is_file():
            lines.append(f"{_sha256(path)}  {rel}")
    (EVIDENCE / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    summary["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    summary["all_ok"] = (
        summary["steps"][0]["passed"]
        and summary["steps"][1].get("resolved") is True
        and summary["steps"][2].get("resolved") is True
        and summary["steps"][3]["exit"] == 0
        and summary["steps"][4]["caught"] == summary["steps"][4]["total"] == 5
    )
    (EVIDENCE / "run-all-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nALL OK:" + (" YES" if summary["all_ok"] else " NO"))
    print("summary: evidence/run-all-summary.json；hashes: evidence/SHA256SUMS.txt")
    return 0 if summary["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
