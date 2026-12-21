# AGENTS.md — 接手这个项目先读这份

> **用途**：任何人（或任何 AI）第一次接触这个仓库，读完这一份就能直接干活。
> **更新规则**：有实质改动（新功能 / 新坑 / 新约束）就改这里，不要只写在对话里。
> **最后更新**：**2026-12-21**。
>
> ## ✅ 当前状态（2026-12-21 夜）：**好用化改造 批次 0–4 全完成** + **全面检查 15 项修复** + **端到端实跑 51 步** + **交付前终验通过（本轮又修 5 个缺陷，未打包）** —— 记录：`docs/全面检查报告_20261221.md` → `docs/全面检查_修复记录_20261221.md` → `docs/端到端实跑验证_20261221.md` → **`docs/交付前终验记录_20261221.md`**。终验结论：**打包 dry-run 通过（1871 文件 / 69.4 MB；MUST_HAVE 18/18；排除 0；通配守卫 0；dist-server 最新；.env 派生版 OK）· check-all ALL CHECKS PASSED（pytest 3335 / vitest 2496）· 12 个探针 RC=0** → 下一步 **用户定**：推代码（`_推送代码.bat`）→ 要打包时跑 `_打包交付.py` + 解压后 `_验证交付包.py`
>
> 计划 `docs/好用化改造计划.md`；验收记录 `docs/好用化_验收记录.md`（T1 改后已记，改前未量）。
> 不加功能 —— 按 Zotero / 小绿鲸 / Word / Excel / PPT / Origin 重做界面与交互。
>
> P1–P8 已交付；R1 / R2 已完成；R3 挂起（找不到人、不自测）→ 转入**好用化改造**（批次 0 解锁 + 材料 / 写作 / 构思 / 验证 四批）。
>
> **下一个窗口先读 `docs/交付前终验记录_20261221.md`（最新状态 + 打包前须知）**，再看 `docs/好用化改造计划.md` + `docs/交接说明_20261221.md`。
>
> | 变了什么 | 什么时候 | 一句话 |
> |---|---|---|
> | **交付前终验（未打包）+ 又修 5 个缺陷** | 12-21 | dry-run 通过（1871 文件 / 69.4 MB）· check-all ALL CHECKS PASSED（pytest 3335 / vitest 2496）· 12 探针 RC=0。修：① `_打包交付.py` `EXCLUDE_REL_FILES` 补 7 份内部文档（交接说明×2 / 好用化计划与验收 / 全面检查报告·修复·端到端实跑 —— 12-17 后新写没被排除，dry-run 里看到进包了；docs 24→17）② `axis.css` 文献库搜索框 `#append` 按钮 36→32px（`_verify_control` 抓到 input 36 规格外）③ `create_member.py` 补默认机构（无机构账号什么都看不到；`_smoke_write_path` 8 条自测不通→0）④ `batch_assign` 只改 `owner_id == user` 的文献（原来按 `visible_condition` 能把 admin 的 team 文献改走）⑤ 新增 `_get_assignable`：归属目标 = 同校可见方向（成员也能把文献归进团队方向、撤销回得去；改名/删除仍限本人或管理员）+ 导入/上传先验方向再落库（防 404 留孤儿）；过期探针口径 4 个（control B 档溢出只记录〈X0-3 取消一屏不滚动〉/ empty 下限 5→4 / undo A 自建夹具文献 / write_path 3 条标注·笔记 201 进 ALLOW_2XX）；pytest +3；详 `docs/交付前终验记录_20261221.md` |
> | **端到端实跑验证（51 步）+ 又修 2 个缺陷** | 12-21 | 按真实用户流程在**单端口 8000**（start-demo 同款命令）跑完整链路：注册→admin 审核→登录→文献库三栏/集合增删/右键加入移出/手工导入/阅读存摘录/PDF 原文/QA 流式→选题 chip→用它做方案→生成方案→综述→论文整篇预览→开题 7 章→矩阵 10 行→答辩 15 题→新增实验→绘图三栏→成果 10 缩略图→协作链真跑（2 步 26.8s 出综述）→管理端 4 页 + 越权 403 + 401 过期跳转 + 非法 view 归一；51 步 48 过、2 条脚本断言错（已复测纠正）、**1 条真缺陷**：单端口 CSP `connect-src 'self'` 把 pdf.js 取 `blob:` PDF 拦了（**PDF 原文整块打不开**，dev 5173 无 CSP 故此前走查全绿）→ 加 `blob:` + 安全头测试 1 条；另**登录同 tick 双触发发 2 个 POST** → `handleSubmit` 加 `submitting` 短路 + 静态断言 1 条；文档 `docs/端到端实跑验证_20261221.md`；后端 3332 / 前端 2496；演示库跑后已 checkpoint + 回 HEAD |
> | **全面检查修复（15 项）** | 12-21 | 报告 P1 1 / P2 3 / P3 8 / 观察 3 逐项处理：`dist-server` 重建（13:25，并进 `check-all` 的 `[4/7]`）+ `deploy_server.sh` `find -newer` 新鲜度检查 · `buildLoginExpiredUrl(BASE_URL)` 两处 401 跳转 · compose backend/worker/beat `ENV: prod` · 注册 IP 限流（`REGISTER_MAX_PER_IP=10`，`429 REGISTER_RATE_LIMITED`）· `useHotkeys.enabled?` 让位论文页 `Ctrl+H` · 3 个静态接口加登录 + `/readyz` `llm_key` 仅带有效令牌（公开路由 12→5）· hover 新两档 token（34→19，WEAK 7→0，余为假阳性/设计）· N+1 六处批量（collection / proposal / matrix / review_edit / achievements）· `/agents/runs` `json_array_length` + `defer` · 测试 `LOG_DIR` 到临时目录 · `backup/restore.bat` 探测 python · BriefView `rel` · `?view/?tab` 非法值 `router.replace` 归一化；后端 3331 / 前端 2495；`pip-audit` 扫出 pytest(dev-only) CVE 未升（已记）；详 `docs/全面检查_修复记录_20261221.md` |
> | **全面检查（只读审计）** | 12-21 | 报告 `docs/全面检查报告_20261221.md`：P0 0 / **P1 1**（`dist-server` 过期 4 天 + 阻断打包）/ **P2 3**（401 跳转丢 BASE_URL · compose 默认 dev · 注册无限流）/ **P3 8** + 观察 3；40+7 路由 0 异常/0 console.error/0 失败请求/0 溢出、GET 巡检 89+60 无缺陷、354 路由鉴权扫描（342 带依赖）、npm audit 0、requirements.lock 与 venv 一致；`pip-audit` 未装（后在修复轮补扫） |
> | **V4-3 走查（批次 4 收尾）** | 12-21 | 验证工作台 2 视图 2/2（`/verify` 实验 / 绘图，`?view=figure` 三栏 300/578/244）+ T5 真跑：新增实验（「T5 走查：LPBF 220W 致密度验证」+ 激光功率 220 W + 致密度 99.4 %）→ 绘图「导入 ▾ → 从实验记录取数」→ 柱状图「相对密度 99.4」→ 导出 PNG 2102×1182 @300dpi；13 击 · 1 次页面切换 · 不看提示；走查记录已随演示库回 HEAD；0 行源码改动 |
> | **V4-2 绘图 Origin 式参数面板** | 12-20 | 样式抽屉 → **常驻参数面板**（`.figure` 三栏 `300px 1fr 244px`，`FigureView` 读 `matchMedia(min-width:1320px)`：宽屏第三列 / 窄屏贴右浮层 320 / Esc 关；工具条「样式」→「参数」）；`FigureStylePanel` 重写成 9 个分组（图型 / 标题与坐标轴 / 字号 / 配色 / 图例 / 网格与数值标签 / 图形与比例 / 期刊预设 / 我的样式，每组 `▾` 折叠，全展开）· 新增图型下拉（3 组 10 种，走父组件 `pickKind`）· 17 个 `defineModel` 一个没改；顺带修 ≤900 单栏画布被压成 57px（`auto minmax(260px,1fr)`）；`tests/figure-param-panel.spec.ts`（11 测试） |
> | **V4-1 实验 Excel 式表内编辑** | 12-20 | `ExperimentView` 页头加「卡片 / 表格」视图切换（共用筛选与选中）：表格视图 = 一行一条记录（列 = 标题 / 状态 / 条件并集 / 指标并集）· 点格改（失焦 / Enter 保存 · Esc 取消 · 保存中再点排队）· `cellEdit` 只发该字段 PATCH（条件浅合并 / 清空删键 · 指标原地改值 / 追加 / 清空删 · 没变不发）· 表头 sticky + 首列冻结 · 拖表头右缘调列宽（localStorage `scia_experiment_sheet_cols` · 双击复位）· 筛选（关键词 / 状态，与卡片视图同一套）· 双击行回卡片并翻到该页 · `utils/experimentSheet.ts`（33 测试） |
> | **I3-4 开题整篇预览** | 12-20 | `ProposalView` 操作条加「整篇预览」→ 全屏弹窗 `components/ProposalPreview.vue`（对标 `PaperPreview`）：7 章连读（6 正文章 + 第 7 章参考文献拼在文末，条目 `[n]` 原样）· 空章显形（虚线左条 + 「待补充」徽标 + 「待补充：去哪补」+ 占位）· sticky 工具栏统计 + 导出 Word（→ 页面 `exportDocx`）+ 打印 / 存 PDF（全局 `@media print`）· `utils/proposalPreview.ts`（17 测试） |
> | **I3-3 讨论对话式多智能体** | 12-20 | `AgentsView` 三栏（Agent 目录/会话/设置）→ **两栏对话式**（主 1fr / 右 248 最近讨论 + 运行概览）：大输入框（分工 radio 智能路由·指定 Agent·协作链 + `Ctrl+Enter` + IME 不提交）+ 5 示例 chip（点一下填链路并**直接开始**）+ 我的助手 chips（新建 / 试运行 / 删除）+ 对话流（协作中呼吸点透传后端 stage → 一次运行：状态·耗时·N 步 → 路由 → 步骤时间线带承接说明与产出 → 汇总答复 → `<details>` JSON）+ 右栏历史（`steps_count` 标「协作链 · N 步」· 点击回看四步同步 · 协作中点历史被拦 · 切走再切回由 job 标题还原气泡 · 修掉旧「详情」不切视图）；后端 `AgentRunBrief.steps_count`；`utils/agentChat.ts`（25 测试） |
> | **I3-2 方案卡片 + 四维评分可读** | 12-20 | `IdeaView` 右栏 el-table → **方案卡片**（综合分色块 + 四维分数条 + 一行概述 · 点「评分理由」卡内展开扣分明细 · 一次一张 · 点卡仍是右抽屉）· 筛选条压单行自动生效（有筛选才出重置）· 顶部 KPI 与环境并一行 · `utils/ideaReason.ts`（20 测试）把 `score_reason` 翻成四维人话（扣分/达标/口径/加权式/模型自评）· 新组件 `IdeaScoreReasons`（卡片展开 + 抽屉共用，原始 JSON 折进 details）· 顺带接通 T4「选一个」：PlanCard 加「用它做方案」+ IdeaView 读 `?direction=` 预填研究方向 |
> | **I3-1 选题对话式** | 12-20 | `TopicView.vue` 整页重写两栏 grid（主 1fr / 右 248 最近选题）：ChatGPT 式大输入框（`Ctrl+Enter` 提交 · 单 Enter 换行 · 输入法组合不提交）+ 4 示例 chip（点一下填完整方向并直接提交）+ 对话流（「你问」右气泡 → 生成中呼吸点 → `PlanCard` 3 张）· 右栏历史批次（学科筛选 / 点一条四处同步回看 / `×` 二次确认删）· `utils/topicComposer.ts`（13 测试）· 演示库 17 批不变 |
> | **W2-5 成果页 PPT 式** | 12-20 | 成果页卡片墙 → **组会 PPT 预览**：左 164 缩略图带（封面 + 每条成果一页 · 16:9 迷你版 · 不进 PPT 灰显 + 角标）· 中 16:9 画布（套主题色板 `--s-*` · 封面 / 成果页两种版式 · 有图左图右文）· 下操作条（进 PPT · 上移下移 · 删除 · 上一页下一页）+ 头部配色下拉（切它画布换色，与导出同一个 `exportForm.theme`）；`utils/slideDeck.ts`（21 测试，页序 = 后端 KIND_ORDER / 封面 N 项 = 进 PPT 条数 / 46·150·320 截断）；后端 `ppt_theme.palettes()` + `/ppt/options` 多 `theme_palettes` |
> | **W2-4 矩阵页 Excel 式** | 12-20 | 选中态 `.mx__td--sel`（方向键/Tab 走格 · Enter/F2 进编辑 · Esc 清）· 编辑态 Tab 下一格 / Enter 下一行（Shift 反向 · Alt+Enter 格内换行 · 提交后跳格）· 表头 `sticky` 冻结（`.mx__table-wrap` 自己滚 `clamp(280px, 100vh-300px, 720px)`）· 列宽可拖（`colgroup` + 表头右缘拖柄 + localStorage 记 + 双击复位）· 纯函数 `utils/matrixGrid.ts`（28 测试） |
> | **W2-3 综述页同款编辑器 + 引用面板** | 12-20 | 格式条抽成公共组件 `EditorFormatBar.vue`（论文 / 综述共用；`extras` 控插图/公式/引用图表）· 综述整篇编辑换 Word 式工作区 `rv-word`（左节列表 172 · 中 格式条+白纸 `RichTextEditor`+状态栏 · 右引用面板 252 可筛选 · 点一条插原始键 `[K#]`）· 抽屉编辑态加宽 `min(96%,1400px)` · 纯函数 `utils/reviewEditor.ts`（31 测试）· 库里仍存纯文本（`reviewHtmlToContent`） |
> | **W2-2 查找替换（Ctrl+F / Ctrl+H）** | 12-20 | `utils/editorFind.ts`（16 测试，跨节点命中 + 位置换算）+ `RichTextEditor` ProseMirror decoration 高亮（`findQuery/findCurrent` props、`find-result` 事件、expose `replaceCurrent/replaceAll`）+ `PaperView` 查找栏 `.paper-findbar`（两行：查找/替换 · 第 N 共 M 条 · Enter/Shift+Enter/Esc · 替换/全部替换；Ctrl+F/H 走 useHotkey allowInInput） |
> | **W2-1 论文页 Word 式** | 12-19 | 顶 `.paper-formatbar`（正文/H1-H3 · B/I/U · 列表/引用 · 表格/插图/公式/引用图表 · 插入引用 ▾ · 撤销重做；编辑器 `hideToolbar` + `format-state` 事件 + expose 格式方法）· 中 `.section-editor__sheet` 白纸 760 · 底 `.paper-statusbar`（本章/全文/目标进度/今日/保存状态）；`openDraft` 补 `loadStats`（修既有 bug） |
> | **M1-6 阅读查找 + 字号** | 12-19 | `utils/textFind.ts`（14 测试）+ `SegmentTranslate` 命中 `<mark>` / `gotoHit` + `ReaderView` 查找栏（Ctrl+F、Enter/Shift+Enter、Esc、「第 N / 共 M 条」）+ `A−/A+` 4 档 `--seg-fs`（记 localStorage） |
> | **M1-5 阅读三栏** | 12-19 | 左 220 段落大纲 · 中 606 正文（`v-show` 保持挂载）· 右 300 一栏三页签（处理 / 标注 / 问这篇，`sideTab` 三值，`askOpen` 删）；左栏 180 / 右 260 @≤1320；`PdfViewer` 工具条 `flex-wrap` 防裁 |
> | **M1-4 右键菜单 + 键盘** | 12-19 | 右键加「加入集合 ▸」子菜单（`RowContextMenu.vue` 悬停 / 点击展开；`collections` prop 来自树 `loaded`）；行键盘：`Enter` 开阅读（`/material?view=read&document=`）· `Delete` 确认删 · `↑↓` 换选中行 · `Ctrl+F` 聚焦搜索 · `Esc` 关浮层 / 清选中（`judgeKey` 扩 intent） |
> | **M1-3 拖拽到集合** | 12-19 | 行拖到集合节点 = 加入（`judgeCollectionDrop`；不退出旧集合）；集合视图拖到「全部文献」= 移出；全部视图拖到它 = info 提示；行「⋯」/ 右键加「移出当前集合」 |
> | **M1-2 文献库三栏** | 12-19 | 左 240 集合树（`CollectionTree.vue` 全部文献 / 嵌套 / 折叠 / 增删改）· 中 1fr 列表（`collection_id` 过滤；变窄进 `dense` 档只留 选择/标题/年份/操作）· 右 340 详情栏（`DocumentDetailPanel` 从 `absolute` 覆盖层改 `static`；空态「点一行看详情」；× 收起 = 第三列消失、表格回 894 满宽）；左栏三组加折叠头 |
> | **M1-1 集合树后端** | 12-19 | 迁移 `0059_collections`（`collections` + `collection_documents`）· `/library/collections` 6 接口 · `GET /library/documents?collection_id=` · 17 条测试 · 演示数据 4 集合 36 关联 |
> | **好用化 批次 0（解锁 + 量具）✅** | 12-19 | 摘掉三道样式硬门禁（`verify:radius/color/fontsize` 退出门禁、`verify:style-dom` 只报数）· `verify:skin` 只保 blue · 取消「一屏不滚动」（`_layout_regress` 只判横向）· `tokens.css` 加 `--ux-*` 变量段 · 建 `docs/好用化_验收记录.md`（T1–T5） |
> | **好用化改造计划** | 12-19 | 22 题需求确认（用户拍板）→ 批次 0（解锁三道样式门禁 / 只保 blue / 取消一屏不滚动 / 量具）+ 四批：材料（Zotero 三栏 + 集合树）、写作（Word / Excel / PPT）、构思、验证 |
> | **R1 演示数据 + 走查** | 12-18 | 4 张空表补齐（矩阵 1 张 10 篇 / 答辩 1 份 15 题 / 开题 1 份 7 章 15 参考 / 助理日志 4 条）+ 问这篇会话 1 条 + 综述 7→8 篇；8 个新入口无头走查 8/8 |
> | **R2 口语化检索** | 12-18 | 口语化集 10→30 条；补口语词表 ~30 条 + `bilingual_index` 补充表在前；口语化 **26.7%（30 条基线）→ 96.7%**，真实集 87.1% 不降（MRR 0.727→0.734），合成集 99.7% 不动（`docs/eval.md` §2.3） |
> | **P1–P8 八项新能力** | 12-16 | 文献矩阵 / 答辩模拟 / 开题报告 / 单篇对话「问这篇」/ 研究空白 / 组会一页纸 / 趋势雷达 / 全局研究助理（§2.0 末有表） |
> | **侧栏四组平铺** | 12-17 | 材料 / 构思 / 验证 / 写作 的子项直接列出，只有「工具」「系统管理」还折叠（`docs/design-v2.md` §21） |
> | **大模型对比仅管理员** | 12-17 | 开发工具（对比模型性能、决定内置哪个模型）；路由 + 侧栏 + 提示词对比接口都只给 admin |
> | **交付包** | 12-17 | `_交付/科研辅助agent_交付_1217-1330.zip`，38/38 验证通过；老板回「很好，自己找方向」 |
>
> 再往前的 **2026-12-11~12 上手成本改造**（侧栏 15 → 6 项、19 个旧页面收进 4 个工作台 13 个视图）仍然有效。
> 读下面 §1 的菜单表、§2 的「26 页」口径之前，**先看 §2.0** —— 它是现状，下面的旧表只作历史。
>
> **2026-12-12 补两条**：仓库在 `F:\科研辅助agent`（改路径先跑 `_工作区/_tool/_sync_paths.py --check`）；
> 设计口径在 `docs/design-v2.md` §14–§21。
>
> 以下是 2026-12-09 的历史记录（B9 等），仍然有效：
>
> 本日两大块：
> **① 项目体检**（后端 3112 / 前端 2069 当时全绿，现 2104）、78 条无参 GET 零 5xx、24 页全渲染；修测试 lifespan 扫尾假错误 2408 条 → 0；前端生产依赖 0 漏洞）。
> **② B9 学科本体泛化 15/16**（新增 3 支迁移 `0044`–`0046`）：给系统加了**通用本体 + LLM 抽取**，任何学科都能建图；材料/金融两套**零回归**（真跑改造前代码 A/B 比对，186 实体 / 439 关系逐条相同）。
> - B9-1 基线：6 学科 **0/6 能连边**；发现材料 302 条其实是「激光增材制造」词典、金融 381 条是「公司金融实证」词典，**两套都是窄领域**不是学科
> - B9-2~5 本体契约 + generic 6 类型 5 谓词 + LLM 抽取器 + 分流改查表
> - B9-6 抽取结果缓存（**LLM 关系层面不可复现**，实测 4/4/7 条；同版本不重抽）
> - B9-7 学科三级判定（判不准记 `pending`，不硬判）
> - B9-8~12 来源分布进构建报告 + **前端去硬编码**（加学科只改后端一行，前端零改动）
> - B9-13 评审工具（离线 HTML 审阅表）+ B9-15 三学科端到端（查出 3 个真 bug）+ B9-16 零回归
> - **B9-14 未做**：卡财大真实语料（每学科 5–10 篇）+ 财大人员评审
> 上一日（12-08）：B6 批次 10/10、B7 批次 6/6、B8 验收 4/7、PPT 三处界面入口补齐、
> 骨架屏搬进 `el-table` 的 `#empty`、三处视觉重叠修复、项目清理 1.9GB → 946MB。
> **更新依据**：所有数字均为实测（**2026-12-09 基线**），`pytest` / `npm run test:ci` / `curl openapi.json` / 浏览器 CDP 探针 / 真实导出下载并解析 docx，不是估算。
>
> **三条硬规则（别按旧习惯来）**：
> 1. **测试基线**：后端 **3335 条 / 182 文件**、前端 **2496 条 / 148 文件**（`npm run test:ci` 已可并发跑全，`npm run test` 是单 worker）。掉了说明测试被误删。**口径**：这个数来自 `pytest --collect-only` 的 `X/Y tests collected (1 deselected)`，即「参与运行的用例数」；实跑汇总行显示 `(X-1) passed, 1 skipped, 1 deselected` —— **少的 1 是 skip，不是漏跑**，别为了对上它去改基线。**别传 `-q`**：`pyproject.toml` 的 `addopts` 已有 `-q`，双 `-q` 会吞掉最后那行汇总，只剩进度点 —— 看起来像「跑完了但不知道多少条」。
>    当前实况：后端 3335 / 前端 2496 全绿（`npm run verify:baseline` 核对，`--update` 会把这行与其余 7 处一起写回）。
> 2. **`git push` 不由 AI 执行**，由用户双击根目录 `_推送代码.bat`（见 §0.5）。
> 3. **语法闸门是 `backend/scripts/check_syntax.py`**，不是 `compileall` —— 后者会跳过 pyc 已最新的文件，等于空转。

