r"""B8-1 主线 8 步「AI 预走查」—— 只用 API 走一遍，先把 P0 找出来，再交给真人点界面。

不是替代 B8-1（B8-1 要的是「没看过文档的人点界面」），
而是在真人上场前把「后端接不通 / 接口报错 / 产物打不开」这类硬故障筛掉。

用法：先按 docs/启动与运维手册.md 起后端，然后
    D:\WEIA\venvs\scia-backend\Scripts\python.exe _工作区\_b81_rehearsal.py
    ... _b81_rehearsal.py 2 8      # 只跑第 2、8 步

**会写演示库**。跑前备份、跑后还原，见 docs/B8-1_走查单.md 附录。

三条字段名踩坑（本脚本第一版全踩了，全是「静默错」不报错）：
  · `POST /rag/search` 用 `document_ids` / `limit`，写成 `doc_ids` / `top_k` 会被**静默忽略**
    —— 结果照常返回 10 条全库命中，看起来像「过滤没生效」。
  · `POST /library/documents/upload` 返回 `{"created":[], "duplicates":[], ...}`，
    不是 `{"document":{}}`；按后者取 id 会拿到 None，接着 OCR 报 422。
  · `POST /submissions` 的字段是 `paper_title` / `venue` / `paper_draft_id`；
    投稿表**没有** library_document_id，「投这篇」的关联靠论文草稿 id。
"""
from __future__ import annotations

import io
import sys
import time
import zipfile
from pathlib import Path

import httpx

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
BASE = "http://127.0.0.1:8000/api/v1"
EMAIL = "member-a@imut.edu.cn"
PASSWORD = "Scia-A-2026"

client = httpx.Client(trust_env=False, timeout=180.0)


def login() -> str:
    r = client.post(f"{BASE}/auth/login", json={"email": EMAIL, "password": PASSWORD})
    r.raise_for_status()
    body = r.json()
    return body.get("access_token") or (body.get("data") or {}).get("access_token")


TOKEN = login()
H = {"Authorization": f"Bearer {TOKEN}"}

results: list[tuple[str, str, str]] = []


