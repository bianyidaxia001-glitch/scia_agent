"""解压交付包，逐项验证它在目标环境里能不能真跑起来。

验证的不是「文件在不在」，而是「拿到包的人能不能用」：
  ① 本地跑（8000 端口）：dist 的 index.html 引用 /assets/
  ② 服务器跑（nginx /scia/）：dist-server 的 index.html 引用 /scia/assets/
  ③ .sh 是 LF（CRLF 会让 shebang 失效）
  ④ .bat 是 CRLF + GBK（cmd 按 936 解析）
  ⑤ 数据库有迁移版本、有演示数据
  ⑥ .env 有 LLM Key
  ⑦ 没有不该进包的东西（个人材料 / node_modules / .git / 日志）
"""
from __future__ import annotations

import re
import shutil
import sys
import zipfile
from pathlib import Path

# 本脚本放在 _工作区/ 下，项目根目录是它的上一级。
# 写成 .parent 会把「根」指到 _工作区/，打出来的包缺一半文件。
ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
# 按「交付」匹配 + 取修改时间最新的包：打包脚本现在的命名是
# 科研辅助智能体系统_交付包_v2.0_日期.zip（旧名 科研辅助agent系统.zip 也匹配），
# 原 glob「*交付_*.zip」要求「交付」后紧跟下划线，对不上「交付包_」。
PKG = sorted((ROOT / "_交付").glob("*交付*.zip"), key=lambda p: p.stat().st_mtime)[-1]
TMP = Path("C:/Users/Huajixia-Li/AppData/Local/Temp/scia_pkg_verify")

print(f"验证对象：{PKG.name}\n")

if TMP.exists():
    shutil.rmtree(TMP)
TMP.mkdir(parents=True)
with zipfile.ZipFile(PKG) as z:
    names = z.namelist()
    z.extractall(TMP)

# v2.0 起包内带外层目录（科研辅助智能体系统_日期/），旧包根级直出。
# 统一上移一层，让下面的检查都按「frontend/... 根级」找。
subdirs = [d for d in TMP.iterdir() if d.is_dir()]
if len(subdirs) == 1 and not (TMP / "frontend").exists():
    for child in subdirs[0].iterdir():
        shutil.move(str(child), str(TMP / child.name))
    subdirs[0].rmdir()

ok, fail = [], []


def check(cond: bool, label: str, detail: str = "") -> None:
    (ok if cond else fail).append(label)
    print(f"  {'✓' if cond else '✗'} {label}" + (f"  [{detail}]" if detail else ""))


print("=== ① 本地 8000 端口 ===")
idx = TMP / "frontend" / "dist" / "index.html"
check(idx.is_file(), "dist/index.html 存在")
if idx.is_file():
    html = idx.read_text(encoding="utf-8")
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)
    check(len(assets) > 0, f"引用 /assets/ 绝对路径（{len(assets)} 个）")
    check("/scia/" not in html, "不含 /scia/ 前缀（本地版不该有）")

print("\n=== ② 服务器 /scia/ 子路径 ===")
idx2 = TMP / "frontend" / "dist-server" / "index.html"
check(idx2.is_file(), "dist-server/index.html 存在（上服务器版；缺了不影响本地演示）")
if idx2.is_file():
    html2 = idx2.read_text(encoding="utf-8")
    assets2 = re.findall(r'(?:src|href)="(/scia/assets/[^"]+)"', html2)
    check(len(assets2) >= 2, f"引用 /scia/assets/ 前缀（{len(assets2)} 个）")
    # 检查对应的 js 文件真的在包里的路径能对上
    if assets2:
        js_rel = assets2[0].replace("/scia/", "")
        check((TMP / "frontend" / "dist-server" / js_rel).is_file(),
              f"引用到的 {Path(js_rel).name} 真实存在")

print("\n=== ③ Shell 脚本行尾（必须 LF）===")
for sh in ["deploy_server.sh"]:
    p = TMP / sh
    if p.is_file():
        raw = p.read_bytes()
        crlf = raw.count(b"\r\n")
        check(crlf == 0, f"{sh} 全是 LF", f"CRLF={crlf}")
        check(raw.startswith(b"#!/"), f"{sh} 首行是 shebang")

