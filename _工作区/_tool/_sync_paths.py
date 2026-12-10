# -*- coding: utf-8 -*-
"""把 `backend/.env` 里的**项目绝对路径**校准到当前实际位置。

## 为什么需要它

全仓库的路径写法分两类：

1. **能自动推导的（绝大多数）**：后端起于 `BACKEND_DIR = Path(__file__).resolve().parents[2]`，
   `DATABASE_URL` 用相对路径 `../data/...`，`_工作区/*.py` 用 `Path(__file__).resolve().parent`。
   这些改名字不会坏。
2. **推导不了的**：`backend/.env` 里那 3 行 MCP 配置。MCP server 由**外部进程**拉起，
   工作目录不确定，只能给绝对路径 —— 于是它成了全仓库唯一会在改名后静默失效的地方。

**静默**是关键：路径错的时候 server 照样能启动、工具照样能连上，只是
"看不到文件"或"git 报 not a repository"。这种失败不会指出真正原因，比启动报错难查得多。

## 用法

```bash
# 看当前是否一致（不一致退出码 1，可挂进 check-all.bat）
python _工作区/_sync_paths.py --check

# 直接校准
python _工作区/_sync_paths.py
```

幂等：已是正确值时不做任何写入。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# 本脚本在 `_工作区/` 下，项目根是上一级。
ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
ENV_FILE = ROOT / "backend" / ".env"

#: 需要校准的三行。值是"怎么从这一行里取出路径、怎么放回去"。
#: 不用通用正则扫全部 `X:/...` 的原因：`.env` 里还有 `STORAGE_DIR=./storage`
#: 这类相对值、以及注释里的示例路径，通用规则会误改。
TARGETS = (
    # 形如 `...server-filesystem,<项目根>/docs`
    {
        "key": "MCP_FILESYSTEM_ARGS",
        "pattern": re.compile(r"^(MCP_FILESYSTEM_ARGS=.*,)(.+?)(/docs)\s*$", re.M),
        "rebuild": lambda m: f"{m.group(1)}{ROOT.as_posix()}{m.group(3)}",
    },
    # 形如 `...;GIT_BASE_DIR=<项目根>;...`
    {
        "key": "MCP_GIT_ENV",
        "pattern": re.compile(r"^(MCP_GIT_ENV=.*GIT_BASE_DIR=)([^;]+)(;.*)$", re.M),
        "rebuild": lambda m: f"{m.group(1)}{ROOT.as_posix()}{m.group(3)}",
    },
    # 形如 `path=<项目根>`
    {
        "key": "MCP_GIT_DEFAULTS",
        "pattern": re.compile(r"^(MCP_GIT_DEFAULTS=path=)(\S+)\s*$", re.M),
        "rebuild": lambda m: f"{m.group(1)}{ROOT.as_posix()}",
    },
)


def main() -> int:
    check_only = "--check" in sys.argv

    if not ENV_FILE.exists():
        print(f"✗ 找不到 {ENV_FILE}")
        return 2

    text = ENV_FILE.read_text(encoding="utf-8")
    original = text
    drifted: list[tuple[str, str, str]] = []

    for target in TARGETS:
        m = target["pattern"].search(text)
        if m is None:
            # 结构变了就明说，不要静默跳过 —— 跳过等于让改名继续静默失效
            print(f"✗ {target['key']} 的结构已变，本脚本的正则不再匹配，请手动核对")
            return 2
        old = m.expand(r"\g<2>") if target["key"] != "MCP_GIT_DEFAULTS" else m.group(2)
        new_line = target["rebuild"](m)
        new_path = ROOT.as_posix()
        if old.rstrip("/").casefold() != new_path.casefold():
            drifted.append((target["key"], old, new_path))
        text = text[: m.start()] + new_line + text[m.end():]

    if not drifted:
        print(f"✓ .env 的三个 MCP 路径已指向当前项目：{ROOT.as_posix()}")
        return 0

    print(f"项目实际位置：{ROOT.as_posix()}")
    print("发现不一致：")
    for key, old, new in drifted:
        print(f"  {key}")
        print(f"    现在：{old}")
        print(f"    应为：{new}")

    if check_only:
        print("\n（--check 模式，未写入。去掉 --check 即可校准。）")
        return 1

    ENV_FILE.write_text(text, encoding="utf-8", newline="")
    print(f"\n✓ 已校准 {ENV_FILE.relative_to(ROOT)}（{len(drifted)} 处）")
    print("  注意：改的是配置，正在跑的后端需要重启才会重新读 .env。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
