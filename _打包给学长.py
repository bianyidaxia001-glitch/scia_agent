"""给学长看的演示包。

与 _打包给组员.py 的区别：
- 组员要改代码 → 带源码、分工书、看板、.env；
- 学长只要跑起来 → 带源码 + 预构建前端 + 数据库 + .env，
  **不带** _分工书 / docs 里与本项目无关的排期文档 / 组长的验证脚本。

只保留「能让系统跑起来」的必要内容，外加一份启动说明。
"""

from __future__ import annotations

import os
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "_交付"

# 只打包这些顶层条目（白名单，比黑名单安全）
INCLUDE_TOP = {
    "backend",
    "frontend",
    "data",
    "docs",
    "README.md",
    ".env.example",
    "start-demo.bat",
    "start-demo.ps1",
    "_学长演示说明.md",
    "_一键安装依赖.bat",
}

# 任意层级的缓存/产物目录
EXCLUDE_ANY_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".vitest_tmp",
    "node_modules",
    ".venv",
    "dist-server",
    "logs",
    # storage 必须带上：演示库里 1 篇文献挂了原文 PDF，DB 的 file_key 指向
    # backend/storage/documents/.../xxx.pdf。排除它，学长解压后点标题会报
    # 「文件不存在」，刚打通的「看 PDF → 导出 Word → 提取图表」整条链路全废。
    # 11-13 实测：exclude 时 collect() 里 .pdf 为 0 个。
    "tests",            # 学长只需跑起来，测试代码不带（也避免打包测试里的假 Key）
}

EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".pyd", ".log", ".sqlite3-journal")
EXCLUDE_NAMES = {
    ".DS_Store",
    "Thumbs.db",
    "_mig_test.sqlite3",
    "_打包给组员.py",
    "_打包给学长.py",
    "_给组员的说明_先看我.md",
    "requirements-dev.txt",
    "pytest.ini",
}
EXCLUDE_PREFIXES = ("vitest.config.ts.timestamp-",)

# 备份 / 临时文件：按模式排除，而不是逐个列名字。
# 踩过的坑：手工列了 `scia_demo.sqlite3.bak-before-0015`，
# 后来又生成 `...bak-before-cleanup` 就漏了，3.4MB 的备份被打进包里。
EXCLUDE_PATTERNS = (
    ".bak",
    ".bak-",
    ".orig",
    ".rej",
    "~",
    ".tmp",
    ".old",
)


def _is_excluded_name(fn: str) -> bool:
    """文件名是否属于备份/临时文件。"""
    return any(fn.endswith(pat) or pat + "-" in fn for pat in EXCLUDE_PATTERNS)

# frontend/dist 要保留（学长不装 Node 也能跑），但去掉 sourcemap 省体积
EXCLUDE_SUFFIXES_DIST = (".map",)


# 密钥只允许出现在这一个文件里。散落到源码/文档/日志一律拦下。
SECRET_ALLOWED_FILES = {"backend/.env"}

# 用正则而不是裸字符串：`sk-` 单独出现会误报一大堆——
# `risk-register`、`mask-image`、`task-xxx` 里都含 `sk-`。
# 真实 Key 形如 sk-c7a1b2c3...（sk- 后接 10 位以上字母数字），且前面是词边界。
SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_-]{10,}"), "大模型 Key"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "私钥"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS Access Key"),
)

# 不该给学长看的 docs 内部文档（排期、分工、交接、录音分析）
EXCLUDE_DOC_FILES = {
    "docs/重新分工与执行顺序.md",
    "docs/交接说明.md",
    "docs/剩余4天排期_重排.md",
    "docs/偏离评估_对照录音27.md",
    "docs/组员开工前待办.md",
    "docs/启动与运维手册.md",   # 组长自用运维手册，学长不需要
    "docs/老页面交接说明_QA与多智能体.md",
    # 11-13 新增的三份内部口径文档：里面有「被追问时怎么答」「9 项缺口」
    # 「哪些是客观受限」等内部判断依据，不外发（用户 11-13 拍板）。
    "docs/对学长应答口径.md",
    "docs/对照学长要求_待办与缺口清单.md",
    "docs/已知限制.md",
}

