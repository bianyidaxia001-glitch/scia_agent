"""给已有文献补挂开放获取全文 PDF（走 `POST /library/documents/{id}/fulltext`）。

## 为什么需要这份脚本

M1 换库后，337 篇里只有 1 篇能进精读（原文 PDF 随 95 篇旧文献一起删了）。
阅读器点开是「这篇文献还没挂原文」空态 —— 这是演示必踩风险的第一条。

## 候选从哪来

`_corpus/oa_candidates.json`，由 Semantic Scholar 批量接口按 DOI 查 `openAccessPdf` 得来
（230 个 DOI 里 143 个有 OA 版本）。**这家接口 429 很紧**，脚本里已加退让重试。

## 三个必须先过滤掉的坑（都是实测出来的）

1. **SSRN 的 DOI 链接返回的不是 PDF**（`https://doi.org/10.2139/ssrn.xxxx` 打不开或返回 HTML）
   → 直接跳过 `doi.org/10.2139` 开头的
2. **机构库的 bitstream 链接可能是落地页**（`text/html`）
   → 校验首 5 字节是不是 `%PDF-`，不是就换下一个
3. **扫描版 PDF 没有文本层**，后端会返回 422（`attach_fulltext` 的硬要求）
   → **上传前先用 pymupdf 抽一次文本**，抽不到就跳过。不然每篇都白跑一次 HTTP

## 用法

    cd backend
    D:/WEIA/venvs/scia-backend/Scripts/python.exe ../_工作区/_tool/_attach_oa_fulltext.py --target 30
    ... --target 30 --execute        # 真正上传
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
import urllib.parse
import uuid
from pathlib import Path

BACKEND = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
) / "backend"
sys.path.insert(0, str(BACKEND / ".." / "_工作区" / "_tool"))

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
UA = "Mozilla/5.0 (compatible; SCIA-corpus/1.0)"

ROOT = BACKEND.parent
CORPUS = ROOT / "_工作区" / "_corpus" / "finance_corpus.json"
CANDIDATES = ROOT / "_工作区" / "_corpus" / "oa_candidates.json"
TMP = ROOT / "_工作区" / "_corpus" / "_pdf_tmp"

BASE = "http://127.0.0.1:8000/api/v1"
ADMIN = ("admin@imut.edu.cn", "Scia2026demo")

#: 这些域名/前缀的"PDF 链接"实测拿不到 PDF，先排除，省时间
SKIP_PREFIX = (
    "https://doi.org/10.2139",   # SSRN：DOI 解析后要登录/返回 HTML
    "https://www.ssrn.com",
    "https://papers.ssrn.com",
)


def api(method: str, path: str, token: str | None = None, body: dict | None = None):
    safe = urllib.parse.quote(path, safe="/?=&%")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + safe, data=data, method=method,
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    with _OPENER.open(req, timeout=180) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw else {}


def login() -> str:
    return api("POST", "/auth/login", body={"email": ADMIN[0], "password": ADMIN[1]})["access_token"]


def download(url: str, dest: Path) -> bool:
    """下载并校验是 PDF。返回是否成功。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/pdf,*/*"})
        with _OPENER.open(req, timeout=60) as r:
            head = r.read(5)
            if head != b"%PDF-":
                return False
            dest.write_bytes(head + r.read())
        return dest.stat().st_size > 20_000  # 太小多半是错误页伪装的
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        return False


def has_text_layer(path: Path) -> tuple[bool, int]:
    """用 pymupdf 抽文本。抽不到说明是扫描版，后端会 422。"""
    try:
        import fitz  # pymupdf
    except ImportError:
        return True, -1  # 没装就跳过这层判断，让后端兜
    try:
        with fitz.open(path) as doc:
            chars = sum(len(page.get_text().strip()) for page in doc)
        return chars >= 200, chars  # 与后端 MIN_FULLTEXT_CHARS 同量级
    except Exception:  # noqa: BLE001 - 损坏的 PDF 一律当失败
        return False, 0


_TAG = re.compile(r"<[^>]+>")
_NORM = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")


def _norm_title(s: str) -> str:
    """标题归一化：剥 HTML 标签 + 反转义实体 + 去标点 + 小写。

    2026-12-12：原来用 `item["title"].strip() == title.strip()` 精确比对，
    13 个候选判成「库里找不到文献」。原因是三处不一致：
    ① 语料标题带 `<i>Says Who?</i>` 这类斜体标签，库里存的是剥过的；
    ② `&amp;` 在两边一边转义过一边没有；
    ③ 末尾句点/冒号一边有一边没有。
    **精确比对在这种跨源数据上永远不会稳**，必须归一化。
    """
    s = _TAG.sub(" ", s or "")
    for a, b in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#x27;", "'")):
        s = s.replace(a, b)
    return _NORM.sub("", s.lower())


def find_doc_id(token: str, doi: str | None, title: str) -> str | None:
    """按标题在库里找 document id。**按 DOI 查不了**（列表接口没有 doi 参数）。"""
    want = _norm_title(title)
    if not want:
        return None
    # 用归一化后的前 30 个字符去搜（搜索接口对标签和标点敏感，去掉更稳）
    probe = title[:_TAG.sub(" ", title).find(" ") + 1 if "<" in title else 40] or title[:30]
    for q in (probe, title[:30], title[:20]):
        try:
            res = api("GET", f"/library/documents?q={urllib.parse.quote(q)}&page_size=20", token)
        except Exception:  # noqa: BLE001 - 搜不到就换下一个探针
            continue
        for item in res.get("items") or []:
            if _norm_title(item["title"]) == want:
                return item["id"]
    return None


def already_has_fulltext(token: str) -> set[str]:
    """已经挂了原文的 document id 集合，用来跳过 —— 否则重跑会把成功的再传一遍
    （`attach_fulltext` 会替换旧文件，不报错但白花一次上传+抽文本）。"""
    ids: set[str] = set()
    page = 1
    while True:
        res = api("GET", f"/library/documents?has_file=true&page_size=100&page={page}", token)
        items = res.get("items") or []
        ids.update(i["id"] for i in items)
        if len(items) < 100:
            break
        page += 1
    return ids


def upload(token: str, doc_id: str, path: Path, filename: str) -> tuple[bool, str]:
    """multipart 上传。urllib 没有现成的 multipart，手搓一个。"""
    boundary = "----SCIA" + uuid.uuid4().hex
    body = b""
    body += f"--{boundary}\r\n".encode()
    body += f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode()
    body += b"Content-Type: application/pdf\r\n\r\n"
    body += path.read_bytes()
    body += f"\r\n--{boundary}--\r\n".encode()

    req = urllib.request.Request(
        f"{BASE}/library/documents/{doc_id}/fulltext",
        data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                 "Authorization": f"Bearer {token}"},
    )
    try:
        with _OPENER.open(req, timeout=300) as r:
            d = json.loads(r.read().decode())
            return True, f"chunks={d.get('chunks')} replaced={d.get('replaced')}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} {e.read().decode()[:160]}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {str(e)[:120]}"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=30, help="成功挂上多少篇就停")
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--max-try", type=int, default=90, help="最多试多少个候选")
    args = ap.parse_args(argv)

    cands = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    # 优先试机构库（SSRN 基本必失败），再按原顺序
    cands.sort(key=lambda c: (0 if "ssrn" in c["pdf"].lower() else 1))

    print(f"候选 {len(cands)} 条，目标 {args.target} 篇，最多试 {args.max_try} 条")
    print(f"模式：{'执行' if args.execute else 'dry-run'}")

    token = login() if args.execute else ""
    TMP.mkdir(parents=True, exist_ok=True)
    have = already_has_fulltext(token) if args.execute else set()
    if have:
        print(f"库里已有 {len(have)} 篇挂了原文，这些会跳过")

    ok = tried = 0
    failures: list[tuple[str, str]] = []

    for c in cands:
        if ok >= args.target or tried >= args.max_try:
            break
        url = c["pdf"]
        if url.startswith(SKIP_PREFIX):
            continue
        tried += 1
        title = c["title"][:50]

        if not args.execute:
            print(f"  [{tried}] 将尝试 {title}")
            continue

        doc_id = find_doc_id(token, c.get("id"), c["title"])
        if not doc_id:
            failures.append((title, "库里找不到对应文献"))
            print(f"  [{tried}] ✗ 找不到文献：{title}")
            continue
        if doc_id in have:
            print(f"  [{tried}] - 已有原文，跳过：{title}")
            continue

        dest = TMP / f"{doc_id}.pdf"
        if not download(url, dest):
            failures.append((title, "下载失败或不是 PDF"))
            print(f"  [{tried}] ✗ 下载失败：{title}")
            time.sleep(1)
            continue

        has_text, chars = has_text_layer(dest)
        if not has_text:
            failures.append((title, f"无文本层（{chars} 字符）"))
            print(f"  [{tried}] ✗ 扫描版跳过：{title}")
            dest.unlink(missing_ok=True)
            continue

        good, msg = upload(token, doc_id, dest, f"{c['title'][:80]}.pdf")
        if good:
            ok += 1
            have.add(doc_id)
            print(f"  [{tried}] ✓ {title}（{chars} 字符，{msg}）")
            dest.unlink(missing_ok=True)
        else:
            failures.append((title, msg))
            print(f"  [{tried}] ✗ 上传失败：{title} — {msg}")
            dest.unlink(missing_ok=True)

    print(f"\n成功 {ok} 篇 / 试了 {tried} 条 / 失败 {len(failures)}")
    if failures:
        print("\n失败原因分布：")
        from collections import Counter
        for reason, n in Counter(r for _, r in failures).most_common(6):
            print(f"  {n:>3}× {reason[:70]}")
    return 0 if ok >= args.target else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
