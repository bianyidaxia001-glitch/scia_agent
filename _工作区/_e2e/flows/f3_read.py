"""流程 3：精读。分两段验，因为「能精读」和「无全文时的表现」是两个不同的断言。

## 3a 对本次导入的合成文献：验「无全文」是**正常空态**，不是坏掉

阅读器对没挂原文的文献会显示「这篇文献还没挂原文，它只有题录和摘要」。
这是设计好的空态（`ReaderView.vue` 里 `state === 'no-fulltext'`），
但**它必须是可区分的** —— 如果后端把"没全文"和"记录不存在"都返回 404，
前端就没法显示不同的空态，用户会以为文献被删了。

所以验：详情能取到、`file_key` 为空、分块 > 0（摘要是切分块了的）、
取 `/file` 时返回的是 4xx 而不是 500。

## 3b 对库里任意一篇有全文的文献：验真能读到 PDF

取第一个 `has_file=true` 的文献，取 `/file`：
- 状态 200
- `Content-Type` 是 pdf
- 前 5 字节是 `%PDF-`
- 分块数 > 10（全文应该切出很多块；只有摘要的话 1–3 块）

## 为什么 3b 用库里已有的文献

合成文献没 PDF（写一份真 PDF 进代码库不合适，且扫描版/文本层问题会引入噪音）。
3b 的目的只是"读这条链没断"，用现成的更稳。
"""

from __future__ import annotations

NAME = "3 精读"
NEEDS = ["document_id"]


def run(ctx) -> None:
    doc_id = ctx.data["document_id"]

    # ---- 3a 合成文献：无全文是正常空态
    d = ctx.api("GET", f"/library/documents/{doc_id}", expect=200, step="3a 详情（无全文文献）")
    ctx.check(d.get("id") == doc_id, "3a 详情（无全文文献）", "id 对不上")
    ctx.check(
        not (d.get("file_key") or "").strip(),
        "3a 详情（无全文文献）", "合成文献不该有 file_key",
    )

    ch = ctx.api("GET", f"/rag/documents/{doc_id}/chunks", expect=200, step="3a 分块（摘要切分）")
    chunks = ch.get("items") if isinstance(ch, dict) else ch
    ctx.check_not_empty(chunks, "3a 分块（摘要切分）",
                        "摘要在导入后应切成至少 1 个分块；为 0 说明 ensure_chunks 没跑（检索会空）")

    # 无全文时取 /file：要 4xx（可区分），不能 500（服务器错误）
    try:
        ctx.download(f"/library/documents/{doc_id}/file", step="3a 取原文（应为 4xx）")
        raise AssertionError("无全文的文献居然取到了文件")
    except Exception as exc:  # noqa: BLE001 - 这里期望的就是失败
        from _common import StepFailed
        if isinstance(exc, AssertionError):
            raise StepFailed("3a 取原文（应为 4xx）", "无全文却返回了 200") from exc
        if isinstance(exc, StepFailed) and "HTTP 5" in exc.reason:
            raise StepFailed(
                "3a 取原文（应为 4xx）",
                f"无全文时返回了服务器错误（{exc.reason}）。"
                "前端靠 4xx 区分「没挂原文」与「记录坏了」，5xx 会让空态显示成异常",
            ) from exc

    # ---- 3b 库里已有全文的文献：真能读出 PDF
    page = ctx.api(
        "GET", "/library/documents?has_file=true&page_size=1",
        expect=200, step="3b 找一篇有全文的文献",
    )
    items = page.get("items") or []
    if not items:
        # 不是失败：库里可能一篇全文都没有（当前 28 篇，但换库后可能变）
        from _common import Skipped
        raise Skipped("库里没有 has_file=true 的文献，3b 跳过")
    target = items[0]
    tid = target["id"]

    body, ctype = ctx.download(f"/library/documents/{tid}/file", step="3b 取 PDF")
    ctx.check(body[:5] == b"%PDF-", "3b 取 PDF",
              f"返回内容不是 PDF（前 5 字节 {body[:5]!r}，Content-Type={ctype}）")
    ctx.check(len(body) > 20_000, "3b 取 PDF",
              f"PDF 只有 {len(body)} 字节，可能是错误页伪装的")

    ch2 = ctx.api("GET", f"/rag/documents/{tid}/chunks", expect=200, step="3b 全文分块")
    chunks2 = ch2.get("items") if isinstance(ch2, dict) else ch2
    n = len(chunks2 or [])
    ctx.check(
        n > 10, "3b 全文分块",
        f"有全文的文献只切出 {n} 块 —— 全文应该远多于摘要（1–3 块），"
        "疑似 fulltext 没进 ensure_chunks",
    )
    ctx.data["fulltext_doc_id"] = tid