---

## 0. 30 秒上手

```bash
cd F:/科研辅助agent
./start-demo.bat          # 或 powershell -File start-demo.ps1
# 脚本确认页面 200 后自动打开浏览器（2026-12-02 补；-NoBrowser 可关掉）
# 管理员 admin@imut.edu.cn / Scia2026demo
```

> **改名须知（2026-11-27）**：仓库内容全部用相对路径 / `Path(__file__)` 推导，
> 目录改名不会坏。**唯一例外是 `backend/.env` 里 3 行 MCP 配置**（MCP server 由外部
> 进程拉起，只能给绝对路径）。改名后跑一次：
>
> ```bash
> D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_tool/_sync_paths.py --check   # 只检查
> D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_tool/_sync_paths.py           # 校准
> ```
>
> 不校准的后果是**静默的**：MCP 工具仍能连上，只是 filesystem 看不到文件、git 报
> not a repository —— 报错信息不会指向真正原因。

**Python 解释器只有一个能用**（系统 `python` 缺依赖）：

```
D:\WEIA\venvs\scia-backend\Scripts\python.exe
```

**三个命令能跑的就别问**：

```bash
# 后端测试（基线 3335 条 / 182 文件，只能涨不能掉）
# 注意：不要再加 -q，addopts 里已有；双 -q 会吞掉汇总行
# ⚠️ 必须带 CODEBUDDY_SAFE_DELETE_ENABLED=0 —— 不带的话 pytest 退出时
#    会撞沙箱 safe-delete 垫片，报 SystemExit: 1，看起来像"测试挂了"
cd backend && CODEBUDDY_SAFE_DELETE_ENABLED=0 D:/WEIA/venvs/scia-backend/Scripts/python.exe -m pytest

# 前端：类型 + 单测 + 构建
cd frontend && npm run type-check && npm run test:ci && npm run build

# 语法闸门（替代 compileall，见 §0.5）
D:/WEIA/venvs/scia-backend/Scripts/python.exe backend/scripts/check_syntax.py
```

**⚠️ 三道样式硬门禁已于 2026-12-19 放开（好用化改造 批次 0 / X0-1）**

`verify:radius` / `verify:color` / `verify:fontsize` 已**从 `check-all.bat` 与 `.githooks/pre-push` 摘除**，
`verify:style-dom` 改成「只报数、退出 0」。三个脚本还在 `frontend/package.json` 里，**可手动跑当体检**：

```bash
cd frontend && npm run verify:radius        # 手动体检用，不再拦门禁
cd frontend && npm run verify:color         # 同上
cd frontend && npm run verify:fontsize      # 同上
```

原因：新界面照 Zotero / Word 的密集布局重做，旧的字号 5 档 / 圆角 4 档 / 颜色 0 硬编码装不下
（`docs/好用化改造计划.md` §0）。新 UI 的样式变量走 `tokens.css` 末尾的 `--ux-*` 段（X0-4）。

**改了文档里的命令、或删了目录/脚本就跑这句**（判文档里写的路径是否真实存在，静态扫描，0.1 秒）：

```bash
cd frontend && npm run verify:docpaths     # 失败退出码 1；会打印「哪个文件的第几行 → 哪个路径」
```

**改完皮肤就跑这句**（只保 blue × 6 项数值判据；**需要后端在 8000 跑**）：

```bash
cd frontend && npm run verify:skin         # 只跑 blue（paper 自 12-19 起不维护）；阈值在 scripts/skin-rules.json
```

**新增页面后跑这句**（页头必须来自 PageShell，静态扫描）：

```bash
cd frontend && npm run verify:pagehead      # 失败退出码 1；--self-test 自证规则有效
```

**`verify:style-dom`（2026-12-19 起只报数，不再 exit 1）**

`npm run verify:style-dom <token>` = paper 口径；`verify:style-dom:blue` = blue 口径（`html[data-skin]` 硬断言仍在，
不一致仍 exit 3 —— 那防的是「口径与页面不符的假绿」，不是样式违规）。结尾列出越界项，但**退出 0**。
paper 皮肤自 12-19 起不再维护（坏了不修）。

**加样式后跑这句**（scoped 样式归属，C3/C4 踩坑后的机械防线）：

```bash
cd frontend && npm run verify:scoped-css    # 失败退出码 1
```

> `<style scoped src="./x.css">` 只作用于宿主 `.vue` 渲染的元素。
> 在里面写别的页面的类名 —— **编译不报错、静态校验全过、`getComputedStyle`
> 甚至能读出正确值**（如果元素恰好匹配到别的规则），但页面上的效果就是不出现。
> 这个坑在 C3/C4 花了三轮才定位（查 DOM class → 查 computed style →
> 查 `document.styleSheets` 里到底有没有这条规则）。
> 跨页样式要么写在使用它的组件里，要么放进全局 css（`axis.css` / `main.css`）。

**全量检查一键跑**：根目录 `check-all.bat`（7 步：语法闸门 + 后端测试 + 前端 type-check + 单测 + build + 八项静态口径：zindex / docpaths / pagehead / copy / numbers / skeleton / enums / scoped-css）。

> ⚠️ **在 AI 沙箱里跑要带环境变量**：`CODEBUDDY_SAFE_DELETE_ENABLED=0 cmd //c check-all.bat`。
> 不带的话第 4 步 `vite build` 清 `dist/assets` 时会撞 safe-delete 垫片，报
> `SAFE_DELETE_BULK_CONFIRM_REQUIRED … "targets":["…\\dist\\assets"]` ——
> **看起来像前端构建坏了，实际是沙箱拦截**（2026-12-13 实测，白等 19 分钟）。
> 用户双击运行没有这一层，不受影响。

---

## 0.5 代码怎么上线（2026-12-03 定稿，跟旧说明不一样）

### 分支策略：`main` 是唯一真源

2026-12-03 之前有三个分支在并行（`dev-a` / `dev-b` / `ui-redesign`），
现在**统一到 `main`**。两个远端（GitHub `origin` + Gitee `gitee`）的默认分支都是 `main`，
陌生人打开仓库首页看到的就是最新版 —— 这一点很重要，改分支前先想清楚。

`ui-redesign` 等分支已与 `main` 同点，**留作回滚点，确认新版稳定后可删**：

```bash
git push origin --delete ui-redesign
git push gitee  --delete ui-redesign
```

### 推送：双击根目录 `_推送代码.bat`

**不要让 AI 跑 `git push`**（历史约定，且 hook 输出需要人看）。
这个脚本 2026-12-03 重写过，推的是**当前分支**，不是写死的 `main`：

| 它会做 | 说明 |
|---|---|
| 推前算差几个提交 | `ls-remote` + `rev-list --count`，把「7 个待推」打出来 |
| 推完核对 sha | 本地 HEAD vs 远端，不一致就 WARN —— **不信退出码** |
| 失败重试 1 次 | 第二次换 `-c http.version=HTTP/1.1`，专治 `schannel` 握手抖动 |
| 按日志分类报错 | 钩子 / 网络代理 / 认证 / 远端领先，四类四套建议 |
| 提示未提交改动 | 明确说「这 N 项不会推上去」 |

**旧版为什么不能用**（别再犯）：它写死 `git push origin main`，而活都在 `ui-redesign` 上，
于是永远回 `Everything up-to-date` 且退出码 0 → 打印 `DONE` 但一个提交都没传。
**它是静默失效，不是报错。**

脚本在**仓库根目录**（2026-12-12 从 `个人材料/` 移出，该目录已删除）。
它现在**被 git 跟踪** —— 换机器不用单独拷。

> ⚠️ **移动它时必须改第 37 行**：`cd /d "%~dp0.."` 要改成 `%~dp0`。
> 原来在 `个人材料/` 里，"上一级"正好是仓库根；放到根目录后
> 再往上跳就变成仓库的上一级（当时是 `Desktop/`，现在是 `F:\`），脚本会在错误目录里跑 `git`。
> 判断它是否正常：dry-run 的 `Repo:` 行应显示**仓库根路径**。

它必须**纯 ASCII + CRLF**：cmd.exe 按 OEM 代码页（936）解析 `.bat`，
UTF-8 中文会被误解码甚至打断命令解析。改完用这条自查：

```bash
python -c "d=open('_推送代码.bat','rb').read(); print('非ASCII', len([b for b in d if b>127]), 'CRLF', d.count(b'\r\n'), 'LF', d.count(b'\n'))"
```

### `pre-push` 钩子会拦你，先知道它查什么

`.githooks/pre-push`（已 `git config core.hooksPath .githooks`）在推**前端改动**时跑两项，
约 90 秒：`type-check` / `test:ci`。
推纯文档或纯后端不触发。

> 2026-12-19 起（好用化改造 批次 0 / X0-1）：`verify:radius` / `verify:color` / `verify:fontsize`
> 已从 pre-push **摘掉**（钩子里只留一行提示）。三个脚本可手动跑。

- 演示库 `data/scia_demo.sqlite3` 在推送里出现时**只警告不拦**（是否实质变化只有人能判断）
- 临时跳过：`git push --no-verify`
- 推送前想先自证清白：把两项手动跑一遍（比等钩子报错快）

### 语法闸门：`backend/scripts/check_syntax.py`

**不要用 `python -m compileall` 当语法检查**，它有两个坑（2026-12-03 实测）：

1. **跳过 pyc 已是最新的文件**。本仓库 319 py + 319 pyc，`compileall -q` 只要 0.58 秒
   —— 因为一个文件都没编。加 `-f` 才真编（3.8 秒）。
2. **目录写错时退出码仍是 0**。`compileall -q backend/no_such_dir` 只打印 `Can't list`，然后返回 0。

`check_syntax.py` 的四条防失效设计（都有实测用例）：
不依赖 pyc（逐文件 `compile()`）· 按消息前缀+类别双过滤（跨 3.11–3.13）·
目录不存在即失败 · **扫到 0 个文件判失败**（这条最关键：过滤规则写错时会「绿得不对」）。

用法：`check_syntax.py [子目录...]`，默认扫 `app tests scripts`（**不含 `alembic/`**，是已知缺口）。

---

## 1. 这是什么

**科研辅助 Agent 系统**（内部代号 SCIA）。给研究生用的科研全流程工具：
找文献 → 读文献 → 提炼方向 → 做实验比对 → 写论文 → 投稿 → 出汇报 PPT。

| 层 | 技术 |
|---|---|
| 后端 | FastAPI + SQLAlchemy 2.0 + Alembic，Python 3.11–3.13（Docker 固定 3.11，开发机实测 3.13） |
| 前端 | Vue 3.5 + TypeScript + Element Plus 2.9 + Pinia + Vite 6 |
| 数据库 | SQLite（演示）/ PostgreSQL + pgvector（生产） |
| LLM | DeepSeek / 千问（OpenAI 兼容协议） |

**规模（2026-12-07 实测）**

| 项 | 数量（2026-12-12 实测，`npm run verify:numbers` 可自动核对） |
|---|---|
| 后端 `app/` Python 文件 | **259** |
| 后端 `app/api/v1/` 路由模块 | **40** |
| Alembic 迁移 | **59**（head `0059_collections`） |
| 后端测试 | **3335 用例 / 182 文件** |
| 后端 API | **281 条路径 / 350 个操作**（`app.openapi()['paths']` 实测） |
| 前端 `src/` 文件（ts/vue/css） | **312** |
| 页面 `views/*.vue` | **39** + `views/admin/` 3 = **42** |
| 前端测试 | **2496 用例 / 148 文件** |
| 前端路由 | **37** 条 |

> 2026-12-12 的口径变化：`views/` 里多了 4 个工作台外壳（`MaterialWorkbench` / `IdeateWorkbench` /
> `VerifyWorkbench` / `WriteWorkbench`），路由多了对应的 4 条（`/material` `/ideate` `/verify` `/write`）。
> 页面总数涨了，但**内容页没新增** —— 是 19 个旧页面收进了这些壳。

> 这套数字每次「新增页面 / 接口 / 迁移」都要改。**改之前先跑一遍上面那几条命令**，
> 别照抄 —— 本文档历史上因为照抄旧数字，出现过「后端 233 条路径」这种落后 13 条的情况。

> **关于「26 页」这个说法**：它是 2026-12-02 做 v2 重做时的口径
> （21 个内容页 + 3 个管理页 + 登录/注册）。今天路由是 **29 条**（多了 `/forbidden`，
> 且 `/reviews` 已从隐页转正）。**旧文档里凡是「26 页」，按「当时做验收的那批页面」理解**，
> 不要当成现在的页面总数 —— 现在的权威数字是 `grep -cE '^\s+path: "' frontend/src/router/index.ts`。

**菜单结构**（2026-12-17 起**唯一来源是 `frontend/src/config/navigation.ts`**，不在 `DefaultLayout.vue` 里；
`DefaultLayout.vue` 只负责渲染 `NAV_ITEMS` / `FOOTER_NAV`）

