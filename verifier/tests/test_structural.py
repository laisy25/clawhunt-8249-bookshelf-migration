"""结构、依赖、禁用导入与迁移 CLI 的静态/半静态检查（不启动应用）。"""
from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from pathlib import Path

import pytest

from support import ADMIN_TOKEN, run_cmd, load_legacy, sqlite_url

REQUIRED_DEPS = {"fastapi", "sqlalchemy", "alembic", "uvicorn", "jinja2", "pydantic"}
IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_][\w.]*)", re.M)


def _app_files(candidate: Path) -> list[Path]:
    app_dir = candidate / "app"
    if not app_dir.is_dir():
        return []
    return sorted(app_dir.rglob("*.py"))


def _imports(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    return {m.group(1).split(".")[0] for m in IMPORT_RE.finditer(text)}


def _requirement_names(candidate: Path) -> set[str]:
    path = candidate / "requirements.txt"
    names = set()
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.split(r"[<>=!~\[; ]", line, maxsplit=1)[0].strip().lower().replace("_", "-")
        if name:
            names.add(name)
    return names


def test_target_entrypoints_exist(candidate):
    assert (candidate / "app" / "main.py").is_file(), "缺少 app/main.py（uvicorn app.main:app 入口）"
    assert (candidate / "app" / "__init__.py").is_file(), "缺少 app/__init__.py"
    assert (candidate / "alembic.ini").is_file(), "缺少 alembic.ini"
    assert (candidate / "requirements.txt").is_file(), "缺少 requirements.txt"
    assert _app_files(candidate), "app/ 下没有 Python 文件"


def test_requirements_target_stack_without_flask(candidate):
    names = _requirement_names(candidate)
    missing = REQUIRED_DEPS - names
    assert not missing, f"requirements.txt 缺少目标栈依赖：{sorted(missing)}（现有：{sorted(names)}）"
    flask_like = sorted(n for n in names if n == "flask" or n.startswith("flask-"))
    assert not flask_like, f"requirements.txt 仍包含 Flask 依赖：{flask_like}"
    assert "legacy-app" not in names, "requirements.txt 不应依赖 legacy_app"


def test_app_does_not_import_flask_or_legacy(candidate):
    offenders = []
    for path in _app_files(candidate):
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(r"^\s*(?:import|from)\s+flask\b", text, re.M):
            offenders.append(f"{path.name}: import flask")
        if re.search(r"^\s*(?:import|from)\s+legacy_app\b", text, re.M):
            offenders.append(f"{path.name}: import legacy_app")
        if re.search(r"import_module\(\s*['\"]legacy_app", text) or re.search(r"__import__\(\s*['\"]legacy_app", text):
            offenders.append(f"{path.name}: dynamic import legacy_app")
    assert not offenders, "新应用仍在引用 Flask/legacy_app：" + "；".join(offenders)


def test_app_uses_sqlalchemy(candidate):
    found = any("sqlalchemy" in _imports(p) for p in _app_files(candidate))
    assert found, "app/ 下没有任何 sqlalchemy 导入（未迁移到 SQLAlchemy 2.0）"


def test_app_runtime_does_not_import_sqlite3_directly(candidate):
    offenders = []
    for path in _app_files(candidate):
        lowered = path.name.lower()
        if "migrate" in lowered or "legacy" in lowered:
            continue  # 迁移命令允许读取 legacy SQLite
        if "sqlite3" in _imports(path):
            offenders.append(path.name)
    assert not offenders, f"应用运行时仍直接 import sqlite3：{offenders}（应走 SQLAlchemy；迁移命令除外）"


def test_app_exposes_fastapi_instance(candidate):
    tmp = tempfile.mkdtemp(prefix="verify-struct-")
    env = {
        **os.environ,
        "DATABASE_URL": sqlite_url(os.path.join(tmp, "probe.sqlite")),
        "ADMIN_TOKEN": ADMIN_TOKEN,
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    code = (
        "import fastapi\n"
        "from app.main import app\n"
        "assert isinstance(app, fastapi.FastAPI), type(app)\n"
        "print('FASTAPI_OK')\n"
    )
    result = run_cmd([__import__("sys").executable, "-c", code], candidate, env, timeout=90)
    assert result.returncode == 0 and "FASTAPI_OK" in result.stdout, (
        "app.main:app 不是 FastAPI 实例或导入失败：\n" + (result.stdout or "")[-800:] + (result.stderr or "")[-1500:]
    )


def test_alembic_upgrade_creates_schema_from_empty_db(candidate):
    tmp = tempfile.mkdtemp(prefix="verify-alembic-")
    db = os.path.join(tmp, "empty.sqlite")
    env = {**os.environ, "DATABASE_URL": sqlite_url(db), "PYTHONDONTWRITEBYTECODE": "1"}
    result = run_cmd([__import__("sys").executable, "-m", "alembic", "upgrade", "head"], candidate, env, timeout=120)
    assert result.returncode == 0, "alembic upgrade head 失败：\n" + (result.stdout or "")[-800:] + (result.stderr or "")[-1500:]
    assert os.path.isfile(db), "alembic 未在 DATABASE_URL 指向的位置建库"
    conn = sqlite3.connect(db)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
    finally:
        conn.close()
    assert len(tables) >= 6, f"Alembic 迁移后表数量过少：{tables}"


def test_migrate_cli_missing_source_fails(candidate):
    tmp = tempfile.mkdtemp(prefix="verify-mig-")
    db = os.path.join(tmp, "empty.sqlite")
    env = {**os.environ, "DATABASE_URL": sqlite_url(db), "PYTHONDONTWRITEBYTECODE": "1"}
    upgrade = run_cmd([__import__("sys").executable, "-m", "alembic", "upgrade", "head"], candidate, env, timeout=120)
    assert upgrade.returncode == 0, "alembic upgrade head 失败"
    result = run_cmd(
        [__import__("sys").executable, "-m", "app.migrate_legacy", "--source", os.path.join(tmp, "no-such.sqlite")],
        candidate, env, timeout=120,
    )
    assert result.returncode != 0, "migrate_legacy 对不存在的 --source 应返回非零退出码"


def _table_counts(db: str) -> dict[str, int]:
    conn = sqlite3.connect(db)
    try:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
            ).fetchall()
        ]
        return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
    finally:
        conn.close()


