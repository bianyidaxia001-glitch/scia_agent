"""语法闸门：把「非法转义」这类告警当错误，且不依赖 pyc 缓存。

## 为什么需要这个脚本，而不是一行 compileall

`python -m compileall` 有两个坑，都实测过（2026-12-03）：

1. **它会跳过「已是最新」的文件**。本仓库有 319 个 .py、319 个 .pyc，
   跑一次 `compileall -q` 只要 **0.58 秒** —— 因为一个文件都没编。
   加 `-f` 才真的编一遍（实测 4.25 秒）。
   「绿了但什么都没查」比没查更危险，所以这里不依赖 mtime，逐文件 `compile()`。

2. **目录写错时退出码仍是 0**。`compileall -q backend/no_such_dir` 只打印
   `Can't list ...`，然后返回 0。也就是说：重命名了 `backend/scripts`，
   闸门会静默失效。这里改为「目录不存在 = 失败」。

## 为什么用「消息匹配」而不是 `-W error::SyntaxWarning`

`-W error::SyntaxWarning` 只在 Python 3.12+ 有效：非法转义在 3.11 是
DeprecationWarning、3.12 起才变 SyntaxWarning。本项目声明支持 3.11–3.13，
所以按**消息前缀**过滤（`invalid escape sequence`）——与版本无关。

同时保留按类别的过滤，兜住其它 SyntaxWarning（如 `is` 与字面量比较）。

## 用法

    python backend/scripts/check_syntax.py            # 检查默认目录
    python backend/scripts/check_syntax.py app tests  # 指定相对 backend/ 的子目录

退出码：0 = 通过；1 = 有告警/语法错误/目录不存在。
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

#: 默认检查的子目录（相对 backend/）。新增顶层包时记得加到这里。
DEFAULT_DIRS = ("app", "tests", "scripts")


def _iter_sources(root: Path):
    for path in sorted(root.rglob("*.py")):
        # 只按「相对 root 的路径」过滤，不能看绝对路径。
        # 反例（2026-12-03 实测复现）：仓库放在 `.../venv/proj/` 下时，
        # 绝对路径的 parts 里带 "venv" → 所有文件都被跳过 → 0 个文件却报成功。
        rel_parts = set(path.relative_to(root).parts)
        if rel_parts & {".venv", "venv", "__pycache__", "node_modules"}:
            continue
        yield path


def check_dir(root: Path) -> list[str]:
    """检查一个目录，返回问题列表（空 = 通过）。"""
    problems: list[str] = []

    with warnings.catch_warnings():
        # ① 按类别：3.12+ 的非法转义、以及 `is` 与字面量比较等
        warnings.filterwarnings("error", category=SyntaxWarning)
        # ② 按消息：3.11 下非法转义是 DeprecationWarning，按类别抓不到
        warnings.filterwarnings("error", message="invalid escape sequence")

        for path in _iter_sources(root):
            try:
                source = path.read_text(encoding="utf-8")
            except UnicodeDecodeError as exc:
                problems.append(f"{path}: 不是 UTF-8（{exc}）")
                continue
            try:
                compile(source, str(path), "exec")
            except SyntaxWarning as exc:
                problems.append(f"{path}: {exc}")
            except SyntaxError as exc:
                line = f"（第 {exc.lineno} 行）" if exc.lineno else ""
                problems.append(f"{path}{line}: {exc.msg}")
            except ValueError as exc:
                # 源码里含 NUL 字节时 compile() 抛 ValueError
                problems.append(f"{path}: {exc}")

    return problems


def main(argv: list[str]) -> int:
    backend = Path(__file__).resolve().parent.parent
    names = argv or list(DEFAULT_DIRS)

    missing = [name for name in names if not (backend / name).is_dir()]
    if missing:
        print("[FAILED] 目录不存在：" + "、".join(missing))
        print(f"         基准目录：{backend}")
        print("         如果目录改过名，请同步更新本脚本的 DEFAULT_DIRS。")
        return 1

    total_files = 0
    all_problems: list[str] = []
    for name in names:
        root = backend / name
        total_files += sum(1 for _ in _iter_sources(root))
        all_problems.extend(check_dir(root))

    # 扫到 0 个文件必须判失败。
    # 这是本脚本最容易失效的方式：过滤规则写错、目录改空、路径判断带上祖先目录，
    # 都会得到「一个文件都没查」然后报成功 —— 比没这个闸门更危险。
    # （2026-12-03 实测复现：仓库位于 `.../venv/proj/` 时 319 个文件全被跳过。）
    if total_files == 0:
        print("[FAILED] 语法闸门没有扫到任何文件 —— 闸门本身失效了，不是通过")
        print(f"         基准目录：{backend}")
        print(f"         检查的子目录：{'、'.join(names)}")
        print("         请检查本脚本的 _iter_sources 过滤规则，或确认目录是否为空。")
        return 1

    if all_problems:
        print(f"[FAILED] 语法闸门：{len(all_problems)} 处问题 / 共 {total_files} 个文件")
        for item in all_problems:
            print(f"  - {item}")
        print()
        print("  修法：含反斜杠的字符串改成 raw string（r\"...\"），或把 \\ 写成 \\\\")
        return 1

    print(f"  语法闸门通过：{total_files} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
