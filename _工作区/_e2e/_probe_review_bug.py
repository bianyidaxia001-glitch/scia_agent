"""最小复现：POST /reviews 传非空 doc_ids 是否必然 500。"""
import sys, json
sys.path.insert(0, "_工作区/_e2e")
from _common import Ctx, login, StepFailed

ctx = Ctx(); login(ctx)

# 取一篇真实文献
page = ctx.api("GET", "/library/documents?page_size=1")
doc = (page.get("items") or [None])[0]
print("用文献:", doc["id"], "|", doc["title"][:40])

for label, body in [
    ("A. 不传 doc_ids（按主题选）", {"topic": "审计质量", "max_documents": 2, "max_chunks": 4}),
    ("B. 传 1 个 doc_ids", {"topic": "审计质量", "doc_ids": [doc["id"]], "max_documents": 2, "max_chunks": 4}),
]:
    try:
        r = ctx.api("POST", "/reviews", body, expect=(200, 201, 202), timeout=300,
                    step=label)
        print(f"  {label}: OK  返回键={list(r)[:5]}")
        rid = r.get("id")
        if rid:
            ctx.api("DELETE", f"/reviews/{rid}", expect=(200, 204))
            print("    （已清理）")
    except StepFailed as e:
        print(f"  {label}: ✗ {e.reason[:90]}")
