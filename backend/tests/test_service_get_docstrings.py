"""`get_*` 取数函数必须声明「服务于读还是写」（B1）。

## 为什么这条规则值得一个机械检查

2026-12-09 修过一个真缺陷：`experiment_lineage.build()` 调了
`experiment_service.get_record()` —— 那是**写**路径的函数（严格按 owner，
连 admin 都不例外）。结果 admin 能在列表里看到别人的实验、点开详情也能看，
**但点「来源链」就 404**。同一张卡片上一个按钮能点、一个不能。

修的时候差点犯第二个错：`experiment_attachment.get_attachment` 看着也像读，
想一起改成 `get_visible_record` —— 但它的调用链是

    delete_attachment → get_attachment → get_record（严格 owner）

改了会让 **admin 获得删除别人附件的权限**。

## 两个同名函数，读写角色相反

这次补声明时又发现一个：`mentor_feedback.get_attachment` 是**真读**（下载用），
写路径 `delete_attachment` 自己重新校验、**不复用它**。

| 函数 | 角色 | 谁在写路径上用它 |
|---|---|---|
| `experiment_attachment.get_attachment` | **写** | `delete_attachment` |
| `mentor_feedback.get_attachment` | **读** | 无（下载端点） |

**同名、相反。** 光靠"看函数名"永远判不出来 —— 所以规则落到 docstring 上：
每个 `get_*` 都写清它服务哪条路径，改之前先读那一句。

## 判据

- 扫描范围：`app/services/**/*.py` 里所有 `def get_*(`（含 `async`）。
- 要求：docstring 非空，且含「读」或「写」。
- 为什么允许只写一个字：不是所有 `get_*` 都有读写分裂
  （`get_template` 是纯读，写它一句"模板只读，无写路径"就够）——
  **要说清的是"有没有另一条路"，不是凑字数**。

## 已知边界

这条检查只看 `app/services`。`app/api/v1` 里的取数逻辑很少，
且端点本身就是"读还是写"（方法名写着）。真出问题的是服务层。
"""

import ast
from pathlib import Path

SERVICES = Path(__file__).resolve().parent.parent / "app" / "services"

READ_WRITE_WORDS = ("读", "写")


def _get_functions() -> list[tuple[Path, ast.AST]]:
    found: list[tuple[Path, ast.AST]] = []
    for path in sorted(SERVICES.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
                "get_"
            ):
                found.append((path, node))
    return found


def test_scan_actually_finds_functions() -> None:
    """先证明扫描本身有效 —— 否则下面那条会在"扫到 0 个"时假绿。"""
    found = _get_functions()
    assert len(found) >= 25, f"只扫到 {len(found)} 个 get_* 函数，AST 扫描可能失效了"


def test_every_get_function_declares_read_or_write() -> None:
    """每个 `get_*` 的 docstring 都要说清服务哪条路径。"""
    offenders: list[str] = []
    for path, node in _get_functions():
        doc = ast.get_docstring(node) or ""
        rel = path.relative_to(SERVICES.parent.parent)
        if not doc.strip():
            offenders.append(f"{rel}:{node.lineno} {node.name} —— 没有 docstring")
            continue
        if not any(w in doc for w in READ_WRITE_WORDS):
            offenders.append(
                f"{rel}:{node.lineno} {node.name} —— docstring 没提「读」或「写」"
            )
    assert not offenders, (
        "取数函数没声明读写边界。"
        "这类函数名看着都像读，实际有的服务于写（如 experiment_attachment.get_attachment），"
        "改错会变成权限漏洞且测试可能不报：\n  " + "\n  ".join(offenders)
    )


def test_two_same_named_get_attachment_have_opposite_roles() -> None:
    """同名函数角色相反这件事，必须在注释里写出来。

    这是 B1 的"知识"部分：不是为了通过检查，是为了让下一个人别按名字猜。
    """
    exp = (SERVICES / "experiment_attachment.py").read_text(encoding="utf-8")
    mentor = (SERVICES / "mentor_feedback.py").read_text(encoding="utf-8")

    # 实验附件：写路径（删前校验）
    assert "这里必须保持 `get_record`" in exp
    assert "delete_attachment → get_attachment → get_record" in exp
    # 导师反馈附件：读路径（下载），且明确写了"删除自己校验、不复用"
    assert "下载专用" in mentor
    assert "delete_attachment" in mentor and "不复用" in mentor
