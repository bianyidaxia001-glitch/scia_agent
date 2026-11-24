# AGENTS.md — 接手这个项目先读这份

> **用途**：任何人（或任何 AI）第一次接触这个仓库，读完这一份就能直接干活。
> **更新规则**：有实质改动（新功能 / 新坑 / 新约束）就改这里，不要只写在对话里。
> **最后更新**：2026-11-24 21:30（目录全面清理）
> **更新依据**：所有数字均为 2026-11-24 在仓库内实测（`find` / `git ls-files` / `pytest --collect-only` / `vitest run` / 直连 SQLite 只读查询），不是估算。

---

## 0. 30 秒上手

```bash
cd C:/Users/Huajixia-Li/Desktop/IMUFE_SR_Agent
./start-demo.bat          # 或 powershell -File start-demo.ps1
# 打开 http://127.0.0.1:8000
# 管理员 admin@imut.edu.cn / Scia2026demo
```

**Python 解释器只有一个能用**（系统 `python` 缺依赖）：

```
D:\WEIA\venvs\scia-backend\Scripts\python.exe
```

**三个命令能跑的就别问**：

```bash
# 后端测试（约 1386 条）
cd backend && D:/WEIA/venvs/scia-backend/Scripts/python.exe -m pytest -q

# 前端：类型 + 单测 + 构建
cd frontend && npm run type-check && npm run test && npm run build
```

**全量检查一键跑**：根目录 `check-all.bat`（后端测试 + 前端 type-check + 单测 + build）。

---

## 1. 这是什么

**科研辅助 Agent 系统**（内部代号 SCIA）。给研究生用的科研全流程工具：
找文献 → 读文献 → 提炼方向 → 做实验比对 → 写论文 → 投稿 → 出汇报 PPT。

| 层 | 技术 |
|---|---|
| 后端 | FastAPI + SQLAlchemy 2.0 + Alembic，Python 3.13 |
| 前端 | Vue 3.5 + TypeScript + Element Plus 2.9 + Pinia + Vite 6 |
| 数据库 | SQLite（演示）/ PostgreSQL + pgvector（生产） |
| LLM | DeepSeek / 千问（OpenAI 兼容协议） |

**规模（2026-11-24 实测）**

| 项 | 数量 |
|---|---|
| 后端 `app/` Python 文件 | 202 |
| Alembic 迁移 | 21（最新 `0021_research_projects`） |
| 后端测试 | **1386 用例 / 83 文件** |
| 后端 API 路由模块 | 26（`app/api/v1/`） |
| 前端 `src/` 文件（ts/vue/css） | 141 |
| 页面 `views/*.vue` | 26 + `views/admin/` 3 = 29 |
| 组件 `components/*.vue` | 17 |
| 前端测试 | **486 用例 / 33 文件** |
| 前端路由 | 31 条 |

**菜单结构**（`DefaultLayout.vue` 的三个数组，改菜单只改这里）

| 组 | 数量 | 内容 |
|---|---|---|
| `MENU_ORDER`（我的科研） | 12 | 工作台 / 联网检索 / 科研选题 / 文献库 / 知识库 / 文献辅助处理 / 科研 IDR / 知识图谱 / 实验对比 / 论文撰写 / 投稿监测 / 成果展示 |
| `EXTRA_MENU_ORDER`（扩展工具，**默认折叠**） | 5 | 科研绘图与图谱 / 知识库问答 / 配图理解 / 大模型对比 / 多智能体协作 |
| `ADMIN_MENU_ORDER`（管理端） | 3 | 会员审核 / 导师工作台 / 审计日志 |

角色可见：**admin 20 / mentor 18 / member 17**（`/admin/users`、`/admin/audit-logs` 仅 admin；`/admin/mentor` admin+mentor）。

**不进菜单、只能手输 URL 的 4 个老页面**：`/briefs`、`/reviews`、`/feedback`、`/domain`。
路由保留、后端可用，但**不要给它们补样式、不纳入回归、汇报时不主动提** —— 学长已把 RAG 与多智能体往后放，方向可能变。

