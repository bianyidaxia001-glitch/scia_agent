"""打「给需求方 / 上服务器」的最终交付包（第二阶段，周二晚交付用）。

## 和 `_打包给组员.py` 的差别

| | 给组员 | 给需求方（本脚本） |
|---|---|---|
| `frontend/dist`（本地版，8000 端口） | 有 | 有 |
| `frontend/dist-server`（子路径版，`/scia/`） | **无**（组员不部署） | **必须有** |
| `backend/.env`（含真实 LLM Key） | 有 | 有（需求方要能直接跑） |
| `.git` | 有（组员要 pull） | **无**（需求方不需要 11 MB 历史） |
| 交接文档_* | 有 | 无（那是给组员看的） |

`dist-server` 是 `deploy_server.sh` 唯一的托管源（`FRONTEND_DIST` 指向它）。
11-08 那次是手工构建塞进包里的，之后重新打包就丢了，而文档还写着「已带」——
结果是上服务器必然白屏。本脚本把它设成 MUST_HAVE，缺了直接中止。

用法：
    python _打包交付.py --dry-run    # 只列清单，不打包
    python _打包交付.py              # 生成 zip 到 _交付/
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

# 本脚本放在 _工作区/ 下，项目根目录是它的上一级。
# 写成 .parent 会把「根」指到 _工作区/，打出来的包缺一半文件。
ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
OUT_DIR = ROOT / "_交付"

# 顶层整个不要
EXCLUDE_TOP_DIRS = {
    ".workbuddy",        # AI 本地记忆，与项目无关
    "个人材料",           # 简历 / 会议录音 / 需求方原始包（38.7 MB，不能外发）
    "_交付",              # 打好的包本身，避免套娃
    "_看板发布",           # 看板发布到公网用的副本，与 _看板_第二阶段.html 相同
    "_工作区",            # 待办/看板/打包脚本/样例，是我方内部工作文件（2026-11-16 归拢）
    ".git",              # 需求方不需要版本历史（省 11 MB）
    # 2026-12-13 新增：包里没有 `.git`，`.githooks/pre-push` 就是**死文件** ——
    # 装了也没人会用（`git config core.hooksPath` 指向一个不存在的仓库）。
    # 它之前一直混在包里，是因为排除规则只列举了「看起来像垃圾」的名字，
    # 而 `.githooks` 看起来像正经目录。收件人翻到它会以为少了什么。
    ".githooks",
    "node_modules",
    ".venv",
    ".dist-backup-tmp",
    ".shots",
    "_subpath_shots",    # 子路径部署验证的截图
    "_board_final",
    "_board_dbg",
    # 2026-11-28 新增：根目录 _shots/ 是页面验收截图（13 张 / 1.3 MB）。
    # .gitignore 早就排除了它，但本脚本靠"列举"排除，漏了这一项 ——
    # 打包清单里一直混着它，只是体积小、没人看清单所以没被发现。
    "_shots",
    # 2026-12-07 新增：`_备份/` 是本地备份区（30 MB），三类内容都不该外发：
    #   · git filter-repo 的中间产物（already_ran / commit-map / ref-map …）—— 纯垃圾
    #   · `_备份_仓库_*.bundle` —— 整个 git 历史，包里刻意不带历史
    #   · `_备份_演示库_*.sqlite3` —— 数据库旧快照，正式库已在 data/ 下
    # 它此前靠「通配守卫」才被拦下（报红中止），而不是规则排除 ——
    # 说明列举式清单又漏了一类，这类目录应显式排除。
    "_备份",
}

# 任意层级都不要的目录名
EXCLUDE_ANY_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".vitest_tmp",
    "node_modules",
    ".venv",
    "logs",
    # 演示库迁移前的回滚备份（组长本地用，多 4.8 MB）
    "_backup",
    # 2026-11-28 新增：vitest 把 node 编译缓存写在这里（548 个文件 / 2.7 MB）。
    # 它不在任何"看起来像垃圾"的名字下，只在 .gitignore 里 —— 靠肉眼列举永远会漏。
    ".tmp",
    "coverage",
    "htmlcov",
}

# 目录名以这些前缀开头的，整目录跳过。
# 用途：docs/_截图_1117（39 张验收截图 / 4.5 MB）这类带日期的截图目录。
EXCLUDE_DIR_PREFIXES = (
    "_截图_",
    "_shots_",
)

# 任意层级都不要的后缀
EXCLUDE_SUFFIXES = (
    ".pyc", ".pyo", ".pyd",
    ".log",
    ".sqlite3-journal", ".db-journal",
    # 2026-12-17 新增：SQLite 的 WAL 与共享内存是**运行期文件** ——
    # 开发机 8000 的后端开着就会有两个（本次 325 KB 的 wal）。
    # 它们属于「一边在写一边在打包」的现场，不该进包；只带主文件（已 checkpoint 的状态）才是干净的。
    ".sqlite3-wal", ".sqlite3-shm",
    # 覆盖率产物：backend/.coverage.json 有 951 KB，里面是测试夹具数据
    # （含 236 个假手机号）。它被 .gitignore 排除，但本脚本原先没排除。
    ".coverage.json", ".coverage",
)

EXCLUDE_NAMES = {
    ".DS_Store",
    "Thumbs.db",
    "_mig_test.sqlite3",
    "_打包给组员.py",
    "_打包交付.py",
    "_验证交付包.py",
    # 给组员的交接文档，需求方不需要
    "交接文档_贾静雯.md",
    "交接文档_李衿宁.md",
    "Agent用法_给组员.md",
    "_样式基座_给组员.md",
    "_开工前任务与提示词.md",
    # ---- 内部评估文档（2026-11-28）----
    #
    # ⚠️ 2026-11-28 这里原本还排除了 `".env"`，理由是「真实 Key 不能外发 + 包可能被转发」。
    # **2026-12-14 按需求方要求改回「带 .env」**（他要拿到就能直接演示问答/综述，
    # 不想在服务器上手工填 Key）。这不是把旧结论推翻，是条件变了：
    # 明确「只他自己用、不再转发」。
    #
    # 改回的方式**不是原样复制** `.env`，见下面 `derive_env_text()` ——
    # ① `SECRET_KEY` 每次打包重新随机生成（不把开发机的签名密钥带出去）；
    # ② `MCP_*` 全部注释掉（那几个值是开发机的绝对路径，别的机器上
    #    会「连得上但看不到文件」，属于最难查的静默失效）。
    #
    # ⚠️ 如果将来这份包要发给**第三方**（学校 / 其他老师 / 学生），
    # 必须改回「不带 .env」或换一个额度受限的新 Key —— 真实 Key 收不回来。
    # AGENTS.md 是 AI 协作日志（117 KB），里面写着「汇报时不主动提」这类
    # 给对方看的策略，以及「这个功能做偏了」的自我复盘 —— 那是写给开发者自己的，
    # 不是交付文档。真正的技术文档在 docs/（architecture / api / deploy…）。
    "AGENTS.md",
    # 改造前的完整备份（38.57 MB）。2026-12-12 发现它一直被裹进包里 ——
    # 占整个包体积的一半以上（包 74 MB → 实际内容 36 MB），
    # 而且收件人打开会看到「两个版本」，第一反应是「哪个才是现在的？」
    # 它是简历「前后对比」的实物依据，留在仓库里，但**不进交付包**。
    "最初版本.zip",
    # 这两份是「我方还能补什么」的内部评估，开头就写明「写给项目负责人（也是唯一的开发者）」。
    # 里面「不缺功能，缺的是深度的证明」「还有哪些洞」这类判断，
    # 给收件人看等于主动递一份短板清单。
    "项目体检报告_20261127.md",
    "创新与增强清单_20261127.md",
    # 2026-12-07 新增：根目录下的 `nul`。
    # 它是 12-02 UI 重做时 `head ... > nul` 的误产物（内容是 tokens.css 的副本），
    # 因为 `nul` 是 Windows 的**保留设备名**，`del` / `os.remove` 都返回「拒绝访问」，
    # 物理上删不掉 —— 只能在这里排除。它没被 git 跟踪，也不影响任何功能。
    "nul",
}

# 具体路径（相对根目录、posix 形式）整目录排除。
#
# 与 EXCLUDE_TOP_DIRS 的区别：那个按「顶层目录名」排除，这个是「某个子树不要」——
# 顶层目录本身要留，里面的某一块不要。
EXCLUDE_REL_DIRS = {
    # 2026-12-07 新增：`data/samples/` 是 B0-8 下载的 50 篇 arXiv 原始 PDF 素材
    # （368 MB）。它是**建演示库用的原料**，不是运行依赖 ——
    # 演示库的原文 PDF 全在 `backend/storage/documents/…`（2.3 MB / 36 个文件），
    # 已核实 11 条 file_key 与 11 个附件都指向 storage，没有一条指向 samples。
    #
    # 留在包里的代价是决定性的：383 MB 的包发不出邮件、传不进微信，
    # 收件人第一步就卡在「怎么给我」。而它多出来的价值是零。
    # 需要复现素材时按 `docs/素材包说明.md` 重新下载（脚本也在仓库里）。
    "data/samples",
}

# ---- 按「相对路径」精确排除的**文件**（2026-12-13 新增）----
#
# ## 为什么需要这一组
#
# `EXCLUDE_NAMES` 排掉了 `AGENTS.md`，理由写得很清楚：
# 「里面写着『汇报时不主动提』这类给对方看的策略，以及『这个功能做偏了』的自我复盘」。
#
# **但同一性质的内容，`docs/` 下还有 10 份没排** —— 这是只处理了一个文件、
# 没处理同类。2026-12-13 交付前逐份翻出来：
#
# | 文档 | 里面写了什么 |
# |---|---|
# | `验收标准.md` | 开头就写「**为什么不发给他**：他不问就不发。但以后他说『这不是我要的』时，这是能拿出来的东西」 |
# | `计划表.md` | 「问需求方『什么算成了』→ **不问，等他说**」、R3「用户答：不问，等他说」、甲方新需求排期 |
# | `坑清单.md` | 69 条内部踩坑记录，逐条写「这块做偏了、当时怎么错的」 |
# | `交接说明_20261212.md` | 内部交接（换窗口/换人先读） |
# | `上手成本改造计划.md` | 内部改造计划，含「原始设想 vs 实际落地」差异表 |
# | `前端测试覆盖率.md` | 内部质量报告 |
# | `诊断工具确认.md` | 内部工具说明 |
# | `B9_*.md` ×3 | 学科本体泛化的历史过程文档 |
# | `界面视觉排查_20261208.md` | 内部排查过程 |
# | `骨架屏收益实测.md` | 内部实测报告 |
#
# 判据很简单：**这份文档是「写给我们自己的」还是「写给收件人的」？**
# 前者都在这里排掉。收件人真正要看的是 `已知限制.md`（哪些做不到 + 为什么）
# 和 `演示脚本.md`（他自己演示时照着说）—— 这两份**刻意保留**。
EXCLUDE_REL_FILES = {
    "docs/验收标准.md",
    "docs/计划表.md",
    "docs/坑清单.md",
    "docs/交接说明_20261212.md",
    "docs/上手成本改造计划.md",
    "docs/前端测试覆盖率.md",
    "docs/诊断工具确认.md",
    "docs/B9_学科本体泛化.md",
    "docs/B9_抽取基线.md",
    "docs/B9_零回归比对.md",
    "docs/界面视觉排查_20261208.md",
    "docs/骨架屏收益实测.md",
    # 纯开发者自查表（「给表加列 / 给枚举加值之后」照着跑），收件人不会用；
    # 里面两条 smoke 命令指向 `_工作区/_tool/`，也不在包内。
    "docs/写入了但读不出来_检查清单.md",
    # 2026-12-17 新增（P1–P8 那批）：和 docs/计划表.md 同性质 —— 内部执行计划，
    # 里面写着「要你本人做的（两件）」「待推 6 个」这类只给开发者的口吻。
    # 它 12-16 才建，所以 12-14 的包没有它、这次打包会第一次把它带出去 —— 必须排掉。
    "docs/下一步计划表.md",
    # ---- 2026-12-21 新增（交付前终验逐份翻出来）----
    # 12-17 那次打包之后新写的一批，全都是「写给我们自己的」，按同一判据排掉：
    #   · 交接说明_*   开头就是「给下一个窗口的 AI」，写着待推提交数、交付包没打、
    #                  以及「AI 不执行 git push」这类内部约定
    #   · 好用化改造计划 / 好用化_验收记录   内部执行计划与量具记录（改前未量、D2 待用户走）
    #   · 全面检查报告 / 修复记录 / 端到端实跑验证   内部审计：逐条列着 P1–P3 缺陷、
    #                  「注册无限流」「hover 假阳性」、测试账号与演示库还原过程 ——
    #                  给收件人看等于主动递一份短板清单（与 AGENTS.md 被排除同一个理由）
    # 12-18 的交接说明当时就漏排了（那天不在 12-17 的打包清单里，也没人想起加回来）。
    "docs/交接说明_20261218.md",
    "docs/交接说明_20261221.md",
    "docs/好用化改造计划.md",
    "docs/好用化_验收记录.md",
    "docs/全面检查报告_20261221.md",
    "docs/全面检查_修复记录_20261221.md",
    "docs/端到端实跑验证_20261221.md",
    "docs/交付前终验记录_20261221.md",
    # 包里没有 `.git`，这个脚本双击必然失败（它会 `git push`）
    "_推送代码.bat",
    # 演示库的备份/还原/同步：开发者运维用的，收件人不需要
    "sync.bat",
    "backup.bat",
    "restore.bat",
}

EXCLUDE_PREFIXES = (
    "vitest.config.ts.timestamp-",
    "_verify_",          # 一次性验证脚本
    "_probe_",
    "_dbg_",
    "_measure_",
    "_样例_",             # 演示用样例文件，不是交付内容
    # ---- 我方内部工作记录，绝不能进交付包 ----
    # 这些文件里写的是「还差什么」「什么做偏了」「建议跳过哪几项」「草稿残缺」，
    # 给需求方看到等于自己把问题清单递过去。2026-11-15 打完团发现它们混进了包
    # （591 个文件里有 4 个），因为旧规则只排除了顶层**目录**、没排除顶层文件。
    "_核查_",             # 录音需求对照核查：逐条列出未做项与偏差
    "_诊断_",             # 内部诊断报告（模型输出偏少的真实原因）
    "_待办_",             # 交付前待办清单（含「建议跳过」判断）
    "_看板_",             # 任务看板（组员分工、完成状态、跳过决策）
)

# 关键文件：打完后必须存在，缺一个就中止
MUST_HAVE = [
    # 能直接跑起来（本地 8000）
    # 两个都要：`.env` 让收件人开箱即可演示 AI 功能（派生版，见 derive_env_text）；
    # `.env.example` 留着，他改配置时有个干净模板可比对。
    "backend/.env",
    "backend/.env.example",
    "backend/app/main.py",
    "backend/requirements.txt",
    "data/scia_demo.sqlite3",
    "frontend/dist/index.html",
    "frontend/package.json",
    "start-demo.ps1",
    "start-demo.bat",
    "deploy_server.sh",
    "deploy_nginx.conf",
    "docker-compose.yml",
    # 文档
    "README.md",
    "交付说明.md",
    "服务器部署指南.md",
    # 接口文档（2026-12-07 加）。收件人看的是「有哪些接口能不能对接」，
    # 而这份此前停留在 12-02、连实验记录整条线都没写 —— 缺了它等于没有接口说明。
    "docs/api.md",
    "docs/architecture.md",
    # 演示数据里的 PDF 原件：库和文件必须同进同出，否则「有记录但打不开原文」
    "backend/storage",
]

# ---- 「上服务器」才需要的产物：本地包不要求，缺了只提示 ----
#
# 2026-12-12 修：`frontend/dist-server/index.html` 原本在 MUST_HAVE 里，
# 于是**包打不出来** —— `dist-server` 是 `npm run build:server` 的产物
# （专给 nginx 子路径 /scia/ 用），本地演示用的是 `dist`。
# 而真打包时 `if missing or ... : return 1` 会直接中止，报「检查未通过」。
#
# 判断依据：收件人拿到包先双击 `start-demo.bat` 在本地看，那一步只用 `dist`。
# 服务器部署是后续动作，那时才需要重新 `npm run build:server`。
# 所以把它们从「必须有」降级为「有就用、没有提示」——
# 既不再拦本地包，也不会让人误以为可以直接传服务器。
SERVER_ONLY = [
    "frontend/dist-server/index.html",
]


# `_工作区/` 整体是内部工作文件（待办、规格草稿、一次性脚本），不打包。
#
# 但 `docs/eval.md` 写着「基线数据由 _工作区/_eval_rag.py 生成，一条命令可复跑」，
# 并把三条命令逐条列了出来。脚本不在包里，这句话就是假的 ——
# 而「所有数字都能复跑」恰好是这个项目最想让接手人相信的一件事。
# 所以只放行评测设施本身（5 个文件 / 81 KB），其余仍一律不打包。
#
# ⚠️ 2026-12-12：清理提交 75eb84e 把这 5 个文件删掉了，**这条白名单现在匹配不到任何文件**。
# 留着不删的理由：它是"评测设施该随包走"这条决定的唯一记录，
# 将来按 `docs/eval.md` 开头的命令恢复文件后，白名单立刻重新生效（不用再想起来改这里）。
# 行为上无害 —— `should_skip_file` 是遍历仓库时判断"是否跳过"，白名单里多一个不存在的路径
# 不会去复制什么，也不会报错。**别因为它"看起来没用"删掉。**
WORKSPACE_WHITELIST = (
    # ⚠️ 路径必须是**磁盘上真实存在的**（2026-12-13 修）。
    # 这几条原来指向 `_工作区/_eval_rag.py` —— 那是 2026-12-13 18:42 之前的旧位置，
    # 脚本后来移进了 `_tool/`（见 `_eval_rag.py` 第 62-71 行的注释：语料留 `_工作区/eval/`、
    # 脚本进 `_tool/`）。于是白名单**一条都匹配不到**，包里只剩语料、没有脚本。
    #
    # 后果很具体：`docs/eval.md` 通篇教人敲 `python ../_工作区/_tool/_eval_rag.py`，
    # 收件人照着做 → `No such file or directory` → 「87.1% 能复跑吗」这个
    # 最该被信任的点，反而成了第一个崩的地方。
    #
    # 判据：白名单里的每个路径都必须在打包前 `exists()`，
    # `_验证交付包.py` 会核对包内是否有这几个文件。
    "_工作区/_tool/_eval_rag.py",
    "_工作区/_tool/_gen_eval_queries.py",
    "_工作区/_tool/_gen_eval_zh.py",
    "_工作区/eval/queries_synthetic.jsonl",
    "_工作区/eval/queries_real.jsonl",
    "_工作区/eval/queries_colloquial.jsonl",
)


def should_skip_dir(rel: Path) -> bool:
    if not rel.parts:
        return False
    # 先判「具体路径」（如 data/samples），它比顶层名更精确
    if rel.as_posix() in EXCLUDE_REL_DIRS:
        return True
    if len(rel.parts) == 1 and rel.parts[0] in EXCLUDE_TOP_DIRS:
        return True
    if rel.name in EXCLUDE_ANY_DIRS:
        return True
    if rel.name.startswith(EXCLUDE_DIR_PREFIXES):
        return True
    return False


def should_skip_file(rel: Path) -> bool:
    """文件级跳过。**第一行先判精确路径**（`EXCLUDE_REL_FILES`），再走名字/后缀规则。

    ⚠️ 2026-12-13 踩过：本函数原来只按 `name` 判（不看所在目录），
    于是「排除 `docs/计划表.md`」这种需求表达不了 —— `docs/` 下同名文件会被一起放过。
    补的时候我把新函数**追加在文件末尾**，结果与这个同名、后者覆盖前者，
    新增的排除逻辑实际是死的（打包清单里那 12 份文档照样在）。
    教训：加函数前先 grep 同名 ── `grep -n "def should_skip_file"` 应该只有一行。
    """
    if rel.as_posix() in EXCLUDE_REL_FILES:
        return True
    name = rel.name
    if name in EXCLUDE_NAMES:
        return True
    if name.endswith(EXCLUDE_SUFFIXES):
        return True
    if name.startswith(EXCLUDE_PREFIXES):
        return True
    if name.startswith(".wbapp_") and name.endswith(".genie"):
        return True
    return False


def derive_env_text(src: Path) -> str:
    """从源 `.env` 派生**包内版本**，而不是原样复制。

    ## 为什么要派生，不是复制

    源 `.env` 是开发机在用的，里面有两类内容**换台机器就出问题**：

    | 项 | 复制过去会怎样 |
    |---|---|
    | `SECRET_KEY` | 所有拿到包的人共用同一个 JWT 签名密钥。不是立刻出事，但没必要 —— 每次随机一个就行 |
    | `MCP_*`（含 `F:/科研辅助agent/...`） | MCP server 由外部进程拉起，只能给绝对路径。别的机器上那个目录不存在，**工具仍然「连得上」，只是看不到文件、git 报 not a repository** —— 报错不指向真正原因，是最难查的一类 |

    AI 的 `LLM_*_API_KEY` **原样保留**（这是本次改动的目的：开箱即可演示）。

    ## 为什么 MCP 是「注释掉」而不是「改成相对路径」

    MCP server 是外部进程，工作目录不受本项目控制，相对路径没有意义。
    注释掉之后 `load_servers()` 返回空列表，工具会明确报
    「未配置任何 MCP server」—— **明确报错比静默失效好**。
    """
    if not src.is_file():
        raise FileNotFoundError(f"源 .env 不存在：{src}")

    out: list[str] = []
    skipped_mcp: list[str] = []
    for line in src.read_text(encoding="utf-8").splitlines():
        s = line.strip()

        if s.startswith("SECRET_KEY="):
            out.append(f"SECRET_KEY={secrets.token_urlsafe(48)}")
            continue

        # MCP_ 开头的键全部收进文件末尾的注释块（保留原文，改起来有参照）
        if s.startswith("MCP_"):
            skipped_mcp.append(line)
            continue

        # 上面被抽走的位置留一句占位说明
        if s.startswith("#") and "MCP" in s:
            continue

        out.append(line)

    if skipped_mcp:
        # 前面的行里可能留下孤立的 MCP 相关注释块，去掉尾部空行再统一追加
        while out and not out[-1].strip():
            out.pop()
        out.append("")
        out.append("# ---- MCP 外部工具：本次交付默认关闭 ----")
        out.append("# MCP server 由外部进程拉起，只能给**绝对路径**。下面这些值是开发机的路径，")
        out.append("# 在你的电脑上不存在 —— 保留着会让工具「连得上但看不到文件」，比不配更难查。")
        out.append("# 要用就取消注释，并把路径改成你机器上的真实目录。")
        for line in skipped_mcp:
            out.append(f"# {line}")
        out.append("MCP_SERVERS=")

    return "\n".join(out) + "\n"


def collect() -> list[Path]:
    picked: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        cur = Path(dirpath)
        rel_dir = cur.relative_to(ROOT)

        dirnames[:] = [
            d for d in dirnames
            if not should_skip_dir((rel_dir / d) if rel_dir.parts else Path(d))
        ]

        for fn in filenames:
            rel = (rel_dir / fn) if rel_dir.parts else Path(fn)
            if not should_skip_file(rel):
                picked.append(rel)

    # `_工作区` 在 os.walk 里已被整目录跳过，这里单独补回白名单里的几个评测脚本
    for item in WORKSPACE_WHITELIST:
        if (ROOT / item).is_file():
            picked.append(Path(item))

    return sorted(picked, key=lambda p: p.as_posix())


def group_summary(files: list[Path]) -> None:
    buckets: dict[str, list[int]] = {}
    for rel in files:
        top = rel.parts[0] if len(rel.parts) > 1 else "(根目录文件)"
        sz = (ROOT / rel).stat().st_size
        b = buckets.setdefault(top, [0, 0])
        b[0] += 1
        b[1] += sz

    print(f"\n{'目录':<26}{'文件数':>8}{'体积':>12}")
    print("-" * 46)
    for name, (cnt, size) in sorted(buckets.items(), key=lambda x: -x[1][1]):
        print(f"{name:<26}{cnt:>8}{size / 1024 / 1024:>11.2f}M")
    total_cnt = sum(b[0] for b in buckets.values())
    total_sz = sum(b[1] for b in buckets.values())
    print("-" * 46)
    print(f"{'合计':<26}{total_cnt:>8}{total_sz / 1024 / 1024:>11.2f}M")


def check_dist_server() -> bool:
    """子路径产物是否新鲜：index.html 必须比 src 里最新的文件更晚。

    只判「存在」不够 —— 11-08 的坑就是目录在、内容是旧的，
    上服务器后接口全 404（前端资源带旧哈希，后端已换）。

    ## 2026-12-12 改：不存在时**不再判失败**
    这个产物只有「上服务器（nginx 子路径 /scia/）」才需要。
    本地演示包用 `dist`，收件人双击 `start-demo.bat` 就走通了。
    原先它不存在返回 False → 主流程 `if missing or ... : return 1` 直接中止，
    于是**本地包根本打不出来**（实测：真打包会在「检查未通过」处退出）。

    现在的语义：
    - 存在且新鲜 → ✓ 可以直接传服务器
    - 存在但旧   → ✗ 仍判失败（旧的传上去必然 404，这个坑必须继续拦）
    - 不存在     → ○ 提示「仅本地演示可用」，不拦
    """
    idx = ROOT / "frontend" / "dist-server" / "index.html"
    if not idx.is_file():
        print("○ frontend/dist-server/index.html 不存在")
        print("  这个包只能本地演示（dist）。要上服务器先跑：cd frontend && npm run build:server")
        return True

    src = ROOT / "frontend" / "src"
    newest_src, newest_name = 0.0, ""
    if src.is_dir():
        for p in src.rglob("*"):
            if p.suffix in {".vue", ".ts", ".css"} and p.is_file():
                m = p.stat().st_mtime
                if m > newest_src:
                    newest_src, newest_name = m, p.name

    if newest_src and idx.stat().st_mtime < newest_src:
        print(f"✗ frontend/dist-server 比源码旧（{newest_name} 更新）")
        print("  重新构建：cd frontend && npm run build:server")
        return False

    print("✓ frontend/dist-server 是最新的")
    return True


def ignored_untracked() -> set[str]:
    """git 认为「该忽略、也没跟踪」的文件（相对路径，posix 形式）。

    ## 为什么用 git 而不是再写一份排除清单

    本脚本上面那些 EXCLUDE_* 是「我知道这些不该进」。真正出事的是
    「我不知道的那些」—— 2026-11-28 实测漏了四类，每一类都被 .gitignore
    排除、却都不在脚本的清单里。清单会随项目演进漂移，`.gitignore` 不会：
    谁往仓库里加了新的缓存目录，第一反应一定是改 .gitignore。

    用 `git ls-files -o -i --exclude-standard`：
      -o  只列未跟踪的
      -i  只列被忽略规则命中的
      --exclude-standard  按 .gitignore / .git/info/exclude / 全局配置判断
    """
    try:
        proc = subprocess.run(
            ["git", "ls-files", "-o", "-i", "--exclude-standard"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=120,
        )
        if proc.returncode != 0:
            return set()
        return {
            line.strip().replace("\\", "/")
            for line in proc.stdout.splitlines()
            if line.strip()
        }
    except Exception:  # noqa: BLE001 - 守卫失败不该阻断打包，但会少一道检查
        return set()


def main() -> int:
    dry = "--dry-run" in sys.argv
    files = collect()

    print("=" * 56)
    print("交付包清单（收件人：需求方 / 财大演示）")
    print("=" * 56)
    group_summary(files)

    # 关键文件检查
    picked_set = {f.as_posix() for f in files}
    print("\n关键文件：")
    missing = []

    def present(k: str) -> bool:
        if k in picked_set:
            return True
        return any(f.startswith(k + "/") for f in picked_set)

    for k in MUST_HAVE:
        ok = present(k)
        print(f"  {'✓' if ok else '✗'} {k}")
        if not ok:
            missing.append(k)

    # 「上服务器才需要」的产物：缺了不拦，但要明确说清这个包能干什么
    print("\n上服务器才需要的（缺了不拦，但只能本地演示）：")
    for k in SERVER_ONLY:
        print(f"  {'✓' if present(k) else '○'} {k}")

    # 必须排除的检查
    print("\n必须排除的（应为 0 项）：")
    allowed_ws = set(WORKSPACE_WHITELIST)
    bad = [
        f.as_posix() for f in files
        if (
            f.as_posix() not in allowed_ws
            and (
                f.parts[0] in {"个人材料", ".workbuddy", "_看板发布", "_工作区", ".git", "_shots"}
                or "node_modules" in f.parts
                or f.name.endswith((".pyc", ".log"))
                or f.name.startswith(".wbapp_")
                # 内部评估文档（2026-11-28 加）
                # 注：`.env` 2026-12-14 从这条移出 —— 需求方要求开箱即用。
                # 它不能只靠「在不在」判，改由下面第 ⑦ 段的派生版校验兜住。
                or f.name == "AGENTS.md"
            )
        )
    ]
    print(f"  {'✓ 0 项' if not bad else '✗ ' + str(len(bad)) + ' 项混进来了'}")
    for b in bad[:5]:
        print("    ", b)

    # ---- 通配守卫：靠列举排除永远会漏 ----
    #
    # `backend/.env` 在 `.gitignore` 里，所以会被这道守卫抓到。
    # 2026-12-14 起它**是刻意进包的**（需求方要求开箱可演示），
    # 归属「已知并同意」而不是「漏掉的垃圾」，因此在这里显式豁免。
    # 仍会在下面单独校验它是派生版（SECRET_KEY 已换、MCP 已关）。
    #
    # 上面所有规则都是「我知道这些不该进」。真正出事的是「我不知道的那些」：
    # 2026-11-28 实测漏了 frontend/.tmp（548 个文件 / 2.7 MB node 编译缓存）、
    # backend/.coverage.json（951 KB）、_shots/（13 张截图）、docs/_截图_1117/（4.5 MB）。
    # 它们有一个共同点：**都被 .gitignore 排除**。
    #
    # 所以加这道守卫：git 认为不该入库的东西，除非是我们刻意要发的构建产物
    # （dist / dist-server），否则一律报红。
    print("\n通配守卫（git 忽略的垃圾不应混入）：")
    ignored = ignored_untracked()
    ALLOW_IGNORED_PREFIXES = (
        "frontend/dist/",
        "frontend/dist-server/",
        # 2026-12-14：`backend/.env` 在 .gitignore 里但有刻意进包（见 derive_env_text）。
        # 用精确路径而不是前缀 —— 别把 backend/.env.bak 之类的一起放行。
        "backend/.env",
        # 演示库与 storage 是刻意入库的（.gitignore 里有 ! 例外），不会出现在这个集合里；
        # 万一出现也不该拦 —— 它们是交付必需项，由 MUST_HAVE 保证。
        "data/",
        "backend/storage/",
    )
    # 单个文件用 == 判，目录用 startswith —— 混用 startswith 会把
    # `backend/.env.bak`、`backend/.env.local` 这类一起放行。
    ALLOW_IGNORED_FILES = {"backend/.env"}
    junk = [
        p for p in sorted(ignored & picked_set)
        if p not in ALLOW_IGNORED_FILES and not p.startswith(ALLOW_IGNORED_PREFIXES)
    ]
    print(f"  {'✓ 0 项' if not junk else '✗ ' + str(len(junk)) + ' 项'}")
    for j in junk[:8]:
        print("    ", j)

    print("\n子路径产物时效性：")
    dist_ok = check_dist_server()

    if missing or bad or junk or not dist_ok:
        print("\n✗ 检查未通过，中止。")
        return 1

    if dry:
        print("\n[dry-run] 未生成 zip。")
        return 0

    OUT_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%m%d-%H%M")
    out = OUT_DIR / f"科研辅助agent_交付_{stamp}.zip"

    # 只清理本脚本以前生成的包（靠 "交付_" 前缀识别）。
    # 绝不清 _交付 里的其他文件 —— 11-14 13:41 因为无条件 glob('*.zip')
    # 删过一个来源不明的 zip，无法恢复。
    for old in OUT_DIR.glob("*交付_*.zip"):
        if old != out:
            old.unlink()
            print(f"  清理旧包：{old.name}")

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in files:
            if rel.as_posix() == "backend/.env":
                # 派生版：换 SECRET_KEY、关 MCP（理由见 derive_env_text）
                zf.writestr(rel.as_posix(), derive_env_text(ROOT / rel))
            else:
                zf.write(ROOT / rel, rel.as_posix())

    size_mb = out.stat().st_size / 1048576
    print(f"\n✓ 已生成：{out.name}")
    print(f"  {size_mb:.1f} MB / {len(files)} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