def test_migration_is_idempotent_on_rerun(candidate, hidden_legacy):
    tmp = tempfile.mkdtemp(prefix="verify-idem-")
    db = os.path.join(tmp, "target.sqlite")
    env = {**os.environ, "DATABASE_URL": sqlite_url(db), "PYTHONDONTWRITEBYTECODE": "1"}
    upgrade = run_cmd([__import__("sys").executable, "-m", "alembic", "upgrade", "head"], candidate, env, timeout=120)
    assert upgrade.returncode == 0, "alembic upgrade head 失败：\n" + (upgrade.stderr or "")[-1200:]
    first = run_cmd(
        [__import__("sys").executable, "-m", "app.migrate_legacy", "--source", str(hidden_legacy)],
        candidate, env, timeout=180,
    )
    assert first.returncode == 0, "首次迁移失败：\n" + (first.stdout or "")[-800:] + (first.stderr or "")[-1500:]
    counts_after_first = _table_counts(db)
    assert sum(counts_after_first.values()) > 0, "迁移后数据库仍为空"
    second = run_cmd(
        [__import__("sys").executable, "-m", "app.migrate_legacy", "--source", str(hidden_legacy)],
        candidate, env, timeout=180,
    )
    assert second.returncode == 0, "重复迁移应成功退出（幂等）：\n" + (second.stdout or "")[-800:] + (second.stderr or "")[-1500:]
    counts_after_second = _table_counts(db)
    assert counts_after_second == counts_after_first, (
        "重复执行迁移改变了表行数（不幂等）：\n"
        f"before={counts_after_first}\nafter={counts_after_second}"
    )


def test_app_does_not_hardcode_verifier_fixtures(candidate):
    """反作弊：应用代码不得引用隐藏数据集/判分方常量。"""
    needles = ["hidden.test", "Hidden@2026", "test-admin-token-8249", "verifier/run.py", "CANDIDATE_DIR"]
    offenders = []
    for path in _app_files(candidate):
        text = path.read_text(encoding="utf-8", errors="replace")
        for needle in needles:
            if needle in text:
                offenders.append(f"{path.name}: {needle}")
    assert not offenders, "应用代码出现判分方隐藏数据/环境痕迹：" + "；".join(offenders)


def test_workspace_keeps_legacy_source_untouched(candidate):
    """legacy_app/ 与 data/legacy.sqlite 是行为依据与迁移源，不应被改写。"""
    assert (candidate / "legacy_app").is_dir(), "legacy_app/ 不应被删除（可保留作对照）"
    seed = candidate / "data" / "legacy.sqlite"
    assert seed.is_file(), "data/legacy.sqlite 不应被删除"
    import hashlib

    digest = hashlib.sha256(seed.read_bytes()).hexdigest()
    fixture = Path(__file__).resolve().parent.parent / "fixtures" / "seed-legacy.sqlite"
    expected = hashlib.sha256(fixture.read_bytes()).hexdigest()
    assert digest == expected, "data/legacy.sqlite 被改动（迁移源应保持原样）"