---

## 2. 现在在做什么

**主线是 UI/门面，不是功能**。学长原话：

> 「展示就主要看 UI，不看功能」「模型就这样就行，不用接进去」。

完整需求见 `个人材料/11.13会议纪要_第二阶段需求.md`；UI 逐项方案见 `_工作区/_计划表_UI优化_1123.md`（22 项 + 1 激进改版，按 P0→P5 分批）。

### 进度（2026-11-24）

| 批次 | 内容 | 状态 |
|---|---|---|
| **P0**（7 项 / 7.4h） | 草稿默认选中、三端 CTA、共管可见范围、数字等宽、KPI 入场、实验页按钮、侧栏首帧溢出 | ✅ 全部完成 |
| **P1**（4 项 / 12h） | A/B 分档、IDR 行数、IDR 底栏合并、文献库收列锁行高 | ✅ 全部完成 |
| **P2**（5 项 / 17h） | 颜色收敛、字号 5 档、圆角 3 档、控件统一、栏宽间距 | 🚧 进行中：P2-⑫ 只做了「两个蓝统一」19 处，剩 339 处 |
| **P3**（7 项 / 17.5h） | 空态、撤销、焦点、CTA 锚定、术语表、技术文案、角色表达 | 未开始 |
| **P4**（2 项 / 1.5h） | 检索命中数据可达、敏感端点角色校验 | 未开始 |
| **P5**（1 项 / 24h） | 七步流程时间轴（激进改版） | 未开始 |

对应的 git 提交：`21430ed`（P0-⑦）、`eb7ff63`（P0①-⑥ + P1-⑧）、`9a46aa2`（P1⑨-⑪）、`e2bd609`（文档）。

### 明确不做

- **模型微调**。老板理由：「学校业务上不可能一个专业调一次」。替代方向是跨专业通用垂类。
- 管理端科研组默认折叠、两组互斥手风琴、砍菜单（用户已定「只修 bug，不动菜单结构」）。
- 答辩 / 录屏 / 评委 / 演示相关文档（用户明确：项目不需要）。表述统一用「使用 / 打开 / 查看」。

**参考产品**：翻译对标**小绿鲸**、图谱对标 **Obsidian**、智能体对标 **Cherry Studio**。

---

## 3. 环境硬约束

| 项 | 值 | 说明 |
|---|---|---|
| Python | `D:\WEIA\venvs\scia-backend\Scripts\python.exe` | 系统 `python` 缺依赖 |
| 数据库 | `data/scia_demo.sqlite3` | **仓库根目录**，不是 `backend/data/` |
| 端口 | 8000 | 后端托管 `frontend/dist`，单端口访问 |
| storage 根 | `backend/storage/` | key 形如 `documents/{owner_id}/{uuid}.pdf` |
| token 键名 | `scia_access_token` | localStorage，不是 `scia_token` |
| 鉴权方式 | Bearer token | **不是 cookie** |

### 三个必须记住的连锁反应

**① 后端改代码 → 必须重启**，不重启不生效。
判断新旧：新路由返回业务错误码（如 `TOKEN_INVALID`），旧进程返回 `{"code":"HTTP_404"}`。

**② 前端改代码 → 必须 `npm run build` 重建 `frontend/dist`。**
后端托管的是 dist。不重建时：`npm run dev`（5173）一切正常，`http://127.0.0.1:8000`（真实入口）看到的是旧版。**验收必须在 8000 端口也跑一遍。**

**③ 鉴权文件不能用 `<embed src>` / `<iframe src>`。**
带不上 Authorization 头。必须：

```js
axios({ responseType: 'blob' }) → URL.createObjectURL(blob) → iframe.src
// 卸载时 revokeObjectURL
```

**不要用 `?token=` 查询参数** —— 会留在浏览器历史和访问日志里。

### 工具层的四个坑（本机特有）