# 文本类文件才扫密钥；二进制跳过（sqlite3 / png / zip 里不会有明文 Key）
TEXT_SUFFIXES = {
    ".py", ".md", ".ts", ".vue", ".js", ".json", ".bat", ".ps1",
    ".txt", ".yml", ".yaml", ".conf", ".sh", ".css", ".html", ".mjs",
}


def rel_str(p: Path) -> str:
    return p.as_posix()


def collect() -> list[Path]:
    picked: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        cur = Path(dirpath)
        rel_dir = cur.relative_to(ROOT)

        if not rel_dir.parts:
            dirnames[:] = [d for d in dirnames if d in INCLUDE_TOP]
        else:
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_ANY_DIRS]

        for fn in filenames:
            rel = (rel_dir / fn) if rel_dir.parts else Path(fn)

            if not rel.parts or rel.parts[0] not in INCLUDE_TOP:
                continue
            if fn in EXCLUDE_NAMES:
                continue
            if _is_excluded_name(fn):
                continue
            if fn.endswith(EXCLUDE_SUFFIXES):
                continue
            if fn.startswith(EXCLUDE_PREFIXES):
                continue
            if rel_str(rel) in EXCLUDE_DOC_FILES:
                continue
            # dist 里的 sourcemap 不需要
            if "dist" in rel.parts and fn.endswith(EXCLUDE_SUFFIXES_DIST):
                continue

            picked.append(rel)

    return sorted(picked)


def scan_secrets(files: list[Path]) -> list[tuple[str, str, str]]:
    """扫描密钥。返回 [(文件, 命中片段, 说明)]。

    允许 `backend/.env` 带 Key——学长要能直接跑起来，那里是设计上就该放 Key 的位置。
    但 Key **不能散落到任何其他文件**：源码注释、文档、日志里出现就是泄露。
    """
    hits: list[tuple[str, str, str]] = []
    for rel in files:
        rel_s = rel_str(rel)
        if rel_s in SECRET_ALLOWED_FILES:
            continue
        if rel.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for pattern, desc in SECRET_PATTERNS:
            m = pattern.search(text)
            if m:
                # 只报位置，不打印实际内容
                line_no = text.count("\n", 0, m.start()) + 1
                hits.append((rel_s, f"第 {line_no} 行", desc))
    return hits


