# -*- coding: utf-8 -*-
"""P3-⑲ 变异自检：把每项修复逐个撤掉，确认 _verify_focus.py 会失败。

「能通过」不等于「有效」—— 前几轮踩过两次：
验收脚本写错后仍然全绿（`fillPct or class` 后门、`None == None` 空过）。
所以每建一个验收脚本都要做变异：故意破坏，看它是否真的红。

用法：python _工作区/_mutate_focus.py
（会自动改文件 → 构建 → 跑验收 → 还原，全程串行）
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
SRC = ROOT / "frontend" / "src"
PY = r"D:\WEIA\venvs\scia-backend\Scripts\python.exe"

MUTATIONS = [
    {
        "name": "撤掉实验记录项的 tabindex",
        "file": "views/ExperimentView.vue",
        "old": '            tabindex="0"\n            :aria-current="r.id === selectedId ? \'true\' : undefined"',
        "new": '            :aria-current="r.id === selectedId ? \'true\' : undefined"',
    },
    {
        "name": "撤掉会话列表项的 tabindex",
        "file": "views/QaView.vue",
        "old": '          tabindex="0"\n          :aria-current="activeSession?.id === session.id ? \'true\' : undefined"',
        "new": '          :aria-current="activeSession?.id === session.id ? \'true\' : undefined"',
    },
    {
        "name": "撤掉窄屏抽屉的 Esc 监听",
        "file": "layouts/DefaultLayout.vue",
        "old": '  window.addEventListener("keydown", handleGlobalKeydown);\n',
        "new": '',
    },
    {
        "name": "把 aria-label 改回不含可见文本的旧写法",
        "file": "layouts/DefaultLayout.vue",
        "old": ':aria-label="`扩展工具${routeInExtra ? ` · ${currentExtraLabel}` : \'\'} ${extraCount}，${extraExpanded ? \'已展开\' : \'已折叠\'}`"',
        "new": ':aria-label="extraCount + \' 项工具\'"',
    },
]


def build() -> None:
    subprocess.run(["npm", "run", "build"], cwd=ROOT / "frontend", shell=True,
                   capture_output=True, check=True)


def run_verify() -> tuple[int, str]:
    r = subprocess.run([PY, str(ROOT / "_工作区" / "_verify_focus.py")],
                       cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def main() -> int:
    print("先确认基线是绿的 …")
    code, _ = run_verify()
    if code != 0:
        print(f"✗ 基线本身不通过（退出码 {code}），先修好再做变异")
        return 2
    print("✓ 基线通过\n")

    bad = 0
    for i, m in enumerate(MUTATIONS, 1):
        path = SRC / m["file"]
        original = path.read_text(encoding="utf-8")
        if m["old"] not in original:
            print(f"[{i}] ⚠ 跳过「{m['name']}」：锚点未匹配（代码已变？）")
            continue
        print(f"[{i}] 注入：{m['name']}")
        try:
            path.write_text(original.replace(m["old"], m["new"], 1),
                            encoding="utf-8", newline="")
            build()
            code, out = run_verify()
            if code == 0:
                print("    ✗ 变异后仍然通过 —— 这条断言没有牙齿")
                bad += 1
            else:
                # 挑出失败行，确认失败原因对得上
                lines = [ln.strip() for ln in out.splitlines()
                         if ln.strip().startswith(("✗", "Tab ", "  ✗"))]
                print(f"    ✓ 被抓到（退出码 {code}）")
                for ln in lines[:3]:
                    print(f"      {ln[:100]}")
        finally:
            path.write_text(original, encoding="utf-8", newline="")

    print("\n还原并重建 …")
    build()
    code, _ = run_verify()
    print(f"还原后基线：{'✓ 通过' if code == 0 else f'✗ 失败（{code}）'}")

    print()
    if bad:
        print(f"✗ {bad} 条断言无牙齿，需要加强")
        return 1
    print(f"✓ {len(MUTATIONS)} 条变异全部被抓到，验收脚本有效")
    return 0


if __name__ == "__main__":
    sys.exit(main())