print("\n=== ④ Windows 批处理（必须 CRLF + GBK）===")
for bat in ["start-demo.bat", "_一键安装依赖.bat", "check-all.bat"]:  # sync.bat 已淘汰（2026-11-20 打包白名单）
    p = TMP / bat
    if not p.is_file():
        check(False, f"{bat} 存在")
        continue
    raw = p.read_bytes()
    crlf = raw.count(b"\r\n")
    lf_only = raw.count(b"\n") - crlf
    try:
        raw.decode("gbk")
        gbk_ok = True
    except UnicodeDecodeError:
        gbk_ok = False
    check(lf_only == 0, f"{bat} 全是 CRLF", f"LF-only={lf_only}")
    check(gbk_ok, f"{bat} 可被 GBK 解码")

print("\n=== ⑤ 数据库 ===")
db = TMP / "data" / "scia_demo.sqlite3"
check(db.is_file(), "data/scia_demo.sqlite3 存在")
if db.is_file():
    import sqlite3

    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    ver = c.execute("select version_num from alembic_version").fetchone()
    check(bool(ver), "alembic_version 有值", ver[0][:8] if ver else "")
    docs = c.execute("select count(*) from documents").fetchone()[0]
    chunks = c.execute("select count(*) from document_chunks").fetchone()[0]
    fb = c.execute("select count(*) from mentor_feedback").fetchone()[0]
    check(docs >= 90, "文献数 >= 90", f"{docs} 篇")
    check(chunks >= 680, "分块数 >= 680", f"{chunks} 块")
    check(fb >= 7, "mentor_feedback 有演示留言", f"{fb} 条")
    c.close()

print("\n=== ⑥ 配置 ===")
#
# ## 判据在 2026-12-14 反转了
#
# 原来是「`backend/.env` **必须不在**包里（含真实 LLM Key，绝不能外传）」。
# 那条在「包可能被再转发」的前提下是对的。
#
# 现在需求方明确要求「开箱即可演示问答/综述，不想手工填 Key」，条件是
# 「只他自己用、不再转发」—— 于是改成**必须在**，但必须是**派生版**：
# SECRET_KEY 每次重新随机、MCP 的绝对路径关掉。判据要跟着验证这件事，
# 而不是只验证「文件在不在」—— 只查存在性的话，原样复制源 .env 也会通过，
# 那就把开发机的签名密钥和几个本机路径一起带出去了。
env = TMP / "backend" / ".env"
check(env.is_file(), "backend/.env 在包里（开箱即可演示 AI 功能）")
check((TMP / "backend" / ".env.example").is_file(), "backend/.env.example 在包里（改配置时的干净模板）")

if env.is_file():
    _env_txt = env.read_text(encoding="utf-8", errors="ignore")
    _env_lines = [ln.strip() for ln in _env_txt.splitlines()]
    _kv = {}
    for ln in _env_lines:
        if ln and not ln.startswith("#") and "=" in ln:
            k, _, v = ln.partition("=")
            _kv[k.strip()] = v.strip()

    check(bool(_kv.get("LLM_API_KEY")), "  LLM_API_KEY 有值（否则问答/综述直接报未配置）")
    _secret = _kv.get("SECRET_KEY") or ""
    check(len(_secret) >= 32, f"  SECRET_KEY 非空且 ≥32 字符（实际 {len(_secret)}）")
    # 源码里那个 SECRET_KEY 绝不能出现 —— 它进了包等于把开发机的 JWT 签名密钥外发
    _src_env = ROOT / "backend" / ".env"
    if _src_env.is_file():
        _src_secret = ""
        for ln in _src_env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.strip().startswith("SECRET_KEY="):
                _src_secret = ln.split("=", 1)[1].strip()
        check(_secret != _src_secret, "  SECRET_KEY 不是开发机那把（每次打包重新随机）")

    check(not _kv.get("MCP_SERVERS"), "  MCP_SERVERS 为空（开发机绝对路径在别的机器上会静默失效）")
    _abs = [
        ln for ln in _env_lines
        if not ln.startswith("#")
        and any(p in ln for p in ("F:/科研辅助agent", "D:/WEIA", "C:////Users////"))
    ]
    check(len(_abs) == 0, "  非注释行里没有开发机绝对路径", f"{_abs[:2]}" if _abs else "")

