"""打「组员开工包」—— 不依赖 GitHub 也能把最新代码送到组员手上。

## 为什么需要这个

2026-11-11 实测：本机网络下 GitHub 的 git 协议端点不通
（`/info/refs?service=git-receive-pack` 直连 21 秒被断开、走代理 5483 也失败），
而 github.com 网页本身能打开。也就是说 `git push` 卡在网络，不是认证问题。

push 不通 → 组员 clone 不到最新代码 → 组员无法开工。
所以这里把工作区打成 zip 直接发，绕开 GitHub。

## 包里放什么

包含（组员开工必需）：
- 全部源码：backend/app、frontend/src、frontend 配置文件
- `.git`（仅 1.5M）—— 组员解压后就是完整仓库，有自己的分支可切，网络恢复后直接 push
- `backend/.env`（含大模型密钥，本地运行必需；这也是它没进 git 的原因）
- `data/scia_demo.sqlite3`（演示数据库）
- `frontend/dist`（已构建产物，不装 Node 也能直接演示）
- 文档与分工书

排除（组员自己能生成，或体积大）：
- `frontend/node_modules`（300M+，组员 `npm install` 自己装）
- `backend/.venv`（同理）
- 所有 `__pycache__` / `*.pyc`
- `_shots`、临时脚本

## 注意

`.env` 里有大模型 API Key。这个包**只发组内**，不要传群文件或网盘公开链接。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "_交付" / "IMUFE_SR_Agent_组员开工包.zip"

# 整个目录排除
EXCLUDE_DIRS = {
    "node_modules",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".git-rewrite",
    "_shots",
    "_交付",
    ".vitest_tmp",
    # !! 敏感 !! `_归档` 里有录音、简历材料、会议记录。看板 D06 原话：
    # 「_归档 里有录音、简历材料、会议记录，外发出去是事故。」
    # 它被 .gitignore 挡住所以不会进 git，但这个打包脚本不走 git，必须在这里也挡住。
    "_归档",
}

# 后缀排除
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".log", ".bak-before-0015"}

# 文件名排除（这些是开发过程中的临时物）
EXCLUDE_NAMES = {
    ".DS_Store",
    "Thumbs.db",
}


def should_skip(path: Path) -> bool:
    # 任意一级目录命中排除名单
    for part in path.parts:
        if part in EXCLUDE_DIRS:
            return True
    if path.name in EXCLUDE_NAMES:
        return True
    if path.suffix in EXCLUDE_SUFFIX:
        return True
    # vitest 每次运行生成的临时配置副本
    if path.name.startswith("vitest.config.ts.timestamp-"):
        return True
    return False


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    # 不调用 unlink：沙箱环境的 safe-delete 保护会直接拦截，而 zipfile 用 'w'
    # 打开时本来就会把同名文件截断，所以直接覆盖即可。

    files: list[Path] = []
    skipped = 0
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if should_skip(path):
            skipped += 1
            continue
        files.append(path)

    print(f"待打包 {len(files)} 个文件（跳过 {skipped} 个）")
    print(f"输出：{OUT}")

    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in files:
            arc = Path("IMUFE_SR_Agent") / path.relative_to(ROOT)
            zf.write(path, arc.as_posix())

    size_mb = OUT.stat().st_size / 1024 / 1024
    print(f"完成，{size_mb:.1f} MB")

    # 自检：确认关键文件真的在里面
    must_have = [
        "IMUFE_SR_Agent/start-demo.bat",
        "IMUFE_SR_Agent/backend/.env",
        "IMUFE_SR_Agent/data/scia_demo.sqlite3",
        "IMUFE_SR_Agent/frontend/dist/index.html",
        "IMUFE_SR_Agent/frontend/package.json",
        "IMUFE_SR_Agent/docs/交接说明.md",
        "IMUFE_SR_Agent/backend/app/main.py",
        "IMUFE_SR_Agent/.git/HEAD",
    ]
    with zipfile.ZipFile(OUT) as zf:
        names = set(zf.namelist())
    print("\n关键文件自检：")
    missing = []
    for item in must_have:
        ok = item in names
        print(f"  {'OK  ' if ok else 'MISS'} {item}")
        if not ok:
            missing.append(item)

    # 反向自检：不该进去的东西确实没进去
    print("\n排除项自检（应全部为 0）：")
    for bad in ("node_modules", ".venv", "__pycache__", "_归档"):
        n = sum(1 for x in names if f"/{bad}/" in x)
        print(f"  {bad:<16} {n} 个")
        if n:
            missing.append(f"误包含 {bad}")

    if missing:
        print(f"\n有问题：{missing}")
        return 1
    print("\n包体完整。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
