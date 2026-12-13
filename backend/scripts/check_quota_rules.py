"""核对配额规则（`services/quota.PATH_RULES`）是否都匹配真实路由。

## 为什么是独立脚本，不是启动自检

`services/quota.classify` 靠一张**字符串前缀表**决定哪些请求受配额管。
这张表和真实路由是两份独立的东西 —— 改路由、改前缀、拼错单词，
都会让某条规则**静默失效**（该限的没限，不报错、没人发现）。

第一版把这个校验放在 `create_app()` 里，用 `app.openapi()` 拿真实路径。
两个后果，都不划算：

1. **慢**：`openapi()` 要为 258 个路径生成完整 Schema，约 1.5 秒。
   而测试的 `client` fixture 每个用例都新建 app → 3134 条用例多花约 20 分钟。
2. **换 `app.routes` 又不准**：新版本 FastAPI 的 `include_router` 是惰性展开的，
   `app.routes` 只有 7 条、`api_router.routes` 里 path 是空串。

所以挪到这里：**手动或 CI 跑，一次 1.5 秒无所谓；运行时零开销**。
与 `verify:routes`（比对前端调用的接口与 openapi）是同一类工具。

## 用法

    cd backend
    D:/WEIA/venvs/scia-backend/Scripts/python.exe scripts/check_quota_rules.py

退出码：0 = 全部匹配；1 = 有规则失效（该修 `PATH_RULES`）。
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def main() -> int:
    from app.main import create_app
    from app.services import quota

    # 这里可以用 openapi()：只跑一次，1.5 秒能接受
    app = create_app()
    real_paths = set(app.openapi().get("paths") or {})
    if not real_paths:
        print("✗ openapi() 返回 0 条路径 —— 检查 API 路由是否注册成功")
        return 1

    dead = quota._verify_paths_exist(real_paths)  # noqa: SLF001 - 就是来测它的
    total = len(quota.PATH_RULES)

    print(f"配额规则 {total} 条，真实路径 {len(real_paths)} 条")
    if not dead:
        print(f"✓ 全部 {total} 条规则都能匹配到真实路径")
        # 顺带把每条规则命中的路径数列出来，方便判断「这条规则是不是太宽」
        rel = {quota._rel_path(p) for p in real_paths}  # noqa: SLF001
        print("\n每条规则覆盖的路径数（0 = 失效）：")
        for prefix, kind in quota.PATH_RULES:
            n = sum(1 for p in rel if p.startswith(prefix))
            flag = "" if n else "  ← 失效"
            print(f"  {prefix:36} {kind:9} {n:>3}{flag}")
        return 0

    print(f"✗ {len(dead)} 条规则匹配不到任何路径（改路由后忘了同步 PATH_RULES？）：")
    for prefix in dead:
        print(f"    {prefix}")
    print("\n修法：改用真实存在的前缀，或删掉这条规则。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
