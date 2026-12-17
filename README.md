# 科研辅助 Agent 系统

面向研究生课题组的科研辅助 Agent 系统：文献检索 → 选题 → 文献精读（逐段对照翻译）→ 科研 Idea → 知识图谱 → 实验对比 → 论文撰写 → 投稿监测 → 成果 PPT 的全流程工具，附带 RAG 知识库问答、多智能体协作与文献检索简报。

**跨专业通用**：面向**内蒙古财经大学研究生**（6 个研究方向：金融 / 会计 / 审计 / 财政税收 / 统计学 / 数字经济），
图谱走「通用本体 + 大模型抽取」，任何学科都能建图 —— 加一个学科只需要在后端加一行，前端零改动。
提示词按「高校研究生课题组」编写，不绑定单一专业。

支持**私有化部署、多用户权限、管理员审核、数据安全与合规**。

## 目录结构

```
.
├── backend/                 # FastAPI 后端
│   ├── app/
│   │   ├── main.py          # 应用工厂 + 前端托管 + 中间件
│   │   ├── core/            # 配置、日志、缓存、口令与令牌、统一错误
│   │   ├── db/              # 引擎、会话、基类
│   │   ├── models/          # ORM 模型（用户/文献/论文/实验/成果/图库/任务 ...）
│   │   ├── schemas/         # Pydantic 模型
│   │   ├── services/        # 业务服务（rag / qa / review / paper / ppt / graph ...）
│   │   ├── prompts/         # 提示词（改文件即生效，按 mtime 重读）
│   │   └── api/v1/          # 35 个业务路由模块
│   ├── alembic/versions/    # 54 支迁移（head 0054，连续无缺号）
│   ├── scripts/             # 运维脚本（create_admin / check_syntax / seed_*）
│   ├── tests/               # 3293 条 pytest / 180 文件
│   ├── storage/             # 上传的 PDF 与提取出的图（入库，别删）
│   ├── logs/                # 运行日志（gitignored，启动时自动重建）
│   ├── requirements.txt     # 运行依赖
│   ├── requirements-ocr.txt # OCR 可选依赖（120MB，不装则扫描件只能登记不能识别）
│   └── requirements-dev.txt # 开发/测试依赖
├── frontend/                # Vue3 + TypeScript + Element Plus（中文界面）
│   ├── src/
│   │   ├── api/             # http 封装（Bearer 令牌注入/统一错误）与各模块接口
│   │   ├── stores/          # Pinia 状态（登录态 / 当前研究方向）
│   │   ├── router/          # 路由与 RBAC 守卫
│   │   ├── views/           # 34 个页面 + admin/ 3 个
│   │   ├── components/      # 54 个顶层组件 + figure/ domain/ llm/ 三个子目录
│   │   ├── composables/     # useECharts / useJobCenter / useUploadQueue ...
│   │   ├── styles/          # v2 token（v2/）+ 皮肤层（skin/blue.css）
│   │   └── layouts/         # 主框架布局（侧栏 + 菜单）
│   ├── tests/               # 2226 条 vitest / 135 文件
│   ├── scripts/             # 13 道静态口径校验（radius/color/fontsize/zindex/pagehead/
│   │                        #   copy/enums/scoped-css/skeleton/numbers/baseline/routes/docpaths）
│   ├── nginx.conf           # 生产静态服务 + /api 反代
│   └── Dockerfile           # 多阶段构建
├── data/scia_demo.sqlite3   # 演示库（337 篇 / 6 个财经方向 / 4753 分块 / 28 篇带原文，开箱即用）
├── docs/                    # 26 份文档（见下方「文档索引」）
├── _工作区/                 # 验收探针与诊断工具（不进交付）
├── docker-compose.yml       # 单机私有化编排（postgres/redis/minio/backend/frontend/worker/beat）
├── start-demo.ps1/.bat      # 一键启动（单端口 8000，自动开浏览器）
└── .env.example             # 环境变量模板（真实 .env 不入库）
```

> **当前状态：M1–M6 六个里程碑于 2026-12-13 全部完成**（财经语料换血 → 8 条主流程走查 →
> 多机构隔离与导出删除 → 检索可复跑评测 → 交付文档重写 → 五项工程债清零）。
> 「做完了吗」的判据与已知缺口见 [`docs/已知限制.md`](docs/已知限制.md)；
> 开发侧的排期与验收清单属内部资料，不在本包内。
> 下面这份 Sprint 清单是 2026-11 的分期记录，已完成的批次不再回填。

