"""验证 B1-5：研究方案 PATCH 是否真的把 problem / feasibility / resources 存进去了。

## 为什么必须用真实 HTTP 而不是单测

「保存成功但没存进去」这类缺陷的成因是**前端漏发字段**。
组件单测如果只 mock `apiUpdateIdea`，永远发现不了 —— 它测的是「调用发生了」，
不是「服务端真的收到了这三个字段」。

所以这里走真实链路：
`PATCH /api/v1/ideas/{id}` → 再 `GET` 回读 → 逐字段比对。

## 用哪个账号 / 哪条数据

- 用管理员登录（`admin@imut.edu.cn`），能改所有 schema；
- **自己新建一条测试方案**（`POST /ideas` 太贵会调模型），
  改为：直接挑库里已有的那条，改前把原值存下来，测完**还原**。
- 若库里没有可取的数据，脚本会跳过并退出码 2（不算失败）。

## 用法

```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_verify_idea_patch.py
```

退出码：0 = 三字段都能存回；1 = 有字段丢失；2 = 没有可测数据 / 环境不可用。
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
EMAIL = "admin@imut.edu.cn"
PASSWORD = "Scia2026demo"

# 要验证的三个字段，以及各自的测试值（带时间戳，避免与已有内容相同而误判）
FIELDS = ("problem", "feasibility", "resources")


def call(method: str, path: str, token: str | None = None, body: dict | None = None):
    url = f"{BASE}{path}"
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    # 本机有 7890 代理，必须绕开，否则连 127.0.0.1 也会走代理
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=30) as resp:  # noqa: S310
        raw = resp.read()
        return resp.status, (json.loads(raw) if raw else None)


def main() -> int:
    # ---- 1. 登录 ----
    try:
        status, payload = call("POST", "/auth/login", body={"email": EMAIL, "password": PASSWORD})
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 登录失败（后端没起？）：{exc}")
        return 2
    if status != 200 or not payload:
        print(f"✗ 登录返回 {status}")
        return 2
    token = payload["access_token"]
    print(f"✓ 登录 {EMAIL}")

    # ---- 2. 找一条可改的方案 ----
    try:
        status, page = call("GET", "/ideas?page=1&page_size=1&mine=false", token=token)
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 列表请求失败：{exc}")
        return 2
    if status != 200 or not page or not page.get("items"):
        print("✗ 库里没有可测的方案，跳过（退出码 2，不算失败）")
        return 2

    idea = page["items"][0]
    idea_id = idea["id"]
    print(f"✓ 目标方案：{idea['title'][:40]}（{idea_id[:8]}…）")

    # ---- 3. 备份原值 ----
    status, before = call("GET", f"/ideas/{idea_id}", token=token)
    if status != 200 or not before:
        print(f"✗ 读取详情失败：{status}")
        return 2
    originals = {f: before.get(f) for f in FIELDS}
    print("  原值：" + "  ".join(f"{f}={'空' if not originals[f] else '有值'}" for f in FIELDS))

    # ---- 4. 写入带时间戳的新值 ----
    stamp = "B1-5-verify-" + str(int(__import__("time").time()))
    new_values = {
        "problem": f"[{stamp}] 问题：激光选区熔化的球化效应",
        "feasibility": f"[{stamp}] 可行性：有 3 台设备、已有 12 篇支撑文献",
        "resources": f"[{stamp}] 资源：SEM、XRD、2 名研究生",
    }
    try:
        status, updated = call("PATCH", f"/ideas/{idea_id}", token=token, body=new_values)
    except urllib.error.HTTPError as exc:
        print(f"✗ PATCH 返回 {exc.code}：{exc.read()[:200]}")
        return 1
    if status != 200:
        print(f"✗ PATCH 状态 {status}")
        return 1
    print("✓ PATCH 200")

    # ---- 5. 回读比对（关键：不信任 PATCH 的返回，重新 GET） ----
    status, after = call("GET", f"/ideas/{idea_id}", token=token)
    if status != 200 or not after:
        print(f"✗ 回读失败：{status}")
        return 1

    bad = 0
    for f in FIELDS:
        got = after.get(f)
        want = new_values[f]
        ok = got == want
        if not ok:
            bad += 1
        print(f"  {'✓' if ok else '✗'} {f:<12} {'存回一致' if ok else f'期望 {want[:24]!r} 实际 {str(got)[:24]!r}'}")

    # ---- 6. 还原（不留痕迹） ----
    try:
        call("PATCH", f"/ideas/{idea_id}", token=token, body=originals)
        print("✓ 已还原原值")
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️ 还原失败，请手工改回：{exc}")

    print()
    if bad == 0:
        print("✓ B1-5 达标：三个字段都能真正存回")
        return 0
    print(f"✗ {bad} / {len(FIELDS)} 个字段丢失")
    return 1


if __name__ == "__main__":
    sys.exit(main())
