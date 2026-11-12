"""同步看板 data.js：把已完成的项打勾，并追加完成说明。

用法：python _同步看板.py [--apply]
不带 --apply 只打印将要做的改动。
"""

from __future__ import annotations

import sys
from pathlib import Path

P = Path("_分工书/看板/data.js")

# (任务 id, 新状态, 追加到 hint 末尾的说明)
UPDATES: list[tuple[str, str, str]] = [
    (
        "A04", "done",
        " **【11-12 已完成并合并】** 三接口 /text /summary /keywords，均收 document_id、"
        "走 library.get_visible 做权限校验、ApiError 统一错误。"
        "实测：对真实文献调 keywords，1.04 秒返回 8 个中文关键词。测试 9 条。",
    ),
    (
        "A05", "done",
        " **【11-12 已完成并合并】** 用 http 封装 + ApiRequestError，无 mockText，"
        "三按钮分别调对应接口。vue-tsc 通过。",
    ),
    (
        "A06", "done",
        " **【11-12 已完成并合并】** 用 pypdf outline 建标题映射（不再按字数猜），"
        "fitz 逐页抽图。实测导出 docx 可打开、含 PK 魔数。"
        "**注意：前端暂无入口按钮，只能通过 /docs 调。**",
    ),
    (
        "A07", "done",
        " **【11-12 已完成并合并】** 图片存 storage，GET 用 FileResponse。"
        "组员原实现调了不存在的 storage.open_stream，被 except 吞成 404，"
        "组长已修并补回归测试。**注意：前端暂无入口按钮。**",
    ),
    (
        "G03", "done",
        " **【11-12 完成】** 14 个提交已推上远端，origin/main = 6c5f5ee。"
        "组员均已拉取到最新代码。",
    ),
    (
        "G10", "done",
        " **【11-12 完成】** 两份交接文档已下发，A 已完成 A04-A07 并合并，B 已交 B01。"
        "能力试探结论：A 需返修一轮才达标准，B 首版质量较好但漏鉴权。",
    ),
    (
        "M01", "doing",
        " **【11-12 进度】** dev-a 已合并（8a59758，含 A04-A07）。"
        "dev-b 待合并 B01，且它落后 main 34 个提交，合并前需先让 B merge main。",
    ),
    (
        "D10", "done",
        " **【11-12 完成】** 已写 docs/交付说明_投稿监测与PDF转Word.md，"
        "含三个客观障碍、可行替代路径、五种情况的效果预期表。",
    ),
    (
        "D11", "done",
        " **【11-12 完成】** 已写 docs/11个菜单交付状态对照表.md，"
        "当前口径 7 完整 / 2 降级 / 0 部分 / 2 占位，含可说与不可说的汇报话术。",
    ),
]


def set_status(s: str, tid: str, new: str) -> tuple[str, str]:
    i = s.index(f'id: "{tid}"')
    j = s.index('status: "', i)
    k = s.index('"', j + len('status: "'))
    old = s[j + len('status: "'):k]
    # s[k:] 从旧的收尾引号开始，所以新值后面不再补引号
    return s[:j] + f'status: "{new}' + s[k:], old


def append_hint(s: str, tid: str, extra: str) -> str:
    """在 hint 字符串结束前插入说明。找不到 hint 就跳过。"""
    i = s.index(f'id: "{tid}"')
    try:
        j = s.index('hint: "', i)
    except ValueError:
        print(f"  [跳过] {tid} 没有 hint 字段")
        return s
    # hint 的下一个任务起点，限定搜索范围，避免误吞别的字段
    try:
        nxt = s.index("  {\n    id:", j)
    except ValueError:
        nxt = len(s)
    k = s.rindex('",', j, nxt)  # 该 hint 的收尾引号
    return s[:k] + extra + s[k:]


def main() -> int:
    apply = "--apply" in sys.argv
    s = P.read_text(encoding="utf-8")
    original = s

    print("计划改动：")
    for tid, status, extra in UPDATES:
        s, old = set_status(s, tid, status)
        s = append_hint(s, tid, extra)
        print(f"  {tid}: {old} -> {status}")

    if s == original:
        print("没有变化")
        return 0

    if apply:
        P.write_text(s, encoding="utf-8")
        print(f"\n已写入 {P}")
    else:
        print("\n（未写入，加 --apply 生效）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
