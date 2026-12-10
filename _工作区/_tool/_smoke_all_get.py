"""对 OpenAPI 里所有无路径参数的 GET 路径发一次请求，找出 5xx 与异常 404。

## 为什么这么做
手工猜路径已经错三次（`/library/stats` 实际是 `/library/documents/stats`，
`/search/global` 实际是 `/global-search`）。猜不可靠，OpenAPI 才是权威。
本脚本只报「路由存在但请求失败」，不判断业务语义。

## 口径
- 401/403 不算缺陷（权限设计）
- 404 算缺陷（路由在 OpenAPI 里却 404 = 挂载问题）
- 422 不算（缺必需参数是正常校验）
- 5xx 一律算缺陷
"""
import httpx, re, sys

B = "http://127.0.0.1:8000"
c = httpx.Client(trust_env=False, timeout=25)
spec = c.get(f"{B}/api/v1/openapi.json").json()

tok = c.post(f"{B}/api/v1/auth/login",
             json={"email": "admin@imut.edu.cn", "password": "Scia2026demo"}).json()["access_token"]
H = {"Authorization": "Bearer " + tok}

targets = []
for path, ops in spec["paths"].items():
    if "get" not in ops:
        continue
    if "{" in path:            # 有路径参数，跳过（需真实 id）
        continue
    targets.append(path)

print(f"待测 GET 路径（无路径参数）：{len(targets)} 条\n")
bad, warn = [], []
for p in sorted(targets):
    try:
        r = c.get(B + p, headers=H)
    except Exception as ex:
        bad.append((p, "EXC", f"{type(ex).__name__}: {ex}"))
        continue
    code = r.status_code
    if code >= 500:
        bad.append((p, code, r.text[:120]))
    elif code == 404:
        bad.append((p, code, r.text[:100]))
    elif code == 422:
        warn.append((p, code, r.text[:80]))

print(f"=== 5xx / 404（缺陷）{len(bad)} 条 ===")
for p, code, msg in bad:
    print(f"  [{code}] {p}\n        {msg}")

print(f"\n=== 422（缺必需参数，非缺陷）{len(warn)} 条 ===")
for p, code, msg in warn[:15]:
    print(f"  {p}")
if len(warn) > 15:
    print(f"  … 另 {len(warn)-15} 条")