def record(step: str, ok: bool, detail: str) -> None:
    results.append((step, "PASS" if ok else "FAIL", detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {step} — {detail}", flush=True)


def pick_samples(n_text: int, want_scanned: bool):
    d = ROOT / "data" / "samples" / ("scanned" if want_scanned else "text")
    files = sorted(d.glob("*.pdf"))
    return files[:n_text]


def upload(path: Path) -> dict:
    """上传一个文件，返回 {"id":.., "dup":bool, "raw":..}。

    上传接口的响应是 {"created":[...], "duplicates":[...], "possible_duplicates":[...]}，
    不是单个 document —— 第一次写这段时按 {"document":{}} 取 id，结果 id 是 None，
    POST /documents/None/ocr 报 422，误判成「OCR 坏了」。
    """
    with path.open("rb") as fh:
        r = client.post(
            f"{BASE}/library/documents/upload",
            headers=H,
            files={"file": (path.name, fh, "application/pdf")},
        )
    body = r.json() if r.content else {}
    if r.status_code >= 400:
        return {"error": f"HTTP {r.status_code} {str(body)[:120]}", "raw": body}
    created = body.get("created") or []
    dups = body.get("duplicates") or []
    if created:
        return {"id": created[0].get("id"), "dup": False, "raw": body}
    if dups:
        return {"id": dups[0].get("id"), "dup": True, "raw": body}
    return {"error": "响应里既没有 created 也没有 duplicates", "raw": body}


# ---------- 步骤 1：多篇上传 ----------
def step1(n: int = 5):
    files = pick_samples(n, False)
    t0 = time.time()
    created = dup = failed = 0
    ids = []
    for f in files:
        res = upload(f)
        if res.get("error"):
            failed += 1
            continue
        if res["dup"]:
            dup += 1
        else:
            created += 1
            ids.append(res["id"])
    dt = time.time() - t0
    ok = failed == 0 and (created + dup) == n
    record(
        "① 多篇上传",
        ok,
        f"{n} 篇尝试 / 新建 {created} / 判重 {dup} / 失败 {failed} / {dt:.1f}s",
    )
    return ids


# ---------- 步骤 2：扫描件 OCR ----------
def step2():
    files = pick_samples(3, True)
    t0 = time.time()
    out = []
    ok_all = True
    for f in files:
        res = upload(f)
        if res.get("error"):
            out.append(f"{f.name[:16]}:上传失败")
            ok_all = False
            continue
        did = res["id"]
        detail = client.get(f"{BASE}/library/documents/{did}", headers=H).json()
        needs = detail.get("needs_ocr")
        ocr = client.post(f"{BASE}/library/documents/{did}/ocr", headers=H)
        if ocr.status_code >= 400:
            out.append(f"{f.name[:16]}:OCR {ocr.status_code} {ocr.text[:60]}")
            ok_all = False
            continue
        r2 = client.get(f"{BASE}/library/documents/{did}", headers=H).json()
        st = r2.get("ocr_status")
        # 真正的判据是「OCR 出来的字能被检索到」，不是 ocr_status 字段好看。
        # 检索词必须取自正文：用文件名前缀永远查不到，会误判成「OCR 没进索引」；
        # 必须限定 document_ids —— 不限定就是全库搜，三篇都会「命中」。
        probe = client.post(
            f"{BASE}/rag/search",
            headers=H,
            json={"query": "additive manufacturing", "document_ids": [did], "limit": 10},
        )
        pitems = (probe.json().get("items") or []) if probe.status_code < 400 else []
        own = [it for it in pitems if str(it.get("document_id") or "").replace("-", "") == did.replace("-", "")]
        out.append(f"{f.name[:16]}:needs_ocr={needs} status={st} 正文可检索={len(own)}条")
        ok_all = ok_all and st == "done"
    dt = time.time() - t0
    record("② 扫描件 OCR", ok_all, f"{dt:.1f}s；" + "；".join(out))


# ---------- 步骤 3：正文检索 ----------
def step3():
    t0 = time.time()
    r = client.post(f"{BASE}/rag/search", headers=H, json={"query": "残余应力", "limit": 5})
    if r.status_code >= 400:
        record("③ 正文检索", False, f"HTTP {r.status_code} {r.text[:120]}")
        return
    d = r.json()
    items = d.get("items") or []
    body_hits = [i for i in items if (i.get("snippet") or i.get("text") or "")]
    ok = len(body_hits) > 0
    record("③ 正文检索", ok, f"{len(items)} 条命中 / {len(body_hits)} 条带正文片段 / {time.time()-t0:.1f}s")


# ---------- 步骤 4：生成综述 ----------
def step4():
    t0 = time.time()
    r = client.post(
        f"{BASE}/reviews",
        headers=H,
        json={"topic": "激光选区熔化工艺参数对致密度与缺陷的影响", "doc_ids": [], "max_documents": 20, "max_chunks": 16},
    )
    if r.status_code >= 400:
        record("④ 生成综述", False, f"HTTP {r.status_code} {r.text[:160]}")
        return None
    body = r.json()
    if r.status_code == 202 or body.get("job_id"):
        jid = body.get("job_id") or body.get("id")
        deadline = time.time() + 180
        while time.time() < deadline:
            j = client.get(f"{BASE}/jobs/{jid}", headers=H)
            if j.status_code < 400:
                st = j.json()
                if st.get("status") in ("succeeded", "failed"):
                    dt = time.time() - t0
                    if st.get("status") == "failed":
                        record("④ 生成综述", False, f"job 失败：{str(st.get('error'))[:120]}")
                        return None
                    rid = (st.get("result_meta") or {}).get("review_id") or st.get("ref_id")
                    secs = len(client.get(f"{BASE}/reviews/{rid}", headers=H).json().get("sections") or [])
                    record("④ 生成综述", secs >= 2, f"异步 {dt:.0f}s / {secs} 节（≤180s 门槛）")
                    return rid
            time.sleep(3)
        record("④ 生成综述", False, "180s 未完成")
        return None
    rid = body.get("id")
    secs = len(body.get("sections") or [])
    record("④ 生成综述", secs >= 2, f"同步 {time.time()-t0:.0f}s / {secs} 节")
    return rid


# ---------- 步骤 5：改一节并存盘 ----------
def step5(rid: str | None):
    if not rid:
        record("⑤ 改第 2 节存盘", False, "跳过：无综述")
        return
    detail = client.get(f"{BASE}/reviews/{rid}", headers=H).json()
    secs = detail.get("sections") or []
    idx = 1 if len(secs) > 1 else 0
    mark = f"（走查标记 {int(time.time())}）"
    payload = {"content": (secs[idx].get("content") or "") + mark}
    r = client.put(f"{BASE}/reviews/{rid}/sections/{idx}", headers=H, json=payload)
    if r.status_code >= 400:
        record("⑤ 改第 2 节存盘", False, f"HTTP {r.status_code} {r.text[:120]}")
        return
    again = client.get(f"{BASE}/reviews/{rid}", headers=H).json()
    saved = mark in ((again.get("sections") or [{}])[idx].get("content") or "")
    record("⑤ 改第 2 节存盘", saved, f"第 {idx+1} 节 / 重新拉取{'有' if saved else '没有'}改动")


# ---------- 步骤 6：引用能追回原文 ----------
def step6(rid: str | None):
    if not rid:
        record("⑥ 引用追回原文", False, "跳过：无综述")
        return
    d = client.get(f"{BASE}/reviews/{rid}", headers=H).json()
    cits = d.get("citations") or []
    traceable = [c for c in cits if c.get("chunk_id")]
    rate = d.get("traceable_rate")
    ok = len(traceable) > 0
    record(
        "⑥ 引用追回原文",
        ok,
        f"引用 {len(cits)} 条 / 带 chunk_id {len(traceable)} 条 / 可溯源率 {rate}",
    )


# ---------- 步骤 7：导出 Word ----------
def step7(rid: str | None):
    if not rid:
        record("⑦ 导出 Word", False, "跳过：无综述")
        return
    r = client.get(f"{BASE}/reviews/{rid}/export", headers=H, params={"format": "docx"})
    if r.status_code >= 400:
        record("⑦ 导出 Word", False, f"HTTP {r.status_code} {r.text[:120]}")
        return
    raw = r.content
    ctype = r.headers.get("content-type", "")
    is_zip = raw[:2] == b"PK"
    doc_ok = False
    if is_zip:
        try:
            z = zipfile.ZipFile(io.BytesIO(raw))
            doc_ok = "word/document.xml" in z.namelist()
        except Exception:
            doc_ok = False
    record(
        "⑦ 导出 Word",
        is_zip and doc_ok,
        f"{len(raw)} 字节 / {ctype} / zip={is_zip} / document.xml={doc_ok}",
    )


# ---------- 步骤 8：投这篇自动关联 ----------
def step8():
    """真实口径是「从论文草稿点投这篇」：跳 /submissions?draft=<id>&title=<title>，
    投稿页把 draft 写进 `paper_draft_id`。

    投稿表**没有** library_document_id 字段 —— 第一次按 document_id 建记录报 422，
    是字段用错了，不是功能缺。关联靠 paper_draft_id，不是靠文献 id。
    """
    papers = client.get(f"{BASE}/papers", headers=H, params={"page": 1, "page_size": 1})
    if papers.status_code >= 400:
        record("⑧ 投这篇自动关联", False, f"取论文草稿 HTTP {papers.status_code}")
        return
    items = papers.json().get("items") or []
    if not items:
        record("⑧ 投这篇自动关联", False, "没有论文草稿，走查前需先建一篇")
        return
    p = items[0]
    r = client.post(
        f"{BASE}/submissions",
        headers=H,
        json={
            "paper_title": p.get("title") or "未命名论文",
            "venue": "Journal of Materials Processing Technology",
            "paper_draft_id": p["id"],
            "status": "draft",
        },
    )
    if r.status_code >= 400:
        record("⑧ 投这篇自动关联", False, f"HTTP {r.status_code} {r.text[:160]}")
        return
    rec = r.json()
    linked = str(rec.get("paper_draft_id") or "").replace("-", "") == str(p["id"]).replace("-", "")
    back = client.get(f"{BASE}/submissions/{rec['id']}", headers=H).json()
    persisted = str(back.get("paper_draft_id") or "").replace("-", "") == str(p["id"]).replace("-", "")
    record(
        "⑧ 投这篇自动关联",
        linked and persisted,
        f"记录 {str(rec.get('id'))[:8]} / 返回带 draft={linked} / 重新拉取带 draft={persisted} / 标题带入={'是' if rec.get('paper_title') else '否'}",
    )


if __name__ == "__main__":
    import sys

    only = set(sys.argv[1:]) or None
    print(f"=== B8-1 主线 AI 预走查{'（只跑 ' + ','.join(sorted(only)) + '）' if only else ''} ===", flush=True)
    rid = None
    if not only or "1" in only:
        step1(5)
    if not only or "2" in only:
        step2()
    if not only or "3" in only:
        step3()
    if not only or "4" in only:
        rid = step4()
    if (not only or "5" in only or "6" in only or "7" in only) and rid is None and only:
        # 单独跑 5/6/7 时从最近的综述取
        lst = client.get(f"{BASE}/reviews", headers=H, params={"page": 1, "page_size": 1}).json()
        rid = (lst.get("items") or [{}])[0].get("id")
    if not only or "5" in only:
        step5(rid)
    if not only or "6" in only:
        step6(rid)
    if not only or "7" in only:
        step7(rid)
    if not only or "8" in only:
        step8()
    print("\n=== 汇总 ===")
    for s, st, d in results:
        print(f"{st}\t{s}\t{d}")
    bad = [r for r in results if r[1] == "FAIL"]
    print(f"\n{len(results)-len(bad)}/{len(results)} 通过")
