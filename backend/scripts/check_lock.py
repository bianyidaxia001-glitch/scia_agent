"""`requirements.txt` 声明的包必须都在 `requirements.lock` 里（2026-12-10）。

## 为什么需要这条检查

`requirements.lock` 上一版是 **2026-11-08** 生成的。此后 `requirements.txt`
陆续加了 4 个包，**但没人重新生成 lock**：

| 包 | 用途 | 缺了会怎样 |
|---|---|---|
| `pymupdf` | PDF 解析、全文提取、PDF→Word | 上传 PDF 后抽不出正文 |
| `python-pptx` | 组会 PPT 导出 | 「导出组会 PPT」直接失败 |
| `latex2mathml` | LaTeX → MathML → Word 原生公式 | 公式只能降级成图片或源码 |
| `mcp` | MCP 客户端 | 多智能体工具集成全不可用 |

**这四个包都是延迟导入**（`import` 写在函数体里，不是模块顶部）。
于是症状非常隐蔽：

- 服务能正常启动，`/readyz` 全绿；
- 2952 条测试全绿（它们走 mock 或跳过）；
- 只有用户真去用某个功能时才抛 `ModuleNotFoundError`。

而 `requirements.txt` 的注释明确写着「需要完全可复现的环境时，请改用
requirements.lock」—— **照着做的人会装出一个残缺系统**，且要等用到才发现。

## 判据

只查一个方向：`requirements.txt` 里声明的每个**直接依赖**，都能在 lock 里找到
同名的 `==` 行。不查反向（lock 里有 txt 没声明的很正常 —— 传递依赖、
dev 工具、OCR 可选包都在 lock 里，这是刻意的）。

## 包名归一化

PyPI 名称大小写不敏感、`-` 与 `_` 等价（PEP 503）：
`python-pptx` / `python_pptx` / `Python-PPTX` 是同一个包。
比对前统一成小写 + 下划线，否则会报假红。

## 用法

    cd backend
    D:/WEIA/venvs/scia-backend/Scripts/python.exe scripts/check_lock.py

退出码 0 = 一致。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
TXT = BACKEND / "requirements.txt"
LOCK = BACKEND / "requirements.lock"

#: 从一行依赖里取包名：
#: - `fastapi>=0.115,<1.0` → `fastapi`
#: - `celery[redis]>=5.4` → `celery`（extras 不是包名的一部分）
#: - `uvicorn[standard]` → `uvicorn`
NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


def normalize(name: str) -> str:
    """PEP 503：`-` / `_` / `.` 等价，大小写不敏感。"""
    return re.sub(r"[-_.]+", "_", name.strip().lower())


def declared_in_txt() -> dict[str, str]:
    """`requirements.txt` 里的直接依赖：归一化名 → 原始名。"""
    out: dict[str, str] = {}
    for raw in TXT.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # 去掉行尾注释（本项目有过 `pkg>=x  # 说明` 的写法）
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = NAME_RE.match(line)
        if m:
            out[normalize(m.group(1))] = m.group(1)
    return out


def locked() -> dict[str, str]:
    """`requirements.lock` 里的包：归一化名 → 版本。"""
    out: dict[str, str] = {}
    for raw in LOCK.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)", line)
        if m:
            out[normalize(m.group(1))] = m.group(2)
    return out


def main() -> int:
    if not TXT.exists() or not LOCK.exists():
        print(f"✗ 缺少文件：{TXT.name} 或 {LOCK.name}")
        return 1

    txt = declared_in_txt()
    lock = locked()

    # 扫描有效性：只在两个文件都读到合理数量时才下结论。
    # 正则写错会「绿得不对」—— 这条与 check_syntax.py 的「扫到 0 个文件判失败」同理。
    if len(txt) < 10:
        print(f"✗ requirements.txt 只解析出 {len(txt)} 个包，正则可能失效了")
        return 1
    if len(lock) < 20:
        print(f"✗ requirements.lock 只解析出 {len(lock)} 个包，正则可能失效了")
        return 1

    missing = [(txt[k], k) for k in sorted(txt) if k not in lock]

    if missing:
        print(f"✗ requirements.txt 声明了 {len(txt)} 个包，lock 里缺 {len(missing)} 个：\n")
        for original, _key in missing:
            print(f"    {original}")
        print(
            "\n  为什么这很严重：这些包如果都是延迟导入，"
            "服务能启动、测试全绿，只有用户真用到时才 ModuleNotFoundError。\n"
            "  而 requirements.txt 的注释让人「需要可复现环境时用 lock」——"
            "照着做会装出残缺系统。\n\n"
            "  修法（在干净环境里）：\n"
            "    pip install -r requirements.txt\n"
            "    pip freeze > requirements.lock\n"
        )
        return 1

    print(
        f"✓ 依赖声明一致：requirements.txt 的 {len(txt)} 个包都在 lock 里"
        f"（lock 共 {len(lock)} 个，含传递依赖与 dev 工具）"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
