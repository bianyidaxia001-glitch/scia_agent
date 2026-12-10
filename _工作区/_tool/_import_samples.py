"""B8-2 第 1 项：把 50 篇素材通过**真实上传接口**导入，统计「有原文率」。

## 为什么不直接写库

B8-2 验的是「导入流程能让每篇都关联上 PDF」。
直接 `INSERT` 一条带 `file_key` 的记录等于跳过了被测流程 ——
文件落盘、`document_attachments` 双写、PDF 探测都跑不到，
测出来的 100% 是假的。

所以走 `POST /library/documents/upload`，与界面上点「导入文献」同一条路径。

## 「有原文」怎么判

`documents.file_key` 非空 **且** `backend/storage/` 里那个文件真实存在。
只看字段不够：落盘失败时字段可能已经写进去了。

## 用法

```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_import_samples.py --dry-run
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_import_samples.py
```

`--dry-run` 只列出将导入哪些文件，不发请求。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
SAMPLES = ROOT / "data" / "samples"
DB = ROOT / "data" / "scia_demo.sqlite3"
STORAGE = ROOT / "backend" / "storage"
BASE = "http://127.0.0.1:8000"
ACCOUNT = {"email": "member-a@imut.edu.cn", "password": "Scia-A-2026"}


def login() -> str:
    body = json.dumps(ACCOUNT).encode()
    req = urllib.request.Request(
        f"{BASE}/api/v1/auth/login",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
        return json.loads(resp.read())["access_token"]


def upload(token: str, path: Path) -> dict:
    """multipart 上传一个文件。手写 multipart 是为了不依赖 httpx/requests。"""
    boundary = f"----b8{uuid.uuid4().hex}"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
        f"Content-Type: application/pdf\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    payload = head + path.read_bytes() + tail

    req = urllib.request.Request(
        f"{BASE}/api/v1/library/documents/upload",
        data=payload,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:  # noqa: S310
            return {"ok": True, "body": json.loads(resp.read())}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
        return {"ok": False, "error": f"HTTP {exc.code}: {detail}"}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "error": str(exc)[:200]}


def audit() -> dict:
    """统计「有原文率」。

    ## 为什么两条都要查

    只查 `file_key` 非空会把「字段写了但文件没落盘」算成有原文；
    只查 storage 目录又会把「文件在但记录没关联」算成有原文。
    两者都满足才算。
    """
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    cur = conn.cursor()
    rows = cur.execute(
        "select id, title, file_key from documents where deleted_at is null"
    ).fetchall()
    conn.close()

    with_key = 0
    with_file = 0
    missing: list[str] = []
    for doc_id, title, key in rows:
        if not key:
            continue
        with_key += 1
        # file_key 形如 `documents/<owner>/<hash>.pdf`，落盘路径是 storage/<key>
        candidate = STORAGE / key
        if candidate.exists() and candidate.stat().st_size > 0:
            with_file += 1
        else:
            missing.append(f"{title[:40]} → {key}")

    total = len(rows)
    return {
        "total": total,
        "with_key": with_key,
        "with_file": with_file,
        "missing": missing,
        "rate_key": with_key / total * 100 if total else 0.0,
        "rate_file": with_file / total * 100 if total else 0.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只列出，不上传")
    parser.add_argument("--limit", type=int, default=0, help="最多导入几篇（0 = 全部）")
    parser.add_argument("--match", default="", help="只导文件名含该串的（重导单篇用）")
    args = parser.parse_args()

    files = sorted(SAMPLES.rglob("*.pdf"))
    # 合成扫描件排在前面：它们最能暴露「OCR 路径没接上」的问题，
    # 排在后面的话一旦总数被封顶就永远轮不到
    files.sort(key=lambda p: (0 if p.name.startswith("synthetic_scan") else 1, p.name))

    if args.match:
        files = [p for p in files if args.match in p.name]
        print(f"按 --match「{args.match}」筛出 {len(files)} 篇")

    print(f"素材 {len(files)} 篇")
    if args.limit > 0:
        files = files[: args.limit]
        print(f"本次只导前 {len(files)} 篇")

    if args.dry_run:
        for path in files:
            size_mb = path.stat().st_size / 1048576
            print(f"  {size_mb:6.1f} MB  {path.name[:70]}")
        return 0

    before = audit()
    print(f"\n导入前：{before['total']} 篇，有 file_key {before['with_key']}，文件真实存在 {before['with_file']}")

    token = login()
    print("已登录\n")

    ok = skipped = failed = 0
    for index, path in enumerate(files, start=1):
        size_mb = path.stat().st_size / 1048576
        if size_mb > 50:
            print(f"  {index:2d}. 跳过（{size_mb:.1f} MB > 50 MB 上限）{path.name[:52]}")
            skipped += 1
            continue
        result = upload(token, path)
        if result["ok"]:
            body = result["body"]
            # 判重命中时后端返 skipped 列表，不算失败
            if body.get("skipped"):
                skipped += 1
                print(f"  {index:2d}. 跳过（已存在）{path.name[:56]}")
            else:
                ok += 1
                created = body.get("created") or []
                print(f"  {index:2d}. ✓ {path.name[:56]}  → {len(created)} 条")
        else:
            failed += 1
            print(f"  {index:2d}. ✗ {path.name[:48]}  {result['error'][:70]}")

    after = audit()
    print("\n" + "=" * 70)
    print(f"本次：成功 {ok} / 跳过 {skipped} / 失败 {failed}")
    print(f"库内：{after['total']} 篇（导入前 {before['total']}）")
    print(f"有 file_key：{after['with_key']}（{after['rate_key']:.1f}%）")
    print(f"文件真实存在：{after['with_file']}（{after['rate_file']:.1f}%）")
    if after["missing"]:
        print(f"\n字段有 key 但文件不存在 {len(after['missing'])} 条：")
        for item in after["missing"][:10]:
            print(f"  {item}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
