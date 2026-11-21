"""人工补录缺失实体与英文别名（KG 任务书第 2/4 步）。

## 为什么用这个脚本而不是手工 SQL

1. **可复跑**：按「类型 + 归一化名称」幂等——已存在的实体只更新 attributes/统计，不重复插入。
2. **可留痕**：所有实体 `locked=True` + lock_note。`build_graph` 重建时**只保留 locked 实体**，
   不锁的话下一次图谱重建就把人工成果清掉了（这是管线设计，见 graph.py 文档字符串）。
3. **统计诚实**：mention_count / document_count 不是拍脑袋填的，是扫描 `document_chunks`
   按 aliases 逐词数出来的；关系证据（chunk + 字符区间）也是真实共现位置。

## 边界

- 只写 `graph_entities` / `graph_relations`，不碰 alembic、不加数据库字段。
- 英文别名一律用语料里**实际出现的写法**（体检报告 E 节有分块数佐证）：
  in situ monitoring(19) 而不是 online monitoring(0)。
- 不删除任何数据。

用法::

    cd backend
    ./.venv/Scripts/python.exe scripts/add_kg_entities.py          # 试跑统计
    ./.venv/Scripts/python.exe scripts/add_kg_entities.py --write  # 真正写入
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.domain import GraphEntity, GraphRelation  # noqa: E402
from app.services.domain.graph import _normalize  # noqa: E402

LOCK_NOTE = "人工补录（KG任务书第2/4步，组员B 2026-11-20）"

#: 新增实体。aliases = 检索扩展词（英文用语料实际写法）+ 中文变体（供 expand 接口匹配查询）。
ENTITIES: list[dict] = [
    {
        "entity_type": "mechanism",
        "name": "熔池",
        "display": "熔池",
        "attrs": {"aliases": ["melt pool", "molten pool"]},
    },
    {
        "entity_type": "method",
        "name": "在线监测",
        "display": "在线监测",
        "attrs": {"aliases": ["in situ monitoring", "in-situ monitoring", "原位监测"]},
    },
    {
        "entity_type": "process",
        "name": "激光粉末床熔融",
        "display": "激光粉末床熔融",
        "attrs": {"family": "粉末床熔融", "aliases": ["laser powder bed fusion", "LPBF"]},
    },
    {
        "entity_type": "material",
        "name": "TC21",
        "display": "TC21",
        "attrs": {"category": "钛合金", "aliases": ["TC21"]},
    },
    {
        "entity_type": "material",
        "name": "钛合金",
        "display": "钛合金",
        "attrs": {"category": "钛合金", "aliases": ["titanium alloy"]},
    },
    {
        "entity_type": "process",
        "name": "激光表面改性",
        "display": "激光表面改性",
        "attrs": {"family": "表面工程", "aliases": ["laser surface modification", "laser surface treatment"]},
    },
    {
        "entity_type": "outcome",
        "name": "ESG投资",
        "display": "ESG投资",
        "attrs": {
            "category": "可持续金融",
            "ontology": "finance",
            "surface": "ESG investment",
            "aliases": ["ESG investment", "ESG investing"],
        },
    },
    {
        "entity_type": "mechanism",
        "name": "公司治理",
        "display": "公司治理",
        "attrs": {
            "category": "治理",
            "ontology": "finance",
            "surface": "corporate governance",
            "aliases": ["corporate governance"],
        },
    },
    {
        "entity_type": "subject",
        "name": "金融科技",
        "display": "金融科技",
        "attrs": {
            "category": "金融科技",
            "ontology": "finance",
            "surface": "fintech",
            "aliases": ["fintech", "financial technology"],
        },
    },
]

#: 给已存在实体补充别名（不新建，避免制造重复实体——体检报告 D3：选区激光熔化=激光选区熔化同义变语序）。
EXISTING_UPDATES: list[dict] = [
    {
        "entity_type": "process",
        "name": "激光选区熔化",
        "add_aliases": ["selective laser melting", "SLM", "选区激光熔化"],
    },
]

#: 新增关系。co = 证据共现词对（subject 侧词, object 侧词），全部来自语料实测（见体检报告）。
RELATIONS: list[dict] = [
    {"sub": "TC21", "pred": "uses_process", "obj": "激光定向能量沉积", "pol": 0, "conf": 0.85,
     "co": ("tc21", ["direct energy deposition", " ded "])},
    {"sub": "TC21", "pred": "uses_process", "obj": "激光表面改性", "pol": 0, "conf": 0.80,
     "co": ("tc21", ["laser surface"])},
    {"sub": "熔池", "pred": "influences", "obj": "孔隙", "pol": 1, "conf": 0.75,
     "co": (["melt pool", "molten pool"], ["porosity"])},
    {"sub": "激光粉末床熔融", "pred": "influences", "obj": "孔隙", "pol": 1, "conf": 0.75,
     "co": (["laser powder bed fusion", "lpbf"], ["porosity"])},
    {"sub": "激光粉末床熔融", "pred": "influences", "obj": "残余应力", "pol": 1, "conf": 0.70,
     "co": (["laser powder bed fusion", "lpbf"], ["residual stress"])},
    {"sub": "公司治理", "pred": "affects", "obj": "企业违规", "pol": 0, "conf": 0.70,
     "co": (["corporate governance"], ["fraud"])},
    {"sub": "ESG投资", "pred": "affects", "obj": "企业违规", "pol": 0, "conf": 0.60,
     "co": (["esg"], ["fraud"])},
    {"sub": "金融科技", "pred": "affects", "obj": "企业违规", "pol": 0, "conf": 0.55,
     "co": (["fintech", "financial technology"], ["risk", "fraud"])},
]

MAX_EVIDENCE = 6
SNIPPET_WINDOW = 60


def _doc_titles(db) -> dict[str, str]:
    """document_id -> title 映射（DocumentChunk 没有 document relationship）。"""
    from app.models.document import Document

    return {str(d.id): (d.title or "") for d in db.execute(select(Document)).scalars()}


def _scan_chunks(db) -> list[dict]:
    """把分块拉成轻量列表：text 小写一份用于匹配，原始文本用于算字符区间。"""
    from app.models.chunk import DocumentChunk

    rows = db.execute(select(DocumentChunk)).scalars()
    out = []
    for c in rows:
        text = c.text or ""
        out.append({"chunk": c, "text": text, "lower": text.lower()})
    return out


def _term_counts(chunks: list[dict], aliases: list[str], titles: dict[str, str]) -> tuple[int, int, list[dict]]:
    """按 aliases 逐词统计：出现总次数、覆盖文献数、证据位置（前 MAX_EVIDENCE 条）。"""
    total = 0
    docs: set[str] = set()
    evidence: list[dict] = []
    for alias in aliases:
        needle = alias.lower()
        for item in chunks:
            start = 0
            while True:
                pos = item["lower"].find(needle, start)
                if pos < 0:
                    break
                total += 1
                chunk = item["chunk"]
                doc_id = str(chunk.document_id)
                docs.add(doc_id)
                if len(evidence) < MAX_EVIDENCE:
                    lo = max(0, pos - SNIPPET_WINDOW)
                    hi = min(len(item["text"]), pos + len(alias) + SNIPPET_WINDOW)
                    evidence.append({
                        "document_id": doc_id,
                        "document_title": titles.get(doc_id, ""),
                        "chunk_id": str(chunk.id),
                        "char_start": pos,
                        "char_end": pos + len(alias),
                        "snippet": item["text"][lo:hi],
                    })
                start = pos + len(needle)
    return total, len(docs), evidence


def _co_evidence(chunks: list[dict], left: list[str], right: list[str], titles: dict[str, str]) -> list[dict]:
    """找同时包含左右词对的分块作为关系证据。"""
    evidence: list[dict] = []
    for item in chunks:
        low = item["lower"]
        l_hit = next((t for t in left if t.lower() in low), None)
        r_hit = next((t for t in right if t.lower() in low), None)
        if not l_hit or not r_hit:
            continue
        pos = low.find(l_hit.lower())
        chunk = item["chunk"]
        doc_id = str(chunk.document_id)
        lo = max(0, pos - SNIPPET_WINDOW)
        hi = min(len(item["text"]), pos + len(l_hit) + SNIPPET_WINDOW)
        evidence.append({
            "document_id": doc_id,
            "document_title": titles.get(doc_id, ""),
            "chunk_id": str(chunk.id),
            "char_start": pos,
            "char_end": pos + len(l_hit),
            "snippet": item["text"][lo:hi],
        })
        if len(evidence) >= MAX_EVIDENCE:
            break
    return evidence


def _entity_by_name(db, entity_type: str, name: str) -> GraphEntity | None:
    return db.scalar(
        select(GraphEntity).where(
            GraphEntity.entity_type == entity_type,
            GraphEntity.normalized_name == _normalize(name),
        )
    )


def run(write: bool) -> int:
    db = SessionLocal()
    try:
        chunks = _scan_chunks(db)
        titles = _doc_titles(db)
        print(f"分块 {len(chunks)} 个")
        created = updated = rel_created = 0

        for spec in ENTITIES:
            aliases = list(spec["attrs"].get("aliases", []))
            mentions, docs_n, evidence = _term_counts(chunks, aliases, titles)
            existing = _entity_by_name(db, spec["entity_type"], spec["name"])
            if existing is None:
                print(f"[新增] {spec['display']:<10} {spec['entity_type']:<10} "
                      f"mentions={mentions} docs={docs_n} aliases={aliases}")
                if write:
                    db.add(GraphEntity(
                        entity_type=spec["entity_type"],
                        canonical_name=spec["name"],
                        normalized_name=_normalize(spec["name"]),
                        display_name=spec["display"],
                        attributes={**spec["attrs"], "evidence": evidence},
                        mention_count=mentions,
                        document_count=docs_n,
                        locked=True,
                        lock_note=LOCK_NOTE,
                    ))
                    db.flush()
                created += 1
            else:
                print(f"[已存在] {spec['display']}——跳过（脚本幂等）")

        for spec in EXISTING_UPDATES:
            ent = _entity_by_name(db, spec["entity_type"], spec["name"])
            if ent is None:
                print(f"[警告] 待补别名的实体不存在：{spec['name']}")
                continue
            attrs = dict(ent.attributes or {})
            cur = list(attrs.get("aliases", []))
            add = [a for a in spec["add_aliases"] if a not in cur]
            if not add:
                print(f"[已存在] {ent.display_name} 别名已齐——跳过")
                continue
            print(f"[补别名] {ent.display_name}: +{add}")
            if write:
                attrs["aliases"] = cur + add
                ent.attributes = attrs
                ent.locked = True
                ent.lock_note = LOCK_NOTE
                db.flush()
            updated += 1

        if not write:
            print("\n(试跑模式，未写库。加 --write 真正写入)")
            return 0

        # 关系：写入实体之后再挂
        for spec in RELATIONS:
            sub = db.scalar(
                select(GraphEntity).where(GraphEntity.canonical_name == spec["sub"]))
            obj = db.scalar(
                select(GraphEntity).where(GraphEntity.canonical_name == spec["obj"]))
            if sub is None or obj is None:
                print(f"[跳过] 关系缺端点：{spec['sub']} -{spec['pred']}-> {spec['obj']}")
                continue
            dup = db.scalar(
                select(GraphRelation).where(
                    GraphRelation.subject_id == sub.id,
                    GraphRelation.predicate == spec["pred"],
                    GraphRelation.object_id == obj.id,
                ))
            if dup is not None:
                print(f"[已存在] {sub.display_name} -{spec['pred']}-> {obj.display_name}")
                continue
            evidence = _co_evidence(chunks, *spec["co"], titles)
            db.add(GraphRelation(
                subject_id=sub.id,
                object_id=obj.id,
                predicate=spec["pred"],
                polarity=spec["pol"],
                confidence=spec["conf"],
                support_count=max(len(evidence), 1),
                evidence=evidence,
                locked=True,
            ))
            rel_created += 1
            print(f"[关系] {sub.display_name} -{spec['pred']}->{obj.display_name} "
                  f"证据 {len(evidence)} 条")

        if write:
            db.commit()
        print(f"\n完成：新增实体 {created}，补别名 {updated}，新增关系 {rel_created}")
        return 0
    finally:
        db.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="补录缺失实体与英文别名（KG 第 2/4 步）")
    ap.add_argument("--write", action="store_true", help="真正写库（默认只试跑）")
    return run(write=ap.parse_args().write)


if __name__ == "__main__":
    raise SystemExit(main())