def main() -> int:
    dry = "--dry-run" in sys.argv
    files = collect()

    total = sum((ROOT / p).stat().st_size for p in files)

    by_top: dict[str, list[int]] = {}
    for p in files:
        top = p.parts[0] if len(p.parts) > 1 else "(根目录)"
        size = (ROOT / p).stat().st_size
        by_top.setdefault(top, [0, 0])
        by_top[top][0] += 1
        by_top[top][1] += size

    print(f"共 {len(files)} 个文件，{total / 1024 / 1024:.1f} MB\n")
    print(f"{'位置':<16}{'文件数':>8}{'体积':>12}")
    print("-" * 38)
    for top in sorted(by_top, key=lambda k: -by_top[k][1]):
        c, s = by_top[top]
        print(f"{top:<16}{c:>8}{s / 1024 / 1024:>11.1f}M")
    print("-" * 38)

    print("\n必要文件确认：")
    checks = {
        "_学长演示说明.md": "启动说明（第一眼看这个）",
        "_一键安装依赖.bat": "帮学长装 Python 依赖",
        "backend/app/main.py": "后端入口",
        "backend/requirements.txt": "运行依赖清单",
        "backend/.env": "环境配置（含大模型 Key）",
        "data/scia_demo.sqlite3": "演示数据库",
        "frontend/dist/index.html": "预构建前端",
        "start-demo.bat": "一键启动",
        "start-demo.ps1": "启动脚本",
    }
    # 演示 PDF 是随机文件名，不能写死路径：按目录检查有无 .pdf 即可。
    # 少了它，DB 的 file_key 会指向不存在的文件。
    pdfs = [p for p in files if "backend/storage/documents" in rel_str(p) and p.suffix == ".pdf"]
    checks["backend/storage/documents/*.pdf"] = f"演示原文 PDF（{len(pdfs)} 个）"
    missing = []
    for rel, desc in checks.items():
        if rel.endswith("*.pdf"):
            ok = len(pdfs) > 0
        else:
            ok = (ROOT / rel).is_file() and Path(rel) in files
        print(f"  {'✓' if ok else '✗'} {rel:<34}{desc}")
        if not ok:
            missing.append(rel)

    # 不该出现的东西
    print("\n不该打包的内容确认：")
    forbidden = {
        "_分工书": "内部分工材料，学长不需要",
        "_归档": "组长私人材料",
        "node_modules": "依赖目录",
        ".git": "版本历史",
        "docs/重新分工与执行顺序.md": "内部排期",
        "docs/交接说明.md": "内部交接",
        "docs/剩余4天排期_重排.md": "内部排期",
        "docs/偏离评估_对照录音27.md": "内部分析",
        "_给组员的说明_先看我.md": "组员的文档",
        "docs/对学长应答口径.md": "内部应答话术（11-13 拍板不外发）",
        "docs/对照学长要求_待办与缺口清单.md": "内部缺口核对（11-13 拍板不外发）",
        "docs/已知限制.md": "内部限制清单（11-13 拍板不外发）",
    }
    bad = []
    fset = {rel_str(p) for p in files}
    for k, why in forbidden.items():
        present = any(s == k or s.startswith(k + "/") for s in fset)
        print(f"  {'✗ 出现了' if present else '✓ 已排除'} {k:<32}{why}")
        if present:
            bad.append(k)

    if missing:
        print("\n[中止] 缺少必要文件。")
        return 1
    if bad:
        print("\n[中止] 有不该带的内容。")
        return 1

    # 密钥扫描：Key 只允许在 backend/.env 这一处
    print("\n密钥扫描：")
    secret_hits = scan_secrets(files)
    if secret_hits:
        for rel, where, desc in secret_hits:
            print(f"  ✗ {rel:<40}{where}（{desc}）")
        print("\n[中止] 密钥散落到 .env 之外的文件，先清掉再打包。")
        return 1
    print(f"  ✓ 已扫描 {sum(1 for p in files if p.suffix.lower() in TEXT_SUFFIXES)} 个文本文件")
    print(f"  ✓ 密钥仅存在于 {', '.join(sorted(SECRET_ALLOWED_FILES))}（学长运行所需）")

    # 备份/临时文件防线：这类文件体积大、无用途，混进包里纯属噪声
    print("\n备份与临时文件：")
    strays = [rel_str(p) for p in files if _is_excluded_name(p.name)]
    if strays:
        for s in strays:
            print(f"  ✗ {s}")
        print("\n[中止] 包内有备份/临时文件，检查排除规则。")
        return 1
    print("  ✓ 无 .bak / .orig / .tmp 类文件")

    if dry:
        print("\n--dry-run，未生成压缩包。")
        return 0

    OUT_DIR.mkdir(exist_ok=True)

    # 交付目录里只该有一个当前版本。
    # 踩过的坑：一晚上打了 3 次包，名字带时间戳，_交付/ 里堆了 6 个，
    # 发的时候很容易挑错（其中还有旧文档版本、含 .bak 的版本）。
    # 所以打包成功后清掉同系列旧包，并把最后一个包里最老的那个也带走。
    old_pkgs = sorted(OUT_DIR.glob("科研辅助Agent_演示包_*.zip"))

    stamp = datetime.now().strftime("%m%d-%H%M")
    out = OUT_DIR / f"科研辅助Agent_演示包_{stamp}.zip"

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in files:
            zf.write(ROOT / rel, arcname=Path("科研辅助Agent") / rel)

    size = out.stat().st_size
    print(f"\n已生成：{out}")
    print(f"压缩后 {size / 1024 / 1024:.1f} MB（原始 {total / 1024 / 1024:.1f} MB）")

    with zipfile.ZipFile(out) as zf:
        corrupt = zf.testzip()
        n = len(zf.namelist())
    if corrupt:
        print(f"[警告] 损坏：{corrupt}")
        return 1
    print(f"回读校验通过：{n} 个条目，无损坏")

    # 只在打包验证通过后才清理，避免删完发现新包坏了
    removed = 0
    for old in old_pkgs:
        if old.resolve() == out.resolve():
            continue
        try:
            old.unlink()
            removed += 1
        except OSError as exc:
            print(f"  [提示] 旧包未能删除（可能被占用）：{old.name} — {exc}")
    if removed:
        print(f"已清理同系列旧包 {removed} 个，_交付/ 只保留当前版本")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