已完成 **Sprint 0 工程骨架**、**Sprint 1 认证与权限底座**、**Sprint 2 前端骨架与 B/S 打通**、**Sprint 3 文献库基础能力**、**Sprint 4 检索配置与多源接入**、**Sprint 5 简报闭环与定时任务**、**Sprint 6 RAG 分块检索与 AI 综述**、**Sprint 7 科研 Idea 生成与推送（FR3）**、**Sprint 8 闭环反馈与迭代学习（FR4）**、**Sprint 9 领域专属能力（FR5.1—FR5.4）**、**Sprint 10 多智能体协作**、**Sprint 11 / 11.5 知识库问答助手（RAG QA，含附件问答与联网兜底）**。

已具备能力（**M1–M6 于 2026-12-13 全部完成**：财经语料换血 → 8 条主流程走查 → 多机构隔离与导出删除 →
检索可复跑评测 → 交付文档重写 → 五项工程债清零。已知缺口与边界见 `docs/已知限制.md`）：

- **可用的 B/S 前端**（全中文）：登录、注册申请、工作台、文献库、检索配置、文献简报、RAG 检索与综述、科研 Idea、反馈与迭代、领域知识、**多智能体协作**、**知识库问答**、会员审核、审计日志；路由级 RBAC 守卫
- **文献库（FR2.1 / FR2.2 基础）**：PDF 上传、DOI（Crossref 官方 API）、链接、BibTeX、手工录入五类来源；元数据抽取与置信度标注；三级自动去重（DOI / 标题+年份 / 文件 sha256）；标签、星标、手动合并、编辑与删除
- **检索配置与多源接入（FR1.1 / FR1.2 基础）**：关键词组（关键词 + 同义词组 + AND/OR + 作者/期刊/年份 + 目标源 + 频率）；四源官方 API 适配器与每源连接测试；**逐源检索日志**（查询串、状态、耗时、结果数、实际生效的过滤条件、字段完整率）；可解释的相关性评分；命中一键导入文献库
- **文献简报闭环（FR1.4 / FR1.5 基础）**：基于检索命中生成简报（标题/作者/来源/摘要/相关性评分/推荐理由/链接）→ 提交审核 → 管理员通过/驳回 → **定时自动发送**；投递记录与成功率统计（区分 成功/失败/跳过）；**未通过审核一律拒绝发送**
- **RAG 检索与 AI 综述（FR2.3 基础 / FR2.5）**：**文档分块（带 char_start/char_end 锚点，可定位回原文，实测锚点回溯成功率 100%）** → 片段级可溯源检索（**两段式：词项区分度过滤 + IDF 式加权候选窗口**，避免 `audit` 这类高频词把长尾相关文献挤出候选；
  **跨语言查询扩展**：中文提问按领域词表映射为英文检索词，词表未覆盖时由大模型改写、不可用则如实降级）
  **实测（2026-12-13，财经语料）**：中文提问找英文文献 **31 条，裸检索 recall@5 只有 6.5% → 扩展后 87.1%**、MRR 0.727；
  同语言查询 334 条 99.7%（回归基线）；口语化提问 10 条 60.0%。**这三组数可一条命令复跑**（见 `docs/eval.md`）→ 大模型综述（章节/对比表/时间线/研究空白/引用列表）→ **引用校验（可溯源率 + 章节词面支撑度，不可溯源章节明确标出）**；提示词版本化落账；**未配置大模型时明确拒绝（422），不用规则拼凑内容冒充模型输出**
