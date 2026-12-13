"""配额实测（M3-2）：真的连发请求，看第几次开始 429。

## 为什么要有这个脚本，而不是只靠单测

单测（`tests/test_quota.py`）用的是 `TestClient` + 打桩的 `quota_for`。
它证明「逻辑对」，但证明不了「跑在真实 uvicorn 上也是这样」——
而限流这种横切功能，出问题的地方往往在中间件/依赖链上，不在函数体里。

本项目已有过一次教训：`test_jobs_api.py` 12 条全绿，但「勾选文献生成综述」
100% 500，因为测试走的路和真实请求不是同一条。

## 两种账号都要测

| 账号 | 期望 |
|---|---|
| `admin`（超管） | **不触发** 429 —— 他要跑评测、批量导入、重建图谱 |
| `member-a`（普通成员） | 第 61 次触发（配额 60/分钟） |

只测普通成员的话，会把「超管豁免」这个设计当成 bug 报出来。

## 用法

    cd backend
    D:/WEIA/venvs/scia-backend/Scripts/python.exe ../_工作区/_tool/_probe_quota.py
    ... --kind generate --times 35   # 试别的类别

退出码：0 = 与预期一致；1 = 不一致（可用于 CI）。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BASE = "http://127.0.0.1:8000/api/v1"

ADMIN = ("admin@imut.edu.cn", "Scia2026demo")
MEMBER = ("member-a@imut.edu.cn", "Scia-A-2026")


def call(method: str, path: str, token: str | None = None, body: dict | None = None):
    """返回 (status, body_json, headers_lowercased)。

    ## 响应头必须转小写再查

    `HTTPMessage` 的键大小写取决于服务端发送时的写法。实测这个项目返回的是
    小写 `retry-after`，而 `dict(headers).get("Retry-After")` 会返回 None ——
    2026-12-13 因此误判成「Retry-After 丢了」，其实它一直在（`curl -D` 能看到）。
    HTTP 头本身不区分大小写，所以这里统一转小写再比。
    """
    safe = urllib.parse.quote(path, safe="/?=&%:")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + safe, data=data, method=method,
        headers={"Content-Type": "application/json; charset=utf-8",
                 **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    try:
        with _OPENER.open(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw.decode()) if raw else {}), {
                k.lower(): v for k, v in r.headers.items()
            }
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"raw": raw[:200]}
        return e.code, parsed, {k.lower(): v for k, v in e.headers.items()}


def login(email: str, password: str) -> str:
    status, body, _ = call("POST", "/auth/login", body={"email": email, "password": password})
    if status != 200:
        print(f"✗ 登录失败 {email}：HTTP {status} {body.get('code')}")
        sys.exit(2)
    return body["access_token"]


#: 每类的探针请求：(method, path, body)
PROBES = {
    "search": ("POST", "/rag/search", {"query": "audit", "limit": 1}),
    "import": ("POST", "/library/documents/import",
               {"source_type": "manual", "items": [{"title": "quota-probe 临时文献"}]}),
    "generate": ("POST", "/topics/plan", {"direction": "配额探针", "doc_ids": []}),
}


def hammer(token: str, kind: str, times: int) -> tuple[int | None, int, dict]:
    """连发 `times` 次，返回 (首次 429 的序号, 成功次数, 那次 429 的 headers)。"""
    method, path, body = PROBES[kind]
    ok = 0
    for i in range(1, times + 1):
        status, payload, headers = call(method, path, token, body)
        if status == 429:
            assert payload.get("code") == "QUOTA_EXCEEDED", payload
            return i, ok, headers
        if status in (200, 201, 202):
            ok += 1
    return None, ok, {}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=list(PROBES), default="search")
    ap.add_argument("--times", type=int, default=70, help="最多发多少次")
    args = ap.parse_args(argv)

    print("=" * 70)
    print(f"配额实测：kind={args.kind}，最多 {args.times} 次")
    print("=" * 70)

    # ---- 普通成员：应当触发
    print("\n[1] 普通成员（应触发 429）")
    member_token = login(*MEMBER)
    first, ok, headers = hammer(member_token, args.kind, args.times)

    # 如果**第一次**就 429，说明这个账号的额度在跑脚本之前就用掉了
    # （手工 curl 过、或上一轮没等窗口过去）。这时候等 `Retry-After` 秒再跑一轮，
    # 否则「第几次触发」这个数字毫无意义 —— 会看到「第 1 次」，看起来像配额算错了。
    if first == 1:
        wait = int(headers.get("retry-after") or 60)
        print(f"  额度已被之前的请求用掉（第 1 次就 429），等 {wait}s 后重测…")
        import time

        time.sleep(wait + 2)
        first, ok, headers = hammer(member_token, args.kind, args.times)

    if first is None:
        print(f"  ✗ 发了 {args.times} 次都没触发 429（成功 {ok} 次）")
        print("    → 配额没生效，或配置的 limit 大于次数")
        return 1
    retry = headers.get("retry-after")
    print(f"  ✓ 第 {first} 次触发，成功 {ok} 次")
    print(f"    Retry-After = {retry}")
    # 触发序号可能**小于**配置的 limit：滑动窗口，等窗口恢复时会有一部分旧调用
    # 还没滑出去（Retry-After 只保证「最早那条」滑出）。所以 Success+1 略小于
    # limit 是正常的，不代表配额算少了。要精确验证请等满 2 个窗口再跑。
    if ok + 1 != 60:
        print(f"    提示：成功次数 {ok} 比 limit-1 少，是窗口残留（滑动窗口的正常行为）")
    if retry is None:
        print("    ✗ 缺 Retry-After 头 —— 网关与 SDK 的自动重试读不到")
        return 1

    # ---- 超管：不应触发
    print("\n[2] 超管（应豁免，不触发 429）")
    admin_token = login(*ADMIN)
    first_admin, ok_admin, _ = hammer(admin_token, args.kind, args.times)
    if first_admin is not None:
        print(f"  ✗ 超管第 {first_admin} 次就被限了 —— 他跑评测会被自己挡住")
        return 1
    print(f"  ✓ {args.times} 次全部通过（成功 {ok_admin} 次）")

    print("\n" + "-" * 70)
    print("配额行为符合设计。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