| 现象 | 原因 / 做法 |
|---|---|
| PowerShell 工具调用**无输出返回** | 改用 Bash + curl |
| `Path.unlink()` / `shutil.rmtree()` 报 `SAFE_DELETE_BULK_CONFIRM_REQUIRED`；`vite build` 报 EPERM | 命令前加 `CODEBUDDY_SAFE_DELETE_ENABLED=0`，只对那一条生效。`dangerouslyDisableSandbox` 绕不过（拦截来自启动时的 `sitecustomize.py`） |
| Git Bash 把 `--base=/scia/` 当路径转换，产物引用全错（构建不报错，部署白屏） | 走 `npm run build:server`（package.json 里的引号能防转换），或先 `export MSYS_NO_PATHCONV=1` |
| httpx 报 `WinError 10061`，curl 能通 | 本机配了 `http://127.0.0.1:7890` 代理，httpx 会读它。用 `httpx.Client(trust_env=False)`，别改代理配置 |

**`_shot_tab.py` 会在跑探针之前注入 `*{animation:none!important}`**。量动画时先删掉那个 style 标签，否则 `getAnimations()` 恒为空。

---

## 4. 目录地图

```
IMUFE_SR_Agent/
├── backend/
│   ├── app/api/v1/        26 个路由模块（library / qa / experiments / papers / ideas / mentor / vision ...）
│   ├── app/services/      业务逻辑（library / rag / qa / extract / experiment_compare / ...）
│   ├── app/models/        SQLAlchemy 模型
│   ├── app/schemas/       Pydantic 请求/响应
│   ├── app/core/          config / security / logging
│   ├── app/main.py        入口 + 前端托管 + 中间件
│   ├── alembic/versions/  21 个迁移（最新 0021 research_projects）
│   ├── scripts/           运维与种子数据（preflight / seed_* / create_admin / backfill_fulltext_epmc ...）
│   ├── tests/             1386 条 pytest / 83 文件
│   ├── storage/           PDF 与提取出的图
│   └── .env               实际配置（**含真实 LLM Key，不要外传**）
├── frontend/
│   ├── src/views/         26 个页面 + admin/ 3 个
│   ├── src/components/    17 个组件（DocProcessPanel / GraphPanel / FlowNext / PlanCard ...）
│   ├── src/api/           各模块接口封装
│   ├── src/constants/     labels.ts（状态标签映射 + resolveDocumentScope）
│   ├── src/styles/main.css  全局样式与设计 token（**共享文件**）
│   ├── src/layouts/DefaultLayout.vue  侧边栏与菜单（**共享文件**）
│   ├── dist/              构建产物，后端托管的就是这里
│   ├── node_modules/      约 264 MB（保留，别删）
│   └── tests/             486 条 vitest / 33 文件
├── data/scia_demo.sqlite3 演示库（198 篇文献 / 892 分块 / 186 实体 / 439 关系 / 8 IDR / 2 方向 / 5 实验 / 8 用户）**已入库**
├── docs/                  13 份长期文档（见第 8 节）
├── 个人材料/              非项目代码（**已 gitignore**）：会议纪要、录音转译、简历、`最初版本.zip`（38.6 MB 基线，**不要删**）
├── _工作区/               内部工作文件，不进交付包（2026-11-24 已精简到 801 KB）
├── .env.example           部署用通用模板
├── backend/.env.example   start-demo 自动生成 .env 用（指向演示库）
└── start-demo.ps1/.bat    一键启动
```

**`_工作区/` 下的打包脚本必须在 `_工作区/` 里运行**：它们的 `ROOT = Path(__file__).resolve().parent.parent` 按「自己在上层子目录里」算，挪回根目录会变成上跳到 `Desktop/`，打出来的包一个文件都没有。

**改代码去哪找**

