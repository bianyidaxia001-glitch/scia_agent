"""ORM 元数据完整性：库里有几张表，模型就得认几张（2026-12-10 复验补）。

## 这份测试守的是一个**静默的**数据丢失风险

`alembic revision --autogenerate` 的对比基准是 `Base.metadata`（模型）。
`env.py` 只 `import app.models`，所以**没被 `app/models/__init__.py` 转出的模型
在 Alembic 眼里等于不存在**。

真实发生过的例子：`DomainExtraction` 定义在 `services/domain/extraction_cache.py`。
功能完全正常 —— 表建得出来（迁移里手写了）、ORM 查得到、测试全绿。
但它在 metadata 里没有，于是下一支 `--autogenerate` 会生成：

    op.drop_table('domain_extractions')

而这张表是 B9-6 的 LLM 抽取缓存，存在理由就是「抽取结果不可复现」
（同一段摘要跑三次得到 4 / 4 / 7 条关系）。删掉不可重建。

**「删表」这种操作不会报错，也不会被任何现有测试发现**，只能靠这条断言守住。

## 为什么判据是「库表 ⊆ 模型表」而不是「两边完全相等」

反方向（模型有、库里没有）也可能发生，但它的表现是**响的**：
查询直接抛 `no such table`，开发时立刻发现。而「库里有、模型没有」
要等到下次生成迁移才爆，且爆的时候是删数据。两个方向的危害不对称，
所以这里只锁住危险的那一侧；另一侧由各业务的集成测试自然覆盖。

## 反向验证

把 `app/models/__init__.py` 里 `DomainExtraction` 那行 import 删掉，本测试必须红。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import app.models  # noqa: F401  确保元数据完整注册
from app.db.session import Base

BACKEND = Path(__file__).resolve().parents[1]
DEMO_DB = BACKEND.parent / "data" / "scia_demo.sqlite3"


def _business_tables(db_path: Path) -> set[str]:
    """库里所有业务表（排除 sqlite 内部表与 alembic 自己的版本表）。"""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "select name from sqlite_master where type='table' "
            "and name not like 'sqlite_%' and name != 'alembic_version'"
        ).fetchall()
    finally:
        conn.close()
    return {r[0] for r in rows}


@pytest.mark.skipif(not DEMO_DB.exists(), reason="演示库不存在")
def test_every_table_in_db_is_known_to_models() -> None:
    """**核心断言**：库里存在的表必须都在 `Base.metadata` 里。

    缺一张 = 下次 `--autogenerate` 会生成 `DROP TABLE` = 静默删数据。
    """
    in_db = _business_tables(DEMO_DB)
    in_models = set(Base.metadata.tables)

    unknown = sorted(in_db - in_models)
    assert not unknown, (
        "库里有这些表，但模型元数据里没有：\n  "
        + "\n  ".join(unknown)
        + "\n下一次 `alembic revision --autogenerate` 会生成 DROP TABLE。\n"
        "修法：把模型挪到 app/models/ 并在 app/models/__init__.py 里转出。"
    )


def test_domain_extraction_is_registered() -> None:
    """B9-6 的抽取缓存表 —— 它曾经就是那个「漏掉」的表，单独钉一条。

    这条比上面那条更早失败：不需要演示库，只要有模型定义就能查。
    """
    assert "domain_extractions" in Base.metadata.tables, (
        "domain_extractions 不在 Base.metadata 里 —— "
        "DomainExtraction 必须在 app/models/__init__.py 转出"
    )
    # 顺带确认 service 层拿到的是**同一个类**，不是另建了一份同名表
    from app.models.domain_extraction import DomainExtraction as FromModels
    from app.services.domain.extraction_cache import DomainExtraction as FromService

    assert FromModels is FromService, (
        "service 层与 models 层是两份不同的类 —— 会出现两次 Table 定义"
    )
