"""清洗库里被转义的 HTML 摘要（2026-12-07）。

## 为什么要清洗存量

`clean_abstract` 修好之前入库的那批摘要，存的是 `&lt;div class="section abstract"&gt;`
这种**转义后的 HTML 字符串**，而不是纯文本。修好抓取逻辑只对**此后新抓的**
生效，已经躺在库里的不会自动变好。

不清的后果：`/briefs` 详情的「摘要」列直接显示成 `&lt;div class=...` 给用户看
（实测 3 条简报条目、47 条检索命中、2 篇文献）。

## 为什么复用 `clean_abstract` 而不是在这里另写

清洗必须与抓取用**同一个函数**。各写一份的结果是两套口径：
以后改了抓取（比如新增一种上游格式），清洗脚本不知道，反过来也一样。
这是本项目 `AGENTS.md` 反复记录过的「同一事实只在一处维护」。

## 用法

    python scripts/clean_escaped_abstracts.py --dry-run   # 只看会改哪些
    python scripts/clean_escaped_abstracts.py             # 真改

**先备份数据库**（`cp data/scia_demo.sqlite3 个人材料/scia_demo_备份_<时间>_清洗前.sqlite3`）。
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.brief import BriefItem  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.search import SearchHit  # noqa: E402
from app.services.metadata.crossref import clean_abstract  # noqa: E402

logger = logging.getLogger(__name__)

#: 三张表各自的「摘要」列。
#:
#: 只查这三张：`documents.abstract` 是文献库展示用的，
#: `search_hits.abstract` 是检索结果，`brief_items.abstract_snippet` 是简报条目。
#: 其他表没有摘要列，不做无谓扫描。
TARGETS = [
    ("brief_items", BriefItem, "abstract_snippet"),
    ("search_hits", SearchHit, "abstract"),
    ("documents", Document, "abstract"),
]


def _looks_escaped(value: str | None) -> bool:
    """是否含被转义的尖括号。

    判据用 `&lt;` / `&gt;` 而不是「有没有 `&`」——
    纯文本摘要里合法地出现 `&amp;` 不该被当成脏数据（虽然清洗后也一样，但会多报噪音）。
    """
    if not value:
        return False
    return "&lt;" in value or "&gt;" in value


def main() -> int:
    parser = argparse.ArgumentParser(description="清洗被转义成实体的 HTML 摘要")
    parser.add_argument("--dry-run", action="store_true", help="只统计与预览，不写库")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    total_changed = 0
    with SessionLocal() as db:
        for table_name, model, column in TARGETS:
            col = getattr(model, column)
            rows = db.scalars(select(model).where(col.is_not(None))).all()

            changed = 0
            samples: list[tuple[str, str]] = []
            for row in rows:
                original = getattr(row, column)
                if not _looks_escaped(original):
                    continue
                cleaned = clean_abstract(original)
                if cleaned == original:
                    # 清洗后没变，说明里面的 `&lt;` 是正文的一部分，不动
                    continue
                if len(samples) < 3:
                    samples.append((original[:70], (cleaned or "")[:70]))
                if not args.dry_run:
                    setattr(row, column, cleaned)
                changed += 1

            logger.info("%-16s 扫描 %4d 行，需清洗 %d 行", table_name, len(rows), changed)
            for before, after in samples:
                logger.info("    前：%s", before)
                logger.info("    后：%s", after)
            total_changed += changed

        if args.dry_run:
            logger.info("\n[dry-run] 共 %d 行待清洗，未写库", total_changed)
            return 0

        db.commit()
        logger.info("\n已提交：共清洗 %d 行", total_changed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
