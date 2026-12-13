#!/usr/bin/env python
"""机构生命周期自检：`UNREACHABLE_TABLES` 是否覆盖了所有「无主表」。

## 为什么这是独立脚本，不是 `create_app()` 里的一段

同一个教训（2026-12-13，M3-2 踩过）：放进 `create_app()` 的代码会被
**每条用例的 client fixture 各跑一遍**（3134 次）。那次把全量测试从
5.5 分钟拖到 25 分钟。

机械防线的正确位置是「手动/CI 跑一次」的独立脚本 —— 与 `verify:routes` 同理。

## 它防的是什么

`purge_org` 的删除范围是从 `Base.metadata` 现算的：有 owner 列就按 owner 删，
有外键就跟着外键删。**唯一覆盖不到的是「既无 owner 列、又无外键」的表** ——
那种表必须在 `org_lifecycle.UNREACHABLE_TABLES` 里显式登记并写清为什么不删。

不登记不会报错，只会让那张表的数据在一次 purge 之后原封不动地留着，
而没人知道（孤儿复扫能抓到一部分，但复扫只看外键，无外键的表它看不到）。

所以：**加一张无主表而忘了登记，这个脚本必须红。**

用法：

    python backend/scripts/check_org_lifecycle.py

退出码 1 表示有未登记的表。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 允许 `python backend/scripts/check_org_lifecycle.py` 直接跑（scripts 目录不在 sys.path）
_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


def main() -> int:
    import app.models  # noqa: F401 - 触发全部模型注册
    from app.db.session import Base
    from app.services import org_lifecycle

    missing = org_lifecycle.assert_reachable_tables_registered()
    if missing:
        print(f"✗ 有 {len(missing)} 张表既无 owner 列也无外键，且未在 UNREACHABLE_TABLES 登记：")
        for name in missing:
            table = Base.metadata.tables[name]
            cols = ", ".join(c.name for c in table.columns)
            print(f"    {name}  (列: {cols[:90]})")
        print()
        print("  这类表在 purge 一个机构时会被静默跳过 —— 数据永远留着而没人知道。")
        print("  请在 backend/app/services/org_lifecycle.py 的 UNREACHABLE_TABLES 里登记，")
        print("  并写清「为什么不删」（例如：审计日志需留存 / 系统级配置 / 无法按机构拆分）。")
        return 1

    total = len(Base.metadata.sorted_tables)
    registered = len(org_lifecycle.UNREACHABLE_TABLES)
    print(f"✓ {total} 张表全部可追溯（{registered} 张显式登记为不删）")
    for name, reason in sorted(org_lifecycle.UNREACHABLE_TABLES.items()):
        print(f"    {name}: {reason.splitlines()[0][:70]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