print("\n=== ⑦ 不该进包的东西（应全部不存在）===")
picked = {str(p2.relative_to(TMP)).replace("\\", "/") for p2 in TMP.rglob("*") if p2.is_file()}
for bad, label in [
    (".git/HEAD", ".git 历史"),
    ("个人材料/", "个人材料"),
    ("node_modules/", "node_modules"),
    ("frontend/src/", None),  # src 应该在
]:
    if label is None:
        continue
    hit = [n for n in picked if n.startswith(bad)]
    check(len(hit) == 0, f"无 {label}", f"{len(hit)} 项")
check(any(n.startswith("frontend/src/") for n in picked), "源码 frontend/src 在包里")
check(not any(n.endswith(".log") for n in picked), "无 .log 文件")
check(not any(n.endswith(".pyc") for n in picked), "无 .pyc 文件")
check(not any("__pycache__" in n for n in picked), "无 __pycache__")

# 内部工作记录：写的是「还差什么」「什么做偏了」「建议跳过哪几项」，
# 给需求方看到等于把问题清单递过去。2026-11-15 实测混进过 4 个，补这道闸。
# 只查顶层：docs/ 下的同名关键词是正常文档，不在此列。
internal = [
    n for n in picked
    if "/" not in n and n.startswith(("_核查_", "_诊断_", "_待办_", "_看板_"))
]
check(len(internal) == 0, "无内部工作记录", f"{len(internal)} 项 → {internal}")

print("\n=== ⑧ 文档 ===")
for doc in ["README.md", "服务器部署指南.md"]:
    check((TMP / doc).is_file(), f"{doc} 在包里")
check(not (TMP / "AGENTS.md").is_file(), "AGENTS.md 不在包里（内部开发文档，给需求方看等于递问题清单）")

print("\n=== ⑨ 包内文档的互相引用（引用必须指向包内真实文件）===")
#
# ## 为什么需要这一节（2026-12-13 新增）
#
# `npm run verify:docpaths` 只判「**仓库里**这个路径存不存在」。
# 但交付包是仓库的**子集** —— 12 份内部文档被刻意排除，而 README 的
# 「文档索引」当时正指着 `docs/计划表.md` / `docs/验收标准.md`。
# 结果是：仓库里 docpaths 全绿，**包里那两条链接全是死链**。
#
# 这是「子集」特有的一类缺陷：校验的域（仓库）比交付的域（包）大。
# 所以必须**在解压后的包里**再判一次。
import re as _re

_REF = _re.compile(
    r"(?<![\w/.\-])"
    r"((?:docs|frontend/scripts|backend/scripts|_工作区)/[\w\-./\u4e00-\u9fff]+\.(?:md|py|mjs|json|jsonl))"
)
_GIT = _re.compile(r"\bgit\s+(log|show|diff|cat-file)\b")

_pkg_docs = []
for pat in ("*.md", "*.txt", "docs/*.md", "_工作区/**/*.md"):
    _pkg_docs.extend(TMP.glob(pat))

_dead = []
_checked_refs = 0
for doc in _pkg_docs:
    if not doc.is_file():
        continue
    for lineno, line in enumerate(doc.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
        for m in _REF.finditer(line):
            ref = m.group(1)
            if any(ch in ref for ch in "*<…") or "xxx" in ref:
                continue
            # 删除线包住的是「已删但留档」，跳过
            before = line[max(0, m.start() - 2):m.start()]
            after = line[m.end():m.end() + 2]
            if before == "~~" or after == "~~":
                continue
            # 引用所在的那一段是 git 命令 → 指向历史文件
            seg = line[max(0, m.start() - 60):m.end() + 20]
            if _GIT.search(seg):
                continue
            _checked_refs += 1
            if not (TMP / ref).exists():
                _dead.append(f"{doc.relative_to(TMP).as_posix()}:{lineno} → {ref}")

check(
    len(_dead) == 0,
    f"包内 {_checked_refs} 处文档引用都能在包里找到",
    f"死链 {len(_dead)} 处 → {_dead[:4]}" if _dead else "",
)

print("\n" + "=" * 52)
print(f"通过 {len(ok)} 项 / 失败 {len(fail)} 项")
if fail:
    print("失败项（下面列的是**检查项描述**，不是失败原因）：")
    for f in fail:
        print("  -", f)
print("=" * 52)

shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if not fail else 1)