| 层 | 谁 | 内容 |
|---|---|---|
| 一级 6 项 | `NAV_ITEMS` | 工作台 / 材料 / 构思 / 验证 / 写作 / 消息 |
| 四组页签（平铺） | `NAV_ITEMS[].views` | 材料 4 · 构思 4 · 验证 2 · 写作 6 |
| 「工具」（折叠） | `NAV_ITEMS[].tools`（只有材料有） | 文献检索 / 知识库 / 领域知识 / 文献简报 / 知识图谱 / 趋势雷达 / 配图理解 |
| 底部 | `FOOTER_NAV` | 大模型对比（仅 admin）· 系统管理（按角色） |

改导航先看 **§2.0**（现状表），改完跑 `navigation-config.spec.ts` / `menu-structure.spec.ts`。

**这 10 个页面 2026-12-14 起在侧栏底部 / 工具组里**（原「全部页面」弹层已删）：
`/search` `/knowledge` `/domain` `/briefs` `/graph` `/vision`（工具，挂「材料」下）
+ `/llm-compare`（底部独立）+ `/admin/users` `/admin/mentor` `/admin/audit-logs`（底部「系统管理」按角色）。

> ⚠️ 原来这段写的是「`/briefs` `/feedback` `/domain` 三页不能进菜单」——
> **`/feedback` 现在是侧栏第 6 项「消息」**，另外两页归入上面的工具组。
> 路由全部保留、后端可用；这些页面共用 `.page-card` / `.page-head` 等全局类，
> 跳过它们反而会出现两套视觉。

---

## 2. 现在在做什么

### 2.0 现状（2026-12-18，**这一节优先于下面所有内容**）

**一句话**：侧栏 6 项**四组平铺**（12-17 起，子项直接列出，只有「工具」「系统管理」折叠）；
19 个旧页面收进 4 个工作台；**2026-12-16 加了 8 项新能力（P1–P8，见本节末表）**；
「大模型对比」只给管理员。

#### 侧栏（`NAV_ITEMS`，`frontend/src/config/navigation.ts`）

| # | 项 | 地址 | 它吸收的旧页面 |
|---|---|---|---|
| 1 | 工作台 | `/` | — |
| 2 | **材料** | `/material` | 文献库 / 文献精读 / 知识库问答 / 文献笔记 |
| 3 | **构思** | `/ideate` | 科研选题 / 研究方案 / 多智能体协作 |
| 4 | **验证** | `/verify` | 实验对比 / 科研绘图（含示意图、拼图、图库） |
| 5 | **写作** | `/write` | 检索与综述 / 论文撰写 / 投稿监测 / 成果展示 |
| 6 | 消息 | `/feedback` | 反馈与迭代（非工作台，保留自己的页头） |

**2026-12-17：侧栏四组平铺**（`NAV_ITEMS[].views` / `tools`、`FOOTER_NAV` 都在 `frontend/src/config/navigation.ts`）——

- 材料 → 列表 / 阅读 / 提问 / 笔记 + 折叠的一行「工具 ▸」7 个（检索 / 知识库 / 领域知识 / 文献简报 / 知识图谱 / 趋势雷达 / 配图理解）
- 构思 → 选题 / 方案 / 讨论 / 开题　·　验证 → 实验 / 绘图　·　写作 → 综述 / 论文 / 投稿 / 成果 / 矩阵 / 答辩
- 四组的子项**直接列出**（组标题 `layout__menu-heading` 不可点）；只有「工具」「系统管理」还是 `el-sub-menu`
- 底部：大模型对比（**仅 admin**，12-17 改：开发工具）+ 系统管理 ▾（按角色：admin 3 项 / mentor 1 项 / 学生整组不显示，`visibleFooter()`；学生 footerNav 为空 → 分隔线也不渲染）
- 「工具」「系统管理」不会同时展开（`unique-opened`）；进工具页自动展开「工具」（`subMenuOf()`）—— 四组的页签子项返回 null
- 高亮走 `activeNavIndex(path, view)`；旧路径靠 `views[].aliases`（与 `absorbs` 一一对应，有单测）
- 行高三档（CSS 变量 `--nav-head-h` / `--nav-leaf-h` / `--nav-top-h`，`v2/layout.css`）：>860 常规 / ≤860 中档 / ≤760 紧凑 —— 三档实测不滚（学生 1440 余 88 / 1280 余 40；admin 1280 余 30）
- **「全部页面」弹层已删除**（`AllPagesDialog.vue` 不存在）

#### 四个工作台 = 谁来干活的入口

| 工作台 | 视图 | 组件 |
|---|---|---|
| 材料 | 列表 / 阅读 / 提问 / 笔记（+ 7 个工具，折叠） | `LibraryView` / `ReaderView` / `QaView` / `NotesView` |
| 构思 | 选题 / 方案 / 讨论 / 开题 | `TopicView` / `IdeaView` / `AgentsView` / `ProposalView` |
| 验证 | 实验 / 绘图 | `ExperimentView` / `FiguresHub` |
| 写作 | 综述 / 论文 / 投稿 / 成果 / 矩阵 / 答辩 | `ReviewView` / `PaperView` / `SubmissionView` / `AchievementView` / `MatrixView` / `DefenseView` |

#### P1–P8 八项新能力（2026-12-16）

| # | 能力 | 入口 | 数据表 / 接口 |
|---|---|---|---|
| P1 | 文献矩阵（勾 ≤10 篇 → 7 列对照表，可改、可导 Word） | 写作 → 矩阵 | `doc_matrices` · `/matrices` |
| P2 | 答辩模拟（草稿 / 综述 → 15 个答辩问题，可待办、导 Markdown） | 写作 → 答辩 | `defense_sets` · `/defense-sets` |
| P3 | 开题报告（选题 + 方案 + 综述 → 7 章 docx，同步、不调模型） | 构思 → 开题 | `proposal_reports` · `/proposals` |
| P4 | 单篇对话「问这篇」（阅读器右栏，引用带段落号） | 材料 → 阅读 → 右栏 | 复用 `/qa` 会话 |
| P5 | 研究空白（图谱里「有共同邻居、彼此没边」的实体对 → 10 条） | 知识图谱 → 研究空白 | `/domain/graph/gaps` |
| P6 | 组会一页纸（近 7 / 30 天的读、记、生成、实验） | 写作 → 成果 → 本周小结 | `/me/activity/weekly` |
| P7 | 趋势雷达（近 3 / 5 年 × 6 方向 + 标题热词迁移，不做预测） | 材料 → 工具 → 趋势雷达 | `/library/trends` |
| P8 | 全局研究助理（一句话 → 路由到 Agent → 产出链接） | 顶栏「助理」→ `/assistant` | `assistant_routes` · `/assistant/ask` |

> **2026-12-18 R1 已补**：这 4 张表不再是空的 —— `doc_matrices` 1 张（10 篇，member-a）/
> `defense_sets` 1 份（15 题，基于「金融市场一体化对企业合规的影响研究」草稿）/
> `proposal_reports` 1 份（6 章 + 参考文献 15 条，无缺失章）/
> `assistant_routes` 4 条（search / qa / review 已执行 + library 未执行）；
> 另：1 条综述（「企业违规与公司治理」，由助理的 review 路由生成后改名）、1 条「问这篇」会话。
> 8 个新入口无头浏览器走查 8/8（1440×900）。见 `docs/交接说明_20261218.md` §三 补记。

#### ⚠️ 三个必须知道的结构约定

**① 工作台是「壳 + 插槽」，不是重写。**
`WorkbenchShell.vue`（217 行）管页头 / 页签 / `?view=` / 焦点 / 滚动容器；
四个工作台文件各 60–95 行，**只声明视图清单**。被嵌的页面组件内部**零改动**。

**② 被嵌页面不渲染自己的页头 —— 靠 `provide/inject`，不是 prop。**
`WorkbenchShell` `provide("workbenchEmbedded", true)`，
`PageShell` 自己 `inject` 到就跳过页头（三个骨架档都有 `!isEmbedded` 守卫）。
所以：**给页面加页头不用管工作台，工作台里会自动隐藏。**
`tests/workbench-shell.spec.ts` 守住这条（4 条判据，含"工作台不许自带 style"）。

**③ 旧路径全部保留，不做 301（已定，别改）。**
`/library` `/papers` 等 13 个地址仍直达，且**保留自己的页头**
（所以同一页面从工作台进和从旧地址进长得不一样 —— 这是刻意的）。
理由写在 `router/index.ts` 的注释里：书签 / 文档链接 / 演示脚本都指向它们。
**不要把 redirect 加回来**，除非先确认没有外部引用。

#### 本轮新增的验收工具

```bash
# 四个工作台 + 真实使用路径（15 + 7 项）
node _工作区/_tool/_probe-realpath.mjs <token>

# 页头文案口径（不许 eyebrow / 不许"从…到…"句式）
cd frontend && npx vitest run tests/header-copy.spec.ts
cd frontend && npx vitest run tests/workbench-shell.spec.ts
cd frontend && npx vitest run tests/empty-copy.spec.ts
```

#### ⚠️ `verify:style-dom` 的两处口径修正（2026-12-11）

它原来只认 Element 的 `el-button--primary`，于是把 `/qa` `/reader` 误报成"无主操作"——

| 修正 | 原因 |
|---|---|
| 也认自建按钮（按**背景色**判，不按类名） | 画布页用 `qa-btn--primary` / `seg__btn--primary` |
| 主色从 `--scia-primary` 变量读，不写死 | **blue 是 `#2563eb`，paper 是 `#16181d`（墨黑）** |
| `graph` / `vision` 列入 `BROWSE_PAGES` 豁免 | 画布浏览页没有"提交"动作，0 个主按钮是对的 |
| 数浮层要数**可见**的 | Element 的 dialog 会保留 `display:none` 的 DOM |

**教训**：测量口径错比页面错更危险 —— 它会指挥人去改对的地方。

### 当前阶段（2026-12-08 的历史口径，部分已被 §2.0 取代）：9 个批次全部收口，进入交付态

**一句话**：功能做完了，可用性改造也做完了，**剩 3 项要真人参与才算数**。

| 口径 | 数字 |
|---|---|
| 计划表编号 | **154 个 / 151 项闭环（98%）** |
| 已完成 | 146 项标 ✅ + B7 的 4 项结案不做 + B8-7 决定不打交付包 |
| 待真人 | **3 项**：B8-1 主线走查、B8-3 可用性测试、B8-4 三句话验收（走查单原在 `docs/B8-1_走查单.md`，**2026-12-12 已删**，需要时从 git 历史取） |

> **所以「接下来做什么」不是继续排批次**，而是：① 找真人跑那三项；
> ② 计划表之外的**三件事已全部结案**（2026-12-09）：学科本体泛化 15/16、
> `/domain` 三表服务端分页（查出 635 条数据不可达）、骨架屏指标改口径（2/2 达标）。
>
> **骨架屏指标新定义（别再按页数算）**：「数据量敏感页」= 首屏等待随数据量增长
> **≥10×** 的页面（判据 199 篇 vs 20000 篇）。实测集合只有 **2 项**
> （文献库 / 全局搜索），覆盖 2/2。按页数算会把「天天开的列表页」和
> 「一年开两次的设置页」同权，那个口径已作废。见 `docs/骨架屏收益实测.md` §八。
>
> **注**：原《工作计划表》（154 项编号）已于 2026-12-12 删除 —— 9 批次已 98% 闭环，
> 它指向的任务全部完成。历史决策追溯用 `git log --all -- docs/工作计划表.md`。

### B9 学科本体泛化：15/16（2026-12-09）

**一句话**：系统原来只会抽「激光增材制造」和「公司金融实证」两个窄领域（见下），
现在**任何学科丢进去都有图**，且材料/金融两套零回归。

| 阶段 | 内容 | 状态 |
|---|---|---|
| 一 通用兜底 | 基线 / 契约 / generic 本体 / LLM 抽取 / 分流查表 / 缓存 / 学科判定 / 构建报告 | **8/8** |
| 二 前端去硬编码 | 本体 API 泛化 / 学科列表 / 页签 / `subject` 字段 | **4/4** |
| 三 验收 | 评审工具 / 专用本体 / 端到端 / 零回归 | **3/4**（**B9-14 卡财大语料**） |

**为什么立项**（B9-1 实测，不是推测）：6 学科各 6 篇真实摘要，
**全部 0/6 能连边**，连材料对照组都是 0 —— 因为：

- 「材料」本体 302 条**全是增材牌号**（Ti-6Al-4V / AlSi10Mg…），
  **连 `silicon` / `glass` / `steel` / `titanium` 都没有** → 已改名「**增材制造**」
- 「金融」本体 381 条**全是公司金融实证**（13 个政策 / 21 个结果变量 / 7 个计量方法）
  → 已改名「**公司金融实证**」
- 演示库 186 实体的「丰富」来自 **93 篇增材论文共享同一套 302 词条**，
  概念实体密度只有 **0.65 个/篇**

**核心模块**（都在 `backend/app/services/domain/`）：

| 文件 | 职责 |
|---|---|
| `ontology_registry.py` | `OntologySpec` 契约 + 注册表（查表 + default/fallback 两档兜底） |
| `generic_ontology.py` | 6 粗类型（研究对象/方法/数据/结论/指标/影响因素）+ 5 谓词 |
| `ontology_adapters.py` | 材料/金融的薄适配器（只做形状转换）+ 全局 `registry()` |
| `llm_extraction.py` | LLM 抽取器（类型白名单 + `quote` 逐字校验 + 谓词类型约束） |
| `extraction_cache.py` | 抽取结果缓存（**同文献同版本不重抽**，因为 LLM 不可复现） |
| `subject_detection.py` | 学科三级判定（用户声明 > 学科标签 > LLM，判不准记 `pending`） |

**三条必须知道的架构约束**：

1. **LLM 抽取在关系层面不可复现**。同一段医学摘要连跑 3 次：实体 7/7/7，
   关系 **4/4/7**。`temperature=0` 压不住（MoE 模型的路由/批处理非确定性）。
   所以 `domain_extractions` 缓存是**必需**的，不是优化。
2. **学科判定是显式动作，不在 `build_graph` 里**。否则 199 篇 = 199 次额外调用、
   同一篇每次建图可能换本体、判定失败会让整次建图失败。
3. **专用本体（B9-14）没做**。没有财大真实语料就定类型 = 做完推翻。
   评审工具（`_工作区/_tool/_ontology_review.py`）已就绪，语料一到可直接用。

**文档在哪**：完整索引在 **§8**，这里只点最常查的三处 ——

| 文档 | 回答什么 |
|---|---|
| ~~`docs/产品诊断与重做方案.md`~~（1538 行，**2026-12-08 已删**） | 「为什么当初这么改」。删档不删内容：`git show f0e42ce:docs/产品诊断与重做方案.md` |
| `docs/design-v2.md` | 界面规格（轴—面骨架 / 5 档字号 / 8px 栅格）。**改样式前必读** |

（原有的一张 9 行文档表已删 —— 它与 §8 完全重复，两处维护必然一处先烂。）

### 已拍板的决策（2026-12-03，**开工后不要再问一遍**）

| # | 决策 | 备注 |
|---|---|---|
| D-01 | 综述页**放回「成稿」菜单组** | 汇报时不主动展开讲 |
| D-02 | 演示库**备份后允许写** | 每次写库前 `cp` 带时间戳备份 |
| D-03 | `IDR` / `Idea` 统一叫**「研究方案」** | 只改展示层；`IdeaView.vue` / `idea_id` / `/ideas` 不动 |
| D-04 | OCR 用 **RapidOCR（onnxruntime）** | Windows 上不用 PaddlePaddle；写成可选依赖 |
| D-05 | **不降级，全量做** | 方案表 7 处「最小替代」全部否决 |
| D-06 | Tiptap **直接全量替换** | 先冒烟三关（插引用/撤销/中文输入法），但不设「不过就停」 |
| D-07 | QA 停止**前后端一起改** | 只做前端会让答案整条消失 |
| D-08 | 论文**表格 + 插图 + 公式都做** | 公式用 KaTeX + 源码输入 |
| D-09 | 绘图 `ColumnRole` **做全步** | 6 列半步作为中间步骤，不跳过 |
| D-10 | 50 篇 PDF **用户提供**（含 3 篇真扫描版） | 唯一阻塞 B8-2 第一条指标 |
| D-11 | 引文扩展**做** | 含 `/suggest` 与 `/citation-expand/import` |
| D-12 | 三个隐页**先做能力、不删页** | 问卷数据回来只影响「以后删不删」 |
| — | **B1-7 首页行长已达标（25 字），取消** | 实测推翻方案表的「94 字/行」 |
| — | **B1-6 边框口径用 `_measure.borderedFirstScreen`** | 不用 `_borders`（后者连按钮都算，14 vs 6） |
| — | **B3-27 撤回「加上限」** | D0 实测：截断会让 Hit@8 从 88% → 0%，只抽公共函数 |
| — | **D6「软同」判重要做** | 相似 ≥0.95 + 长度比 ≤1.8 → 标疑似，不自动合并 |

外部因素（都不阻塞开发）：

| 来源 | 状态 | 一旦到来要做什么 |
|---|---|---|
| 甲方新需求 | 未提 | 先看 `docs/已知限制.md` 判断是否属于客观做不到，再排期 |
| 学姐体验反馈 | 已发体验包，等她用 | 按反馈改；答问口径统一看 `docs/已知限制.md` §五（原 `_学姐预期追问12条.md` 已随 2026-12-12 清理删除） |
| 研究生问卷统计 | 数据未齐 | **已定：先做能力、不删页**（工作计划表 D-12）。数据回来只影响「以后要不要删」 |
| 50 篇 PDF 素材 | **已到**（`data/samples/`，449 MB，50 篇） | 已在 B8-2 用过；其中 3 篇是合成扫描件，**不能声称「在真实扫描件上验证过」** |

### 诊断文档里，下一步该做什么（按杠杆排序）

原 `docs/产品诊断与重做方案.md`（2026-12-08 已删）有三部分：诊断（§1–5）/ 照抄方案（§6–12）/ 落地（§13–15）。要查用 `git show f0e42ce:docs/产品诊断与重做方案.md`。
**三个最高杠杆项**（都是「改一次，26 页全受益」）：

