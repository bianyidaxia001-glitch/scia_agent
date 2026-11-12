"""同步看板：把 B01-B07 / M01 / M04 / D06 标记完成。

用法：
    python _同步看板2.py            # 预览
    python _同步看板2.py --apply    # 应用
"""

from __future__ import annotations

import sys
from pathlib import Path

P = Path(__file__).resolve().parent / "_分工书" / "看板" / "data.js"

STATUS = {
    "B01": "done",
    "B02": "done",
    "B03": "done",
    "B04": "done",
    "B05": "done",
    "B06": "done",
    "B07": "done",
    "M01": "done",
    "M04": "done",
    "D06": "done",
}

HINTS = {
    "B01": (
        " **【11-12 完成】** 组长收尾：补鉴权（原不带 token 也返回 200）、"
        "接 documents（原 documents 恒为空，doc_ids 只能靠编）、"
        "方案落库（原 topic_plans 0 行，选定/换一批/带入实验都做不了）。"
    ),
    "B02": (
        " **【11-12 完成】** 组长收尾：加文献选择与真实三维度展示、换 Element Plus、"
        "修全局 axios 15 秒超时导致的必然超时（选题实测 17-39 秒）。"
    ),
    "B03": (
        " **【11-12 完成】** 三维度逐条标 source=literature/model_inferred，"
        "前端绿/琥珀区分，附防造假校验（标了 literature 却指不出文献则强制降级）。"
    ),
    "B04": (
        " **【11-12 完成】** 后端由组员交付；前端由组长补齐（列表/搜索/筛选/"
        "新增编辑弹窗/删除二次确认/两种空态）。补 admin 可看全部记录。"
    ),
    "B05": (
        " **【11-12 完成】** 复用 extract.py 的现成算法，不重写。"
        "落地时修四个缺口：build_chunks 先删再建、英文 percent 抽不到、"
        "致密度同义词缺失、误差被当准确率。"
    ),
    "B06": (
        " **【11-12 完成】** 无可比数据时不调模型直接说明原因；"
        "模型编出未提供的指标会被丢弃；置信度归一 high/medium/low。"
    ),
    "B07": (
        " **【11-12 完成】** 28 条逐条人工核对原文，准确率 82.1%（23/28）。"
        "校验中发现并修掉三类规则缺陷（±误差、数字截断、相对变化量），"
        "从 67.9% 提升到 82.1%。准确率已写进页面提示。"
    ),
    "M01": (
        " **【11-12 完成】** dev-a 与 dev-b 均已合并进 main；"
        "dev-b 的 router.py 冲突已解，并把 A 遗留的「import 写在文件末尾」规范化。"
    ),
    "M04": (
        " **【11-12 完成】** 9 处只说「暂无」的空态补上「数据从哪来 / 下一步做什么」；"
        "实验页筛选无结果加「清除筛选」按钮；选题页新增生成前引导区。"
    ),
    "D06": (
        " **【11-12 完成】** 包内 _归档 0 条、密钥仅 backend/.env、"
        "data 库 3.4MB；解压到另一目录实测 11 项全过（能启动/能登录/"
        "88 篇文献/前端可开/鉴权生效/大模型可调）。"
    ),
}


def main() -> int:
    apply_ = "--apply" in sys.argv
    s = P.read_text(encoding="utf-8")

    for tid, status in STATUS.items():
        i = s.index(f'id: "{tid}"')
        j = s.index('status: "', i)
        k = s.index('"', j + len('status: "'))
        old = s[j + len('status: "'): k]
        s = s[:j] + f'status: "{status}' + s[k:]
        print(f"  {tid}: {old} -> {status}")

        hint = HINTS.get(tid)
        if hint:
            j2 = s.index('hint: "', i)
            try:
                nxt = s.index("  {\n    id:", j2)
            except ValueError:
                nxt = len(s)
            k2 = s.rindex('",', j2, nxt)
            s = s[:k2] + hint + s[k2:]

    if apply_:
        P.write_text(s, encoding="utf-8")
        print("\n已写入 data.js")
    else:
        print("\n预览模式，未写入。加 --apply 生效。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