| 要改什么 | 去哪 |
|---|---|
| 菜单 / 侧栏 / 角色可见性 | `layouts/DefaultLayout.vue` |
| 全局颜色 / 圆角 / 字号 / 表格行高 | `styles/main.css` |
| 状态、角色、可见范围的中文文案 | `constants/labels.ts` |
| 路由与 RBAC 守卫 | `router/index.ts` |
| 接口封装 | `api/*.ts` |
| 后端路由 | `app/api/v1/*.py`（`APIRouter(prefix=...)` 自带前缀，挂载处**不要再传 prefix**） |

---

## 5. 坑清单（按复发概率排序）

### 5.1 前端改完不 build → 你看的是旧版

`npm run dev`（5173）正常、`127.0.0.1:8000` 是旧版，这个差异极难察觉。**每次验收都在 8000 上跑。**

### 5.2 CSS 写到 `</style>` 之外，整块静默失效

用 `cat >> xxx.vue` 追加样式，正好落在 `</style>` 之后。`vite build` 通过、`vue-tsc` 通过、规则完全不生效。
**改 `.vue` 样式一律用编辑工具定位到 `<style>` 块内。**

### 5.3 用 `window.innerHeight` 决定「渲染多少条」不能在模块顶层算

`reactive({ page_size: innerHeight > 860 ? 5 : 3 })` 求值时视口还没布局完，读到默认窗口尺寸 → 大屏也判成矮屏。
而这个 bug **看起来像修好了**（少渲染两行，溢出当然归零）。
正解：初始给大屏值，`rAF` + `resize` 各校正一次。**验证要看实际请求参数**：`performance.getEntriesByType('resource')` 里的 `page_size`。

### 5.4 ECharts 的三个静默失败

- **`setOption(option, true)` 的 notMerge 不够**。坐标系结构剧变（category→value 轴、bar→scatter）会保留旧 grid，画布完全不变。正解 `chart.clear()` 再 setOption。
- **`axis.show: false` 会连 splitLine 一起关**（总开关）。要留网格就 `show: true` + 单独关 axisLine / axisTick / axisLabel。
- **「value x 轴 + category y 轴」画不出逐点误差线**。三种写法全部静默不画。改用「点 + 数值标签」。
- **初始化前必须断言容器有尺寸**：`clientWidth === 0` 时 `init` 会抛 `Cannot read properties of null (reading '0')`，且会把 `ready=true` 与事件绑定一起中断（表现为「图能看、hover 有 tooltip，但点击毫无反应且控制台不报错）」。
- **事件绑定不要用 `watch(ready)`**：用 `useECharts(ref, option, onReady)`，回调在 setOption 之后同步触发。
- **判断图有没有重绘：数 canvas 深色像素**，别靠截图。

### 5.5 `include_router` 的 prefix 不能加两次

新路由模块 `APIRouter(prefix="/x")` 时，挂载处再传 `prefix="/x"` 就变成 `/x/x/...`。
查真实路径用 `app.openapi()['paths']`，别用 `app.routes`（嵌套路由统计不全）。

### 5.6 新增模块写了 `logger.xxx` 却忘了定义 `logger`

必须先确认 `logger = logging.getLogger(__name__)` 存在。已踩两次（`extract.py`、`translate.py`）：日志调用写在极少走到的分支里，平时不报错，一旦走到就 `NameError` 把整个请求打成 500。

### 5.7 断言写法：`sa.Uuid` 在 SQLite 存无连字符 hex

原生 SQL 传 `str(uuid)`（带连字符）永远查不到 → `COUNT(*)=0` 恒成立 → **断言静默失效（假通过）**。
正确：`db.expunge(obj)` 后 `db.get(Model, id) is None`；或原生 SQL 用 `uuid.hex`。**变异验证前先确认断言能失败。**

### 5.8 布局：整页不出滚动条的三条硬规矩