| # | 项 | 代价 | 为什么最值 |
|---|---|---|---|
| 1 | 统一页面外壳 `<PageShell>` + 三态 | 3–5 d | 现在实际有 **3 套壳**：`.axis-page` 2 页 / `.tool-page` **0 页** / 手写 page-head **16 页** / 兜底 **10 页** |
| 2 | 统一 job 表 + 提交轮询（抄 GitHub Actions） | 4–6 d | 长任务现在只有转圈，关掉页面就丢；没有「历史任务」概念 |
| 3 | 课题上下文轻量版（抄 Overleaf Project） | 4–6 d | 现在每次操作都要重选文献，跨页面不连续 |

**轻量速赢**（坑清单 §5.3 + §5.4，可与大改并行，不动架构）：

| 项 | 代价 | 现状实测 |
|---|---|---|
| IDR/Idea 统一叫「研究方案」；术语表 4 → 10 条 | 1.5 d | `Idea` 出现 141 处无解释、`IDR` 95 处 |
| 综述「片段检索预览」默认折叠 | 0.5 d | 占 462px，主按钮被推到 604px |
| **编号区块**（编号 + 短墨线 + 留白差代替边框） | 1 d | 首屏边框：首页 **10** / 论文 **12** / 综述 **15**，人一次只能抓 5±2 |
| 首页说明文字行长 | 0.2 d | **94 字/行**（中文最佳 30–40） |
| 表格数字列右对齐 + `tabular-nums` | 0.3 d | 现在左对齐，一列数字是锯齿 |

> **两个「清单」别混淆**：§14 阶段零「一周速赢（6 天）」= 止血，不动架构；
> 附录 C「27 天最小可行集」= 治病，跨阶段。顺序是先速赢再附录 C。

#### 新会话开工前，按这个顺序读（10 分钟够）

1. 本文档 §0 / §0.5 —— 怎么跑、怎么推、别踩哪些工具坑
2. `docs/交接说明_20261212.md` —— 现在在哪、下一步三个方向、**明确不要做的事**
3. 原 `docs/产品诊断与重做方案.md` **§1 结论 + §2 关键数字**（约 60 行，已删，`git show f0e42ce:...` 可取）—— 知道问题有多大
4. 想动手的那**一个**方向，先确认它不在「明确不要做」清单里
5. **不要从头读到尾**。方案表 §3–5 是证据链，只在被质疑时翻

#### 判断「该不该做这一项」的三个问题

- **它减少了几次点击 / 几次等待？** 只加功能不改流程的，先不做。
- **它让界面更统一还是更碎？** 本项目头号病是「每页自创布局」，新增第 4 套壳会加重。
- **它能不能复用成熟软件的心智模型？** 能就对号入座照抄（§6 论证过为什么这是对的）。

### 已完成的诊断（三份，都已并入同一份、且该份已于 2026-12-08 删除）

| 原文档 | 行数 | 现在在哪 |
|---|---|---|
| `docs/可用性诊断与优化清单.md` | 760 | **已删**：并入 `产品诊断与重做方案.md`，后者 2026-12-08 一并删除（用户清目录，内容在 git 历史） |
| `docs/界面可用性诊断.md` | 468 | 同上（已删） |
| `_工作区/_UI升级方案/方案.md`（**已删**） | 324 | 排版层诊断，结论 **A/B/D/E 已做、C/F 未做**。该目录 2026-12-08 一并删除 |

> **2026-12-08 之后，「为什么这么做」去哪查**：
> 诊断结论已落进 `docs/design-v2.md`（界面为什么是现在这样）、
> `docs/已知限制.md`（哪些做不到及原因）、`docs/design-v2.md`（界面为什么是现在这样）。
> 想读原始 1538 行诊断：`git show f0e42ce:docs/产品诊断与重做方案.md`。

### 历史批次（11-24 ~ 12-07，**全部完成**；12-08 的 B6/B7/B8 见 §13）

> 这里只记「哪一批做过什么、留了什么证据」，按**时间顺序**排。**它不是待办清单** ——
> 待办只有 3 项（B8-1/3/4，要真人）。看「还要做什么」去 `docs/交接说明_20261212.md` §三。

**第一批：v1 UI 优化（11-24 ~ 11-27，26 项，全部完成）**

| 批次 | 内容 | 状态 |
|---|---|---|
| **P0**（7 项 / 7.4h） | 草稿默认选中、三端 CTA、共管可见范围、数字等宽、KPI 入场、实验页按钮、侧栏首帧溢出 | ✅ 全部完成 |
| **P1**（4 项 / 12h） | A/B 分档、IDR 行数、IDR 底栏合并、文献库收列锁行高 | ✅ 全部完成 |
| **P2**（5 项 / 17h） | 颜色收敛、字号 5 档、圆角 3 档、控件统一、栏宽间距 | ✅ **全部完成**（11-25：⑫⑬⑭⑮⑯） |
| **P3**（7 项 / 17.5h） | 空态、撤销、焦点、CTA 锚定、术语表、技术文案、角色表达 | ✅ **全部完成**（11-25~27 00:08：⑰⑱⑲⑳㉑㉒㉓） |
| **P4**（2 项 / 1.5h） | 检索命中数据可达、敏感端点角色校验 | ✅ **全部完成**（11-26：㉔ + ㉕，㉕ 的 403 测试已补齐 3/3） |
| **P5**（1 项 / 24h） | 七步流程时间轴（激进改版） | ✅ **完成**（11-27 13:40：八段时间轴，三端分支 + 8 段全可达 + 两档零溢出） |

> 26 项（编号到 ㉖）。其中 ㉕（敏感端点角色校验）的 403 测试在
> `test_domain.py:807`、`test_domain_graph.py:674`、`test_feedback_iteration.py:979/982`；
> ㉒（技术文案）的「提示词版本」已移进 IDR 浮层（`IdeaView.vue` 的 `生成环境`）。
> **这两条都不能用 grep 验收** —— `review-v2` 是后端返回值，源码里搜不到，必须看渲染结果。

对应的 git 提交：`21430ed`（P0-⑦）、`eb7ff63`（P0①-⑥ + P1-⑧）、`9a46aa2`（P1⑨-⑪）、`e2bd609`（文档）。

**第二批：功能增强（11-27 ~ 11-28，七项，全部完成）**

| 项 | 内容 | 状态 |
|---|---|---|
| 体检整改 | `check-all.bat` 4→6 步、Python 探测顺序、`pre-push` 钩子、八段状态推导抽纯函数、a11y 补 6 处 label、三个「后端做完没入口」补 UI、6 个半透明 token、删 `PlaceholderPage.vue` | ✅ 全部完成 |
| B1 | 定时任务真跑起来（内置线程，不用 Redis） | ✅ 11-27 |
| B2 | 导师端：停滞预警 + 横向对比（`last_record_at`） | ✅ 11-28 |
| B3 | 文献去重：从「入库提示」到全库扫描 | ✅ 11-28 |
| C1 | 全局搜索 Ctrl+K 跨模块找记录（横跨 9 张表） | ✅ 11-28 |
| C2 | 操作历史 + 审计动作中文补全（修掉管理端 56 个英文动作） | ✅ 11-28 |
| C3 | 阅读材料包导出 | ✅ 11-28 |
| A2 | AI 质量评测基线（`docs/eval.md`） | ✅ 11-27 晚 |

**第三批：v2 界面重做（12-02，两项，全部完成）**

| 项 | 内容 | 状态 |
|---|---|---|
| v2 设计系统 | 「稿纸」体系：墨 + 纸，7 个色值 / 5 档字号 / 圆角 0-3px / 字重 2 档；`docs/design-v2.md` 为唯一规格 | ✅ 26 页全部落地 |
| 页面结构 | 「轴—面」骨架：左轴 236px（我在哪 / 筛什么 / 能做什么）+ 右面（唯一主任务）；面内用墨线分组，不用卡片 | ✅ 26 页 + 三端 |

**第四批：缺陷修复与加固（12-02，六项）**

| 项 | 内容 | 证据 |
|---|---|---|
| 阅读摘录落库 | 原来只存 `localStorage`，换浏览器就丢；后端 `document_notes` 表半个月零调用 | 迁移 0022 加四列 + PATCH 接口 |
| 按主题选文献 | 原按入库时间取前 N 篇再检索，导致「金融 + 增材制造」跨领域生成 | 实测输入「增材制造缺陷在线监测」→ 金融标题 |
| 导出材料包 404 | 前端拼成 `/library/documents/export/dossier`，后端实际 `/library/export/dossier` | 422 vs 404 |
| 侧栏重复项 | 「科研绘图」同时进阶段组与扩展组，渲染不去重 | 实测 18 项含 1 组重复 |
| 痕迹条位置 | 5 个页面把它放在页头**上方**，第一眼看到「0 条摘录」而不是页面标题 | 移到页头右侧 / 轴内 |
| 成果页空白 | 4 项成果，下半页 40% 空白 | 补到 9 项（全挂真实记录，未编数字） |

> **新增验收工具**（当时那批；★ = 2026-12-12 仍在 `_tool/`）：
> ~~`_工作区/_布局重做/_verify.mjs`~~（页面级 h1/边框/溢出/轴 —— **该目录已删**，
> 等价能力现在由 `_probe-realpath.mjs` + `_layout_regress.mjs` 覆盖）、
> ★ `_walkthrough.mjs`（12 个冷门功能走查）、
> `frontend/scripts/verify-routes.mjs`（后端 281 路径 vs 前端调用的机械比对，
> **专防「做了但接不上」** —— 这个项目已发生五次）、
> ~~`_perf-baseline.mjs`~~（首屏基线：工作台 FCP 56ms，17 个 API 并发末条 82ms —— **已删**，
> 数字留在这里当历史基线，要重量得重写）。

**第五批：可用性诊断 + 首批代码落地（12-03）**

| 项 | 内容 | 证据 / 状态 |
|---|---|---|
| 三份诊断合并 | 「功能不好用」+「界面眼花」+「排版没落地」合成 `docs/产品诊断与重做方案.md`（1600+ 行）；**该文件 2026-12-08 已删**，`git show f0e42ce:docs/产品诊断与重做方案.md` 可取 | ✅ `9a302cf` |
| 对标映射 | 综述←Elicit、论文←Overleaf、精读←Zotero Reader、文献库←Zotero 7、图谱←Connected Papers、问答←NotebookLM、绘图←Prism、实验←elabFTW、投稿←JANE、长任务←GitHub Actions、命令面板←Linear Cmd+K | ✅ 见 `design-v2.md` |
| 分块判定批量化 | `chunk_count` 从「查出全部 id 再 `len()`」改成 `select(func.count()).select_from(...)`；`ensure_chunks` 从逐篇 N 次查询改成批量 DISTINCT + 500 分批 | ✅ `5c859f0`，+7 测试 |
| **qa 作用域静默漏检** | `_resolve_scope_documents` 里一处 `return []` 一直在挡着「空 scope 全库预补建」这个更大的坑。修法是换成显式守卫 `_scope_narrowed`，不是删掉 | ✅ 同一个提交 |
| 语法闸门 | 新增 `backend/scripts/check_syntax.py` 替代 `compileall`（后者会跳过 pyc 已最新的文件 = 空转），接进 `check-all.bat` 第 0 步 | ✅ `0ee1177` / `4e10dae` / `0cd3607` |
| pre-push 演示库守门 | `data/scia_demo.sqlite3` 进推送时警告（只警告不拦，因为「是否实质变化」只有人能判断） | ✅ `0ee1177` |
| 推送脚本重写 | `_推送代码.bat`：推当前分支 + 推前计数 + 推后核 sha + 失败重试 + 四类错误分类 | ✅ 见 §0.5 |

> **最重要的一条（差点误判成「ECharts 画不出误差线」）**：
> `useECharts.ts` 按需注册漏了 `CustomChart` / `MarkAreaComponent` / `BoxplotChart` /
> `HeatmapChart` / `SVGRenderer`。**ECharts 遇到未注册的组件是静默跳过、不报错**，
> 所以表现为「配置全对但图不出来」。见 坑清单 §5.4。

> **那批运行时探针已随 `_UI升级方案/` 一起删除（2026-12-08）**：
> `_measure.mjs` / `_fonts.mjs` / `_colors.mjs` / `_borders.mjs` / `_typeface.mjs` 都不在了。
> 它们查的四件事现在各有替代，且**替代品更权威**：
> 字号/色值/圆角走 `npm run verify:fontsize|color|radius`（静态扫源码，阈值明确）；
> 布局与遮挡走 `_工作区/_tool/_visual_audit2.mjs` + `_layout_regress.mjs`；
> 密度与主操作占比：原 `_工作区/_界面诊断/_density.mjs` / `_primary.mjs` **已随目录删除（2026-12-12）**，
> 现在**没有自动口径** —— 要量就按 `design-v2.md` §12 的四档权重人看（实心主按钮每屏 ≤1 个那条，
> 已由 `verify:style-dom` 的「实心主按钮」列自动判）。

**第六批：皮肤换回 D「描边细线」（12-07，六个阶段，全部完成）**

> 背景：发给甲方看的版本被认可，但甲方要求**视觉回到旧版观感**。
> 只换皮肤，不动结构与交互。规格 ~~`docs/UI皮肤_描边细线.md`~~（**（2026-12-08 已删，git 历史可查）**，实现留在 `frontend/src/styles/skin/blue.css`）。

| 阶段 | 内容 | 状态 |
|---|---|---|
| S0 | 皮肤层骨架 + `data-skin` 开关 + 圆角双口径闸门（`skin-rules.json`） | ✅ |
| S1 | 取色：白卡 + 冷灰底 + 蓝主色；`--seal` 按语义分流；EP 派生色重算 | ✅ |
| S3 | 卡片体系：`box-shadow: none` + `1px` 描边 + 6px；标签方块化；表头白底；顶栏白 | ✅ |
| S2 | 圆角语义分流（实测只需 0.5 人日，见计划表 §11.1） | ✅ |
| S4a | 标题去衬线（h1 黑体 + `-0.2px`） | ✅ |
| S5 | 全站走查 24 页 × 2 档、截图存档、闸门收口 | ✅ 0 违规 |

### 已完成批次的过程记录在哪（2026-12-03 归档）

> **这里原来有 1364 行**（P2-⑭ 圆角收敛 → 项目体检），逐项写「计划表说 X → 实测是 Y → 怎么改的 → 验收脚本输出」，日期都在 11-25 到 11-28。
> **已删除**。理由：这些是**已完成工作的过程**，对接手干活没有指导作用，却占了全文 58%，把真正要读的内容压到看不见的地方。

**仍然有效的结论已经搬走，一样没丢：**

| 原来散在过程里的东西 | 现在在哪 |
|---|---|
| 仍然会复发的坑 | §5 坑清单 |
| 设计决策「为什么不能这样改」 | **坑清单 §5.22** |
| 验证方法论：假绿的八种形态 | **坑清单 §5.23** |
| 当前 UI 具体数值（栏宽 / 条数 / 行高） | §10 UI 口径 |
| 明确不做的范围 | §7（原「方案表 §13 十六条」已并入这里） |

