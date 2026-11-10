"""演示就绪度自检（交付前必跑）。

## 为什么需要这个脚本

本项目实测过多个「页面全空但接口 200」的陷阱：
- 文献导入了但没建分块 → 检索返回 0 条，问答如实说「资料不足」；
- 中文提问在英文语料里 bigram 全不命中 → 检索返回 0 条；
- 摘要为空 → 文献只能靠标题被检索，问答质量极差。

这些都不是报错，是「安静地不可用」。本脚本把它们变成可判定的断言，
让「能不能拿去答辩」有一句客观结论，而不是靠人工点页面猜。

## 检查项（11 项）

| # | 检查 | 判定 |
|---|---|---|
| 1 | 数据库连通 | 能执行查询 |
| 2 | 文献总量 | ≥ 60 篇（演示规模） |
| 3 | 有摘要的文献 | 占比 ≥ 90% |
| 4 | 中文摘要覆盖 | ≥ 18 篇含【中文摘要】 |
| 5 | 分块非空 | 0 篇「有摘要但无分块」 |
| 6 | 分块健康 | chunks ≥ documents |
| 7 | 检索-中文 | 中文提问必须返回命中 |
| 8 | 检索-中文命中中文块 | 返回片段中至少一条含中文摘要 |
| 9 | 检索-英文 | 英文提问必须返回命中（未被中文摘要破坏） |
| 10 | 检索-扩展生效 | 中文提问应触发 query_expansion |
| 11 | 审计与配置 | SECRET_KEY 非占位值；可见范围配置合理 |

## 用法

    cd backend
    $env:DATABASE_URL="sqlite+pysqlite:///../data/scia_demo.sqlite3"

    python scripts/verify_demo_ready.py            # 打印报告
    python scripts/verify_demo_ready.py --strict   # 任一 FAIL 即退出码 1（用于交付闸门）
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.models.user import User
from app.services import query_expansion

ZH_MARKER = "【中文摘要】"

# 演示用固定提问：覆盖 5 个主题，中英文各一组
ZH_QUERIES = (
    "扫描速度对孔隙率有什么影响",
    "残余应力如何控制",
    "熔池几何如何控制",
    "缺陷检测方法",
)
EN_QUERIES = (
    "shielding gas flow porosity",
    "shrinkage porosity",
)

MIN_DOCUMENTS = 60
MIN_ABSTRACT_RATIO = 0.90
MIN_ZH_ABSTRACTS = 18


@dataclass(slots=True)
class Check:
    """单条检查结果。"""

    name: str
    passed: bool
    detail: str
    # 仅提示、不影响判定（如 Redis 未装）
    warn: bool = False


@dataclass(slots=True)
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, name: str, passed: bool, detail: str, *, warn: bool = False) -> None:
        self.checks.append(Check(name=name, passed=passed, detail=detail, warn=warn))

    def print(self) -> None:
        print("=" * 100)
        print("演示就绪度自检")
        print("=" * 100)
        for item in self.checks:
            if item.warn:
                mark = "WARN"
            elif item.passed:
                mark = "PASS"
            else:
                mark = "FAIL"
            print(f"[{mark}] {item.name}")
            print(f"       {item.detail}")
        print("=" * 100)
        failed = [item for item in self.checks if not item.passed and not item.warn]
        warned = [item for item in self.checks if item.warn]
        passed = len([item for item in self.checks if item.passed])
        print(f"通过 {passed} / 共 {len(self.checks)} 项（失败 {len(failed)}，警告 {len(warned)}）")
        if failed:
            print("失败项：")
            for item in failed:
                print(f"  - {item.name}：{item.detail}")
        if warned:
            print("警告项（不影响演示主链路）：")
            for item in warned:
                print(f"  - {item.name}：{item.detail}")
        print()
        print("结论：" + ("可以拿去演示/答辩" if not failed else "尚不可交付，请先修复失败项"))
        print("=" * 100)


def main() -> int:
    parser = argparse.ArgumentParser(description="演示就绪度自检")
    parser.add_argument("--strict", action="store_true", help="有 FAIL 时退出码为 1")
    args = parser.parse_args()

    report = Report()
    settings = get_settings()
    db = SessionLocal()
    try:
        # ---------------- 1. 数据库连通
        try:
            db.execute(select(func.count()).select_from(Document)).scalar()
            report.add("数据库连通", True, f"DATABASE_URL={settings.DATABASE_URL}")
        except Exception as exc:  # noqa: BLE001
            report.add("数据库连通", False, f"查询失败：{type(exc).__name__}: {exc}")
            report.print()
            return 1

        # ---------------- 2. 文献总量
        total_docs = db.execute(select(func.count()).select_from(Document)).scalar() or 0
        report.add(
            "文献总量",
            total_docs >= MIN_DOCUMENTS,
            f"{total_docs} 篇（阈值 ≥{MIN_DOCUMENTS}）",
        )

        # ---------------- 3. 有摘要的文献占比
        enough = db.execute(
            select(func.count())
            .select_from(Document)
            .where(func.length(func.coalesce(Document.abstract, "")) >= 80)
        ).scalar() or 0
        ratio = enough / total_docs if total_docs else 0.0
        report.add(
            "有摘要文献占比",
            ratio >= MIN_ABSTRACT_RATIO,
            f"{enough}/{total_docs} = {ratio:.1%}（阈值 ≥{MIN_ABSTRACT_RATIO:.0%}）",
        )

        # ---------------- 4. 中文摘要覆盖
        zh_count = db.execute(
            select(func.count())
            .select_from(Document)
            .where(Document.abstract.like(f"%{ZH_MARKER}%"))
        ).scalar() or 0
        report.add(
            "中文摘要覆盖",
            zh_count >= MIN_ZH_ABSTRACTS,
            f"{zh_count} 篇含中文摘要（阈值 ≥{MIN_ZH_ABSTRACTS}）",
        )

        # ---------------- 5. 没有「有摘要但无分块」的文献
        orphans = db.execute(
            select(func.count())
            .select_from(Document)
            .where(
                func.length(func.coalesce(Document.abstract, "")) >= 80,
                ~select(DocumentChunk.id)
                .where(DocumentChunk.document_id == Document.id)
                .exists(),
            )
        ).scalar() or 0
        report.add(
            "分块非空",
            orphans == 0,
            f"{orphans} 篇有摘要但无分块（应为 0；若有，跑 POST /rag/documents/{{id}}/reindex）",
        )

        # ---------------- 6. 分块健康度
        total_chunks = db.execute(select(func.count()).select_from(DocumentChunk)).scalar() or 0
        report.add(
            "分块健康度",
            total_chunks >= total_docs,
            f"{total_chunks} 个分块 / {total_docs} 篇文献（应 ≥ 篇数）",
        )

        # ---------------- 7~10. 检索实测
        user = db.scalar(select(User).where(User.role == "admin").order_by(User.created_at))
        if user is None:
            report.add("检索实测", False, "库中没有 admin 用户，无法执行检索")
        else:
            zh_empty: list[str] = []
            zh_hit_zh_chunk = 0
            zh_extension_used = 0
            for query in ZH_QUERIES:
                hits, expansion = query_expansion.search_with_expansion(
                    db, user=user, query=query, limit=5
                )
                if not hits:
                    zh_empty.append(query)
                    continue
                if expansion is not None and expansion.used:
                    zh_extension_used += 1
                if any(ZH_MARKER in (hit.chunk.text or "") for hit in hits):
                    zh_hit_zh_chunk += 1

            report.add(
                "检索-中文查询有命中",
                not zh_empty,
                (
                    f"{len(ZH_QUERIES) - len(zh_empty)}/{len(ZH_QUERIES)} 条中文提问有命中"
                    + (f"；未命中：{zh_empty}" if zh_empty else "")
                ),
            )
            report.add(
                "检索-命中中文摘要片段",
                zh_hit_zh_chunk > 0,
                f"{zh_hit_zh_chunk}/{len(ZH_QUERIES)} 条中文提问命中到含中文摘要的片段",
            )
            report.add(
                "检索-查询扩展生效",
                zh_extension_used > 0,
                f"{zh_extension_used}/{len(ZH_QUERIES)} 条中文提问触发了跨语言扩展",
            )

            en_empty = []
            for query in EN_QUERIES:
                hits, _ = query_expansion.search_with_expansion(
                    db, user=user, query=query, limit=5
                )
                if not hits:
                    en_empty.append(query)
            report.add(
                "检索-英文查询未被破坏",
                not en_empty,
                (
                    f"{len(EN_QUERIES) - len(en_empty)}/{len(EN_QUERIES)} 条英文提问有命中"
                    + (f"；未命中：{en_empty}" if en_empty else "")
                ),
            )

        # ---------------- 11. 检索功能（关键词组 / 命中 / 导入闭环）
        # 这三项对应 2026-11-07 排查出的三个真实问题，留作回归闸门：
        # 年份全丢（Crossref issued=[[null]]）、检索导入不建分块、命中记录为空。
        try:
            from app.models.search import KeywordGroup, SearchHit, SearchRun

            group_total = db.query(KeywordGroup).count()
            run_total = db.query(SearchRun).count()
            hit_total = db.query(SearchHit).count()
            report.add(
                "检索-关键词组与日志",
                group_total > 0 and run_total > 0 and hit_total > 0,
                f"关键词组 {group_total} 个；检索日志 {run_total} 条；命中记录 {hit_total} 条",
            )

            # 年份必须能解析出来，否则「按年份筛选 / 时间线」会静默失效
            year_rows = (
                db.query(SearchHit.year).filter(SearchHit.year.isnot(None)).count()
            )
            ratio = (year_rows / hit_total * 100) if hit_total else 0.0
            report.add(
                "检索-命中年份覆盖",
                hit_total == 0 or ratio >= 80.0,
                f"有年份 {year_rows}/{hit_total} 篇（{ratio:.1f}%，阈值 80%）"
                "；该指标守住 Crossref 的 issued=[[null]] 解析缺陷",
            )

            # 检索导入的文献必须已建分块，否则进了库却检索不到
            imported_ids = [
                row[0]
                for row in db.query(SearchHit.document_id)
                .filter(SearchHit.document_id.isnot(None))
                .all()
            ]
            if imported_ids:
                have_chunk = {
                    row[0]
                    for row in db.query(DocumentChunk.document_id)
                    .filter(DocumentChunk.document_id.in_(imported_ids))
                    .distinct()
                    .all()
                }
                missing = len(set(imported_ids)) - len(have_chunk)
                report.add(
                    "检索-导入文献已建分块",
                    missing == 0,
                    f"检索导入 {len(set(imported_ids))} 篇，其中 {missing} 篇无分块"
                    + ("（无分块的文献永远检索不到）" if missing else ""),
                )
            else:
                report.add(
                    "检索-导入文献已建分块",
                    True,
                    "尚无检索导入的文献，跳过（不影响演示）",
                    warn=True,
                )
        except Exception as exc:  # noqa: BLE001
            report.add("检索-功能就绪", False, f"检查失败：{type(exc).__name__}: {exc}")

        # ---------------- 12. 配置项
        secret_ok = "change-me" not in (settings.SECRET_KEY or "").lower() and len(
            settings.SECRET_KEY or ""
        ) >= 16
        report.add(
            "配置-SECRET_KEY",
            secret_ok or settings.ENV == "dev",
            f"ENV={settings.ENV}；SECRET_KEY 长度={len(settings.SECRET_KEY or '')}"
            + ("（dev 环境，占位值可接受但演示前建议替换）" if not secret_ok else ""),
            warn=not secret_ok,
        )
        report.add(
            "配置-检索后端",
            settings.RETRIEVAL_BACKEND in {"keyword", "hybrid"},
            f"RETRIEVAL_BACKEND={settings.RETRIEVAL_BACKEND}",
        )
        # Redis 只影响 Celery 定时任务，不影响演示主链路，仅作提示
        report.add(
            "配置-Redis（仅提示）",
            True,
            "未启动 Redis 时 /readyz 为 degraded，但检索与问答不受影响；如需演示定时简报再装 Memurai",
            warn=True,
        )
    finally:
        db.close()

    report.print()
    failed = [item for item in report.checks if not item.passed and not item.warn]
    if failed and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