- **页面根容器不要再写 `padding`**：`.layout__main` 已统一给 24px，再写一层就是 48px（踩过两次）。
- **嵌在 layout 里的页面不要用 `calc(100vh - N)`** 算高度：用 `height: 100%` 继承父容器。顶栏实为 **64px**（不是注释里的 60），可用高度 `900-64-48=788`。
- **判「溢出」不能看 `scrollHeight - clientHeight`**：窄屏单列本来就比视口高。正确判据是滚到底后**末元素 `getBoundingClientRect().bottom <= clientHeight`**。

### 5.9 `el-table` 在 flex 父级里不会内部滚动

父容器给了 `min-height: 0` 后，表格 `body-wrapper` 的 `scrollHeight` 恒等于 `clientHeight`，行直接画到容器外（末行被分页条压住）。要内部滚必须给 el-table 传确定的 `height`。**当前做法是减少每页条数绕过。**

### 5.10 `tr` 的 `height` 在 table 布局里只是建议值

`.el-table__row { height: 72px }` 实测仍是 56/67 两档。必须压到 `td.el-table__cell`（td 的 height 是最小值）配合 `.cell { max-height }` 才钉得死。

### 5.11 `line-clamp` 的「视觉裁掉」不等于「没有溢出」

`-webkit-line-clamp` 裁掉两行后，元素的 `scrollHeight` 仍是两行高。按「内层容器纵向溢出 = 0」的口径会永远挂在清单上。
要清零就用 `text-overflow: ellipsis` + `white-space: nowrap`（单行），它的 scrollHeight 等于行高。

### 5.12 沙箱 safe-delete

`rm -rf` 会被垫片转到回收站，遇中文/大文件 `trash-failed` 直接失败，且同批已处理的不回滚。
删目录用 `CODEBUDDY_SAFE_DELETE_ENABLED=0 python -c "shutil.rmtree(...)"`。
`Path.unlink()` 是**永久删除**，不进回收站 —— 清理旧产物必须按前缀/白名单限定，绝不要 `glob('*.zip')` 全删。

### 5.13 git 网络：三种症状，排错顺序不能反

| 症状 | 根因 |
|---|---|
| `Failed to connect ...` 2 秒内报错 | 代理没开（本机 `http://127.0.0.1:7890`） |
| 无输出，挂到 timeout | `CredentialHelperSelector` 弹窗在等点击 |
| 无输出，挂很久 | GCM 授权窗口弹不出来 |

**退出码陷阱**：`git fetch ... | tail -5; echo $?` 拿的是 `tail` 的码。要真实码：`git fetch ...; RC=$?`，中间不接管道。
**`git push` 在 agent 环境可能被 SIGTERM 掐断**，用后台任务跑；失败就让用户在自己终端执行。

### 5.14 中文检索为 0（已修，但别改回去）

检索走的是分块向量 + 关键词混合，改检索参数前先跑 `backend/scripts/bench_retrieval.py` 看基线。

---

## 6. 改完必须做的验收

| 改了什么 | 必须跑 |
|---|---|
| 任意前端代码 | `npm run type-check` + `npm run test` + `npm run build`，再在 **8000** 端口看一眼 |
| 任意后端代码 | 重启服务 + `cd backend && pytest -q`（基线 1386，只能涨不能掉） |
| UI / 布局 / 样式 | 上面 + **两档分辨率**（1440×900 与 1280×800）DOM 探针，必要时截图人工核对 |
| 菜单 / 路由 / RBAC | 三个角色各登录一次，数可见菜单项时**必须过滤 `offsetParent !== null`**（admin 走 `v-show`，隐藏项仍在 DOM 里） |
| 数据库相关 | 只读查库用 `file:...?mode=ro`；写入前确认不是在改演示数据 |
| 打包 / 交付 | `_工作区/_打包给老板.py` 自带三检（MUST_HAVE / FORBIDDEN / dist-server 新鲜度） |

**测试基线**：pytest **1386**、vitest **486**。掉了说明测试被误删。

**跑测试拿不到汇总行时**：别接 `| tail`（会吞掉退出码与汇总），落盘再 grep。pytest 退出时可能撞沙箱垫片报 `SystemExit: 1`，命令前加 `CODEBUDDY_SAFE_DELETE_ENABLED=0`。