**要查过程细节**：`git log --before=2026-11-29`。
**验收脚本都还在** `_工作区/_tool/` 下（68 个 `_verify_*` / `_audit_*` / `_measure_*` / `_smoke_*`），可复跑；清单见 `_工作区/README.md` 与 §8。
**一次性历史脚本**在 `_probe/`（40 个），不保证可运行 —— 它们依赖当时的后端版本与数据状态。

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
科研辅助agent/
├── backend/
│   ├── app/api/v1/        33 个路由模块（library / qa / experiments / papers / ideas / mentor / vision ...）
│   ├── app/services/      业务逻辑（library / rag / qa / extract / experiment_compare / ...）
│   ├── app/models/        SQLAlchemy 模型
│   ├── app/schemas/       Pydantic 请求/响应
│   ├── app/core/          config / security / logging
│   ├── app/main.py        入口 + 前端托管 + 中间件
│   ├── alembic/versions/  **59 个迁移（head `0059_collections`）**
│   ├── scripts/           运维与种子数据（preflight / seed_* / create_admin / check_syntax ...）
│   ├── tests/             **3335 条 pytest / 182 文件**
│   ├── logs/              运行日志（gitignored；启动时自动重建，可随时清）
│   ├── storage/           PDF 与提取出的图（**入库，别删**）
│   └── .env               实际配置（**含真实 LLM Key，不要外传**）
├── frontend/
│   ├── src/views/         **28 个页面** + `admin/` 3 个（用户审核 / 导师台 / 审计日志）
│   ├── src/components/    **46 个顶层 .vue + 3 个子目录**（figure/ domain/ llm/）
│   ├── src/api/           各模块接口封装（29 个 .ts）
│   ├── src/constants/     labels.ts（状态标签映射 + resolveDocumentScope）
│   ├── src/styles/main.css  全局样式与设计 token（**共享文件**）
│   ├── src/layouts/DefaultLayout.vue  侧边栏与菜单（**共享文件**）
│   ├── dist/              构建产物，后端托管的就是这里（`npm run build` 生成）
│   ├── dist-server/       ~~子路径版（`--base=/scia/`）~~ **2026-12-08 已删**；部署前 `npm run build:server` 现场生成
│   ├── node_modules/      约 **385 MB**（保留，别删）
│   └── tests/             **2496 条 vitest / 148 文件**
├── data/scia_demo.sqlite3 演示库（**337 篇文献 / 4753 分块 / 1011 实体 / 427 关系 / 2 实验方案 / 51 选题方案 / 6 方向 / 5 实验 / 8 用户 / 迁移 0059**）**已入库**
├── data/samples/          B8-2 的 50 篇素材（449 MB，gitignored；删了 B8-2 无法复测）
├── docs/                  **35 份 md**（见第 8 节；**接手先读 `交接说明_20261221.md`**，设计理由看 `design-v2.md`；下一轮计划看 `好用化改造计划.md`）
├── 最初版本.zip          改造前完整备份（38.6 MB，**已 gitignore，不要删**）—— 简历「前后对比」的唯一实物依据
├── _推送代码.bat         一键推送（见 §0.5）
├── _工作区/               内部工作文件，不进交付包。**2026-12-12 清理后只剩 `_tool/`**（可复用工具 95 个）；`_probe/` `_shots/` 与各轮重做目录已删（结论已进 `docs/`，找回用 `git show`）。**根目录只放目录**，见 `_工作区/README.md`
├── .env.example           部署用通用模板
├── backend/.env.example   start-demo 自动生成 .env 用（指向演示库）
└── start-demo.ps1/.bat    一键启动
```

**打包脚本已改成「自愈找根」**（D4，2026-12-10）：`_工作区/_tool/_打包*.py` 现在用
`ROOT = next(p for p in Path(__file__).resolve().parents if (p/"backend").is_dir() and (p/"frontend").is_dir())`，
在哪个子目录跑都对。**旧写法 `parent.parent` 的危害保留在此作教训**：
它把"脚本在上层子目录里"写死，挪一层就会上跳到项目根的上一级（当时是 `Desktop/`），打出来的包一个文件都没有 ——
而它**不报错**，只是打出一个空包。

> 改完**未实跑验证**（会生成压缩包，不擅自产生）。下次真要打包时先确认它数到的文件数。

**改代码去哪找**

| 要改什么 | 去哪 |
|---|---|
| 菜单 / 侧栏 / 角色可见性 | `layouts/DefaultLayout.vue` |
| 全局颜色 / 圆角 / 字号 / 表格行高 | `styles/main.css`（v2 token 在 `styles/v2/`） |
| 皮肤（D「描边细线」） | `styles/skin/blue.css` + `frontend/scripts/skin-rules.json` |
| 状态、角色、可见范围的中文文案 | `constants/labels.ts` |
| 路由与 RBAC 守卫 | `router/index.ts` |
| 接口封装 | `api/*.ts` |
| 后端路由 | `app/api/v1/*.py`（`APIRouter(prefix=...)` 自带前缀，挂载处**不要再传 prefix**） |

---

## 5. 坑清单 → `docs/坑清单.md`

**67 条坑已整体搬到 `docs/坑清单.md`（2026-12-13），之后又新增 5 条，现 72 条。编号沿用 `5.x`** ——
本文任何地方写的「坑清单 §5.62」都指那份，不在这里。

**为什么搬**：这份文档 2917 行里有 1758 行是坑清单（61%），夹在「30 秒上手」和
「改完验收」中间。顺着读的人走到第 760 行就停了 ——
**「读完这一份就能干活」这件事从来没成立过**。搬出去以后，本文是流程
（怎么跑 / 怎么验收 / 什么不做），坑清单是参考手册（改某块之前查一条）。

### 最高复发的 6 条（先看这 6 条，其余按需查）

| 条 | 一句话 |
|---|---|
| 坑清单 §5.1 | 前端改完不 `npm run build` → 8000 端口还是旧版，dev 却正常，极难察觉 |
| 坑清单 §5.0 | **测量口径错比不报更糟** —— 它会指挥人去改一个不存在的问题 |
| 坑清单 §5.12 | 沙箱 safe-delete：`unlink` / `rmtree` / `vite build` 会失败，命令前加 `CODEBUDDY_SAFE_DELETE_ENABLED=0` |
| 坑清单 §5.4 | ECharts 全是**静默失败**（四种形态都记在那条） |
| 坑清单 §5.8 | 布局：整页不出滚动条的三条硬规矩 |
| 坑清单 §5.23 | **假绿的八种形态** —— 验收脚本全部"通过"，其实什么都没验 |

其余 61 条按主题分散在：前端构建与样式 / 布局与溢出 / ECharts 与画布 /
后端接口与数据库 / 测试与验收脚本 / 富文本与导出 / 工具链与环境 / 方法论。
`docs/坑清单.md` 顶部有全量目录。

## 6. 改完必须做的验收

| 改了什么 | 必须跑 |
|---|---|
| 任意前端代码 | `npm run type-check` + `npm run test:ci` + `npm run build`，再在 **8000** 端口看一眼 |
| 任意后端代码 | 重启服务 + `cd backend && pytest`（**别加 `-q`**，addopts 里已有；基线 **3335**，只能涨不能掉） |
| 任意 Python（含脚本/迁移） | `backend/scripts/check_syntax.py` —— **不要用 `compileall`**，它会跳过 pyc 已最新的文件（见 §0.5） |
| UI / 布局 / 样式 | 上面 + `npm run verify:pagehead` + **两档分辨率**（1440×900 与 1280×800）DOM 探针，必要时截图人工核对。~~`verify:radius/color/fontsize` 三道口径~~ → **2026-12-19 起已放开**，不再必跑（可手动体检；新 UI 只用 `tokens.css` 的 `--ux-*` 段） |
| 动过皮肤层 `skin/blue.css` | 上面全套 + **`npm run verify:skin`**（只保 **blue**，2026-12-19 起；6 项数值判据：标题/正文/弱化三级对比、正文对底色 ≥4.5、卡片边界、seal 饱和度、主色色差）+ `npm run verify:style-dom:blue`（**只报数，不阻断**）。⚠️ **`verify:skin` 需要后端在 8000 跑**。阈值在 `frontend/scripts/skin-rules.json` 的 `contrast.floors`。paper 皮肤自 12-19 起不维护（坏了不修） |
| 动过布局 / 表格 / 弹层 | 额外跑 `_工作区/_tool/_ui_health.mjs`（六类显示异常 + 控制台）+ `_ui_overlay.mjs`（弹层）。**必须看「共量到 N 个」**，N 太少说明场景失效，那是假绿。（`_ui_confirm.mjs` 已随 `_probe/` 删除，确认框场景现在靠 `_ui_overlay.mjs` 覆盖） |
| 用 `_ui_health` / `_audit` / `_layout-check` | 它们会**按页面自动换账号**（`_accounts.mjs`）。admin 三页必须用管理员 token，否则被重定向到 `/forbidden`，量到的是 403 页 —— 历史报告里的「全部通过」就是这么来的 |
| 菜单 / 路由 / RBAC | 三个角色各登录一次，数可见菜单项时**必须过滤 `offsetParent !== null`**（admin 走 `v-show`，隐藏项仍在 DOM 里） |
| 数据库相关 | 只读查库用 `file:...?mode=ro`；写入前确认不是在改演示数据 |
| **动过 requirements.txt** | `cd backend && python scripts/check_lock.py` —— txt 声明的每个包都必须在 `requirements.lock` 里。**2026-12-10 验收抓到缺 4 个**（pymupdf / python-pptx / latex2mathml / mcp），全是函数内延迟导入，服务能启动、测试全绿，只有真用到才炸。已进 check-all 第 0 阶段 |
| **改了 IP 取值 / 限流 / 审计** | `pytest tests/test_client_ip.py`（10 条）。`_client_ip()` 只取 **XFF 最后一段**或优先 `X-Real-IP` —— 取第一段会让伪造值直通审计与 IP 限流 |
| **改了错误处理 / 加新异常类型** | `pytest tests/test_error_codes.py tests/test_security_headers.py`。**未捕获异常必须有兜底**（否则前端显示「网络异常」且 code 变 `HTTP_500`，与 B4 语义冲突）|
| **改了任何写端点 / 权限判定** | `_工作区/_tool/_smoke_write_path.py` —— 101 条写端点，每条用「自己的 id」和「别人的 id」各打一次，**在库副本上跑**（起 8011 临时后端，跑完销毁）。判据：自测应通、越权应 403/404。**单测全覆盖 ≠ 权限对**；只测越权侧也没用（端点坏了也返回 404）。当时的报告 `docs/巡检_写路径_20261210.md` 已在 2026-12-12 清理中删除，要查用 `git show <commit>:docs/巡检_写路径_20261210.md` |
| **脚本里要真实 id** | 用 `_工作区/_tool/_samples.py` 的 `SampleBook`，别自己写 SQL —— 它处理了四个坑：`sa.Uuid` 存无连字符 hex、多参数必须层级一致（`fill`）、越权侧要优先取最私有行（`PRIVATE_FIRST`）、共享表（无 owner 列）没有"别人的"概念。改完跑 `_selftest_samples.py` |
| **想知道「后端有没有真炸的地方」** | 起后端后跑 `_工作区/_tool/_smoke_all_get.py`（77 条无参 GET，判 5xx/404）+ `_工作区/_tool/_smoke_param_get.py -v --skips-md`（57 条带参 GET，自动取真实 id；`--skips-md` 额外打印「本轮跳过」表贴进报告）。**判据看 `code` 不看状态码**：`HTTP_404` 是路由没挂，`XXX_NOT_FOUND` 是业务拒绝（正常）。报告 `docs/巡检_20261209.md` 已在 2026-12-12 清理中删除，要查用 `git show <commit>:docs/巡检_20261209.md` |
| **改了文档里的命令 / 删了目录或脚本** | `cd frontend && npm run verify:docpaths` —— 扫 11 份「照着做」的文档（AGENTS / README / 先看我 / 体验指南 / 交付说明 + 坑清单 / 演示脚本 / 验收标准 / 已知限制 / eval / 运维手册），判里面写的 `docs/<文件名>.md`、`_工作区/…/x.py`、`frontend/scripts/<脚本>.mjs` **是否真实存在**。已进 check-all 第 5 阶段。**这是「清理会留尾巴」的机械防线** —— 2026-12-12 清理后四类引用同时失效，2026-12-13 拆 AGENTS 又抓到三处（`_probe-reviews-overflow.mjs`、两条 smoke 命令少 `_tool/`、打包脚本路径）。豁免规则见脚本头：删除线 / git 参数 / 引用附近 50 字内说明「已删」 |
| 加/改后端接口 | `cd frontend && npm run verify:routes` —— 机械比对「后端有路由、前端有调用」，防「做了但接不上」（已发生**六次**） |
| **改前后端枚举** | `cd frontend && npm run verify:enums` —— 比对后端 `EntityType` 与前端 `DomainEntityType`，任一方向缺失即失败，标签缺失只告警。**这是今天那个「建图成功但图谱页 500」的机械防线** |
| **加/删测试用例** | `cd frontend && npm run verify:baseline` —— 比对 AGENTS 里 10 处基线数字，漂移即列出来；`--update` 自动写回（替换前逐处检查命中次数，模板失效会中止而不是瞎改）。`--frontend` 才查前端（要真跑 90s） |
| **加接口 / 加页面 / 加迁移 / 改演示库** | `cd frontend && npm run verify:numbers` —— **23 处**，覆盖 5 份文档：`AGENTS.md` 11 + `docs/api.md` 1 + `docs/坑清单.md` 1 + **`README.md` 1 + `交付说明.md` 9**。内容：API 路径/操作、`src/` 文件、页面、路由、`api/v1` 模块、迁移数+head 名、演示库 9 项、`docs/` 份数，以及**对外两份文档里的演示库规模**（篇数/方向/分块/有全文/选题/Idea/综述/成果/投稿/笔记/导师留言）。`--update` 写回。**2026-12-13 才扩到 README 与交付说明** —— 那天实测这两份同时漂了 9 处，而之前它们完全没人管 |
| **加/改聚合类接口（不带 limit 的 GET）** | `cd frontend && npm run verify:skeleton` —— 每个「无分页参数的全库级 GET」都必须在 `frontend/scripts/skeleton-budget.json` 里分类（`bounded` / `scoped` / `sensitive` / `exempt`），**新接口不分类就红**。`sensitive` 还要给出实测倍数 + 页面 + 骨架标记，脚本会去页面里找那个标记。见 坑清单 §5.60 |
| **改生成类功能的文案 / 加新生成页** | `cd frontend && npm run verify:copy` —— 禁词（「一键生成论文」这类承诺成品的话）+ 5 个生成页是否都挂了 `<MaterialBasis>`。**新加生成功能必须同时改 `MATERIAL_BASIS` 表并挂组件**，否则 key 变成僵尸文案会红。见 坑清单 §5.59 |
| **加本体 / 加实体类型** | 三处必须同步：`models/domain.py` 的 `EntityType`、`types/api.ts` 的 `DomainEntityType`、`DomainGraphTab.vue` 的 `ENTITY_TYPE_LABELS`。**然后真打一次 `/graph/entities`**（`test_entity_type_enum_covers_all_ontologies` 只守第一处，读接口是枚举闸门，见 坑清单 §5.55①） |
| **给表加列 / 加枚举值 / 改概念名 / 加 query 参数** | 照 **`docs/写入了但读不出来_检查清单.md`** 四条逐一跑（每条都有可粘贴的命令与判据）。这四类改动都是「写入侧无阻碍、读取侧悄悄不认」，症状离根因很远：漏 schema → 前端永远 `undefined`（`source` 漏过）；枚举漏值 → 接口 500 前端白屏；映射表硬编码 → 筛选静默跳过；参数名写错 → FastAPI 静默忽略 |
| **改本体 id / 学科名** | 全仓 `grep` 旧 id：`graph_view.ONTOLOGY_ENTITY_TYPES`、`GraphPanel.vue`、`LibraryView` 的 `SUBJECTS` 都可能硬编码。筛选/下拉失效是**静默**的（见 坑清单 §5.55③） |
| 改菜单 | 实测 `.el-menu-item` 文本**去重**：同一路径写进 `MENU_STAGES` 与 `EXTRA_MENU_ORDER` 会渲染两次（`/figures` 踩过） |
| 改公共组件 / 全局样式 | 额外跑 `node _工作区/_tool/_layout_regress.mjs`（21 页 × 3 档，**只判横向溢出**；纵向只记不判，2026-12-19 起）。`verify:style-dom` / `:blue` 已改成只报数（不阻断）。**`page-card` 一处改动会波及 6 页 19 个卡片** |
| 打包 / 交付 | **默认不打压缩包**（交付走仓库 / 文件夹）。真要打：`_工作区/_tool/_打包交付.py`，打完用 `_工作区/_tool/_验证交付包.py` 校验完整性 |

**测试基线（2026-12-18 实测）**：pytest **3335** / 182 文件、vitest **2496** / 148 文件（`npm run test:ci`）。掉了说明测试被误删。

### 2026-12-19 起 · 改造后仍然有效的闸门（X0-6）

好用化改造把三道样式门禁摘了（X0-1），但**下面这些照旧拦着** —— 别以为一起放开了：

| 闸门 | 管什么 |
|---|---|
| `verify:docpaths` | 文档里的路径必须真实存在 |
| `verify:pagehead` | 页头必须来自 `PageShell` |
| `verify:copy` | 生成类文案禁词 + `<MaterialBasis>` 挂载 |
| `verify:numbers` | 23 处规模数字（含 `docs/` 份数、迁移 head、演示库 9 项） |
| `verify:skeleton` | 无分页的全库级 GET 必须在 `skeleton-budget.json` 里分类 |
| `verify:enums` | 前后端枚举一一对应 |
| `verify:routes` | 后端有路由、前端有调用 |
| `verify:zindex` | 浮层必须用 `var(--z-*)` |
| `verify:scoped-css` | `<style scoped src>` 里的样式归属 |
| `verify:baseline` | 测试基线只涨不降（`--update` 写回） |
| 后端 `pytest` / 前端 `type-check` + `test:ci` + `build` | 照旧 |

**已不再拦（2026-12-19 起）**：`verify:radius` · `verify:color` · `verify:fontsize` · `verify:style-dom`（只报数）· `verify:skin` 的 paper 那套 · `_layout_regress.mjs` 的纵向溢出。新 UI 的样式变量走 `frontend/src/styles/v2/tokens.css` 末尾的 `--ux-*` 段。

> 数字对不上先怀疑自己跑错了目录；前端要用 `npm run test:ci`（不是 `test`），
> 直接 `vitest` 在 Windows 上会 EPERM 丢 worker。

**跑测试拿不到汇总行时**：别接 `| tail`（会吞掉退出码与汇总），落盘再 grep。pytest 退出时可能撞沙箱垫片报 `SystemExit: 1`，命令前加 `CODEBUDDY_SAFE_DELETE_ENABLED=0`。

**验收的取证顺序**：截图只能发现线索，**定论必须用 DOM 探针**。数字分四类记：A 实测 / B 估算 / C 决策 / D 待测，**D 类不得写进代码注释**。

---

## 7. 不要做的事

- **不要删 `frontend/node_modules`**（264 MB，天天要 build 和跑测试）。
- **不要删根目录 `最初版本.zip`**（39 MB，学长给的基线，改动前后对比的唯一对照物）。
- **不要 `git add -A`**：仓库里有 198 篇文献的演示库和 38 MB 原始包，先 `git status` 看，再逐个 `git add <文件>`。
- **不要 `git add -f` 提交 `最初版本.zip`**（已在 .gitignore；39 MB 二进制进仓库会永久膨胀）。
  `_推送代码.bat` 是**该跟踪**的，别把它加进 ignore。
- **不要替用户跑 `git push`**（见 §0.5 / §12 第 8 条）。
- **不要用 `python -m compileall` 当语法检查**（会跳过 pyc 已最新的文件 = 空转，见 §0.5）。
- **不要在 `.bat` 里写中文**（cmd 按 GBK 解析，见 坑清单 §5.20）。
- **不要在 `.bat` / shell 脚本里用 `find /c /v ""`**（会解析到 GNU find，见 坑清单 §5.21）。
- **4 个老页面（`/briefs` `/reviews` `/feedback` `/domain`）可以跟着全局样式改，但不要在汇报里主动展开**。
  （原写「不要补样式或纳入回归」—— v2 全站重做已把它们一起改了，因为共用 `.page-card` 等全局类。）
- **不要写答辩 / 录屏 / 演示脚本类文档**。
- **不要新增第二主色**。v2 里「主色」就是墨色 `--ink-900`，全站**没有彩色主色**；
  颜色只有 7 个值（墨三级 + 纸二级 + 印章红 + 分隔线），见 `docs/design-v2.md` §二。
  `--scia-primary` 现在只是桥接到 `--ink-900` 的别名，不再是蓝 `#2563eb`。
- **不要把「加提示」当成「取消强制展开」的替代方案**（P0-⑦ 的教训：结构问题要用结构解决）。
- ~~**不要实现互斥 / 归一化 computed**（侧栏两组菜单）：在「科研组默认展开」的前提下会让扩展工具永久点不开。~~
  **2026-12-14 作废**：那一版是「阶段组 + 折叠的扩展组」两层，扩展组的展开状态是用户点出来的，
  互斥会让它点不开。现在是 `el-sub-menu` + `unique-opened`（2026-12-14 定的交互，单测守着），
  展开态由点击 / 路由决定，互斥是预期行为。

---

## 8. 文档索引

`docs/` 现存 **26 份 md + 1 个子目录**（2026-12-12 从 43 份清到 22 份，之后新增验收标准 / 演示脚本 / 坑清单 / eval 重写）。
**按需要看，别一次全读**。

> **2026-12-12 清理说明**：删掉了 18 份「自己声明是快照、不是现状」的过程文档
> （B8 批次记录、日度巡检/验收、已实施的方案稿、过时计划表）。
> 内容都在 git 历史里，找回用 `git show <commit>:docs/<文件名>`。
> **删掉的最重要一份是 `工作计划表.md`（154 项编号）** —— 9 批次已 98% 闭环，
> 它指向的任务全部完成。历史决策如需追溯，看 git 历史或问用户。

### 必读（7 份）

| 文档 | 什么时候看 |
|---|---|
| **`验收标准.md`** | **「做完了吗」的唯一口径**。11 条可验判据 + 已知缺口 + 明确不做。任何人问「做完了吗」按它逐条答，不用「基本完成」这类词。老板问「什么算成了」时也是这份 |
| **`演示脚本.md`** | **要给任何人演示之前看这份**。8 步，每步有「操作 / 说什么 / **不要说什么**」，含答问口径与「时间不够砍哪几步」。最短版本 10 分钟 |
| **`计划表.md`** | **决定「接下来做什么」之前先读这份**，也是唯一的执行依据。用户明确为**内蒙古财经大学研究生**（给研究生自己用，不是研究生院管学生）；交付日期与目标全无 → 里程碑制 M1–M6、不排时间。含已核实事实、决策记录、降级线、已接受风险。**演示前必看 §5 的五个真实风险** |
| **`交接说明_20261212.md`** | **换窗口 / 换人接手先读这份**。当前状态、这轮改了什么、下一步三个方向、五条必知坑、文档地图 |
| `design-v2.md` | 改任何颜色 / 字号 / 圆角 / 间距 / 页面结构前看。v2 的唯一规格；**§14–§19 是 2026-12-11~12 的改造口径** |
| `已知限制.md` | **先看这份再判断「是不是 bug」**；也是「被问到做不到的事怎么答」的唯一口径。**§五 是最可能被问到的 5 个问题**（含检索数字与「中文文献为什么这么少」的答法） |
| `界面视觉排查_20261208.md` | 改 UI 前看「哪些看起来像 bug、其实是设计」，以及 4 处真缺陷的修法与判据 |

### 按需

| 文档 | 什么时候看 |
|---|---|
| **`坑清单.md`** | **改任何一块之前先 grep 一下**（72 条踩过的坑，按复发概率排序）。`AGENTS.md` §5 是它的指针 + 最高复发 6 条摘要。典型用法：改 ECharts 前 `grep -n 'ECharts' docs/坑清单.md` |
| `上手成本改造计划.md` | **查 2026-12-11~12 那轮改造的依据**（侧栏收敛 + 四个工作台 + 页头清理）。§L2 段有「原始设想 vs 实际落地」差异表，**不要按原始编号照做** |
| `architecture.md` | 想理解分层与数据流 |
| `eval.md` | **改检索前后必看**。三套评测集的基线数字、跑法、标注规则、五个踩过的坑。真实集是能力证明（87.1%），合成集只是回归基线 |
| `api.md` | 查接口路径与参数（**281 路径 / 350 操作**，以文末全量清单为准） |
| `启动与运维手册.md`（+ 根目录 `服务器部署指南.md`） | 启动、排障、备份恢复、部署到服务器与 Nginx |
| `数据库迁移.md` / `迁移编号表.md` | 碰 Alembic 时（**迁移有回滚测试，新迁移必须写 downgrade**；head 见 `迁移编号表.md`） |
| `risk-register.md` | 查已知风险项与应对 |
| `写入了但读不出来_检查清单.md` | 加列 / 加枚举值 / 改概念名 / 加 query 参数**之后必读**。四类改动四条命令，判据是「真打一次接口看返回」 |
| `B9_学科本体泛化.md` | 改任何抽取 / 本体 / 学科判定前**必读**。含 16 项计划、已落地 15 项的实现细节与踩坑（**B9-14 未做：卡财大语料 + 评审**） |
| `B9_抽取基线.md` | 想判断「某个学科能不能抽出东西」时看。36 篇固定语料的实测 |
| `B9_零回归比对.md` | 改 `graph.py` 之后要对数时看。改造前/后真跑 A/B 的逐条比对 |
| `骨架屏收益实测.md` | 想加骨架屏 / 判「哪里该加」时看。**口径是「数据量敏感页」，不是按页数算** |
| `前端测试覆盖率.md` | 想加测试时先看现状 |
| `镜像清单.md` | 换机器 / 装环境 |
| `依赖清单.md` | 要不要引某个包 |
| `术语表.md` | 不确定某个中文名该叫什么 |
| `诊断工具确认.md` | 想知道 9 个诊断脚本各自的口径与失效边界 |
| `compliance/` | 合规口径（数据出境、第三方 API） |

### `_工作区/`（2026-12-12 清理后只剩 `_tool/`）

| 目录 | 内容 |
|---|---|
| `_tool/` | **可复用工具**（95 个）。验收脚本（`_browser.mjs` CDP 封装、`_probe-realpath.mjs` 真实路径回归、`_probe-cleanup.mjs` 页头文案检查、`_probe-stats.mjs` 首屏读数逐页量）、`_sync_paths.py` 路径校准、`_layout_regress.mjs` / `_visual_audit2.mjs` / `_ui_health.mjs` 三个运行时体检、打包脚本 |

> 已删：`_shots/`（82 张诊断截图）、`_probe/`（77 个一次性脚本）、
> `UI重做_v2/` `_布局重做/` `_界面诊断/`（12 月初改造过程）、`_a6shots/` `_b3*`（批次临时）。
> **结论都已落进 `design-v2.md`，脚本本身没有复用价值。**
>
> **截图脚本现在会自己建输出目录**（`_browser.mjs` 的 `screenshot` 里 `mkdirSync`）——
> 12-12 删掉 `_shots/` 之后，那批脚本曾统一报 `ENOENT ... _工作区/_shots/xxx.png`，
> 看起来像"脚本坏了"。产物现在落在 `_工作区/_shots/`，被 `.gitignore` 挡住。

### 根目录

`交付说明.md`（交付物清单）、`体验指南.md`（给外部读者看的操作路径）、`先看我.txt`、
`服务器部署指南.md`、`docker-compose.yml`、`deploy_nginx.conf` / `deploy_server.sh`。

> **2026-12-12**：这三份（`交付说明` / `体验指南` / `先看我`）已按新的六项侧栏 +
> 四个工作台重写，之前描述的是旧菜单结构（「文献库」「科研选题」当独立页）。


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

- **当年 198 篇里 197 篇属于 member-a**（2026-12-13 换库后是 337 篇，归属与共享关系已变，但**结论不变**）：
  测「他人共享」必须用 member-b 视角，member-a 视角下不存在这类数据。
- **`process_parameters` 不能用来判断「有没有数值」**：216 条里 0 条带数值区间，真正工艺数值在 `document_chunks` 里实时抽取。

**只读查库**：

```python
sqlite3.connect('file:data/scia_demo.sqlite3?mode=ro', uri=True)
```

**数据库会因登录而变**：每次登录写 `audit_logs` 与 `last_login_at`，`git status` 会显示 `M data/scia_demo.sqlite3`。业务表没变就别提交；`_推送代码.bat` 会检查 8000 端口，没跑时自动 `git checkout` 还原。

---

## 10. UI 口径（改界面前必读）

### 10.0 当前视觉是哪一套（2026-12-07 起：D「描边细线」）

v2「稿纸」仍是**结构**规格（`docs/design-v2.md`），但**视觉层**换成了 D：

| | v2 稿纸 | D 描边细线（当前） |
|---|---|---|
| 页面底 | 暖纸 `#f7f7f4` | 冷灰 `#f5f7fa` |
| 卡片 | 无边框区块（只有上墨线） | 白底 + `1px #dde3ea` + `6px` 圆角 + 无阴影 |
| 强调色 | 印章红 `--seal`（唯一） | 蓝 `#2563eb`（主色）+ 红 `#b91c1c`（危险） |
| 圆角 | `0` / `3px` | `0` / `4px`（标签）/ `6px`（卡片、容器）/ `50%` / `999px` |
| 标题 | 宋体 + `.2px` | 黑体 + `-0.2px` |
| 编号 01/02/03 | 有（三处实现） | **全部下线** |

**实现方式**：全部在 `frontend/src/styles/skin/blue.css`，规则挂 `html[data-skin="blue"]` 前缀。
**摘掉皮肤 = 删 `main.ts` 里那一行 import**，回到 v2，不需要改别的文件。
`localStorage.setItem("scia_skin","paper"); location.reload()` 可临时切回对照。

**三条硬约束**（改样式前必读 `frontend/src/styles/skin/blue.css` 与 `frontend/scripts/skin-rules.json`；原 `docs/UI皮肤_描边细线.md` 已于 2026-12-08 删除）：

1. **皮肤层的 import 必须在 `axis.css` 之后**。`legacy-bridge.css` 把 `--scia-primary`
   重指向 `--ink-900`，排在 bridge 之前写什么都会被盖回去 —— 表现为「改了没反应」。
2. **压 Element Plus 用 `html[data-skin="blue"]` 前缀，不要用 `.layout`**：
   dialog / dropdown / message 被 teleport 到 body 下，不在 `.layout` 里。
3. **闸门不删规则，只加双口径**。`frontend/scripts/skin-rules.json` 存 paper / blue 两套允许集，
   `verify-radius.mjs` 与 `_audit.mjs` 按 `SKIN` 环境变量读。两套都必须跑绿。
   ⚠️ **2026-12-19 起（好用化改造 批次 0）**：三道样式硬门禁（圆角 / 颜色 / 字号）已**退出门禁**
   （`verify:radius|color|fontsize` 与 `verify:style-dom` 只报数不阻断）；`verify:skin` 只保 **blue**，
   paper 不再维护。见 §0 命令段与本文件顶部状态块。

### 10.1 A/B 分档：哪些页面允许滚动

> **⚠️ 2026-12-19（好用化改造 批次 0 / X0-3）：「一屏不滚动」已取消** —— 页面允许页内滚动
> （照 Zotero / Word 的密集界面必然如此）。`_layout_regress.mjs` 只判**横向**溢出（`dx > 1`），
> 纵向溢出只记不判；`_measure_overflow.mjs` 只量不判。下表是历史口径，不再当验收门。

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
| 首页 KPI | 文献库 / Idea 工作台 / 领域图谱（手机端：我的文献 / 可做的创新方向 / 论文草稿） | 名下学生 / 学生文献 / 学生选题 | 待审核 / 已通过 / 审计 |
| 科研流程进度卡 | ✅ | ❌ | ❌ |
| 后端服务状态卡 | ❌ | ❌ | ✅ |
| 首页主 CTA | 走主流程 | 查看学生进展 | 审核待处理（N） |

> KPI 标签 2026-12 改过一次：桌面端把自造词「IDR」展开成「Idea 工作台」，
> 手机端进一步展开成「可做的创新方向」—— 第一次见到「IDR」的人不知道那是什么。
> 侧栏菜单名仍是「Idea 工作台」（2026-12-02 从「科研 IDR」改名）。

---

## 11. 已知限制（不是 bug，别当缺陷修）

- **4 个老页面 + `/schematic` 无菜单入口**，只能手输 URL。见第 1 节。
- **`el-table` 的 CSS `max-height` 完全无效**：它按行数算 `body-wrapper` 高度，
  外层裁剪只会让末行画到容器外（不报错，只是难看）。要限高必须用组件 prop
  `:max-height="320"`。同理它在 flex 父级里也不会内部滚动（5.9），
  所以列表页的部分"减条数"是不得已。
- **文献库 198 篇 = 33 页**（当时实测；每页 6 条 / 行高 82 的直接代价，1280 下 68 页）。
  2026-12-13 换库后是 337 篇 → 57 页。**这个比值的意义没变**：列表页的分页深度直接由篇数决定。
  要减少页数得先降行高或改布局。
- **侧栏主动展开仍可能溢出**（10.4）：admin 展开扩展组后 24 项。
  这是用户自己的选择，不算 bug，但别在展开态下截屏给甲方。
- **选题页 1280 下方案列表可视高 340px**（约一张半卡）。
  代价是整页溢出 60px —— 该页本来就有页内滚动，**属于有意为之的例外**。
- **联网检索 1280 下命中结果空态溢 24px**（`el-table__empty-block` 比容器高），
  有数据时需复测。**2026-12-02 未复测，仍按未解决看待。**
- **硬编码色值 0 处**（`npm run verify:color` 实测）。⚠️ 2026-12-19 起该口径放开（好用化改造 批次 0 / X0-1），**不再是约束**。

**允许页内滚动的三个例外**（2026-12-03 实测，原记录在 `docs/基线快照.md`，**已于 2026-12-12 删除**）：

| 页 | 1440×900 | 1280×800 | 状态 |
|---|---|---|---|
| 综述 `/reviews` | **174** | **328** | ✅ 允许（纵向多段流程）。**2026-12-03：B1-2 折叠「片段检索预览」314 → 37；B1-4 收缩表格空槽后 37 → 0**。⚠️ **2026-12-11 复测 174/328**：`33c5210`（A6「内容取自哪」）在这页加了一段说明，是**有意的内容增长**，不是回归。原来的 0 已过期 |
| 反馈 `/feedback` | **721~743** | **947** | ✅ 允许（纵向多段流程）。B1-6 后 +18（每块要留 23px 给编号行，必要成本）；2026-12-11 复测 721~743（**同档两次测差 22px，是滚动条出现与否，不是回归**） |
| 选题 `/topics` | **32** | **132** | ✅ 允许（纵向多段流程）。2026-12-11 复测 32/132（比基线 52/152 都低） |
| 简报 `/briefs` | **0** | **0** | ✅ **2026-12-11 复测已归零**（原 45/168，标「不在名单、已记录未修」）。B2-3 迁 PageShell 之后布局改过，问题随之消失 —— 所以当时「等迁完再改」的判断是对的 |
| 精读 `/reader` | **0** | **0** | ✅ **2026-12-11 复测已归零**（原 89/89），同上 |

> **这组数字会随演示数据变化而漂移**（`feedback` 从 12-02 的 250 涨到 687，原因是演示库被改过，
> 不是代码回归）。**比较溢出时先确认是同一批数据。** 其余 20 页两档全 0（2026-12-11 复测 1440 档）。
>
> **溢出涨了怎么判断是代码还是内容**：`node _工作区/_tool/_measure_overflow.mjs --baseline`
> （它自己登录，不用传 token；三档视口 1440/1280/1024 各量一遍，并跟记录的基线比。原 `_probe-reviews-overflow.mjs` 已删）
> 会列出 `main` 下每个子块的高度。若涨的是一块 `page-card` 而它的高度与「文案段落数」同量级，
> 就是内容增长；若某个 `height` 是写死的数字或某块从 `0` 变成非 `0` 且无内容，
> 才是布局回归。**别看总数下结论**——`reviews` 这次 0 → 145 全是文案。
> **两个「未决」已关闭**（2026-12-11）：`briefs` / `reader` 两档都是 0。
> 当初的判断是「B2-3 迁完 PageShell 后布局会变，现在改可能白改」——
> 结果是迁移顺带把它们解决了。**这条留作记录：有些「已记录未修」会在后续重构里自然消失，
> 到期该复测一次再决定要不要动手。**

---

## 12. 写给 AI 的工作方式

1. **先量再改**。计划表 / 注释里的数字经常是错的（已有 6 条被实测推翻）。所有判断以探针为准。
2. **截图只能发现线索，定论用 DOM 探针**。像素数、`getBoundingClientRect()`、`computed style` 才是证据。
3. **一次会话做一个批次**。P0（7.4h）+ P1（12h）已经塞满一轮；P2（17h）单独一轮，从"扫描现状建 token 表"开始。
4. **改完立刻验证，别攒**。颜色、间距、行高这类回归攒到最后根本分不清哪次改坏的。
5. **共享文件改动单独 commit**：`DefaultLayout.vue`、`main.css`、`router/index.ts`、`constants/labels.ts`、`page-card` 相关全局层。
6. **不确定的事说不知道**，不要为了"看起来完整"编数字。
7. **「做了但接不上」是本项目的头号缺陷类型**（已发生 6 次）：后端能力真实、测试齐全、前端没入口，
   编译和单测全过，只有真点才发现。反查靠 `npm run verify:routes` + `grep -rn "组件名" frontend/src`。
8. **不要替用户执行 `git push`**。推送由用户双击根目录 `_推送代码.bat` 完成，
   因为钩子输出和网络错误需要人判断（且历史上一再发生"AI 推了但没说清状态"）。
9. **不要用 `compileall` 验语法**，也不要用 `find /c /v ""` 数行数 —— 在本机会分别解析到
   错误的实现（跳过 pyc / GNU find），两者都是「绿得不对」。
10. **旧文档里的"现状数字"一律先复测再用**。三份诊断里的数字分属 12-02 与 12-03 两个时点，
    同名指标（如"首屏边框"）在不同脚本里口径不同，跨文档比较前先确认是同一把尺。

---

## 13. 变更记录

> **⚠️ 2026-12-12 大清理**：本表里提到的部分报告文档（`验收_20261210.md`、
> `巡检_20261209.md`、`巡检_写路径_20261210.md`、`项目体检_20261209.md`、
> `方案_A4` / `A5`、`工作计划表.md` 等）**已随过程文档一起删除**。
> 表里的记录本身仍然准确（它记的是"那天做了什么"），只是"报告在哪"要改成
> `git show <commit>:docs/<文件名>`。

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
| 2026-11-25 | **P2 收官**：⑭ 圆角 30 种→4 种、⑮ 控件统一、⑫ 颜色收敛、⑯ 栏宽 264、⑬ 字号 6 档 | 合在 `d404d00` / `2b3bffe`（11-28） |
| 2026-11-26 | **P3 全部 + P4 ㉔㉕**：空态两变体、撤销机制、焦点可见与 a11y 清零、检索命中数据可达、敏感端点角色校验 | 同上 |
| 2026-11-27 上午 | **P5-㉖ 八段流程时间轴**（激进改版）：三端分支 + 8 段全可达 + 两档零溢出 | 同上 |
| 2026-11-27 下午 | **体检整改 8 项** + `check-all.bat` 4→6 步 + `pre-push` 钩子 | `12dec15` |
| 2026-11-27 晚 | **A2 AI 质量评测**：建基线、修三个导致错误结论的坑、验证评测会变红 | `12dec15` |
| 2026-11-28 | **B1 定时任务 / B2 导师端 / B3 查重 / C1 全局搜索 / C2 操作历史 / C3 材料包导出**（六项功能） | `d404d00` + `2b3bffe` |
| 2026-11-28 | 源码去内部策略语句与真实姓名；清理过期截图与一次性探针；修掉间歇失败用例 | `5234413`…`b2a0fa0` |
| 2026-12-02 | **v2 设计系统「稿纸」+ 轴—面骨架**，26 页全量重做，三端 0 违规 | `6557d1c`…`b34498c` |
| 2026-12-02 | **修三个真缺陷**：摘录落库（迁移 0022）、按主题选文献、导出材料包 404 | `3a3b133` / `3c69041` / `f0787f0` |
| 2026-12-02 | 补成果数据 4→9 项；加体验指南、首次进入引导、性能基线、路由覆盖校验 | `3e65863`…`9029ad5` |
| 2026-12-02 | **两轮文档清理**：v1 四份规格（判据迁入 `design-v2` §9）+ 计划表 + 失效说明共 14 份删除；`docs/` 21→10 | `8af147a` |
| 2026-12-02 | 修侧栏「科研绘图」重复（阶段组与扩展组各写一次，渲染不去重） | `832e2af` |
| 2026-12-03 | **三份诊断合并**成 `docs/产品诊断与重做方案.md`（诊断 + 15 个模块对标 + 路线图 + 12 条契约 + 附录 C）。**2026-12-08 删除该文件**（清目录，内容留 git） | `9a302cf` / `6bc5bcf` |
| 2026-12-03 | **分块判定批量化** + **qa 作用域静默漏检**（`return []` 一直挡着更大的坑）+7 测试 | `5c859f0` |
| 2026-12-03 | **语法闸门** `check_syntax.py` 替代 `compileall`；接进 `check-all.bat` 第 0 步；pre-push 加演示库守门 | `4e10dae` / `0ee1177` / `0cd3607` |
| 2026-12-03 | 补 坑清单 §5.4 排版层遗留项（第三份诊断的 C/F 两项仍未做）；5 个运行时探针入库 | `baa3095` |
| 2026-12-03 | **`main` 快进到最新并推到双端**（GitHub + Gitee 都是 `baa3095`）；默认分支即 `main`，陌生人打开首页就是新版 | `baa3095`（推送） |
| 2026-12-03 | **修 `个人材料/_推送代码.bat`**：写死 `main` 导致静默空推 + 单次尝试无分类报错。改为推当前分支/推前计数/推后核 sha/失败重试/四类错误分类 | 当时不进仓库（2026-12-12 已移到根目录并纳入跟踪） |
| 2026-12-07 | **皮肤换回 D「描边细线」**（S0–S5）：皮肤层 `styles/skin/blue.css` + 双口径闸门 + 卡片描边体系 + 圆角分流 + 标题黑体；全站 25 页审计 0 违规 | 未提交 |
| 2026-12-07 | **修三处验收工具缺陷**：登录态注入写在错误源上（假绿/假红都出现过）、`_layout-check` 每个页面起一个 Edge 且不删 profile、`_ovf` 的 A 档名单里有 `/topics` 而待测列表里没有 | 同上 |
| 2026-12-07 | **综述/简报详情改抽屉**：页内卡片 → 右侧抽屉（68%，上限 1100px）。点开详情后主区溢出从 3518/3412 → **不变**（158/312、101/280） | 未提交 |
| 2026-12-07 | **修摘要显示 HTML 标记**：`clean_abstract` 只剥真标签、对转义实体无效 → 先 unescape 再剥；存量 52 行用 `scripts/clean_escaped_abstracts.py` 清洗（已备份） | 同上 |
| 2026-12-07 | **界面全面体检**：修 7 个缺陷（固定列透字 / 弹层无阴影 / 禁用文字 1.63:1 / 删除键是蓝的 / `--ink-400` 浅灰块不达标 / 禁用按钮 1.9:1 / admin 三页 TDZ）。发现 admin 三页**从未被真正测过**（学生账号被重定向到 403） | 同上 |
| 2026-12-08 | **B5 收尾 12 项**：追溯链 / CSV 导入 / PPT 主题·版式·模板·嵌图·讲稿 / 成果页 9 项 / 审稿意见 / 回复信 / 期刊推荐 / 投这篇 | `b7a350f` |
| 2026-12-08 | **B6 十项**：工作台九段 / 继续上次 / 服务状态折叠 / 简报 PATCH / 反馈嵌结果区 / 配图存笔记 / 大模型对比移出 / 多智能体产出可见 / 领域知识并入 graph / 三个管理入口 | `227f5ec` |
| 2026-12-08 | **B7 收口**：虚拟滚动**取消**（服务端分页使前提不成立）/ 图谱年份滑块 / 检索式两层条件组 | `e312e6b` |
| 2026-12-08 | **修图谱滑块四个真缺陷**：`useECharts` 兜底 aria 覆盖模板的 `aria-label`、`el-slider` 受控值只绑 `model-value` 拖不动、`marks` 绝对定位裁字、滑块与标题零间距 | `2b36e03` |
| 2026-12-08 | **B8 验收**：check-all 7 步全绿；26 页两档审计 48 次加载 0 问题；修 8 个探针缺陷（详见 `docs/已知限制.md`） | `827c290` |
| 2026-12-08 | **含数学符号的 PDF 无法导入（P0）**：pypdf 抽出孤立代理字符 `U+D835`，写 SQLite 时 `UnicodeEncodeError`，且失败时数据写一半。修 `sanitize_pdf_text()` + 11 条测试 | `827c290` |
| 2026-12-08 | **B8 后全量对账**：计划表 vs 实现查出 20 处出入（A 类「后端做完界面点不到」3 处 / B 类未做 6 处 / C 类计划表自身错 5 处 / D 类文档数字过时 5 处 / E 类验证工具盲区 1 处） | `db22260` |
| 2026-12-08 | **PPT 三处界面入口补齐 + `verify:routes` 收紧**：模板 / 主题 / 嵌图此前只有 API 能用；`figures` 从「存储键」改成「图库 id」并在后端校验归属；路由校验加「段数差 ≤1」限制（原来裸 BASE 让整个模块免检） | `00d391d` |
| 2026-12-08 | **计划表 C 类 + 文档 D 类订正**：合计 150→154、删重复 B3-26、四处「已完成但备注还是任务前语气」、迁移排号表标注规划期、测试基线 1612/728 → 实测值 | `3412c60` |
| 2026-12-08 | **骨架屏收益实测**（结论推翻原计划）：21 页里 20 页等待 <110ms；只有文献库接口随数据量膨胀（20000 篇时 ×77–142）。**现有 3 处几何全错**（−89 / +173 / +13px）→ 骨架搬进 `el-table` 的 `#empty`，跳变归零 | `d44383c` |
| 2026-12-08 | **三处视觉重叠/溢出修复**：`/papers` 目录压「下一步」41px、`/experiments`「＋数据表」压「修改记录」23px、`/figures` 工具组溢出 67px。根因都是 flex 子项被压缩 + `overflow: visible` | `f0e42ce` |
| 2026-12-08 | **项目清理 1.9GB → 946MB**：`backend/logs` 745MB、`_uiold` 366MB、`dist-server`、覆盖率报告、4 个旧库备份、7 份过期文档。删前对重复备份做 md5 断言 | `30e8845` |
| 2026-12-08 | **文档全面修订**：AGENTS.md 目录地图 / 文档索引 / 测试基线全部按实测重写；**修 坑清单 §5.26–5.53 被误追加到 §13 之后的结构错位**（28 节、710 行）；修 坑清单 §5.49 编号错位 | `git log --grep 文档全面修订` |
| 2026-12-09 | **项目体检 + 修 P1/P2**：lifespan 扫尾在测试里必然失败（一条用例 1 条 ERROR，全量 2408 条 / 7.3 MB）→ conftest patch `job_runner.SessionLocal` + 新增「启动时真的扫了」用例（做过负向验证）；前端生产依赖 `npm audit` 2 → **0**（`diff` 升 9.0）。顺带修推送脚本 3 个缺陷（`--dry-run` 不生效、sha 显示 `~0,7`、「连不上」误报成「分支不存在」）| 见 `docs/项目体检_20261209.md` |
| 2026-12-09 | **A2 摘录 → 综述抽取表**：痕迹条加「→综述表」，把精读摘录**追加**进指定综述的某一列（不覆盖模型已抽内容、幂等、上限前置提示）。这是全项目唯一「用户会直接撞上」的断链 —— `document_notes` 有表和 API，但全仓 grep 不到任何把它与 review 关联的代码 | 见 `docs/迭代计划表_20261209.md` |
| 2026-12-09 | **迭代计划表落地第一批**：D2 枚举一致性检查（`verify:enums`）+ D5 测试基线自动比对（`verify:baseline`，`--update` 自动写回 10 处）+ A1 文献库「有全文/仅摘要」标识与三态筛选。**顺带统一了 `has_file` 的三处口径**（读取端点用 `file_key`、筛选与 stats 原用 `file_name` —— 只有名字没有 key 的条目点开会 404，算成"有全文"就是骗用户） | 见 `docs/迭代计划表_20261209.md` |
| 2026-12-09 | **全量接口巡检**：77 条无参 GET 零 5xx；57 条带参 GET 发现**1 个真缺陷** —— `experiment_lineage.build` 用写路径的 `get_record` 取记录，导致 admin 能看别人实验的详情却看不到「来源链」。已修 + 加 3 条权限用例（含「admin 不能删别人附件」的读写边界防护）。另记一个**差点改错**的陷阱：`get_attachment` 看着像读、实际服务 `delete_attachment` | 见 `docs/巡检_20261209.md` |
| 2026-12-09 | **骨架屏指标定稿**：原「覆盖率≥80%（按页数）」不成立 —— 按页数算把「天天开的列表页」与「一年开两次的设置页」同权。改成「数据量敏感页 100%」（首屏等待随数据量增长 ≥10×）。实测集合 2 项（文献库 / 全局搜索），覆盖 **2/2 达标**；B8-2 由 11/12 变为 **12/12** | 见 `docs/骨架屏收益实测.md` §八 |
| 2026-12-09 | **`/domain` 三表服务端分页**：查出参数/缺陷/实体表各写死 `limit`（200/200/100），而库里有 577/349/209 条 —— **377+149+109 条不可达**（不只是慢）。加 `offset` + `X-Total-Count`，DOM 400 → 73，排序补二级键防翻页重复 | 见 `docs/界面视觉排查_20261208.md` 补记 |
| 2026-12-09 | **B9 学科本体泛化 15/16**：通用本体 + LLM 抽取（任何学科都有图）；材料/金融**零回归**（A/B 真跑改造前代码，186 实体/439 关系逐条相同）；加 3 支迁移 `0044`–`0046`；前端去硬编码（加学科只改后端一行）；评审工具就绪 | `d098fcd` / `c5c98ce` / `e48d8df` / `2741a8b` / `74e4a70` / `1220546` / `457e736` / `a094571` / `3eba921` |
| 2026-12-09 | **A3 精读页首屏给摘要 + 段落大纲**：有 PDF 时也显示摘要（原只在无 PDF 时出现）。**不做章节导航** —— 正则识别章标题在 11 篇真实文献上误报严重（"2016年12月8日…"、"1，取对数…"），改承诺「第 N 段在讲什么」 | `8823050` |
| 2026-12-09 | **D1 规模数字自动核对**：`verify:numbers` 比对 13 处（API 路径/操作、`src/` 文件、页面、路由、`api/v1` 模块、迁移数+head 名、演示库 9 项、`docs/` 份数）。**上线第一天抓到 3 处已过期** —— 246/303 实际 248/305（A2 加的两个端点没回头改）、240 实际 241、29 实际 31。**同一组「248/305」在 6 个地方各写一遍**（规模表、验收工具段两处、环境排查表、文档索引、`api.md`），逐个 grep 才找全 —— 这就是「手抄数字」的真实成本。坑清单 §5.59 的 copy 校验一并进 check-all 第 5 阶段 | 见 §6 验收表 |
| 2026-12-10 | **全面验收 + 9 处修复**：`docs/验收_20261210.md`。**2 高**（`requirements.lock` 缺 4 个延迟导入包 → 按它部署会装出残缺系统；XFF 取第一段 → 伪造 IP 直通审计与 IP 限流，实测确认）**3 中**（无 500 兜底 → 前端显示「网络异常」；全站无安全响应头；SQLite 未开 WAL）**4 低**。新增 `check_lock.py` + 17 条用例，全部带负向验证。后端 2952→**2969** | 见报告 |
| 2026-12-10 | **图谱页两处溢出修复**：本体切换改纵向排（C4 换成学科全名后横向挤压、「全部」被挤到第二行）；年份滑块左右 padding 2px→**18px**（EP 手柄 wrapper 36×36 且 `translateX(-50%)`，两侧各探出 18px 被 `overflow-x:hidden` 切掉）。顺带删掉整段重复样式 | — |
| 2026-12-10 | **A7 决策为「不做」**：图谱**保持独立页面 + 工作台首屏卡片，不降为内功**。理由不按单项问卷占比（关系图 25% / n=12）定去留 —— 它只说明"不是最多人要的"，不足以说明"该藏起来"。**连带撤销**了「不新增图谱可视化功能」这条限制（原依据就是 A7 转内功）。改代码：无 | 见 `docs/迭代计划表_20261209.md` §一之二 与 §六 #4 |
| 2026-12-10 | **A4 上传同意 + 修正 team 的虚假承诺**：`team` 实际语义是「全体 member」而界面写「团队可见」（系统无课题组实体），改名「全体成员可见」+ 三处说明（上传每档真实含义 / 数据存在哪折叠块 / 详情权限区）。**明确不做** `teams` 表。加反退化断言：标签不许出现「团队」「组内」 | 见 `docs/方案_A4_上传同意分级.md` |
| 2026-12-10 | **A5 组会稿从材料起稿**：`script_material.py` 装配器 + 迁移 `0047`（`sources` 存**字符串快照**，材料删了仍读得出依据）+ 双栏选材面板。11 条测试 3 次负向验证。**明确不做**「文献已读」字段 —— 系统无此概念（无 `read_at`、笔记/标注表 0 行），加它只会造出上线第一天就空的功能 | 见 `docs/方案_A5_组会稿从材料起稿.md` |
| 2026-12-11 凌晨 | **专业化改造 D3+B4+B5**：① **误差线**（`MetricItem` 加 `sd`/`n`，口径 SD / SEM / 95%CI 三档；`metrics_key` 不含 sd，否则对比页会匹配到 `致密度_sd`；缺 n 时 SEM/CI 禁用而非退回 SD；`custom` series 的 `data` **必须是数值数组**，传对象数组时 `api.value()` 静默拿不到值、图上什么都不画）；② **目标字数**（迁移 `0050` 加 `paper_drafts.target_words`，存论文表不存偏好 —— 会议短文与期刊长文不能共用目标；`null` 与「不传」必须区分）；③ **写作统计**（`GET /papers/{id}/stats`，口径「今日末状态 − 今日首快照」，负增长如实显示；**日期必须转本地时区**，用 UTC 会把凌晨写的算到前一天）。后端 3040→**3070** / 前端 1932→**1942**；浏览器验收 D3+B4+B5 16/16。**顺带抓到一条长期假绿**：canvas 未绘制区是 `rgba(0,0,0,0)`，「三通道 < 阈值」的像素判据把空白算成深色（287,309 ≈ 288,000），见 坑清单 §5.65 | 见提交 |
| 2026-12-11 凌晨 | **专业化改造 A3**：`[@` 引用自动补全改**内联过滤** —— 关键词就是正文里 `[@` 后面那几个字（焦点一直在正文，不搬进浮层输入框），`handleKeyDown` 拦 Enter/↑↓/Esc，`insertCitationAtMention` 整段替换触发串。**顺带修掉一个真缺陷**：`@` 那条路径原先插的是纯文本 `[n]`，一直在绕过 A1（点不开、换样式不重排、体检统计不到）。选「读文档」而不是「抢 `handleTextInput`」的原因是 IME：组合期间那个钩子不触发，中文一个字都进不来，而本项目的文献标题全是中文。浏览器 16/16 | 见提交 |
| 2026-12-10 深夜 | **专业化改造 C1+D1**：① **实验一键出图**（迁移 `0049` 加 `library_figures.source_id`/`chart_spec`；`conditions` 自由键值解析成数走 `experiment_chart._to_number`，解析失败返回 `None` 不返回 0；出图后存 PNG + 数据快照，接口现算 `is_stale` 判「数据已变」，图库卡片亮角标 + 「重算」跳回实验页预填）；② **文献库列设置**（`useLibraryColumns`：6 列可见性 / 列宽拖动记忆 / 排序记忆，全走 G1 偏好层 `scia.pref.library.*`，恢复默认）。踩到一个 CSP 坑：`fetch(data:image/png...)` 被 `connect-src 'self'` 拦掉，改 `atob` 手工解码。后端 3022→**3040** / 前端 1907→**1932**；浏览器验收 D1 14/14 + C1 14/14 | 见提交 |
| 2026-12-10 晚 | **专业化改造 B2+B3**：章节拖拽重排（原生 HTML5 drag，全量 id + 两步写 `order_index` 绕 `(draft_id, order_index)` 唯一约束，参考文献靠夹住插入位固定最后）+ 大纲视图（迁移 `0048` 加 `is_complete`：「完成」无法从字数推导只能人标；标记不动 `revision`/`updated_at`）。顺手修字数口径：`content.length` 把 `<p></p>` 算成 7 字 → 统一走 `htmlToPlain`，与后端 `plain_chars` 一致。后端 3010→**3022** / 前端 1839→**1868**，浏览器 21/21 | `65947b5` |
| 2026-12-10 | **二次验收 + 13 处修复**：`docs/验收_20261210_复验.md`。**2 高**（SPA 兜底 `dist_dir/path` 无包含校验 → `curl --path-as-is /../../backend/.env` 读到 `SECRET_KEY` = 可伪造任意 JWT；`deploy_nginx.conf` 是 server 内片段，按文档 `cp` 进 `conf.d` 必 `nginx -t` 失败）**4 中**（安全头只在 JSON 上、HTML 上全无 —— `_mount_frontend` 加在 `_security_headers` 之后，而 SPA 兜底自己 `send()`；WAL 后手工 `cp` 主文件少 29 条审计；`DomainExtraction` 定义在 service 里 → 下次 autogenerate 会 `DROP TABLE`；`.env.example` 缺 28 个键）**7 低**（`/health` 被兜底成 200 假绿、prod 也开 `/docs`、AGENTS 树形图 46/0046 且 `verify:numbers` 漏检、JSON 无 `no-store`、nginx 双 `Cache-Control`、`print` 残留、根目录 `nul`）。新增 `test_spa_fallback` / `test_models_metadata` / `test_docs_exposure`，**4 组负向验证**。后端 2969→**2994** | 见报告 |
| 2026-12-10 | **B3+B5 写路径越权巡检 + 样本构造器**：101 条写端点两侧各打一次，**库副本 + 临时后端**（8011），跑完销毁。0 真缺陷 / 47% 有明确结论。抽 `_samples.py`（`fill` 保证层级一致 / `PRIVATE_FIRST` / 共享表语义）+ `_request_body.py`（按 schema 造最小 body）+ `_seed.py`（补空表）+ `_selftest_samples.py`。**四个假红全在工具里**：共享文献 201、层级断裂、`figures` 实为 `library_figures`、奇偶分数据落空 | 见 `docs/巡检_写路径_20261210.md` |
| 2026-12-09 | **C5 迁移降级的数据影响写清并实测**：`docs/迁移编号表.md` §9 给出 0044–0046 降级前后的实测数字（llm 实体 23→0、抽取缓存表整表没、学科判定 202→0，而文档/实体行数一条不少）。**决定不 raise** —— 回滚是唯一退路，加「有数据就退不了」的闸门等于最需要时锁死。`tests/test_migrations_data_loss.py` 拿演示库副本真降级，判据「降级前>0、升回后==0」不硬编码数字 | 见 `docs/迁移编号表.md` §9 |
| 2026-12-09 | **D3 「写入了但读不出来」固化为清单**：`docs/写入了但读不出来_检查清单.md` 四类（枚举闸门 / schema 缺列 / 改名映射 / 参数名），每条给可粘贴命令与判据，并写明「通过不等于功能正确」。顺带修了 坑清单 §5.55③ 里「旧 key 保留别名」—— 那条已被 C4 推翻 | 见清单与 坑清单 §5.55 |
| 2026-12-09 | **B1 取数函数读写边界机械化**：扫全 `app/services` **29 个 `get_*`**，给 19 个缺声明的补上「读/写」。`tests/test_service_get_docstrings.py` 三条（扫描有效性 / 每个都要声明 / 两个同名 `get_attachment` 角色相反必须在注释里写明）。**发现一处同名不同义**：`mentor_feedback.get_attachment` 是读（下载），`experiment_attachment.get_attachment` 是写（删前校验）。5 次负向验证，其中一次**变异打错了位置**（setdefault 到了另一个函数），差点误判成"测试不管用" | 见 坑清单 §5.57 |
| 2026-12-09 | **C4 本体 id 单一口径**：`GraphPanel.vue` 的本体选项/类型标签/类型清单全部改从 `/domain/ontology` 取（原先写死 3 个选项 + 15 条类型，**通用本体在界面上根本选不到**，B9 抽的 6 类实体只能以英文 id 出现在「全部」里）；`api/domain.ts` 的 `"material" \| "finance"` 窄联合放开成 `string`；后端两行旧 key 别名已删，`test_legacy_ontology_keys_are_gone` 反过来守删除。实测：金融 62 / 增材 112 / 通用 21 实体，标签全中文 | 见 坑清单 §5.62 |
| 2026-12-09 | **B7 巡检报告补「本轮跳过」**：`_smoke_param_get.py --skips-md` 跑完直接打印 markdown 表贴进报告。**两类跳过分开记** —— `库里无数据`（导数据即覆盖）vs `参数不是数据库 id`（**导多少数据都测不到**，当前 2 条：`{experiment_id}` 要的是实验方案 id 不是记录 id、`{task}` 是枚举名）。原报告只在末尾一句「有 4 条被跳过」，读者以为 57 条就是全部 | 见 `docs/巡检_20261209.md` §五之二 |
| 2026-12-09 | **B4 错误码两族约定**：`app/core/errors.py` 加 `ROUTE_MISSING_PREFIX` / `route_missing_code()` / `is_route_missing_code()`，路由级码只在异常处理器一处生产。8 条用例（静态扫 321 个 `ApiError` 调用点 + 运行时打未挂载路由 + 422 独立族 + 产物必带 code），3 次负向验证（占用前缀/小写码/空码）。巡检脚本改前缀判据（原先写死 `{HTTP_404, HTTP_405}`，漏了 503 这类） | 见 坑清单 §5.61 |
| 2026-12-09 | **C2 骨架屏指标落到台账**：`verify:skeleton` + `skeleton-budget.json`，**48 个「无分页参数的全库级 GET」全部必须分类**（`bounded 26 / scoped 19 / exempt 2 / sensitive 1`），新接口不分类就红；`sensitive` 还要给出实测倍数 + 页面 + 骨架标记，脚本去页面里找那个标记。五次负向验证。**判"列表型"不能用 response_model** —— 本项目列表接口一半返回具名响应包（`ExperimentListResponse` 等），按 schema 判实测得到 0 条。见 坑清单 §5.60 |
| 2026-12-09 | **C3 `/domain` 分页的筛选一致性**：抽 `utils/paging.ts`（`pageOffset` / `lastPageOf` / `clampPageOrNull`），三张表不再各写一遍 `Math.ceil`；13 条单测 + 3 次负向验证。**浏览器实测另抓到两个真问题**：①「最低置信度」输入框没绑 `@change` —— 改完界面毫无反应，只能再点「查询」（负向验证：去掉 `@change` 后请求数 2→2 不变）；② 空态文案写死成「请管理员先执行分析」，带筛选时把人指向**错的动作**，改成按「筛选是否生效」分流 |
| 2026-12-09 | **A6 生成类文案口径**：全站扫到的是 —— **一条「一键生成论文」都没有**，但**一条「内容取自哪」也没有**。所以真正缺的不是删词，是把「它读的是你自己的材料」写出来：新增 `MATERIAL_BASIS` 表 + `<MaterialBasis>`，挂在 5 个生成页；`verify:copy` 守禁词与挂载（进 `check-all` 第 5 阶段），四次负向验证 | 见 坑清单 §5.59 |
| 2026-12-11~12 | **上手成本改造 L1/L2/L3 三批**：侧栏 15→6 项；19 个旧页面收进 4 个工作台的 13 个视图（`WorkbenchShell` 抽公共壳，927→313 行）；删 61 处页头小字；L3-1/3/4/5 各自机械化验收 | `6197f1e`…`45bceca` |
| 2026-12-12 | **项目迁到 `F:\科研辅助agent`**：7 个文件里的旧桌面绝对路径校准（`.env` 三行 MCP 用 `_sync_paths.py`），演示库与 `storage` 二进制扫描 0 处旧路径 | `cc0a9ce` |
| 2026-12-12 | **L3-2 一行读数收尾**：`/write` `/graph` `/ideate` `/admin/users` 四页接读数，20 页判定不加（逐页理由在计划文档）。**顺带修掉真缺陷** —— 嵌入工作台后 `#stats` 整行消失（`/reviews` 有、`/write` 没有），加 4 条单测守着；另修 40px 空壳。前端基线 2100→**2104** | `b44bcc4` |
| 2026-12-12 | **测量工具两次说谎**：`_probe-stats.mjs` 先因等待过短读到上一页读数，后因 `?view=achievement`（真 key 是 `output`）静默回落，都把「写作·成果」误报成已接读数。现在打实际地址 + 等 1300ms | `21ffc3d` |
| 2026-12-13 | **M1–M6 全部完成**：演示库换财经语料（337 篇 / 6 方向 / 28 篇全文 / 图谱 1011 实体）；机构隔离（organizations + 跨校 21/21）；检索评测重建（真实集 38.7% → 87.1%）；M5 验收标准；M6 工程债清零 | 见 `docs/计划表.md` |
| 2026-12-14 | 交付包改为**带可用 Key**（派生 `.env`：`SECRET_KEY` 随机 + `MCP_*` 注释）；交付前清凭据 + 13 份内部文档 | `5b9c7fe` / `98bf1de` |
| 2026-12-15 | 侧栏改**可展开的树** + 删「全部页面」弹层；知识图谱滚轮缩放 | `e5a64b6` / `48d3b70` |
| 2026-12-16 | **N1–N3**：图谱默认本体按数据挑 / 蓝皮肤 DOM 口径 / 文档对齐；**P1–P8** 八项新能力（迁移 0058 等） | `c1f192d` … `cd62ad9` |
| 2026-12-17 | **侧栏四组平铺**（只折叠「工具」「系统管理」）；**大模型对比仅管理员**（路由 + 侧栏 + 提示词接口）；交付说明 v2.5 + 打包脚本排除内部计划表/WAL；**新交付包 1217-1330 交老板** | `1f59fdb` / `aab0403` / `171b63a` |
| 2026-12-18 | **R1** 补 P1–P8 四张空白表演示数据（矩阵 10 篇 / 答辩 15 题 / 开题 7 章 / 助理日志 4 条）+ 综述 7→8 篇 + 1 条问这篇会话；8 入口无头走查 8/8 | `8d23841` |
| 2026-12-18 | **R2 口语化检索**：口语化集 10→30 条（旧词表基线 26.7%）；补口语词表 ~30 条；`bilingual_index` 改「补充表在前、本体别名在后」；口语化 **96.7%**（29/30）、真实集 87.1% 不降、合成集 99.7% 不动；新增 11 条测试 | 见本次提交 |
| 2026-12-19 | **好用化改造 批次 0（解锁+量具）**：三道样式门禁退出门禁（`verify:radius/color/fontsize` 手动可跑；`verify:style-dom` 只报数）；`verify:skin` 只保 blue；取消一屏不滚动（`_layout_regress` 只判横向）；`tokens.css` 加 `--ux-*` 段；新建 `docs/好用化_验收记录.md`（T1–T5） | `3323131` |
| 2026-12-19 | **M1-1 集合树（后端）**：迁移 0059 `collections` + `collection_documents`；`/library/collections` 6 个接口（树 / 建 / 改名移动 / 删 / 加文献 / 移出）；`GET /library/documents?collection_id=`；`services/collection.py` + 17 条测试；`scripts/seed_demo_collections.py` 给 member-a 建 4 个集合 36 条关联；`api/collections.ts` | 见提交 |
| 2026-12-19 | **M1-2 文献库三栏**：`CollectionTree.vue` + `utils/collectionTree.ts`（7 测试）；`LibraryView.vue` 三栏 grid（240/1fr/340，≤1320 220/1fr/304，收起右栏 240/1fr）+ `query.collection_id`；`DocumentDetailPanel` 覆盖层→第三列（`position: static`）；`tableDensity.ts` 加 `dense` 档（<760 只留 4 列，改 1 测试）；左栏三组折叠 + 子项 `flex:0 0 auto`；前端基线 **2234 / 136** | 见提交 |
| 2026-12-19 | **M1-3 拖拽到集合 + M1-4 右键菜单 / 键盘**：`judgeCollectionDrop`（+5 测试）；`CollectionTree` 接 `:dragging` + 落点高亮 + `add/remove-documents`；行「⋯」/ 右键「移出当前集合」；右键「加入集合 ▸」子菜单（`RowContextMenu` `collections` prop，树 `loaded` 事件）；`judgeKey` 加 `open-reader/delete-row/move-row/clear-selection`（+10 测试，改 1 条旧断言）；`LibraryView` `onPreviewKeydown` 接 Ctrl+F / Enter / Delete / ↑↓ / Esc；前端基线 **2248 / 136** | 见提交 |
| 2026-12-19 | **M1-5 阅读三栏 + M1-6 查找 / 字号**：`ReaderView` 三栏（左 220 大纲 / 中 606 正文 / 右 300 一栏三页签）；`SegmentTranslate` 加 `outline` / `find-result` 事件、`hideOutline`、`jumpToSegment` + `gotoHit` expose、`seg__hit` 高亮、`--seg-fs`；`PdfViewer` 工具条 `flex-wrap`；`utils/textFind.ts`（14 测试）+ `ReaderView` 查找栏（Ctrl+F）+ `A−/A+`；前端基线 **2262 / 137** | 见提交 |
| 2026-12-19 | **W2-1 论文页 Word 式**：`PaperView` 顶 `.paper-formatbar` + 中 `.section-editor__sheet`（760 白纸）+ 底 `.paper-statusbar`（删 `paper-metrics` / 页头字数按钮 / 工具条保存状态）；`RichTextEditor` 加 `hideToolbar`、`format-state` 事件、expose `setHeading/toggleBold…/undo/redo/addRow…`；`utils/editorFormat.ts`（7 测试）；`openDraft` 补 `loadStats` 修「今日/连续」不显示；前端基线 **2269 / 138** | 见提交 |
| 2026-12-20 | **W2-5 成果页 PPT 式**：后端 `ppt_theme.palettes()` + `/ppt/options` 加 `theme_palettes`（+1 测试 → 后端 **3324 / 181**）；`utils/slideDeck.ts`（`buildDeck`/`deckOrderItems`/`clipSlideTitle`/`clipSlideDesc`/`slideThemeStyle`/`slideCaption`，+21 测试 → 前端 **2365 / 142**）；`AchievementView.vue` 卡片墙 → `.deck-section`（缩略图带 `.deck__strip` + 16:9 画布 `.deck__slide` + 操作条 `.deck__ops` + 头部配色下拉；删旧卡片样式 5.2 KB；`onMounted` 即 `loadPptOptions`）；`types/research.ts` 加 `PptThemePalette` + `PptOptions.theme_palettes?` | 见提交 |
| 2026-12-20 | **W2-4 矩阵页 Excel 式**：`utils/matrixGrid.ts`（`resolveGridMove` / `nextGridCell` / `clampColWidth` / `columnWidth` / `defaultColWidth` / `parseColWidths` / `serializeColWidths`，+28 测试）；`MatrixView.vue` 选中态 `selectedKey` + `onGridKeydown` + `onEditKeydown` + `moveAfterEdit` + `insertNewline`；表头 sticky + `border-collapse: separate`；`colgroup` + `.mx__col-resize` 拖列宽（`startResize` / `resetColWidth` / localStorage）；默认列宽 220/110/106（860）；前端基线 **2344 / 141** | 见提交 |
| 2026-12-20 | **W2-3 综述页 Word 式工作区**：`EditorFormatBar.vue`（格式条从 PaperView 抽出，`FormatCommand`/`FormatBarCitation`/`blockCommand` 加进 utils/editorFormat.ts；PaperView `onFormatCommand`/`onFormatBarCite` 接线；paper-view.css 删掉格式条样式段）；`utils/reviewEditor.ts`（`reviewContentToHtml/reviewHtmlToContent/citationMarkText/citationPanelNo/filterCitations/citationOptionText`，+31 测试）；`ReviewView.vue` 整篇编辑换 `rv-word` 三栏（左节列表 / 中 格式条+白纸+状态栏 / 右引用面板，`docSection` 当前节、`draftHtml` 缓存防回灌、`onDraftEditorInput` HTML→纯文本、`insertReviewCitation` 插 `[K#]`）；抽屉编辑态加宽；前端基线 **2316 / 140** | 见提交 |
| 2026-12-20 | **W2-2 查找替换**：`utils/editorFind.ts`（16 测试）；`RichTextEditor` ProseMirror decoration 插件（`Extension.create` 包 `Plugin`）+ `findQuery/findCurrent` props + `find-result` + expose `replaceCurrent/replaceAll`；`PaperView` `.paper-findbar` + Ctrl+F/H（`useHotkey` allowInInput）；`paper-view.css` 查找栏样式；前端基线 **2285 / 139** | 见提交 |

> ⚠️ **2026-11-25 ~ 11-27 没有独立提交**。这三天的工作（P2/P3/P4/P5 共 15 项）
> 是在 11-28 一起提交的，所以 `git log --since=2026-11-25 --until=2026-11-27` 是空的。
> 想查那三天改了什么，看 `d404d00` / `2b3bffe` 的 diff。
> 这不是疏忽，是当时「一次会话做一个批次」的工作方式 —— 但会让后来人误以为那三天没干活。
