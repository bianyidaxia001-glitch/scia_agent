"""从 Europe PMC 补全文（开放获取文献）。

背景（2026-11-14 实测）：
- 库里 91 篇文献只有 1 篇挂了全文 PDF，258/261 个分块是摘要级，导致 RAG 只能基于摘要推演。
- Unpaywall 要求真实个人邮箱，且它给的链接 9 个里 8 个是 403（ScienceDirect / Wiley 反爬）。
- Europe PMC 的 fullTextXML 是**官方 API**，无需 key，命中即可拿到 4-6 万字正文。
  实测 Windows 端全部 85 篇有 DOI 的文献遍一遍：10 篇有 PMCID，占 12%。
  MDPI（10.3390）命中率最高（7/15 = 47%），Elsevier 基本为 0。

做法：DOI → PMCID → fullTextXML → 纯文本 → PDF(PyMuPDF) → storage → file_key → 重建分块。
**只处理 file_key 为空的文献**，不动已有全文。

用法（在项目根目录执行）：
    python backend/scripts/backfill_fulltext_epmc.py --dry-run --limit 3   # 只查不入库
    python backend/scripts/backfill_fulltext_epmc.py --limit 5             # 入 5 篇
    python backend/scripts/backfill_fulltext_epmc.py --limit 99            # 扫全部

注意：
- 需要能访问 ebi.ac.uk（本机需走代理：HTTPS_PROXY=http://127.0.0.1:7890）
- 每篇之间 sleep 0.5 秒，别把对方打挂
- 拿不到 PMCID 的直接跳过，不编造、不用盗版镜像
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import time
import uuid
from pathlib import Path

import httpx

# 不管从哪个目录运行，都把 backend 加进 sys.path
# 脚本位于 backend/scripts/，项目根是上两级；backend 是上一级
_HERE = Path(__file__).resolve().parent
_BACKEND = _HERE.parent
_ROOT = _BACKEND.parent
sys.path.insert(0, str(_BACKEND))
# .env 的 DATABASE_URL 是相对路径（../data/），所以工作目录必须是 backend/
import os
os.chdir(_BACKEND)

API = 'https://www.ebi.ac.uk/europepmc/webservices/rest'
UA = 'scia-demo/0.1 (academic metadata enrichment)'


def clean_xml(xml: str) -> str:
    """把 JATS XML 清洗成可读纯文本，只保留摘要与正文。

    JATS 结构是 <front>(期刊元数据/作者/单位/摘要) + <body>(正文) + <back>(参考文献/致谢)。
    早期版本只删 ref-list，结果开头一大段是 ISSN、DOI、作者邮箱、投稿日期等杂讯，
    占掉前 2 个分块 —— 检索时会被当成正文命中。所以这里先**只提取 abstract 和 body**。
    """
    import html as _html

    pieces: list[str] = []

    # 摘要（可能在 front/abstract 或 body 前的独立 abstract）
    for m in re.finditer(r'<abstract\b[^>]*>(.*?)</abstract>', xml, flags=re.S | re.I):
        pieces.append(m.group(1))

    # 正文
    m = re.search(r'<body\b[^>]*>(.*?)</body>', xml, flags=re.S | re.I)
    if m:
        pieces.append(m.group(1))
    elif not pieces:
        # 没有 body 也没 abstract（极少数），退回全文再清
        pieces.append(xml)

    text = '\n'.join(pieces)

    # 去掉正文里的表格/图/公式对象（纯文本里没有意义，还制造噪声）
    for tag in ('table-wrap', 'fig', 'graphic', 'inline-formula',
                'disp-formula', 'supplementary-material'):
        text = re.sub(rf'<{tag}\b.*?</{tag}>', ' ', text, flags=re.S | re.I)
        text = re.sub(rf'<{tag}\b[^>]*/>', ' ', text, flags=re.I)

    # 块级标签转换行，保住段落边界
    for tag in ('p', 'title', 'sec', 'abstract', 'article-title', 'caption', 'list-item'):
        text = re.sub(rf'</{tag}>', '\n\n', text, flags=re.I)
        text = re.sub(rf'<{tag}[^>]*>', '\n', text, flags=re.I)

    # 其余标签去掉
    text = re.sub(r'<[^>]+>', ' ', text)
    text = _html.unescape(text)

    # 空白归一：保留段落，压缩行内空白
    lines = []
    for ln in text.split('\n'):
        ln = re.sub(r'[ \t]+', ' ', ln).strip()
        if ln:
            lines.append(ln)
    return '\n\n'.join(lines)


def text_to_pdf(text: str) -> bytes:
    """用 PyMuPDF 把纯文本排成 PDF（英文，内置字体够用）。"""
    import fitz

    doc = fitz.open()
    # A4 点单位
    page_w, page_h = 595, 842
    margin = 56
    font_size = 10.5
    line_h = font_size * 1.55
    max_w = page_w - margin * 2

    page = doc.new_page(width=page_w, height=page_h)
    y = margin

    def wrap(s: str) -> list[str]:
        # 按宽度贪心折行（英文按词）
        out, cur = [], ''
        for word in s.split(' '):
            trial = (cur + ' ' + word).strip()
            if fitz.get_text_length(trial, fontname='helv', fontsize=font_size) <= max_w:
                cur = trial
            else:
                if cur:
                    out.append(cur)
                cur = word
        if cur:
            out.append(cur)
        return out

    for para in text.split('\n\n'):
        for line in wrap(para) or ['']:
            if y + line_h > page_h - margin:
                page = doc.new_page(width=page_w, height=page_h)
                y = margin
            page.insert_text((margin, y), line, fontname='helv', fontsize=font_size)
            y += line_h
        y += line_h * 0.45  # 段间距

    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=2)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from app.core.config import get_settings
    from app.models.document import Document
    from app.services import chunking, storage

    settings = get_settings()
    engine = create_engine(settings.DATABASE_URL)

    http = httpx.Client(trust_env=False, timeout=90, follow_redirects=True,
                        headers={'User-Agent': UA})

    with Session(engine) as db:
        docs = db.scalars(
            select(Document).where(
                Document.doi.is_not(None),
                Document.doi != '',
                Document.file_key.is_(None),
            ).limit(200)
        ).all()

        ok = 0          # 成功入库篇数
        tried = 0       # 已尝试篇数（含失败）
        max_try = args.limit * 8   # 兜底：最多试 8 倍，避免一路空转
        for doc in docs:
            if ok >= args.limit or tried >= max_try:
                break
            tried += 1
            doi = doc.doi
            print(f'\n[第 {tried} 篇 / 成功 {ok}] {doi}  {str(doc.title)[:40]}')

            # 1) DOI → PMCID
            pmcid = None
            try:
                r = http.get(API + '/search', params={
                    'query': f'DOI:"{doi}"', 'format': 'json',
                    'resultType': 'lite', 'pageSize': 1})
                if r.status_code == 200:
                    res = (r.json().get('resultList') or {}).get('result') or []
                    if res:
                        pmcid = res[0].get('pmcid')
            except Exception as e:
                print(f'    search 失败: {type(e).__name__}')
            if not pmcid:
                print('    无 PMCID，跳过')
                continue
            print(f'    PMCID {pmcid}')

            # 2) 全文 XML
            try:
                fr = http.get(f'{API}/{pmcid}/fullTextXML')
                if fr.status_code != 200:
                    print(f'    XML HTTP {fr.status_code}，跳过')
                    continue
            except Exception as e:
                print(f'    XML 失败: {type(e).__name__}')
                continue

            text = clean_xml(fr.text)
            print(f'    正文 {len(text):,} 字符')
            if len(text) < 3000:
                print('    正文过短，跳过')
                continue

            if args.dry_run:
                ok += 1
                continue

            # 3) 生成 PDF 并入库
            pdf = text_to_pdf(text)
            stored = storage.save_stream(
                io.BytesIO(pdf), filename=f'{doi.replace("/", "_")}.pdf',
                owner_id=doc.owner_id,
            )
            doc.file_key = stored.key
            db.add(doc)
            db.commit()
            print(f'    PDF {len(pdf) / 1024:.0f} KB → {stored.key[:40]}...')

            # 4) 重建分块
            n = chunking.build_chunks(db, doc)
            print(f'    分块 {n} 个')
            ok += 1
            time.sleep(0.5)

        print(f'\n完成 {ok} 篇（尝试 {tried} 篇）')

        # 汇总
        total = db.scalar(select(__import__('sqlalchemy').func.count()).select_from(Document))
        withfile = db.scalar(
            select(__import__('sqlalchemy').func.count()).select_from(Document)
            .where(Document.file_key.is_not(None))
        )
        print(f'  文献 {total} 篇 | 有全文 {withfile} 篇')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
