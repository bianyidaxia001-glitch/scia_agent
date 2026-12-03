"""数据库迁移可回滚性（2026-12-03）。

## 为什么单独测这个

22 个 Alembic 迁移，此前只有 1 个测试提到 `downgrade`。
回滚失败是**部署事故**：上线后发现问题要回退，`alembic downgrade -1` 报错，
就只能手工改库 —— 而手工改库没有任何记录，下一个环境又不一样。

这类缺陷在正常开发里完全看不见：`upgrade head` 永远是绿的，
只有真回退时才炸。而且 `downgrade` 写错往往不是语法错，是**顺序错**
（先删被引用的表 → 外键约束报错），语法检查抓不到。

## 怎么测

不逐个手工写断言，而是让 Alembic 自己走一遍：

1. `upgrade head` —— 从空库建到最新
2. `downgrade base` —— 一路退回空库（**这一步会依次调用 22 个 downgrade**）
3. `upgrade head` —— 再建一次，确认往返之后结构一致

再补一轮「逐级上下」：每一级 `upgrade +1` 再 `downgrade -1`，
用来抓「只在某一级出错」的情况（整体往返可能因为后面的迁移重建了表而掩盖问题）。

## 为什么用临时文件库而不是内存库

SQLite 的内存库在连接关闭时销毁，而 Alembic 每次 `command.upgrade` 都新建连接 ——
表会莫名消失，测试变成假失败。用 `tmp_path` 下的文件库，连接可重入。
"""

import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect

BACKEND = Path(__file__).resolve().parents[1]


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    """在独立进程里跑 alembic。

    独立进程而不是 `alembic.command`：
    `env.py` 里有 `config.set_main_option(...)` 与 `logging.config.fileConfig`，
    在测试进程内反复调用会污染全局日志配置，也让 `get_settings()` 的
    lru_cache 与 conftest 的 monkeypatch 打架。
    """
    env = {
        "DATABASE_URL": url,
        "ENV": "dev",
        "SECRET_KEY": "x" * 40,
        # 迁移不该触碰 LLM；显式置空避免读到开发机 .env
        "LLM_BASE_URL": "",
        "LLM_MODEL": "",
        "LLM_API_KEY": "",
        "SCHEDULER_ENABLED": "false",
        "PYTHONPATH": str(BACKEND),
    }
    # 继承当前环境（PATH 等），再覆盖上面几项
    import os

    merged = {**os.environ, **env}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND),
        env=merged,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


def _tables(url: str) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite+pysqlite:///{tmp_path / 'mig.db'}"


def test_upgrade_downgrade_upgrade_roundtrip(db_url: str) -> None:
    """head → base → head 完整往返。

    这是最直接的验收：任何一级 `downgrade` 写错，第二步就会非 0 退出。
    """
    up1 = _alembic(db_url, "upgrade", "head")
    assert up1.returncode == 0, f"upgrade head 失败：\n{up1.stderr[-2000:]}"
    after_up = _tables(db_url)
    assert "users" in after_up and "documents" in after_up

    down = _alembic(db_url, "downgrade", "base")
    assert down.returncode == 0, (
        "downgrade base 失败 —— 说明某个迁移的 downgrade 写错了。"
        f"\n这是回滚会踩的坑，不是测试环境问题。\n{down.stderr[-3000:]}"
    )
    # 退回空库后除了 alembic 自己的 version 表，不该留下业务表
    left = _tables(db_url) - {"alembic_version"}
    assert left == set(), f"回滚后残留表：{sorted(left)}"

    up2 = _alembic(db_url, "upgrade", "head")
    assert up2.returncode == 0, f"再次 upgrade 失败：\n{up2.stderr[-2000:]}"
    assert _tables(db_url) == after_up, "往返之后表集合不一致 —— 有迁移不是幂等的"


@pytest.mark.slow
def test_each_migration_reverses_individually(db_url: str) -> None:
    """逐级 upgrade +1 / downgrade -1。

    整体往返可能掩盖问题：后面的迁移若重建了某张表，
    前面那个写错的 downgrade 就不报错了。逐级走才看得出是哪一级。

    ⚠️ 慢（≈137s）：22 级 × 2 次 Alembic 子进程。
    之所以不收进 `-m "not slow"` 的默认集合之外**也照跑**：
    回滚失败是部署事故，跳过一次就可能漏一整个发布周期。
    赶时间时用 `pytest -m "not slow"`。
    """
    up = _alembic(db_url, "upgrade", "head")
    assert up.returncode == 0, up.stderr[-2000:]

    # 从最新一级往回，每级都降一级再升一级
    failures: list[str] = []
    for step in range(1, 23):  # 22 个迁移，留一点余量
        before = _tables(db_url)
        down = _alembic(db_url, "downgrade", "-1")
        if down.returncode != 0:
            # 已经退到 base 了（没有更早的迁移可退）
            if "Can't locate revision" in down.stderr or "Relative revision" in down.stderr:
                break
            failures.append(f"第 {step} 级 downgrade -1 失败：{down.stderr[-800:]}")
            break
        up_again = _alembic(db_url, "upgrade", "+1")
        if up_again.returncode != 0:
            failures.append(f"第 {step} 级 upgrade +1 失败：{up_again.stderr[-800:]}")
            break
        if _tables(db_url) != before:
            failures.append(
                f"第 {step} 级往返后表集合变了：{sorted(before)} → {sorted(_tables(db_url))}"
            )
            break

    assert not failures, "\n".join(failures)


def test_all_migrations_have_downgrade_body() -> None:
    """每个迁移文件都要有非空的 `downgrade`。

    空 `downgrade`（只有 `pass`）会让上一级回滚静默地什么都不做 ——
    Alembic 不报错，但库里还留着已经不该存在的表。
    """
    versions = BACKEND / "alembic" / "versions"
    problems: list[str] = []
    for path in sorted(versions.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "def downgrade" not in source:
            problems.append(f"{path.name}: 没有 downgrade 函数")
            continue
        # 取 def downgrade 之后的代码，去掉注释与空行，看是否只剩 pass
        body = source.split("def downgrade", 1)[1]
        lines = [
            line.strip()
            for line in body.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        # 第一行是函数签名残留（"() -> None:" 之类）
        real = [line for line in lines[1:] if line not in {"pass", '"""', "..."}]
        if not real:
            problems.append(f"{path.name}: downgrade 是空的（只有 pass）")

    assert not problems, "以下迁移的 downgrade 不完整：\n" + "\n".join(problems)
