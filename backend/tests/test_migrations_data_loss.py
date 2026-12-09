"""0044–0046 降级会丢什么数据（C5）。

## 通用可逆测试证明不了这件事

`test_migrations_reversible.py` 走的是「head → base → head」，它验证的是
**结构能往返**。但一个 `downgrade` 完全可以是"结构回去了、数据没了" ——
那种降级在它眼里是**绿的**。

这三支迁移全是加列 / 加表，天生"结构可逆、数据不可逆"：

| 迁移 | 加了什么 | 降级动作 | 丢什么 |
|---|---|---|---|
| `0044` | `graph_entities.source`、`graph_relations.source`、`domain_extractions` 表 | 删三样 | 哪些实体/关系是模型抽的（回退成全 `lexicon`）、全部 LLM 抽取缓存 |
| `0045` | `documents.subject` / `subject_confidence` / `subject_source` | 删三列 | **每篇文献的学科判定** |
| `0046` | `graph_builds.sources` / `ontologies` | 删两列 | 每次建图用了哪些源与本体（可追溯性） |

## 这份测试怎么做

不新造数据，**直接拿演示库的副本降级** —— 那才是最真实的数据形状
（23 个 llm 实体、14 条 llm 关系、202 篇有学科判定、3 条抽取缓存）。

判据是**前后对比**，不是硬编码数字：库里数据会变，断言写成
「降级前 > 0，降级再升级后 == 0」就永远成立，而"丢了"这个事实不会变。
"""

import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

BACKEND = Path(__file__).resolve().parents[1]
DEMO_DB = BACKEND.parent / "data" / "scia_demo.sqlite3"


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    """与 `test_migrations_reversible.py` 同一套调用方式（独立进程，避免污染日志/配置）。"""
    import os

    env = {
        "DATABASE_URL": url,
        "ENV": "dev",
        "SECRET_KEY": "x" * 40,
        "LLM_BASE_URL": "",
        "LLM_MODEL": "",
        "LLM_API_KEY": "",
        "SCHEDULER_ENABLED": "false",
        "PYTHONPATH": str(BACKEND),
    }
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND),
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


def _columns(url: str, table: str) -> set[str]:
    engine = create_engine(url)
    try:
        return {c["name"] for c in inspect(engine).get_columns(table)}
    finally:
        engine.dispose()


def _scalar(url: str, sql: str) -> int:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return int(conn.execute(text(sql)).scalar() or 0)
    finally:
        engine.dispose()


@pytest.fixture
def demo_copy(tmp_path: Path) -> str:
    if not DEMO_DB.exists():
        pytest.skip(f"演示库不存在：{DEMO_DB}")
    target = tmp_path / "demo.db"
    shutil.copyfile(DEMO_DB, target)
    return f"sqlite+pysqlite:///{target}"


def test_0044_to_0046_downgrade_loses_data(demo_copy: str) -> None:
    """降级到 0043 再升回来：结构回来了，数据没回来。"""
    url = demo_copy

    # ---- 降级前的实况（这些数字会打印出来，供文档引用）
    before = {
        "llm_entities": _scalar(url, "select count(*) from graph_entities where source='llm'"),
        "llm_relations": _scalar(url, "select count(*) from graph_relations where source='llm'"),
        "extractions": _scalar(url, "select count(*) from domain_extractions"),
        "subject_set": _scalar(url, "select count(*) from documents where subject is not null"),
        "builds_with_sources": _scalar(
            url, "select count(*) from graph_builds where sources is not null"
        ),
    }
    print(f"\n[C5] 降级前：{before}")

    # 三支迁移都必须真有东西可丢，否则这条测试证明不了任何事
    for key in ("llm_entities", "llm_relations", "extractions", "subject_set"):
        assert before[key] > 0, (
            f"演示库里 {key} 是 0 —— 这条测试需要在有数据的库上跑才有意义"
        )

    # ---- 降到 0043（即撤掉 0044/0045/0046）
    down = _alembic(url, "downgrade", "0043")
    assert down.returncode == 0, f"降级失败：\n{down.stderr[-3000:]}"

    # 结构上确实撤掉了
    assert "source" not in _columns(url, "graph_entities")
    assert "source" not in _columns(url, "graph_relations")
    assert "subject" not in _columns(url, "documents")
    assert "sources" not in _columns(url, "graph_builds")

    engine = create_engine(url)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert "domain_extractions" not in tables, "0044 的 downgrade 没删掉抽取缓存表"

    # ---- 再升回 head：结构回来，**数据不回来**
    up = _alembic(url, "upgrade", "head")
    assert up.returncode == 0, f"重新升级失败：\n{up.stderr[-3000:]}"

    after = {
        "llm_entities": _scalar(url, "select count(*) from graph_entities where source='llm'"),
        "llm_relations": _scalar(url, "select count(*) from graph_relations where source='llm'"),
        "extractions": _scalar(url, "select count(*) from domain_extractions"),
        "subject_set": _scalar(url, "select count(*) from documents where subject is not null"),
        "builds_with_sources": _scalar(
            url, "select count(*) from graph_builds where sources is not null"
        ),
    }
    print(f"[C5] 降级再升级后：{after}")

    # 「模型抽的」标记全部退化成默认值 lexicon —— 这是这条测试的核心断言
    assert after["llm_entities"] == 0, "source 列删了再加，不该保留 llm 标记"
    assert after["llm_relations"] == 0
    assert after["extractions"] == 0, "抽取缓存表被删，数据一定没了"
    assert after["subject_set"] == 0, "学科的判定结果全部丢失"
    assert after["builds_with_sources"] == 0

    # 行还在（表没被删）—— 与"整表丢失"区分开，说明丢的是**列上的值**
    assert _scalar(url, "select count(*) from documents") > 0
    assert _scalar(url, "select count(*) from graph_entities") > 0


def test_0045_subject_can_be_recomputed_but_not_cheaply(demo_copy: str) -> None:
    """丢掉的学科判定能重算，但代价是重跑领域分析 —— 这就是文档要写清"恢复方式"的原因。"""
    url = demo_copy
    docs_total = _scalar(url, "select count(*) from documents")
    subject_set = _scalar(url, "select count(*) from documents where subject is not null")
    assert subject_set > 0

    down = _alembic(url, "downgrade", "0044")
    assert down.returncode == 0, down.stderr[-2000:]
    up = _alembic(url, "upgrade", "head")
    assert up.returncode == 0, up.stderr[-2000:]

    # 文档本身一条不少
    assert _scalar(url, "select count(*) from documents") == docs_total
    # 但学科判定一条不剩：需要重跑 `/domain` 的分析才会回来
    assert _scalar(url, "select count(*) from documents where subject is not null") == 0