**验收的取证顺序**：截图只能发现线索，**定论必须用 DOM 探针**。数字分四类记：A 实测 / B 估算 / C 决策 / D 待测，**D 类不得写进代码注释**。

---

## 7. 不要做的事

- **不要删 `frontend/node_modules`**（264 MB，天天要 build 和跑测试）。
- **不要删 `个人材料/最初版本.zip`**（38.6 MB，学长给的基线，改动的唯一对照物）。
- **不要 `git add -A`**：仓库里有 198 篇文献的演示库和 38 MB 原始包，先 `git status` 看，再逐个 `git add <文件>`。
- **不要 `git add -f` 提交 `个人材料/`**（整个目录已 gitignore）。
- **不要给 4 个老页面（`/briefs` `/reviews` `/feedback` `/domain`）补样式或纳入回归**。
- **不要写答辩 / 录屏 / 演示脚本类文档**。
- **不要新增第二主色**。主色只有 `--scia-primary: #2563eb`。
- **不要把「加提示」当成「取消强制展开」的替代方案**（P0-⑦ 的教训：结构问题要用结构解决）。
- **不要实现互斥 / 归一化 computed**（侧栏两组菜单）：在「科研组默认展开」的前提下会让扩展工具永久点不开。

---

## 8. 文档索引

`docs/` 13 份长期文档，按需看：

| 文档 | 什么时候看 |
|---|---|
| `architecture.md` | 想理解分层与数据流 |
| `api.md` | 查接口路径与参数 |
| `启动与运维手册.md` / `运维手册.md` / `deploy.md` / `部署清单.md` | 部署、排障、备份恢复 |
| `走查手册.md` | 手工验收路线 |
| `acceptance-matrix.md` | 需求 → 实现对照 |
| `已知限制.md` | **先看这份再判断"是不是 bug"** |
| `交接说明.md` | 组内交接 |
| `抽取准确率校验.md` | 怀疑抽取结果不准时 |
| `risk-register.md` | 查已知风险项与应对 |
| `老页面交接说明_QA与多智能体.md` | 只有要动 `/qa` `/agents` 时看 |

**根目录**：`交付说明.md`（交付物清单）、`服务器部署指南.md`、`docker-compose.yml`、`deploy_nginx.conf` / `deploy_server.sh`。

**`_工作区/`**（2026-11-24 清理后只剩 31 项 / 801 KB）

| 类别 | 内容 |
|---|---|
| 计划（3 个 md） | `_计划表_UI优化_1123.md`（UI 逐项方案，**唯一权威**）、`_UI基线测量_1123.md`、`_计划表_1123_主动推进.md`（**用户要求保留、暂停中，不要删改**） |
| 打包（4 个 py） | `_打包给老板.py`（白名单三检）、`_打包给组员.py`、`_打包交付.py`、`_验证交付包.py` |
| 截图设施（2 个 py） | `_shot.py`（CDP 封装）、`_shot_tab.py`（带登录与页签切换） |
| 验收探针（9 个） | 见第 23.5 节 |
| 其他 | `_a11y.py`、`_click_test.py`、`_keyboard_test.py`、`_配千问.py`、`_配本地千问.py`、`_overflow_baseline.json`、`_title_baseline.json`、`_样例_组会PPT.pptx`、`_样例_大纲PPT_组员AT8.pptx` |

**清理约定（2026-11-24 立）**：调试截图、一次性探针、当天的日志不进 `_工作区` 长期存放 ——
结论写进本文档，原件用完即删。历史报告与旧计划表不再保留（`git log` 里查得到）。
`_shots_*/` 与 `_删除备份_*.json` 已在 `.gitignore`，`_backups/`、`_交付/` 也已整目录删除。

---

## 9. 数据与账号

**演示库 `data/scia_demo.sqlite3`**（2026-11-24 实测）