- **科研 Idea 生成与推送（FR3.1—FR3.4 基础）**：基于文献片段生成 Idea（问题/方法/创新点/可行性/资源/风险/相关文献字段完整）→ **四维可解释评分**（新颖性/可行性/影响面/合规，逐项给出依据与权重，模型自评分单列）→ 相关文献带 chunk 锚点**可回溯原文**；订阅偏好（标签 + 分类）自助管理，发布后按订阅匹配推送（**作者本人不推送给自己**，未配置 SMTP 的邮件记 `skipped` 不伪装成功）；收藏 / 1—5 分评分 / 评论、统计口径明示、**Markdown 与 JSON 导出**
- **闭环反馈与迭代学习（FR4.1—FR4.4 基础）**：五类产出物（Idea/综述/简报/文献/检索命中）**统一反馈入口**（结论 + 原因标签 + 自由文本，幂等且强制结构化）→ **结构化偏好库**（权重可解释，反馈修改时真正撤回旧贡献）→ **迭代日志**（改了什么、依据什么、谁批的）→ **A/B 实验**（确定性稳定分流、指标由分流+反馈复算、提升未达 10% 不给推荐结论、样本不足明确提示）→ **采纳会真正改变系统行为**（落地运行时配置并记入 `score_reason.weights`）且可回滚 → 人工干预（修正标签 / 重建索引 / **按反馈再校准评分权重** / 导出反馈样本供二期微调）全部留痕可回滚
- **领域专属能力（FR5.1—FR5.4 基础）**：受控词表驱动的**工艺参数抽取**（单位归一化、区间、限定词、中英文、越界值标记，锚点可回溯原文句子）与**缺陷自动标注**（否定语境识别：「未见裂纹」不计为存在）；**材料—工艺—参数—缺陷—性能知识图谱**（幂等建图、邻居/材料画像、≤3 跳路径推理、参数影响聚合含文献冲突标记）；**实体模块与双向链接**（实体详情/属性/度数、正向链接与反向链接 backlinks、双向链接互相跳转与浏览历史、按来源实体聚合；管理员可新建/改名/删除/**合并实体**、增删关系并可一键同时建立反向链接，全部写审计）；**人工锁定与合并映射**（锁定实体/关系 + 合并映射登记，使人工成果在「重建图谱」后仍保留并自动重套，锁定说明与保留/丢弃计数如实汇报，映射可取消）；**实验方案推荐**（按目标性能推荐参数组合，附文献证据与置信度，证据不足明确拒绝 409）+ 人工可行性评估与统计
- **多智能体协作**：主控 Agent 用大模型理解任务并分派给 **13 个专职 Agent**（检索 / 解析 / 知识库 / 综述 / Idea / 实验 / 外部工具 / 领域 / 简报 / 反馈 / 进度 / 合规安全 / 文档问答），支持指定 Agent 与**链式协作**（前序结果作为后续上下文）；每步的 Agent、状态、耗时、错误与结果全部落库可追溯，失败明确到「第几步 / 哪个 Agent / 什么原因」且绝不编造结果；管理员专属 Agent 对会员既不被路由也不可执行
- **知识库问答助手（RAG 文档问答 Agent，独立页面 `/qa`，回答流式输出）**：**证据来自三处** —— ① 你可见的文献库片段；② **会话内上传的附件**（**PDF / Word（.docx）/ 文本**，上传即抽取分块——`.docx` 取正文段落与表格、表格以 `[表格 n]` 标注，不取页眉页脚等噪声；可基于文件内容作答）；③ 库内无据时自动触发的**联网检索**（只调 arXiv / Crossref / Semantic Scholar 等官方开放接口，**不做网页抓取**，命中再经相关性过滤与重排）。回答**流式逐字返回**：提交后先在对话框出现提问气泡、其下方显示「模型思考中…」，模型开始输出即逐字替换为回答（实测首字 1.3 s，而非等整段生成完）；回答逐条给出 `[K编号]` 引用并**标注来源类型**（文献库/附件/联网），附件引用可回溯到文件内字符区间、联网引用带 DOI/URL。**库内没有相关资料时不会再直接说「无法回答」**，而是联网补充后作答（模型先判依据不足时也会联网再补一轮）。**新建会话无需填标题、范围、文献** —— 标题由 AI 依据对话主题自动生成并在回答交付后补发（不阻塞阅读）；回答附「补充与建议」（适用边界、口径差异、下一步验证）；不存在于片段的引用编号被剔除并如实统计；未配置大模型时如实报错而不编造；界面为「稿纸」体系（墨色 + 暖白纸面，无彩色主色，规格见 `docs/design-v2.md`）
- **大模型双路径**：云端 DeepSeek（OpenAI 兼容，已实测：FR2.5 引用可溯源率 100%/157、FR3.1 五条 Idea 达标）与本地 vLLM/Ollama 接口并存，密钥仅经 `.env` 注入不落代码
- **定时任务**：两条路。**本地演示走内置线程**（`SCHEDULER_ENABLED`，不依赖 Redis），周期执行「定时检索扫描」与「待发送简报扫描」；生产可用 `docker-compose.yml` 里的 Celery Beat + Worker（实测：审核通过后 40 秒自动发出）
- **合规边界**：Web of Science / Scopus / CNKI / 万方 / 微信公众号 仅登记为「需授权」，接口层明确拒绝并说明原因，**不提供任何抓取路径**；检索能力如实披露（`/rag/capabilities` 明确标注向量/混合检索未实现）
- **可见性隔离（FR2.4 基础）**：仅自己 / 团队可见 / 公开三级。拒绝方式按「是否可见」分两种 ——
  **看不见的返回 404**（不泄露「这条记录存在」），**看得见但不是自己的返回 403**，两者都写审计。
  实测：member-b 读/删 member-a 的私有文献 → 404；删 admin 的 team 文献 → 403 `PERMISSION_DENIED`
- 后端可启动，含存活探针 `/healthz`、就绪探针 `/readyz`（依赖不可用时返回 503）
- 配置全部经环境变量注入；非 `dev` 环境使用占位密钥或长度不足 32 字节的密钥会**拒绝启动**；未实现的组件配置（MinIO、OpenSearch/pgvector 后端）会快速失败而非静默降级
- **会员注册审核闭环**：注册 → 待审核 → 管理员通过（可授予角色）/驳回 → 登录；未审核账号一律无法登录
- **RBAC 权限隔离**：管理员 / 会员 / 访客三级角色；越权访问返回 403 **并写入审计日志**
- **审计日志**：登录、注册、审核、越权、文献录入/编辑/合并/删除、检索源连接测试、检索执行、命中导入、简报生成/审核/发送、片段检索、分块重建、综述生成、科研 Idea 生成/修订/发布/反馈/导出/订阅、闭环反馈提交、迭代记录、A/B 实验创建/开始/评估/采纳/回滚、人工干预与应用/回滚全量留痕，接口只读
- 口令使用 Argon2id 哈希，令牌使用 HS256 且只携带用户 id（停用账号立即失效）
- 所有 JSON 响应显式声明 `charset=utf-8`，中文不会因客户端编码假设而乱码
- Alembic 迁移 **54 支（head `0054`，编号 0001–0054 连续无缺号）**，逐支内容见 `docs/数据库迁移.md`；全部可 `downgrade`（`test_migrations_reversible.py` 逐级上下守着）。连接串从应用配置注入，不落密钥
- Docker Compose 七服务编排（postgres/pgvector / redis / minio / backend / frontend / worker / beat）+ OpenSearch 可选 profile（混合检索）
- 后端 pytest 用例 **3293 条 / 180 文件全绿**（不依赖外部数据库/Redis/libpq）；前端 vitest **2226 条 / 135 文件全绿** + `npm run build` 类型检查与构建通过
- 真实链路实测（与语料无关，仍成立）：Crossref DOI 元数据、四源连接测试、三源并行检索（150 条）、Celery Beat→Worker 周期任务、简报审核后自动发送（40 秒）、RAG 分块与可溯源检索、综述生成与**引用校验（含坏引用识别）**、科研 Idea 全流程（33/33）、闭环反馈与 A/B 迭代全流程（42/42，含采纳后权重真实生效与回滚）、**多智能体端到端**（路由到 `domain`/`compliance` 并生成带真实数据的中文汇总；协作链 `library → progress` 两步全成功）、**流式输出实测**（SSE：`user` 事件 10 ms 内到达 → 首个正文增量 1284 ms → `done` 3444 ms）、**Word 附件实测**（真实 `.docx` 70.6 KB → 抽取 30,247 字 / 45 片段，8 条 `origin=attachment` 引用带文件内字符区间）

<details>
<summary><b>历史实测记录（2026-11，旧语料「增材制造 / 材料」—— 保留是因为方法可信，数字别引用）</b></summary>

> **语料已于 2026-12-13 整体换血**（材料科学 0 篇，换成 6 个财经方向 337 篇）。
> 下面这些数字是在**旧语料**上测的，方法与结论仍然有效，但**读数已经不适用** ——
> 对外说「当前能力」时请用本节开头那三组检索指标（99.7% / 87.1% / 60.0%）与 `docs/eval.md`。

- 图谱实体模块与双向链接：实库 2538 篇文献建图 180 实体/535 关系；「扫描速度 ↔ 球化」建立反向链接后两端均标 `bidirectional=true`
- 人工锁定与合并映射：实库重建返回「保留锁定实体 3 个、恢复锁定关系 1 条、套用合并映射 1 条」，重抽出的 source 自动并回目标
- 知识库问答：实库 2538 篇 / 3942 片段，英文问题命中 8 片段、5 条引用全部可溯源且未溯源标记 0；语料无支撑的问题如实返回「资料不足」
- 附件问答 + 联网兜底：上传实验记录后提问「SPEC-7701 的孔隙率和致密度」，答出 0.8% / 99.2% 并标注引用来自附件、字符区间 0–176
- RAG 检索质量体检：40 篇随机抽样对照，整条标题作查询 Hit@1 2%→82%、Hit@8 2%→95%、MRR 0.025→0.879，锚点回溯 100%
- 跨语言检索：6 条中文查询中 5 条由 0 段 → 8 段命中（词表路径零模型调用）
- 语料摘要补齐：多源 arXiv/Crossref/OpenAlex，随机 40 篇可补 30%，实跑 150 篇补全 48 篇，摘要覆盖率 33% → 34%
- 原文补挂：给匹配文献补挂含文本层 PDF → 分块来源 `metadata`→`pdf`，检索「cubic millimetre keyhole」目标文献排名第 2

</details>

### 第三阶段新增（2026-11-20）

- **知识库页（`/knowledge`）**：检索 + 命中依据（引用键、字符区间、命中词）+ 图谱关联实体 + 一键转问答，把原先散在 `/qa` `/reviews` `/domain` 的三件事收在一页
- **检索评测**：`cd backend && python ../_工作区/_tool/_eval_rag.py` —— 三套语料（合成 344 / 真实 31 / 口语化 10），
  输出 recall@5 / recall@10 / MRR，**gold 由标题正则现查、不写死 doc id**（写死的话换语料后会算出 0，看起来像检索坏了）。
  当前基线：合成集 99.7% / 真实集 **87.1%** / 口语化 60.0%。基线数字、标注规则与五个踩过的坑见 `docs/eval.md`
  > 另有两个**同类脚本**：`backend/scripts/eval_retrieval.py` 与 `bench_retrieval.py`。
  > 前者固定 20 条查询、gold 写死 doc id，**2026-12-13 换语料后已失效**（14 个 gold 有 9 个不存在，跑出来 ≈36%）；
  > 后者只做性能基线（p50 69 ms / p95 104 ms），仍可用。**要看检索质量请用上面那一条。**
- **检索深度改写开关**：**默认开启**（2026-11-27 起）。未配大模型时自动退回词表扩展，不影响可用性；页面上可关闭以换取速度（省 1–2 秒与一次调用费用）。实测口语化查询 MRR 0.667 → 0.733
- **图谱参与检索**：查询字面命中图谱实体时，自动补「该实体 + 关系邻居」的英文检索词（`services/graph_expansion.py`）
- **实验 Agent**：按目标性能从图谱推荐参数组合，产出对照组/自变量/因变量/评价方式四要素，每条组合带证据分块；认不出目标性能时返回候选而不猜
- **MCP 外部工具**：接外部 MCP server（当前 filesystem，14 个工具），作为「外部工具 Agent」接入链路；**默认只读**，写操作需显式 `allow_write=true`
- **多模型对比**：`scripts/compare_models.py` 固定 3 类任务跑 4 个模型，自动校验 JSON 格式与条数；实测交互场景千问云端 1.5–4.0 s、本地 8B 1.1–5.3 s、DeepSeek V4 Pro 在结构化任务上 38–74 s
- **Agent 数**：11 → **13**（新增实验、外部工具）

## 快速开始

> **第一次拿到这个文件夹？先看根目录的 [`先看我.txt`](先看我.txt)** ——
> 三步：双击 `start-demo.bat` → 等浏览器打开 → 用 `admin@imut.edu.cn / Scia2026demo` 登录。
>
> 这一步是 2026-12-03 补的。原因是唯一一份真实用户访谈里，对方的第一反应是
> 「打开文件不知道点那个 😂」—— **打不开 = 所有功能都等于不存在**。
> 所以把入口压到最简，详细排查才放进手册。
>
> 之后再按顺序看这三份：
> 1. [docs/启动与运维手册.md](docs/启动与运维手册.md) —— 五分钟启动、出问题怎么排查
> 2. [体验指南.md](体验指南.md) —— **按一条线走完七个功能**：先点哪个、该看到什么、
>    哪些是「做不到」而不是「没做好」
> 3. [docs/已知限制.md](docs/已知限制.md) —— 哪些做不到、为什么、被问到怎么答
>
> 架构与接口：[docs/architecture.md](docs/architecture.md)、[docs/api.md](docs/api.md)。
> 部署：根目录 `服务器部署指南.md`（Nginx、子路径、Docker）。
> 改界面：[docs/design-v2.md](docs/design-v2.md)（色/字/圆角/结构的唯一规格）。

> **你是组员、只拿到了 git clone 的代码？** 仓库里缺两样东西，都有明确原因：
>
> | 缺什么 | 为什么 | 怎么办 |
> |---|---|---|
> | `backend/.env` | `.gitignore` 排除（不入库），但**交付包里带一份**——见下 | 包里已有可直接用的 `.env`，不用改。想换自己的 Key 就编辑它 |
> | `frontend/dist`、`dist-server` | 构建产物，入库会让每次 build 都产生几 MB 的二进制 diff | `cd frontend && npm ci && npm run build`；要部署服务器子路径版再 `npm run build:server` |
>
> **`data/scia_demo.sqlite3` 是入库的**（2026-11-14 起），clone 下来就有完整演示数据 ——
> 它和 `backend/storage/` 里的 PDF 必须同进同出，否则会出现「有 PDF 但库里查不到」的孤儿。
>
> 急着跑起来的话：
> ```powershell
> cd backend
> python -m venv .venv
> .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt   # 注意是 dev，含 pytest
> copy .env.example .env                                              # 不想用大模型就留空 Key
> cd ..\frontend
> npm ci
> npm run build
> cd ..
> .\start-demo.bat
> ```
> 另向组长索取《组员上手文档》，里面写了分支约定和样板页怎么用。

### 登录账号

| 账号 | 密码 | 权限 |
|---|---|---|
| `admin@imut.edu.cn` | `Scia2026demo` | 管理员（全部菜单 + 用户审核 + 审计日志） |
| `member-a@imut.edu.cn` | `Scia-A-2026` | 普通成员（用于演示数据隔离） |
| `member-b@imut.edu.cn` | `Scia-B-2026` | 普通成员 |

### 业务菜单（**六项，四组平铺**；2026-12-16 从树形侧栏改为平铺）

> **侧栏一级是 6 项；材料 / 构思 / 验证 / 写作 的子项直接列在组标题下**（不用点开；组标题不可点），
> 与页面顶部的页签并存、两处都能点。**全站只有「工具」还折叠成一行**（材料的 7 个工具页）。
> 上一版（12-11 ~ 12-14）把 10 个页面藏在「头像菜单 → 全部页面」弹层里，现在**弹层已删除** ——
> 所有页面都能在左侧栏直接找到。

```
工作台                          /
材料                                ← 组标题（不可点）
  列表 / 阅读 / 提问 / 笔记        （= 页面顶部的四个页签）
  工具                          ▸   （折叠的一行，点开是下面 7 项）
    文献检索 / 知识库 / 领域知识
    文献简报 / 知识图谱 / 趋势雷达 / 配图理解
构思
  选题 / 方案 / 讨论 / 开题
验证
  实验 / 绘图
写作
  综述 / 论文 / 投稿 / 成果 / 矩阵 / 答辩
消息（有未读时带红点）
─────────────────────────────
大模型对比                      （仅管理员 · 开发工具：对比模型性能、决定系统内置哪个模型）
系统管理                      ▾   （按角色显示：管理员 3 项 / 导师 1 项 / 学生不显示）
  会员审核 / 导师工作台 / 审计日志
```

**折叠规则**：只有「工具」与「系统管理」还折叠，两者不会同时展开；进入某个工具页 / 管理页时它所属的那一行自动展开。
平铺的三档行高按视口高度自动收（>860 常规 / ≤860 中档 / ≤760 紧凑），三档实测都不滚动。

| 侧栏 | 地址 | 子项 | 吸收的旧页面 |
|---|---|---|---|
| 工作台 | `/` | — | — |
| **材料** | `/material` | 列表 / 阅读 / 提问 / 笔记 + 7 个工具（折叠） | 文献库、文献精读、知识库问答、文献笔记、文献检索、知识库、领域知识、文献简报、知识图谱、配图理解 |
| **构思** | `/ideate` | 选题 / 方案 / 讨论 / 开题 | 科研选题、研究方案、多智能体协作 |
| **验证** | `/verify` | 实验 / 绘图 | 实验对比、科研绘图（含示意图 / 拼图 / 图库） |
| **写作** | `/write` | 综述 / 论文 / 投稿 / 成果 / 矩阵 / 答辩 | 检索与综述、论文撰写、投稿监测、成果展示 |
| 消息 | `/feedback` | — | 反馈与迭代 |

头像菜单现在只剩「退出登录」。大模型对比在侧栏底部单独一项（**仅管理员/开发用**，学生与导师看不到、也进不去 `/llm-compare`）；三个管理页在底部「系统管理」里按角色显示。

> **旧地址全部保留**（`/library` `/papers` `/reviews` `/topics` … 这条链上的业务页仍在 `router/index.ts` 里），
> 书签与演示脚本里的直链不受影响，打开后侧栏对应子项照样高亮。
> 从工作台进和从旧地址进，页头不同 —— 刻意保留，理由见 `router/index.ts` 注释。
> 完整设计口径见 `docs/design-v2.md` §14–§19。

> **当前完成度**（2026-12-13 复核）：**38 条前端路由**（13 个工作台视图 + 6 工具页 + 4 后台页 + 其余），
> 全部能点开、无占位页；
> 后端 **278 条路径 / 344 个操作**、13 个专职 Agent；后端测试 **3293 条 / 180 文件**、前端 **2226 条 / 135 文件**。
> **两条降级**（受客观条件限制，不是没做）：
> ① 检索的知网/万方/WoS/Scopus 需机构授权，只登记不采集；
> ② 投稿监测是手动台账，不做自动抓取（期刊系统有反爬与账号壁垒）。
>
> 被问到「为什么只能这样」时的答问话术见 [docs/已知限制.md](docs/已知限制.md)。

### 方式零：一键启动（推荐）

**单端口模式**：后端直接托管 `frontend/dist`，页面与接口同源。
  
目标机器上**不需要 Node、不需要 npm install**，只有一个进程、一个地址。

```powershell
.\start-demo.ps1              # 启动（自动生成 backend\.env，页面与接口都在 8000）
.\start-demo.ps1 -Check       # 只跑就绪度自检，不改动任何状态
.\start-demo.ps1 -Dev         # 前后端分离模式（改前端代码时用，需已装 Node）
.\start-demo.ps1 -Status      # 查看端口与健康状态
.\start-demo.ps1 -Stop        # 停止服务
```

也可以直接双击根目录的 `start-demo.bat`。

打开 **<http://localhost:8000/>**，用 `admin@imut.edu.cn` / `Scia2026demo` 登录。
  
接口文档在 <http://localhost:8000/docs> 。

**换机器/交给别人时的注意事项**

| 事项     | 说明                                                                                     |
| ------ | -------------------------------------------------------------------------------------- |
| 必备目录   | `backend/`、`data/scia_demo.sqlite3`、`frontend/dist/`、两个 `start-demo.*`                 |
| `.env` | 首次运行自动由 `backend\.env.example` 生成，无需手工复制，也不会覆盖已有文件                                     |
| Python | **3.11 ~ 3.13**（Docker 镜像固定 3.11，开发机实测 3.13）；并 `pip install -r backend/requirements-dev.txt`；可用环境变量 `SCIA_PYTHON` 指定解释器 |
| 数据库    | 默认用随包的 `data/scia_demo.sqlite3`（337 篇 / 4753 分块 / 3 关键词组）；相对路径以 `backend/` 为基准锚定，与启动目录无关 |
| 大模型    | **包里 `backend\.env` 已含可用 Key**，问答/综述/Idea 开箱即用。清空 `LLM_API_KEY` 则只剩文献库、检索、关键词跟踪 |
| Redis  | 可缺省。缺省时 `/readyz` 为 `degraded`，仅影响定时任务，不影响检索与问答                                        |

完整启动步骤、故障排查、端口说明见 **[docs/启动与运维手册.md](docs/启动与运维手册.md)**。

### 方式一：本地直跑（后端 + 前端，开发用）

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt

# 终端 1：启动后端（数据库见下文说明）
cd backend
uvicorn app.main:app --reload --port 8000

# 终端 2：启动前端（vite.config.ts 已配置 /api 与探针代理）
cd frontend
npm install
npm run dev        # 打开 http://127.0.0.1:5173
```

尚无 PostgreSQL 时可先用 SQLite 跑通（**仅用于本地体验，不能用于生产**）。
  
推荐直接复制模板，它已指向随包演示库：

```powershell
cd backend
Copy-Item .env.example .env     # 已含 DATABASE_URL / STORAGE_DIR 的相对路径配置
alembic upgrade head            # 若使用空库才需要；用演示库则跳过
python scripts/create_admin.py --email you@imut.edu.cn   # 交互式输入密码
uvicorn app.main:app --port 8000
```

验证：

```powershell
curl http://127.0.0.1:8000/healthz   # {"status":"ok",...}
curl http://127.0.0.1:8000/readyz    # 依赖未启动时为 503，属预期
```

接口文档：<http://127.0.0.1:8000/docs>

### 方式二：Docker Compose（需要 Docker Desktop）

```powershell
Copy-Item .env.example .env
python -c "import secrets;print(secrets.token_urlsafe(48))"   # 填入 .env 的 SECRET_KEY
docker compose up -d --build
docker compose exec backend alembic upgrade head
docker compose exec backend python scripts/create_admin.py --email you@imut.edu.cn
curl http://127.0.0.1:8000/readyz    # 期望 database/redis 均为 true
```

前端地址：<http://127.0.0.1:8080>（nginx 提供静态资源并把 `/api`、探针反代到后端容器）


> `create_admin.py` 会交互式要求输入密码，脚本内不含任何默认口令。首个管理员创建后，
>   
> 其余成员在 `/api/v1/auth/register` 提交申请，再由管理员在 `/api/v1/admin/users?status=pending` 审核通过。

详见根目录 `服务器部署指南.md`。

## 测试

```powershell
# 后端：3293 条用例 / 180 文件，不依赖外部数据库/Redis/libpq（SQLite 内存库 + 依赖覆盖）
# 注意：不要加 -q，pyproject.toml 的 addopts 里已有；双 -q 会吞掉汇总行
cd backend
pytest

# 前端：TypeScript 严格模式类型检查 + 2226 条单测 / 135 文件 + 生产构建
cd frontend
npm run type-check
npm run test:ci
npm run build
```

## 文档索引

> **下面这张表只列「随包发给你的」文档。** 开发侧的排期、验收判据、踩坑记录
> 属于我们内部资料，不在交付包里 —— 需要时可以单独找我们索取。

| 文档 | 用途 |
|---|---|
| [先看我.txt](先看我.txt) | **最先看这份**：三步跑起来 + 打不开怎么办 |
| [体验指南.md](体验指南.md) | **一条线走完七个功能**：先点哪个、该看到什么、哪些做不到 |
| [已知限制.md](docs/已知限制.md) | **哪些做不到、为什么**（交付必读；含被问到时的解释口径） |
| [演示脚本.md](docs/演示脚本.md) | **要给别人演示时照着走**：8 步，每步「操作 / 说什么 / 不要说什么」 |
| [启动与运维手册.md](docs/启动与运维手册.md) | 启动、排查、端口、Git 说明 |
| [服务器部署指南.md](服务器部署指南.md) | 部署到服务器、Nginx、子路径、Docker |
| [architecture.md](docs/architecture.md) | 总体架构、技术选型决策、安全设计、数据流 |
| [api.md](docs/api.md) | 接口清单（278 路径 / 344 操作） |
| [design-v2.md](docs/design-v2.md) | UI 规格：色板、字号、圆角、页面结构 |
| [eval.md](docs/eval.md) | 检索评测：三套语料、基线数字、标注规则（**可一条命令复跑**） |
| [risk-register.md](docs/risk-register.md) | 风险、影响、应对措施 |
| [数据库迁移.md](docs/数据库迁移.md) / [迁移编号表.md](docs/迁移编号表.md) | 碰 Alembic 时看 |
| [术语表.md](docs/术语表.md) | 领域术语与缩写 |

## 合规声明

- 文献数据仅通过**官方 API、授权数据源、RSS 或用户主动转发**获取，不使用任何绕过平台限制的采集方式。
- 系统不将用户数据用于任何未经授权的训练或商业用途。
- 所有密钥经环境变量注入，仓库内不含任何真实凭据。

## 运维脚本

`backend/scripts/` 下为数据维护脚本（幂等、只调官方 API、可分批续跑）。**下表只列随包发出去的脚本**；打包、诊断、布局探针等属内部工具，不在包内：

| 脚本                                                                               | 用途                       | 用法示例                                                      |
| -------------------------------------------------------------------------------- | ------------------------ | --------------------------------------------------------- |
| [create\_admin.py](backend/scripts/create_admin.py) | 创建管理员账号（密码交互输入，脚本内无默认口令） | `python scripts/create_admin.py --email boss@example.com` |


| [backfill\_abstracts.py](backend/scripts/backfill_abstracts.py) | **批量补全文献摘要**（arXiv → Crossref → OpenAlex，幂等不覆盖，补完自动重建分块） | 先探测：`python scripts/backfill_abstracts.py --limit 40 --random --dry-run`；真跑分批：`python scripts/backfill_abstracts.py --limit 300` |
  
| [attach\_fulltext.py](backend/scripts/attach_fulltext.py) | **给已有文献补挂原文 PDF**（按 DOI 归一化 → 标题匹配到库内文献，**不新建文献**、匹配不到如实报出，抽文后自动重建分块） | 先探测：`python scripts/attach_fulltext.py --dir D:\papers --dry-run --verbose`；真跑：`python scripts/attach_fulltext.py --dir D:\papers` |
| [seed\_papers.py](backend/scripts/seed_papers.py) | **批量入库真实文献**（默认 OpenAlex 官方接口，`has_abstract:true` 保证有摘要；走 `library.build_document` 落库，入库即建分块；幂等） | 先探路：`python scripts/seed_papers.py --queries "audit quality going concern" --limit 10 --dry-run --verbose`；真跑：`python scripts/seed_papers.py --limit 80 --dump-json seed_dump.json` |
| [apply\_zh\_abstracts.py](backend/scripts/apply_zh_abstracts.py) | **把中文摘要追加到 abstract 末尾**（保留英文原文，使中英文查询双向可命中；写完自动重建分块；幂等，`--force` 可修订） | 预览：`python scripts/apply_zh_abstracts.py --file zh_abstracts.json --dry-run`；真写：去掉 `--dry-run` |
| [seed\_demo\_pages.py](backend/scripts/seed_demo_pages.py) | **补示例数据**（成果 3 条 + 投稿 2 条，走 API 而非直插 SQL，幂等） | `python scripts/seed_demo_pages.py` |

补摘要脚本的实测覆盖率约 **30%**（其余为上游确实不提供摘要），详见 `docs/已知限制.md` §2.4；原文补挂已交付但**批量实挂需等课题组提供本方向原文 PDF 目录**（本机现有 PDF 均属其他领域，如实登记、不伪造覆盖率）。

> **数据源实测备注（2026-11-07）**：arXiv Atom API 对本机 IP 限流（HTTP 429/503，单次耗时 15—62 秒），Semantic Scholar 同样 429，二者均不可用于批量抓取；OpenAlex 带 `has_abstract:true` 过滤后 10/10 均返回摘要（122—289 词），响应约 1.8 秒。故 `seed_papers.py` 默认 `--source openalex`，arXiv 保留为备用通道。