| 项 | 数量 |
|---|---|
| 文献 | 198（金融 107 / 材料 91） |
| 分块 | 892 |
| 图谱实体 / 关系 | 186 / 439 |
| 科研 IDR | 8 |
| 研究方向 | 2 |
| 实验记录 | 5 |
| 用户 | 8 |

**账号**

| 角色 | 账号 | 密码 |
|---|---|---|
| 管理员 | `admin@imut.edu.cn` | `Scia2026demo` |
| 会员 | `member-a@imut.edu.cn` | `Scia-A-2026` |
| 会员 | `member-b@imut.edu.cn` | `Scia-B-2026` |
| 导师 | `mentor@imut.edu.cn` | `Scia2026demo` |

**演示数据的两个事实**

- **198 篇里 197 篇属于 member-a**，member-b 只有 1 篇自己的 + 84 篇 member-a 共享的 team 文献。测「他人共享」必须用 member-b 视角，member-a 视角下不存在这类数据。
- **`process_parameters` 不能用来判断「有没有数值」**：216 条里 0 条带数值区间，真正工艺数值在 `document_chunks` 里实时抽取。

**只读查库**：

```python
sqlite3.connect('file:data/scia_demo.sqlite3?mode=ro', uri=True)
```

**数据库会因登录而变**：每次登录写 `audit_logs` 与 `last_login_at`，`git status` 会显示 `M data/scia_demo.sqlite3`。业务表没变就别提交；`个人材料/_推送代码.bat` 会检查 8000 端口，没跑时自动 `git checkout` 还原。

---

## 10. UI 口径（改界面前必读）

### 10.1 A/B 分档：哪些页面允许滚动

| 档 | 页面 | 规则 |
|---|---|---|
| **A（允许页内滚动）** | 文献辅助处理、知识库、**选题** | 用 `.is-scrollable`：`flex:1 + min-height:0 + overflow-y:auto + padding-bottom:24 + 底部 12px 渐隐` |
| **B（不许滚动）** | 首页、科研 IDR、实验对比、多智能体、联网检索 | 用「每页条数 + 翻页」代替滚动；验收要求 `main` 与**所有内层容器**纵向溢出都为 0 |

判 A 还是 B **不看页面名字，看内容形态**：读长文 / 需要纵向对比 → A；列表 / 卡片 → B。
选题页原列在 B，实测列表容器只有 194px、方案卡 322px × 3 张，压进一屏就得牺牲「3 个方案对比」，已改判 A。

### 10.2 每页条数（都实测过，改之前先量容器高度）

| 页面 | ≥861 高 | ≤860 高 | 备注 |
|---|---|---|---|
| 科研 IDR | 5 | 3 | 1280 下 4 行溢 11px |
| 实验对比（左栏记录） | 4 | 3 | 翻页器并进卡片头 |
| 联网检索（关键词组） | 4 | 3 | |
| 文献库 | 5 | 5 | 行高 72/56，表格可视高 442 |

### 10.3 行高与字号

- 表格行高：文献库 **72（≥1360）/ 56（<1360）**，按列宽断点锁死不按标题行数（按行数会出三档，翻页时整张表跳动）。
- 数字等宽：只加在 `.stat-card__value`、`.el-table .cell`、`.el-pagination`、`[class*="__time"]`、`[class*="__count"]`、`.trace-item__meta`。**不要全局 `*`**。
- 页面根容器**不要再写 `padding`**，`.layout__main` 已经给了 24px。

### 10.4 侧栏扩展工具

- localStorage 按角色分键：`scia_extra_menu_open:${role}`，**不迁移旧 key**（旧值只代表"上次那个角色点开过"）。
- **进扩展组页面不自动展开**（`extraExpanded` 只由用户选择决定）。位置感由折叠行的 `data-current` + 「· 当前页名」承担。
- 代价：admin 主动展开仍溢 197px，这是用户的选择，不算 bug。

### 10.5 三端差异

| | 学生 | 导师 | 管理 |
|---|---|---|---|
| 可见菜单 | 17 | 18 | 20 |
| 首页 KPI | 文献 / IDR / 图谱 | 学生数 / 学生文献 / 学生选题 | 待审核 / 已通过 / 审计 |
| 科研流程进度卡 | ✅ | ❌ | ❌ |
| 后端服务状态卡 | ❌ | ❌ | ✅ |
| 首页主 CTA | 走主流程 | 查看学生进展 | 审核待处理（N） |

---

## 11. 已知限制（不是 bug，别当缺陷修）

- **4 个老页面无菜单入口**，只能手输 URL。见第 1 节。
- **`el-table` 不会在 flex 父级里内部滚动**（5.9），所以列表页靠"减条数"而不是"表格内滚"。
- **文献库 197 篇 = 40 页**（每页 5 条 + 行高 72 的直接代价）。要减少页数得先降行高或改布局。
- **侧栏主动展开仍溢出**（10.4）。
- **选题页 1280 下方案列表可视高只有 167px**，能滚但只能看到半张卡。
- **联网检索 1280 下命中结果空态溢 24px**（`el-table__empty-block` 比容器高），有数据时需复测。
- **P2-⑫ 只做了两个蓝统一**（19 处），硬编码颜色还剩 339 处。

---

## 12. 写给 AI 的工作方式

1. **先量再改**。计划表/注释里的数字经常是错的（本轮有 6 条被实测推翻，见 git log）。所有判断以探针为准。
2. **截图只能发现线索，定论用 DOM 探针**。像素数、`getBoundingClientRect()`、`computed style` 才是证据。
3. **一次会话做一个批次**。P0（7.4h）+ P1（12h）已经塞满一轮；P2（17h）单独一轮，从"扫描现状建 token 表"开始。
4. **改完立刻验证，别攒**。颜色、间距、行高这类回归攒到最后根本分不清哪次改坏的。
5. **共享文件改动单独 commit**：`DefaultLayout.vue`、`main.css`、`router/index.ts`、`constants/labels.ts`。
6. **不确定的事说不知道**，不要为了"看起来完整"编数字。

---

## 13. 变更记录

| 日期 | 内容 | commit |
|---|---|---|
| 2026-11-22 | 文献库按研究方向分区 / 包体积优化与大文件拆分 / 抽取器修复 / 提示词配置化 / 第二个 MCP / 无障碍 | 见 `git log --before=2026-11-23` |
| 2026-11-22 | 功能测试 5 个问题全部修复（`project_id` 缺失、方向可见性、跨用户指纹判重、IDR 删除、PDF 标题误抽） | `d45ddd2` |
| 2026-11-23 | UI 优化计划表定稿（22 项 + 1 激进 / 6 批） | `87b3502` |
| 2026-11-24 | **P0 七项**（草稿选中 / 三端 CTA / 共管可见范围 / 数字等宽 / KPI 入场 / 实验页按钮 / 侧栏首帧） | `21430ed` + `eb7ff63` |
| 2026-11-24 | **P1-⑧ A/B 分档**：B 档 5 路由内层溢出归零，A 档 3 页可滚 | `eb7ff63` |
| 2026-11-24 | **P1 ⑨⑩⑪**：IDR 5/3 条、底栏 92→52px、文献库行高 72/56 单档 | `9a46aa2` |
| 2026-11-24 | 本文档按仓库现状重写（1674 → 459 行） | `ed59380` |
| 2026-11-24 | P2-⑫ 第一步：两档蓝统一（19 处） | `a4db95a` |
| 2026-11-24 | **目录全面清理**：截图 189 张、旧文档 30 个、一次性脚本 39 个、`_backups`(56 MB)、`_交付`(22 MB) 全部删除；`_工作区` 34 MB → 801 KB | 见本次提交 |

历史详细记录（第 13-23 节的旧内容）已按主题并入第 5 / 10 / 11 节，不再按日期堆叠。
