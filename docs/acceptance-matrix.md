# 验收矩阵（Acceptance Matrix）

> 契约来源：《科研Agent开发需求对接文件》→《科研辅助 Agent 技术需求规格书》
> 本文件是本项目**唯一的进度与验收状态台账**，每次迭代结束必须更新。

## 状态定义

| 状态 | 含义 |
|---|---|
| 未开始 | 尚无任何实现 |
| 进行中 | 已开始实现，未达到可验证程度 |
| 待验证 | 代码/文档已就绪，但验收证据（测试报告、人工评估）缺失 |
| 已验证 | 验收标准全部满足，且证据可复现 |
| 部分满足 | 仅满足验收标准的部分子项，备注中说明缺口 |
| 二期 | 一期范围外，按降级策略延后 |

## 里程碑对照

| 里程碑 | 内容 | 时间 | 状态 |
|---|---|---|---|
| M1 | 需求规格确认书、原型设计、架构图 | T+2 周 | 进行中（架构图、验收矩阵已完成；交互原型设计与需求规格确认书待甲方确认后定稿） |
| M2 | 可运行原型（核心功能跑通） | T+6 周 | 未开始 |
| M3 | 内测版、测试报告 | T+10 周 | 未开始 |
| M4 | 正式版、部署包、文档 | T+14 周 | 未开始 |
| M5 | 验收报告、培训 | T+16 周 | 未开始 |

---

## 一、FR1 自动检索与每日简报

| 编号 | 需求要点 | 验收标准 | 状态 | 证据 / 验证方式 |
|---|---|---|---|---|
| FR1.1 | 关键词组配置；布尔逻辑、同义词、作者、期刊、时间范围 | 配置 10 组关键词按计划检索，人工抽检召回率 ≥90% | 部分满足 | 已实现并实测：关键词组（关键词+同义词组+AND/OR+作者+期刊+年份范围+目标源+频率），规范化查询表达式可预览；按源如实记录「实际生效的过滤条件」。**定时链路已打通（Sprint 5）**：Celery Beat + Worker 实测周期任务执行成功（`dispatch-due-briefs` 成功），到期判定逻辑（daily 24h / weekly 7d）有单测覆盖。缺口：「配置 10 组 + 召回率≥90% 人工抽检」未执行（R19）；daily/weekly 的**真实 24 小时周期**未观察（仅单测 + 手动触发验证） |
| FR1.2 | 接入 Crossref / Semantic Scholar / arXiv / PubMed / WoS / Scopus / CNKI / 万方 | 每源提供连接测试与检索日志，字段完整率 ≥95% | 部分满足 | 已实现并**真实连通实测**：Crossref / Semantic Scholar / arXiv / PubMed 四源适配器 + 连接测试接口（含审计）+ 逐源检索日志（查询串、状态、耗时、结果数、生效过滤、字段完整率）+ 命中落库与去重标记。实测：3 源并行检索返回 150 条，title 完整率 100%、doi/url 100%、venue 86%、year 72%、authors 42%、abstract 8%。**缺口：WoS / Scopus / CNKI / 万方 因无授权未接入（合规设计，需甲方提供授权）；abstract 完整率 8% 未达 95%（Crossref 本就不返回多数摘要、PubMed 需 efetch 才给摘要），详见 R23；Semantic Scholar 无 Key 时会被限流（R22）** |
| FR1.3 | 微信公众号相关链接合规获取（转发 / RSS / 官方 API / 授权三方） | 提供合规说明与采集日志，链接可溯源 | 未开始 | 已在源注册表中登记为「需授权」并显式拒绝抓取；正式接入形态待甲方确认（R2），合规说明见后续 docs/compliance/ |
| FR1.4 | 每日/每周简报：标题、作者、来源、摘要、相关性评分、推荐理由、链接 | 生成 ≤10 分钟，发送成功率 ≥98% | 部分满足 | 已实现并**实测**：简报生成（时间窗内按相关性选条、跨源去重、排除既往已推送条目）、条目含全部要求字段（标题/作者/来源/摘要/相关性评分/推荐理由/链接）、投递记录与成功率统计接口。实测：生成耗时 **11 ms**（要求 ≤10 分钟）、站内通道投递成功、未配置 SMTP 时邮件记为 `skipped` 且带原因。**缺口：发送成功率 ≥98% 尚无法证明——真实邮件通道未配置、微信公众号通道未定（R2/R26）；需真实收件人样本与 7×24 统计** |
| FR1.5 | 简报审核：审核队列、驳回、修改、定时发送 | 审核留痕，审核通过后发送延迟 ≤5 分钟 | 部分满足 | 已实现并**实测**：状态机 draft→pending_review→approved→sent（**未审核一律拒绝发送，返回 409**）、审核队列查询、驳回必填原因、审核后禁止改内容、可修改标题/删条目、支持 `scheduled_send_at` 定时发送、审核与发送全量审计。实测：审核通过后由 **Celery Beat 在 40 秒**自动发出（要求 ≤5 分钟），投递记录与统计正确。缺口：定时发送的**长周期**（跨小时/跨天）未观察；驳回后「修改→重新提交」已单测覆盖 |
| FR1.6 | 会员机制：邮箱经管理员审核加入；角色分管理员/会员/访客 | 未审核邮箱无法接收，权限隔离测试通过 | 部分满足 | 已实现并**浏览器端到端实测**：注册申请→待审核拦截→管理员审核（通过可授予角色/驳回必填原因）→登录；角色级 RBAC 与越权审计。证据 [test_auth.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_auth.py) / [test_admin_review.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_admin_review.py) / Sprint 2 浏览器记录。缺口：简报「接收」链路未实现，邮箱真实性验证（验证码）未实现 |
| FR1.7 | 用户订阅管理：关键词、频率、接收时段、退订 | 用户自助管理，配置生效 ≤1 分钟 | 未开始 | 待补：订阅 CRUD + 生效时延验证 |

## 二、FR2 多人文献库管理

| 编号 | 需求要点 | 验收标准 | 状态 | 证据 / 验证方式 |
|---|---|---|---|---|
| FR2.1 | 多人上传 PDF / DOI / 链接 / BibTeX，自动抽取元数据 | 标题、作者、年份准确率 ≥95%，摘要 ≥90% | 部分满足 | 已实现并**实测**：PDF/BibTeX 文件上传、DOI（Crossref 官方 API）、链接结构解析、手工录入；字段完整率与准确率见可复现证据 [test_metadata.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_metadata.py) + 真实 Crossref 调用实测。**缺口：准确率指标需在标注集上评测（当前无标注集，见风险 R19）；PDF 标题为启发式推断（置信度 0.35—0.5，强制人工复核）** |
| FR2.2 | 自动去重、版本管理、标签、主题分类、文件夹、星标 | 重复识别率 ≥95%，支持手动合并 | 部分满足 | 已实现并实测：自动去重（DOI / 标题+年份 / 文件 sha256 三级判定，按上传者维度唯一）、标签、星标、手动合并（标签并集+缺失字段补全+来源删除+审计）、编辑与删除。**缺口：版本管理、主题分类、文件夹未实现；重复识别率 ≥95% 需标注集验证（R19）** |
| FR2.3 | 全文检索 + 向量语义检索 + 字段组合检索 | 响应 ≤2 秒，Top10 相关率人工评估 ≥85% | 部分满足 | 已实现并实测：**文档分块（带 char_start/char_end，可定位回原文）+ 片段级关键词检索**（子串匹配 + 标题加权词频打分，可解释）+ 字段组合过滤（文献集/标签/年份）+ 可溯源片段输出。实测：3 篇文献分块成功、检索命中带引用键与字符区间。**检索质量实测（实库 2538 篇 / 3942 段，2026-10-17）**：分块覆盖 2538/2538（无遗漏）、引用锚点回溯成功率 100%（抽样 41 段）、检索 p50 6—121 ms（**≤2 秒达标**）；发现并修复候选窗口缺陷 D23（详见 A85）：整条标题作查询 Hit@8 由 2% → **95%**。**缺口：BM25 与向量混合检索未实现（需 OpenSearch + pgvector，Docker 环境，见 R28）；「Top10 相关率 ≥85%」目前只有「可检索性（Hit@k/MRR）」代理指标，人工相关性评估未做（R10/R19）；跨语言检索已由 A86 的查询扩展解决（中文提问 0 段 → 命中，词表路径零模型调用），但词表外的中文表述仍需大模型改写（未配置模型时如实降级）** |
| A86 | RAG 跨语言检索（中文提问 → 英文语料） | 中文查询能检索到英文文献，且扩展词与路径如实呈现；不改变原有检索语义、不越权 | 已验证 | 新增 [query_expansion.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/query_expansion.py)：① **领域受控词表**（复用 `domain/ontology` 中英别名 + 学术表达补充表，最长优先匹配，进程内缓存）；② **大模型改写**（词表未命中时；不可用则如实降级 `mode=none`）。触发规则：先按原查询检索，**命中不足 limit 才扩展**，扩展命中排在原始命中之后；结果写入问答 `retrieval.query_expansion`、综述 `content.query_expansion`、Idea/Agent 审计。**实库实测（2538 篇英文语料）**：6 条中文查询中 5 条由 **0 段 → 8 段**命中（词表路径，零模型调用；扩展词如 scan speed / relative density / melt pool / in-situ monitoring），已命中充足的英文查询不触发扩展；**真实问答**：中文提问「扫描速度对致密度的影响机理是什么？」→ 文献库命中 8、来源仅 `library`（不再走联网兜底）、5 条引用**未溯源 0**、`insufficient=false`；用例见 [test_query_expansion.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_query_expansion.py) 10 条（词表一致性、最长优先、LLM 路径与降级、**中文查询从 0 命中到命中**、命中充足不扩展、扩展不越权） |
| A85 | RAG 检索候选质量（缺陷 D23 修复） | 常见词查询下长尾相关文献仍能进入候选并排序靠前；小范围检索不降低召回 | 已验证 | [rag.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/rag.py) 改为两段式检索：**词项区分度过滤**（命中占比 ≥ `RETRIEVAL_COMMON_TERM_RATIO`=0.4 的常见词丢弃，至少保留 1 个最低频词项，且仅当可见片段数 ≥ `RETRIEVAL_COMMON_TERM_MIN_CORPUS`=200 时启用）+ **加权候选排序**（权重 1/(1+命中数)，`RETRIEVAL_CANDIDATE_LIMIT`=2000）。**对照实测（40 篇随机抽样）**：整条标题作查询 Hit@1 2%→**82%**、Hit@5 2%→**95%**、Hit@8 2%→**95%**、MRR 0.025→**0.879**（p50 6→121 ms）；近似真实提问 Hit@8 88%→92%、MRR 0.821→0.840（p50 11→25 ms）；真实问答冒烟（DeepSeek）命中 8 段、8 条引用、**未溯源标记 0**。回归用例见 [test_chunking_rag.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_chunking_rag.py)（长尾命中、全高频词不返空、小范围不降召回、词项缺失返空 4 条） |
| A87 | 语料摘要补齐（数据侧） | 无摘要文献可批量补全官方 API 摘要，且**补完即重建分块**、可被检索；统计口径不混淆失败与「上游确实没有」 | 已验证 | 新增运维脚本 [backfill_abstracts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/scripts/backfill_abstracts.py)：多源依次尝试 **arXiv 官方 Atom → Crossref `works/{doi}` → OpenAlex**（`abstract_inverted_index` 按位置还原），**幂等且不覆盖**已有摘要；`--limit/--dry-run/--random/--delay/--min-chars` 参数化；**质量门槛**（短于 40 字或非摘要内容丢弃）；**补完自动 `build_chunks` 重建分块**（否则新摘要检索不到）；统计区分「补全成功 / 上游确实无摘要 / 请求失败」，失败原因逐类汇总；新增配置 `OPENALEX_API_URL`；纯函数用例见 [test_backfill_abstracts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_backfill_abstracts.py) 4 条。**实测**：随机 40 篇 `--dry-run` 探测覆盖率 **30%**（12/40；Crossref 命中 0——受损语料多为 Elsevier/Wiley 图书章节，上游普遍不提供摘要）；**实跑 150 篇 → 补全 48 篇（32%）**、上游确实无摘要 102、失败 0；库内摘要覆盖率 826/2538 → **874/2539（33% → 34%）**、分块 3942 → **4124**（证实分块已随补全重建）；抽查新补摘要文献的摘要词可直接检索到（3 篇中 2 篇命中，未命中那条用的是 2 个泛词查询） |
| A88 | 原文补挂（数据侧：给已有文献补挂 PDF 全文） | 元数据文献补挂原文后分块来源由 `metadata` 变为 `pdf`、全文**当场可检索**；扫描版/损坏 PDF 失败即回滚、不留痕；越权与审计留痕正确 | 已验证 | 修复此前「重复上传被丢弃 → 全文永远进不了检索」的根本原因：`upload` 对判为重复的 PDF 直接 `storage.delete`，导致实库 **0 篇有全文**。新增 [library.attach_fulltext()](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/library.py)（只接受 PDF、抽取文本短于 `MIN_FULLTEXT_CHARS`=200 视为无文本层、抽文后立即 `build_chunks` 重建分块、已有原文时替换并清理旧文件）+ 接口 [POST /api/v1/library/documents/{id}/fulltext](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/library.py)（仅本人/管理员；他人 403、不可见 404；失败写失败审计并回滚）+ 批量脚本 [attach_fulltext.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/scripts/attach_fulltext.py)（DOI 归一化优先 → `title_key` 精确匹配，**不新建文献**、匹配不到如实报出）+ 审计动作 `document.fulltext.attach`。**实库端到端实测**：给匹配文献补挂含文本层 PDF → 分块来源 `metadata`→`pdf`、检索「cubic millimetre keyhole」目标文献排名第 2 且命中块含 `55 J`，事后还原库内状态回到「有原文文献=1」。用例见 [test_fulltext_attach.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_fulltext_attach.py) 8 条（当场可检索、替换清旧、扫描版 422 不改状态、非 PDF 415、403/404/401、批量匹配规则） |
| FR2.4 | 可见范围按团队 / 个人 / 公开设置 | 越权访问测试无漏洞 | 部分满足 | 已实现并实测：角色级 RBAC + 文献三级可见性（private 仅本人 / team 已审核会员 / public 含访客）；越权读按 404 处理不泄露存在性，越权改/删/合并返回 403 并写审计。证据 [test_library_api.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_library_api.py) 4 条越权用例。**缺口：团队粒度（课题组/子组）需团队模型；「越权测试无漏洞」需独立安全测试（NFR4）** |
| FR2.5 | AI 文献综述：章节、引用、对比表、时间线、研究空白 | 给定 20 篇文献，引用可溯源率 ≥95%，人工评审合格 | 部分满足 | 已实现并**实测（含真实大模型）**：综述生成（分块 → 主题片段检索 → 大模型生成 → 结构化输出：章节/对比表/时间线/研究空白/引用列表）、**引用校验**（逐条核对引用编号是否对应真实片段 + 章节级词面支撑度）、提示词版本化落账、失败落账可排查。桩模型实测：6/6 可溯源（100%）；故意插入 [K99] 时如实判 85.71% 并标出不可溯源章节。**真实模型实测（DeepSeek deepseek-flash，V4.1-Flash 云 API）**：20 篇真实 LPBF 文献、relevance 检索命中 14 片段、生成耗时 23.2s、**引用可溯源率 100%（157/157）≥95% 达标**；过程中发现并修复推理型模型 token 预算不足导致 JSON 截断缺陷（综述 max_tokens 8000 / Idea 6000）。**缺口：人工评审合格需评审专家（R31）；章节级词面支撑度在「中文综述 vs 英文语料」场景天然偏低，词面校验不构成语义蕴含证明（R30）** |

## 三、FR3 科研 Idea 生成与推送

| 编号 | 需求要点 | 验收标准 | 状态 | 证据 / 验证方式 |
|---|---|---|---|---|
| FR3.1 | 结合文献库与用户对话生成 Idea 卡片 | 每需求 ≥5 条，人工评估可用率 ≥60% | 部分满足 | 已实现并**实测（含真实大模型）**：Idea 生成（选文献 → 补分块 → 片段检索 → 大模型结构化输出）、四维可解释评分（新颖性/可行性/影响面/合规，规则确定性计算 + `score_reason` 逐项写明依据）、相关文献带 chunk 锚点可回溯。桩模型实测：综合分 0.96、相关文献 2/2 条可溯源、`prompt_version=idea-v1`；未配置模型时 **HTTP 422 `MODEL_NOT_CONFIGURED`**（不用规则拼凑）。**真实模型实测（DeepSeek deepseek-flash）**：同一需求连续生成 **5 条（≥5 条达标）**，字段完整 5/5、相关文献 5—6 条/条均带引用锚点、总评分 0.9994—0.9998、单条耗时 19—27s。**缺口：「可用率 ≥60%」需 ≥10 名试点用户人工评估（R31）；四维评分为词面规则，在「中文 Idea vs 英文语料」跨语言场景下新颖性虚高（如实在 score_reason 标注规则口径，权重待试点标定）** |
| FR3.2 | 含问题、方法、创新点、可行性、所需资源、风险、相关文献 | 字段完整率 100% | 已验证 | Schema 强制字段（title/summary/problem/method/innovation/feasibility/resources/risks/category/tags/related_docs）并落库；实链断言全部非空且 `related_docs` 逐条含 `chunk_id` 与字符区间；字段完整率单测覆盖 [test_ideas.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_ideas.py) |
| FR3.3 | 按创新性、可实现性评分并分类推送 | 评分模型可解释，推送可按用户偏好设置 | 部分满足 | 已实现并**实测**：权重可配置的确定性评分（`score_reason` 含四维依据、权重与合成公式，模型自评分单列用于后续 A/B 对照）；订阅偏好（标签 + 分类 + 开关）自助管理；发布后按订阅匹配推送并**逐条记录**（站内 success / 邮件未配置 SMTP 时 skipped，不伪装成功），作者本人不推送给自己。实测：发布匹配 1 位会员、生成 2 条推送记录（inbox:success + email:skipped）。**缺口：推送渠道仅为站内 + 可选邮件，未接入微信/企业微信（R2/R26）；评分权重需按试点反馈标定** |
| FR3.4 | 收藏、评论、导出、分享 | 操作成功率 ≥99% | 部分满足 | 已实现并**实测**：收藏 / 1—5 分评分 / 评论（可分别提交、幂等 upsert、计数与均值实时刷新）、Markdown 与 JSON 导出（含评分依据、引用字符区间与反馈，带 attachment 文件名）、反馈与推送记录查询、越权读写拦截（非创建者改 403、访客读 404）。**缺口：「分享」未实现（待定形态：站内转发 / 链接 / 微信，R2）；「成功率 ≥99%」需内测期真实操作日志统计（R26）** |

## 四、FR4 闭环反馈与迭代学习

| 编号 | 需求要点 | 验收标准 | 状态 | 证据 / 验证方式 |
|---|---|---|---|---|
| FR4.1 | Idea / 综述 / 简报反馈入口（有用、无用、不可行、理解错误等） | 覆盖率 100%，反馈记录可查询 | 部分满足 | 已实现并**实测**：统一反馈入口覆盖 5 类目标（Idea / 综述 / 简报 / 文献 / 检索命中），结论含「有用/无用/不可行/理解错误/过时/跑题/其他」；同一用户同目标幂等 upsert；反馈记录按角色可查（会员仅本人、管理员全部）；**覆盖率接口**按目标类型给出「有明确结论的目标数 / 目标总数」。实测：Idea 覆盖率 **100%（1/1）**；前端「反馈与迭代」页 + Idea 详情抽屉内直接反馈。**缺口：综述/简报/命中三类目标的覆盖率需在实际使用中累积（接口已支持 idea/review/brief/document 四类统计）；「覆盖率 100%」需内测期推动试用（R31）** |
| FR4.2 | 原因标签 + 自由文本，进入偏好库 | 结构化存储率 100% | 已验证 | 已实现并**实测**：提交时强制「原因标签或自由文本至少一项」（否则 422），落库即结构化；偏好库按 (用户, 维度, 值) 唯一，权重 = (正−负)/(正+负) ∈ [-1,1]，正反馈沉淀主题偏好（标签/分类/主题），负反馈沉淀原因偏好；反馈被修改时**真正撤回**旧贡献（计数归零的记录直接清理）。实测：结构化存储率 **100%**、偏好库写入 `reason/缺少数据`、负反馈不产生主题偏好 |
| FR4.3 | 按反馈迭代提示词、检索策略、排序模型 | 有迭代日志；A/B 测试推荐采纳率提升 ≥10% | 部分满足 | 已实现并**实测**：迭代日志（组件/版本变化/证据/批准人）全员可查；A/B 框架含**确定性稳定分流**、指标由「分流 + 反馈」复算（不手填）、采纳门槛 10% 才给推荐结论、样本不足时明确提示；**采纳会真正落地运行时配置**（`idea.weights` 等，白名单 + 值校验），并留下可回滚快照。实测：10 名成员分流 6/5、对照组有用率 0.1667 vs 实验组 1.0（提升 499.9%）→ 推荐采纳；采纳后新生成的 Idea `score_reason.weights` 变为 `[0.4,0.3,0.2,0.1]`，回滚后恢复默认 `[0.3,0.3,0.25,0.15]`。**缺口：「推荐采纳率提升 ≥10%」是门槛逻辑而非线上实测指标，需真实模型与流量下验证（R29/R31）；检索/排序组件的迭代需先有混合检索（R28）** |
| FR4.4 | 管理员修正标签、重建索引、重训模型 | 干预留痕，回滚机制可用 | 部分满足 | 已实现并**实测**：修正标签（文献/Idea，同步维护检索用 `tags_text`，可回滚）、重建索引（重跑分块，**如实标注不可回滚**，因该操作幂等）、**按反馈再校准评分权重**（一期「重训」的规则侧实现：按正负样本维度区分度重算权重并立即生效，可回滚）、导出反馈样本（供二期真实微调，不伪造训练指标）；全部干预写 before/after 快照 + 审计。实测：标签修正→回滚恢复、重建索引→回滚被拒 409、再校准→新 Idea 采用新权重→回滚恢复默认、样本导出 12 条、干预记录含全部 7 类动作。**缺口：真实模型微调需 GPU 与标注集（R3/R29）；「重训」在一期明确为「权重再校准 + 样本导出」，不做未验证的模型训练声明** |

## 五、FR5 领域专属功能（激光加工 / 增材制造）

| 编号 | 需求要点 | 验收标准 | 状态 | 证据 / 验证方式 |
|---|---|---|---|---|
| FR5.1 | 工艺参数抽取：激光功率、波长、脉宽、频率、扫描速度、粉末材料、层厚、气氛等 | 抽取 F1 ≥0.85（基线双方确认） | 部分满足 | 已实现并**实测**：受控词表驱动抽取（12 类参数 + 粉末材料/气氛），单位归一化（kW→W、mm↔μm、kHz→Hz、℃）、区间/限定词/中英文形态、锚点 `char_start/char_end` 可回溯原文句子、幂等落库 + 审计、越界值（outlier）标记。**微型黄金集 F1 ≥0.85 断言通过**（20 例金标句：[test_domain.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_domain.py) `test_parameter_gold_set_f1_meets_threshold`，35 项领域测试全绿）。**缺口：正式验收口径（抽样规模、标注规范、评委人数）需甲方书面确认（R35）；真实文献规模评测待 Docker/PostgreSQL 环境（compose 已备，本机无 Docker，R28）** |
| FR5.2 | 缺陷本体库：球化、孔隙、裂纹、飞溅、未熔合等，支持自动标注 | 缺陷识别准确率 ≥85%，人工复核 | 部分满足 | 已实现并**实测**：缺陷本体（球化/孔隙/未熔合/飞溅/裂纹/翘曲/分层/氧化/表面粗糙/粘粉/氧化色等）+ **否定语境识别**（「未见裂纹」→ `suppressed`，不计为存在）、否定不跨子句泄漏、度量词不误报、`evidence_kind` 三态（observed/negated/suppressed）。**微型黄金集准确率 ≥0.85 断言通过**（`test_defect_gold_set_accuracy_meets_threshold`）。**缺口：人工复核与正式标注集待甲方确认（R35）** |
| FR5.3 | 材料工艺性能知识图谱，支持查询与推理 | 覆盖 ≥1000 实体，查询响应 ≤3 秒 | 部分满足 | 已实现并**实测**：建图（7 类实体：材料/工艺/参数/参数取值/缺陷/性能/性能取值；关系带证据 chunk 锚点与极性，抑制线索降极性）、幂等重建、实体检索/邻居/材料画像/路径查询（≤3 跳 BFS）/参数影响聚合（含文献冲突标记）、`entity_target=1000` 目标口径。**规模化用例直接断言查询耗时 ≤3s**（`test_graph_query_performance_at_scale`，批量构造实体后实测）。**实体模块（本次新增）**：实体详情（属性/度数/出入边与双向计数）、**正向链接 + 反向链接（backlinks）**、**双向链接标记与互相跳转（含浏览历史）**、按来源实体聚合的反向链接视图、关系证据随链接返回；管理员可人工新建/改名/改属性/删除实体、**合并实体（同类型才允许，重复三元组与自环去重并并入支持度）**、新增/删除关系（可一键同时建立反向链接以构成双向链路），全部写审计。前端领域知识页已对齐全部 21 个 `/domain/graph/*` 路由，含实体模块 UI。**实库规模实测（2026-10-16）**：对 2538 篇真实文献（arXiv/Crossref，**仅题录+摘要、无全文**）完成全库分析与建图，耗时 78.8s，得**实体 180 个、关系 535 条**——**未达 ≥1000 实体目标，如实登记为缺口**：主因是语料只有题录/摘要，实体暴露面不足；达到 1000 需引入 PDF 全文语料（现有 PDF 上传+分块链路已具备）或扩大文献库规模。**双向链接实测**：在实库对「扫描速度 ↔ 球化」建立反向链接后，两端均标记 `bidirectional=true`（forward 30 条/backward 11 条，其中双向 2 对；反链来源聚合 11 个实体） |
| FR5.4 | 实验设计辅助：按目标性能推荐参数组合 | 推荐方案人工评估可行性 ≥70% | 部分满足 | 已实现并**实测**：按目标性能（+可选材料）推荐参数组合，附文献证据、支持计数、置信度与注意事项；**证据不足时明确拒绝（409）不编造参数**；方案落库 + 人工可行性评估（5 分制，≥4 计可行）+ 统计（可行率 vs 目标 70%）。API 权限测试通过（会员 403）。**缺口：「可行性 ≥70%」需人工评审表（R31）；推荐质量依赖词表与语料覆盖（R35）** |
| FR5.5 | 顶刊/会议/专利/标准跟踪（Additive Manufacturing、Acta Materialia、JLA 等） | 更新延迟 ≤24 小时，覆盖指定源 ≥90% | 二期 | 一期范围外，按降级策略延后 |
| FR5.6 | 设备厂商与基金动态，源可配置 | 推送准确率 ≥85%，提供推送日志与准确率统计 | 二期 | 一期范围外，按降级策略延后 |

## 六、科研进度管理

| 编号 | 需求要点 | 验收标准 | 状态 | 证据 / 验证方式 |
|---|---|---|---|---|
| PG1 | 管理员配置并下发会员一对一对比任务（微信渠道） | 任务可下发且接收人可见 | 未开始 | 待补：任务模型 + 下发接口 + 微信通道 |
| PG2 | 提醒接收人按时提交任务总结与完成情况反馈 | 提醒按计划触达 | 未开始 | 待补：Celery 定时提醒 + 触达日志 |
| PG3 | 到期未完成自动向会员与管理员发送逾期提醒 | 逾期当日触发 | 未开始 | 待补：逾期扫描任务 + 用例 |
| PG4 | 接收人提交反馈后实时通知管理员 | 通知时延 ≤1 分钟 | 未开始 | 待补：事件通知链路 + 时延验证 |

## 七、多智能体协作（MA，架构交付物）

需求来源：终局交付物第 3 条「多智能体系统：主控 Agent + 检索、解析、知识库、综述、Idea、领域、简报、反馈、进度、合规安全 Agent」。

| 编号 | 需求要点 | 验收标准 | 状态 | 证据 / 验证方式 |
|---|---|---|---|---|
| MA1 | 主控 Agent 意图路由 | 自然语言任务可自动分派到合适专职 Agent，且**理由可解释** | 已验证 | [registry.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/agents/registry.py)：优先用大模型判定（输出 `{agent, reason}`），未配置/失败时回退关键词规则并**如实标注**「规则路由…（大模型路由不可用：kind）」，绝不伪装成模型决策。**真实实测**：DeepSeek 将「激光粉末床熔融孔隙缺陷与工艺参数关联」路由到 `domain`（理由：属激光加工领域缺陷本体与工艺参数知识）、将「盘点系统合规与审计状况」路由到 `compliance` |
| MA2 | 10 个专职子 Agent 落地 | 检索 / 解析 / 知识库 / 综述 / Idea / 领域 / 简报 / 反馈 / 进度 / 合规安全均可独立调用 | 已验证 | [tools.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/agents/tools.py) 十个 handler 全部复用既有服务（检索、元数据解析、文献库统计、综述、Idea、领域图谱、简报草稿、反馈与 A/B、待办盘点、审计与基线自检），不重复造逻辑；`GET /agents/catalog` 暴露职责与触发词 |
| MA3 | 多 Agent 链式协作 | 多 Agent 按序执行，**前序结果作为后续上下文** | 已验证 | [orchestrator.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/agents/orchestrator.py) 支持 `chain`：顺序执行并把 `previous` 结果传入下一步；单测断言 steps 顺序与 result 聚合；实链 `["library","progress"]` 成功（2 步全成功） |
| MA4 | 执行全过程可追溯，失败不隐藏 | 每一步记录 Agent/状态/耗时/错误；失败必须指出**第几步、哪个 Agent、什么原因**，且不产出编造结果 | 已验证 | `agent_runs` 表持久化 `route_reason / steps / result / answer / error / model / duration_ms` 并写审计 `agent.run`。单测：解析 Agent 缺 doi/url/bibtex → `status=failed`、`result=None`、error 含「第 1 步」与原因；协作链第 2 步失败即中断，第 3 步不执行且不装成功 |
| MA5 | Agent 级权限与越权防护 | 管理员专属 Agent 对会员**既不被路由也不可执行** | 已验证 | 合规安全 Agent 标记 `admin_only`；[registry.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/agents/registry.py) 的 `_candidates` 对会员过滤候选（避免必然失败的路由），`check_permission` 拦截执行并在 steps 落 `denied`；单测覆盖「会员被拒 / 管理员成功」，运行详情越权访问返回 404 |
| MA6 | 前端多智能体工作台 | 任务下发（智能路由/指定/协作链）、路由预览、执行轨迹、汇总答复、结构化结果、Agent 目录、运行历史与统计可用 | 已验证 | [AgentsView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/AgentsView.vue) + [api/agents.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/agents.ts)；`npm run build` 通过（AgentsView 11.28 kB） |
| MA7 | 文档问答 Agent（RAG QA）接入 | 问答能力既可作为独立 Agent 被路由/调用，也与独立页面共用同一实现 | 已验证 | 新增 `qa`「文档问答 Agent」（[registry.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/agents/registry.py)，Agent 总数 **11**）；工具 [tools.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/agents/tools.py) 的 `run_qa` 与 `/qa/sessions/{id}/ask` 共用 [qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa.py) 的 `answer_question`，不重复造逻辑；`GET /agents/catalog` 实机返回 11 个 Agent；单测断言 catalog 含 `qa` 且未配置模型时 Agent 如实 `failed`（`result=None`、error 含「问答失败」） |

> 说明：ADK 类第三方 Agent 框架未引入，编排为自研轻量实现（路由 + 顺序协作 + 落账），避免一期引入额外运行时依赖；如需引入标准 Agent 协议（MCP/A2A）作为二期增强。

## 七之二、知识库问答助手（RAG QA，用户追加需求）

需求来源：用户指示「拓展开发一个基于 RAG 知识库的文档问答助手智能体，创建独立页面，UI 为蓝色科研风（克莱因蓝 + 液态玻璃功能按键）」。

| 编号 | 需求要点 | 验收标准 | 状态 | 证据 / 验证方式 |
|---|---|---|---|---|
| QA1 | 数据模型与迁移 | `qa_sessions` / `qa_messages` 表 + 迁移 0011 可用 | 已验证 | [qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/qa.py)（会话含 `scope`、消息含 `citations`/`retrieval`/`model`/`prompt_version`/`latency_ms`/`error`，均带组合索引）+ [0011_qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_1300_0011_qa.py)；实库 `alembic upgrade head`（0010 → 0011）成功，`alembic current` = 0011 (head) |
| QA2 | 会话级知识范围与越权保护 | 范围（指定文献/标签/年份/全库）随会话持久化；他人会话一律 404（含管理员） | 已验证 | 新建会话持久化 `doc_ids/tag/year`（空范围记为 `doc_ids: []` 即全库）；`get_session` 对非本人一律 404（不泄露存在性，含管理员）；单测覆盖他人读/删 404、管理员越权 404、列表按本人过滤 |
| QA3 | 只依据片段作答 + 引用可溯源 | 回答必须带 `[K编号]` 且编号必须真实命中片段；未命中的剔除并如实统计；检索无命中时明确「资料不足」且**不调用模型** | 已验证 | 引用校验只保留注册表内编号，剔除项写入 `retrieval.untraceable_marks/untraceable_count`；无命中分支直接返回「资料不足」并统计 `visible_chunk_total`（为 0 时额外提示先建索引）；未配置大模型时返回 `error`（含 `not_configured`）而非编造答案 |
| QA4 | 范围即权限 | 限定 `doc_ids` 时只检索这些文献；他人私有文献不可被检索到 | 已验证 | 检索复用 `rag.search_chunks`（内含 `library.visible_condition`）；单测覆盖「按 doc_ids 命中只含目标文献」「他人私有文献命中 0 → 资料不足」 |
| QA5 | 前端独立问答页 | 独立路由页面；蓝色科研风（克莱因蓝 `#002FA7` + 液态玻璃功能按键） | 已验证 | [QaView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/QaView.vue) + [api/qa.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/qa.ts)；路由 `/qa`、菜单「知识库问答」；会话侧栏（`新建会话` 一键，无需标题/范围）、**附件上传与附件卡片（名称/大小/字数/片段数/可移除）**、联网检索开关、多轮追问、引用卡片（来源徽标 文献库/附件/联网 + 标题/作者/年份/片段/联网 URL）、**补充与建议区块**、页面文案精简（去掉能力说明长段与冗余副标题，仅保留模型/联网两枚状态胶囊）；`npm run build` 通过（QaView 16.45 kB）；vite dev 实机请求 `/src/views/QaView.vue` → 200（编译无错） |
| QA6 | 用例与全量回归 | 会话生命周期/越权/引用校验/诚实性/附件（含 .docx）/联网/自动标题/流式事件/能力自述/Agent 集成全覆盖 | 已验证 | [test_qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_qa.py) 38 条；全量 `pytest` **410 条，0 失败/0 错误/0 跳过** |
| QA7 | 真实语料 + 真实模型实测 | 实库可检索、引用可回溯到字符区间、无依据时如实说「资料不足」 | 已验证 | 实测（`boss@example.com`，可见 3942 片段）：英文问题「How does scan speed affect porosity and densification in LPBF?」命中 8 片段、DeepSeek 作答 4 条引用全部可溯源（含 chunk# 与字符区间 0–800 / 1360–2160）；对语料未支撑的问题如实返回「资料不足」并逐条列出缺口；「What in-situ melt pool monitoring methods are used in LPBF?」5 条引用、未溯源标记 0，耗时 5.4s |
| QA8 | 附件上传与「基于文件作答」 | 上传 PDF / **Word（.docx）** / 文本 → 抽取分块 → 提问可依据该文件作答，引用可回溯到文件内字符区间；非法类型与损坏/无文本文件明确报错 | 已验证 | 新表 `qa_attachments` / `qa_attachment_chunks`（迁移 [0012](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_1400_0012_qa_attachments.py)）+ [qa_attachments.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa_attachments.py)（复用文献分块策略与 `storage`，附件只服务本会话、不入文献库）；**`.docx` 由新增的 [metadata/docx.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/docx.py) 抽取正文段落与表格（表格以 `[表格 n]` + 行内 `|` 分隔，不含页眉/页脚/脚注）**，依赖 `python-docx` 已写入 requirements；3 个接口（上传 201 / 列表 / 删除）；不支持类型 415 `UNSUPPORTED_FILE_TYPE`（`.doc` 旧格式在此列，提示中列出支持类型）、无文本 422 `ATTACHMENT_TEXT_EMPTY`、损坏文件 422 `ATTACHMENT_PARSE_FAILED`（均清理落盘文件、不留残留记录）；跨用户读删附件一律 404；删除会话级联清理附件与文件；**实库实测（.md）**：177 字 → 1 片段，提问「SPEC-7701 的孔隙率和致密度」答出 0.8% / 99.2%，引用 `origin=attachment`、字符区间 0–176；**实库实测（真实 .docx，70.6 KB）**：抽取 30,247 字 → 45 片段，提问「这份文档的主题与主要结论是什么」附件命中 8、8 条引用全部 `origin=attachment` 且带文件内区间（如 13600–14400、0–800），回答正确指出「该文档是实验方案而非结果论文，未报告实测数值」 |
| QA9 | 联网检索兜底（不是「库里没有就说无法回答」） | 库内+附件无据时联网检索后作答；模型判定依据不足时联网补充后重新作答；联网失败如实说明 | 已验证 | [qa_websearch.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa_websearch.py) 只调官方开放接口（arXiv / Crossref / Semantic Scholar，**无网页抓取**），两道闸门：① 库内+附件 0 命中 → 先联网再答（`web_search_rounds=1`）；② 模型 `insufficient=true` 且未联网 → 联网后**重新作答一次**（`rounds=2`）。中文问题用大模型改写英文检索词（`web_query_source=llm`），英文问题直接取拉丁词项（不额外调用）；命中做相关性过滤/重排（多词要求命中 ≥2 词项）；逐源失败原因写入 `web_attempts`，全失败时回答中明写「联网检索未成功」。**实库实测**：中文提问（英文语料库）→ 轮次 2、arXiv+Crossref 各 4 条、S2 限流 429 被如实记录，引用 4 条全部 `origin=web` 且带 DOI/URL |
| QA10 | 会话标题与范围零输入（AI 自动命名） | 新建会话不填标题/范围/文献；标题由 AI 依据对话主题自动生成并标注来源 | 已验证 | `qa_sessions.title_source`（`pending`/`llm`/`fallback`，迁移 0012）；前端新建会话仅一次点击；**实库实测**：首问后标题自动变为「SPEC-7701 孔隙率与致密度」且 `title_source=llm`；未配置模型时回退为首问截断并标 `fallback`（单测覆盖，不伪装成 AI 生成） |
| QA11 | 基于证据的补充与建议 | 回答除结论外给出基于资料的补充/建议，便于课题组落地 | 已验证 | 提示词升级 `qa-v2`，新增 `supplements` 字段（适用边界、口径差异、下一步验证建议），随消息落库；**实库实测**：附件问答给出「0.8%+99.2%=100% 为互补口径，勿重复计数」「仅对应 1200 mm/s/280 W/30 μm 参数窗口，不宜外推」「未说明测量方法」3 条建议 |
| QA12 | 回答流式输出 + 交互顺序（先出提问再显示思考中） | 回答边生成边显示；提交后**先在对话框出现提问气泡**，其下方显示「模型思考中…」，随后逐字替换为回答 | 已验证 | 后端 [llm.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/llm.py) 新增 `chat_stream`（OpenAI 兼容 SSE 增量）与 `extract_partial_answer`（从未闭合 JSON 中容错提取正文，正确处理转义/`\uXXXX` 半截）；[qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa.py) 新增 `answer_question_stream` / `ask_stream`（事件 `user`/`delta`/`status`/`done`/`title`；用户消息**先落库下发**；标题生成放在回答交付之后）；接口 `POST /qa/sessions/{id}/ask/stream`（SSE）；前端 [QaView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/QaView.vue) 乐观插入提问气泡 + 助手占位气泡（「模型思考中…」带呼吸点），`apiQaAskStream` 用 fetch + ReadableStream 解析 SSE。单测 6 条（含提取器边界、事件顺序、无据/未配置模型不出 delta、401/404）；**实机实测**：`user` 事件 +10ms、**首个 delta +1284ms**（模型开始输出即到达）、共 90 个 delta、`done` +3344ms、`title` +4253ms，流式拼接正文与落库正文完全一致（均 140 字） |

## 八、非功能需求

| 编号 | 需求要点 | 验收标准 | 状态 | 证据 / 验证方式 |
|---|---|---|---|---|
| NFR1 | B/S 架构，私有化/云部署，Docker 或 K8s | 部署文档与演示 | 进行中 | 已有 docker-compose（postgres/redis/minio/backend/frontend 五服务）+ 前后端 Dockerfile + nginx 反代 + [deploy.md](file:///d:/AI/IMUT_LLM_DsRAG/docs/deploy.md)；前端已浏览器实测。缺口：K8s 清单、镜像 digest 锁定 |
| NFR2 | 检索 ≤2 秒，简报生成 ≤10 分钟，并发 ≥100 | 压力测试报告 | 未开始 | 待补：locust/k6 压测脚本与报告 |
| NFR3 | 年可用率 ≥99.5%，故障恢复 ≤30 分钟 | 监控日志 | 未开始 | 待补：Prometheus/Grafana/Loki + 备份恢复演练 |
| NFR4 | RBAC、数据加密、审计日志、备份恢复 | 安全测试报告 | 进行中 | 已实现：角色 RBAC、越权拦截并写审计、审计日志只读、Argon2id 口令、密钥强度启动自检；缺口：字段级加密、备份恢复演练、第三方安全测试报告 |
| NFR5 | 遵守版权、API 条款、隐私法规，不非法爬取 | 合规说明与承诺函 | 未开始 | 待补：docs/compliance/ |
| NFR6 | 支持新文献源、新模型、新领域插件 | 插件接口文档 | 未开始 | 待补：插件协议文档与示例插件 |
| NFR7 | 中文界面，操作培训 ≤2 小时 | 用户满意度 ≥85% | 部分满足 | 中文界面已交付（登录/注册/工作台/会员审核/审计日志）并通过浏览器实测；缺口：操作手册与培训材料、试点用户满意度问卷（≥10 人） |

## 九、工程与部署验收项（内部 DoD）

| 编号 | 验收项 | 验收标准 | 状态 | 证据 |
|---|---|---|---|---|
| A1 | 后端存活探针 | `GET /healthz` 返回 200 且 status=ok | 已验证 | [test_health.py::test_healthz_returns_ok](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_health.py#L8-L15) |
| A2 | 就绪探针 | 依赖不可用时返回 503 | 已验证 | [test_health.py::test_readyz_returns_503_when_dependency_down](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_health.py#L29-L38) |
| A3 | 数据库连通 | `alembic upgrade head` 无报错、readyz 中 database=true | 待验证 | 已通过 `alembic upgrade head --sql` 离线生成 SQL 验证配置无误；连接实测被 R5（本机无 Docker）阻塞 |
| A4 | 测试可复现 | pytest 全绿 | 已验证 | 见文末「验证记录」 |
| A5 | 无密钥泄露 | 仓库无 .env，.env.example 全占位符 | 已验证 | [.gitignore](file:///d:/AI/IMUT_LLM_DsRAG/.gitignore) + 启动自检用例 |
| A6 | 文档与代码同步 | README 启动步骤可复现 | 部分满足 | PowerShell 路径（venv → 安装 → pytest → uvicorn → curl）已实测通过；Docker 路径未实测（R5） |
| A7 | 前端可访问并打通后端 | 浏览器显示后端健康状态 | 已验证 | 前端骨架（Vue3+TS+Element Plus 中文界面）已交付；浏览器实测 8 步流程全部符合预期，见文末 Sprint 2 验证记录 |
| A8 | docker compose 一键启动 | 5 个服务健康 | 待验证 | 本机未安装 Docker（R5），`docker compose config` 亦无法执行；需在具备 Docker 的环境复测 |
| A9 | 注册审核闭环 | 待审核账号无法登录；审核通过后可登录；驳回需填原因 | 已验证 | 后端 pytest 8 条 + 浏览器实测（注册→拦截→审核→登录） |
| A10 | RBAC 越权拦截 | 会员/访客访问管理员接口返回 403 | 已验证 | test_admin_review.py（3 条）+ 浏览器实测「会员直达 /admin/users 被拦截」 |
| A11 | 越权与审核留痕 | 审核动作与越权尝试均可查询到审计记录 | 已验证 | test_admin_review.py 2 条 + 浏览器审计日志页实测（5 条记录，含「登录被拦截/被拒绝」） |
| A12 | 权限变更即时生效 | 停用账号后旧令牌立即失效；提升角色后无需重登 | 已验证 | test_admin_review.py::test_disabling_user_invalidates_existing_token / test_permission_change_takes_effect_immediately |
| A13 | 统一错误格式 | 业务异常/校验失败均返回 `{code,message,detail}` | 已验证 | [errors.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/core/errors.py) + test_auth.py::test_register_rejects_weak_password |
| A14 | 首个数据库迁移可生成 | `alembic upgrade head --sql` 产出 users/audit_logs 建表 SQL | 已验证 | 见文末验证记录（Sprint 1） |
| A15 | 迁移可在真实数据库执行 | `alembic upgrade head` 实际建表并可用 | 已验证 | Sprint 2 在本机 SQLite 实库执行迁移并成功建表（`alembic current` → 0001 head）；PostgreSQL 实库仍待 Docker（R5） |
| A16 | 前端构建与类型检查 | `npm run build`（vue-tsc 严格模式 + vite 构建）通过 | 已验证 | 见文末 Sprint 2 验证记录（1696 modules transformed，dist 产物生成） |
| A17 | 前后端联通 | 开发代理与生产反代规则一致，`/healthz`、`/api/v1/*` 均可达 | 已验证 | vite proxy 与 [nginx.conf](file:///d:/AI/IMUT_LLM_DsRAG/frontend/nginx.conf) 规则一致；实测 `/healthz`、`/api/v1/ping` 均正确透传 |
| A18 | 数据库迁移可连续执行 | 0001→0002 在真实库上依序执行成功 | 已验证 | Sprint 3 实库执行：`upgrade 0001 -> 0002`，`alembic current` → `0002 (head)` |
| A19 | 元数据抽取管线 | BibTeX / PDF / DOI / 链接四类来源可抽取并归一化 | 已验证 | [test_metadata.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_metadata.py) 21 条 + 真实 Crossref 调用（置信度 0.95、26 位作者、年份 2020） |
| A20 | DOI 走官方接口 | 仅调用 Crossref 官方 API，不抓取网页 | 已验证 | [crossref.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/crossref.py)；实测返回 Nature 官方元数据；链接导入不解析页面（无标题时返回 422 要求手工补全） |
| A21 | 自动去重与手动合并 | 三级判重 + 合并后来源删除且留痕 | 已验证 | [test_library_api.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_library_api.py) 5 条 + 实测（重复跳过 reason=doi、疑似重复提示、合并保留目标字段、来源 404） |
| A22 | 文件存储与清理 | 流式写入、sha256 指纹、大小限制、目录穿越防护、删除无孤儿文件 | 已验证 | [test_storage.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_storage.py) 4 条 + 上传删除实测 |
| A23 | 中文不乱码（互操作） | 所有 JSON 响应声明 `charset=utf-8` | 已验证 | [responses.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/core/responses.py) + test_health.py::test_responses_declare_utf8_charset；PowerShell 客户端实测中文标签/提示正常 |
| A24 | 四源适配器解析正确 | 各源响应可归一化为统一记录（MockTransport 验证） | 已验证 | [test_sources.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_sources.py) 12 条（Crossref/S2/arXiv Atom/PubMed 两段式 + 错误映射） |
| A25 | 需授权源不被采集 | WoS/Scopus/CNKI/万方/微信公众号 一律 auth_required | 已验证 | 注册表 + test_sources.py 参数化 5 条 + 创建关键词组时 422 拒绝（test_search_api.py） |
| A26 | 每源连接测试可用且留痕 | 连接测试返回结论并写入 `search.source.test` 审计 | 已验证 | test_search_api.py 3 条 + **真实连通实测 4/4**（Crossref/S2/arXiv/PubMed 均返回记录） |
| A27 | 逐源检索日志与字段完整率 | 每次检索按源记录查询串/状态/耗时/生效条件/完整率 | 已验证 | test_search_api.py 3 条 + 实链：crossref/arxiv/pubmed 各 50 条、耗时 1.1—1.9 s、完整率逐字段可查 |
| A28 | 相关性评分可解释 | 评分规则确定（标题 1.0 / 摘要刊名 0.5）且给出命中说明 | 已验证 | [scoring.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/search/scoring.py) + test_query_builder.py 5 条 |
| A29 | 命中可导入文献库 | 命中一键入库、命中状态更新、库中已有则跳过 | 已验证 | test_search_api.py 2 条 + 浏览器实测（导入后文献库出现该条） |
| A30 | 分源失败隔离 | 单源限流/失败不影响其它源，错误如实记录 | 已验证 | 实链实测：S2 返回 429 时该源记 failed+`rate_limited`，其余源正常；test_search_api.py::test_run_group_records_per_source_failure |
| A31 | 定时任务链路（Beat→Broker→Worker） | 周期任务被调度并由 Worker 真实执行 | 已验证 | 实测：`celery beat` 启动后发送 `dispatch-due-briefs`，Worker 记录 `succeeded: {'due_briefs': 1, 'sent_briefs': 1}` |
| A32 | 简报生成与内容完整性 | 条目含标题/作者/来源/摘要/相关性/推荐理由/链接，生成 ≤10 分钟 | 已验证 | 实测：10 条、`generation_ms=11`；test_brief_api.py::test_generate_brief_returns_full_item_fields |
| A33 | 强制审核（禁止绕过） | 未审核通过不得发送 | 已验证 | 实测 HTTP 409 `BRIEF_NOT_APPROVED`；test_briefing.py::test_send_requires_approval |
| A34 | 审核通过后 ≤5 分钟发送 | 由定时扫描自动发出 | 已验证 | 实测：审核通过后 **40 秒**被 Beat 周期任务发出（`sent_at` 与 `reviewed_at` 差 37 秒） |
| A35 | 投递记录与成功率统计 | 逐通道/逐收件人记录，skipped 不计入分母 | 已验证 | 实测 `inbox:success` + `email:skipped`；`success=1 success_rate=1.0`；test_briefing.py::test_delivery_stats_excludes_skipped |
| A36 | 定时检索到期判定 | daily/weekly 到期判定与失败隔离 | 已验证 | test_briefing.py::test_find_due_groups_respects_schedule_and_last_run / test_run_due_searches_isolates_group_failures（含停用账号与停用组排除） |
| A37 | 关键词组删除不留悬空外键 | 删除组后简报保留、检索历史清理 | 已验证 | test_brief_api.py::test_deleting_keyword_group_keeps_brief_and_clears_reference（修复了 PostgreSQL 下会触发的 FK 冲突） |
| A38 | 前端简报页 | 生成/列表/详情/审核/发送/投递记录/统计可用 | 已验证 | [BriefView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/BriefView.vue) + `npm run build` 通过（BriefView 14.06 kB） |
| A39 | 文档分块与引用锚点 | 每块可精确定位回原文（偏移可回溯） | 已验证 | [test_chunking_rag.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_chunking_rag.py) 断言 `原文[start:end] == 块文本`；实链 range=0–265 |
| A40 | 分块不超过设定大小且不丢内容 | 带重叠时块长度 ≤ CHUNK_SIZE，且全文被覆盖 | 已验证 | 修复 D14 后实测：150/150/…/89，覆盖 0–1409（原文 1409） |
| A41 | 片段级检索（可溯源） | 命中带引用键、字符区间、命中词与片段 | 已验证 | 实链：`citation_key=<doc>#0`、range=0–265、score=43.5；含可见性/标签/年份过滤用例 |
| A42 | 检索能力如实披露 | 不得把关键词检索包装成混合检索 | 已验证 | `/rag/capabilities` 返回 `vector_search=false, hybrid_search=false`；实链 PASS |
| A43 | 未配置模型必须拒绝生成 | 不得用规则拼凑内容冒充模型输出 | 已验证 | 实链：HTTP 422 `MODEL_NOT_CONFIGURED`；失败综述落库含原因；[test_review.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_review.py) |
| A44 | 综述结构化产出 | 章节/对比表/时间线/研究空白/引用列表齐全 | 已验证 | 实链：sections=3、对比表 2 列、时间线 1 条、研究空白 1 条、引用 6 条 |
| A45 | **引用校验能识别不可溯源引用** | 引用不存在的编号必须被判定并标出 | 已验证 | 实链：注入 [K99] 后 traceable_rate=0.8571（6/7）、untraceable_sections=1、章节「不可溯源的结论」被标出 |
| A46 | 提示词版本化 | 每条综述记录产出它的提示词版本 | 已验证 | `prompt_version=review-v1` 落库并在前端展示；模板集中在 [prompts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/prompts.py) |
| A47 | 前端综述页 | 能力说明/片段检索/生成/详情/引用校验展示可用 | 已验证 | [ReviewView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/ReviewView.vue) + 构建通过（17.08 kB） |
| A48 | 迁移链 0005↔0006 可升可降 | `upgrade head` 与 `downgrade 0005` 均成功 | 已验证 | 实库执行：`Running upgrade 0005 -> 0006`、`Running downgrade 0006 -> 0005`，再次 upgrade 回 head |
| A49 | Idea 四维评分可解释 | 各维度值与依据可查，权重可配置 | 已验证 | 实链 `score_reason` 含 weights/novelty/feasibility/impact/compliance/total_formula/llm_self_score；[test_ideas.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_ideas.py) 覆盖确定性、新颖性反比、可行性三项检查、影响面关键词、合规命中、权重可配 |
| A50 | Idea 相关文献可溯源 | 每条相关文献带 chunk_id 与字符区间 | 已验证 | 实链：2/2 条含 `chunk_id`、`char_start < char_end` 且有片段文本；模型引用键全部无效时退回 `top_chunks` 并如实标注 `related_docs_source` |
| A51 | 未配置模型不得生成 Idea | 不用规则拼凑冒充模型输出 | 已验证 | 实链：HTTP 422 `MODEL_NOT_CONFIGURED`；失败落库含原因并写审计 |
| A52 | 按订阅推送且不推送作者本人 | 匹配依据可查，结果逐条留痕 | 已验证 | 实链：匹配 1 位会员、2 条推送记录（`inbox:success` + `email:skipped`），作者本人 `user_id` 不在推送列表；标签交集与分类命中均有单测 |
| A53 | 未配置投递通道不得伪装成功 | 邮件未配置须记 skipped | 已验证 | 实链：`email:skipped` 且无 `email:success`；与简报通道同一策略 |
| A54 | Idea 可见性与越权隔离 | 会员可见已发布；访客不可见；非创建者不可改 | 已验证 | 实链：会员读已发布 200、访客读 404、非创建者改 403、重复发布 409；越权写审计 |
| A55 | 反馈计数与导出 | 收藏/评分/评论计数实时刷新；导出含依据与反馈 | 已验证 | 实链：收藏=1 评分=1 评论=1；Markdown 导出含评分与字符区间、JSON 导出含 1 条反馈且响应带 attachment |
| A56 | 前端科研 Idea 页 | 生成/订阅/列表筛选/评分展示/发布/反馈/导出/推送记录可用 | 已验证 | [IdeaView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/IdeaView.vue) + `npm run build` 通过（IdeaView 24.07 kB） |
| A57 | 测试可离线复现（无 libpq/无 Redis） | 在仅装 requirements 的机器上 `pytest` 全绿 | 已验证 | 修复 D16 后实测 **264 passed, 1 warning**（不再依赖外部环境变量与 libpq） |
| A58 | 迁移链 0006↔0007 可升可降 | `upgrade head` 与 `downgrade 0006` 均成功 | 已验证 | 实库执行：`Running upgrade 0006 -> 0007`、`Running downgrade 0007 -> 0006`，再次 upgrade 回 head |
| A59 | 反馈入口覆盖多类产出物且幂等 | 5 类目标可反馈；同用户同目标只保留一条 | 已验证 | 实链：5 类目标类型可选；同目标二次提交返回同一 id 且结论更新（不再新增记录） |
| A60 | 反馈必须结构化 | 原因标签或自由文本至少一项 | 已验证 | 单测断言 422 `FEEDBACK_EMPTY`；实链 `structured_rate=1.0` |
| A61 | 反馈归因上下文留存 | 记录产出时的提示词版本/模型/组件 | 已验证 | 实链：`context.prompt_version=idea-v1`、`component=prompt`（按目标类型默认归因） |
| A62 | 偏好库由反馈自动聚合且可撤回 | 权重可解释；反馈修改后不重复累加 | 已验证 | 单测：正反馈主题偏好、负反馈原因偏好、修改后旧条目被清理；实链偏好库 `{"reason":1}`、负反馈不产生主题偏好 |
| A63 | 反馈覆盖率可核验 | 覆盖率接口按目标类型给出比例 | 已验证 | 实链 `with_verdict/targets=1/1`、`coverage_rate=1.0` |
| A64 | A/B 分流稳定且确定 | 同一用户在同实验内始终同一变体 | 已验证 | 单测 + 实链：10 名成员各调用两次，结果一致；分配由 `sha256(experiment:user)` 决定，不需随机数 |
| A65 | 实验指标可复算 | 指标由分流 + 反馈重算，样本量落库 | 已验证 | 实链：对照组 0.1667（1/6）、实验组 1.0（5/5），提升 4.9988 与手工计算一致；`metric_value/sample_size` 落库 |
| A66 | 采纳门槛生效 | 未达门槛不给推荐结论 | 已验证 | 单测：提升 0% 时 `adopt_recommended=false` 且原因写明门槛；无样本时结论为「无法判断」并提示样本不足 |
| A67 | 采纳真正改变系统行为 | 采纳后评分/排序等实际改变，且可回滚 | 已验证 | 实链：采纳后新 Idea `score_reason.weights={0.4,0.3,0.2,0.1}`；回滚后恢复 `{0.3,0.3,0.25,0.15}` |
| A68 | 迭代日志有据可查 | 记录组件、版本变化、依据与批准人 | 已验证 | 实链：`component=prompt, v1→v2`，`evidence` 含完整评估结论；会员亦可读取（透明） |
| A69 | 干预留痕且可回滚 | before/after 快照；可回滚项可恢复，不可回滚项如实说明 | 已验证 | 实链：标签修正→回滚恢复；重建索引 `reversible=false` 且回滚返回 409；再校准→回滚恢复 |
| A70 | 「重训」不伪造结果 | 不声明未验证的模型训练效果 | 已验证 | 一期实现为「导出反馈样本 + 按反馈再校准规则权重」两件可验证的事；样本导出不含任何伪造指标 |
| A71 | 越权拦截 | 会员访问统计/实验/干预管理接口返回 403 | 已验证 | 实链：会员访问 `/feedback/stats`、创建实验、查看干预记录均 403；越权写审计 |
| A72 | 前端反馈与迭代页 | 反馈提交/偏好库/迭代日志/实验/干预可用 | 已验证 | [FeedbackView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/FeedbackView.vue) + [IdeaView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/IdeaView.vue) 闭环反馈入口；`npm run build` 通过（FeedbackView 25.79 kB） |
| A73 | DeepSeek 大模型端点接入（R3/R29 缓解） | OpenAI 兼容、密钥不硬编码、真实评测可复现 | 已验证 | 密钥仅存本地 `backend/.env`（`.gitignore` 覆盖 `.env*`）；[llm.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/llm.py) 统一 OpenAI 兼容协议，本地 vLLM/Ollama 接口保留。**真实评测（2026-10-16）**：GET /models 200；FR2.5 综述（deepseek-flash，20 篇真实 LPBF 文献）引用可溯源率 **100%（157/157）**、耗时 23.2s；FR3.1 同需求连续 5 条 Idea 全部成功（字段完整、相关文献 5—6 条/条带锚点）。过程中发现并修复推理型模型 max_tokens 不足致 JSON 截断缺陷（综述 8000 / Idea 6000）；单测修复后 334/334 全绿 |
| A74 | Docker 编排补齐（R5/R28） | PostgreSQL+pgvector、OpenSearch、MinIO 可编排启动 | 部分满足 | [docker-compose.yml](file:///d:/AI/IMUT_LLM_DsRAG/docker-compose.yml)：pgvector/pgvector:pg16（healthcheck）、redis、minio、**opensearch 2.13.0（可选 profile，单节点，数据落 D 盘）**、backend/frontend/worker/beat；`.env.example` 补 DeepSeek/本地双路径与 OpenSearch 启用说明。**缺口：本机无 docker 命令，实机编排验证待有 Docker 的环境执行（R28）** |
| A75 | 前端领域知识页（FR5） | 对齐 `/domain/*` 全部路由，构建通过 | 已验证 | [DomainView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/DomainView.vue)：四页签（参数与缺陷抽取/**知识图谱实体模块与双向链接**/实验方案推荐与评估/本体词表），覆盖 25 个 `/domain/*` 接口；[api/domain.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/domain.ts) 类型完整；`npm run build` 通过（DomainView 43.24 kB） |
| A76 | 飞书简报推送通道（FR1.4 过渡，R26） | SMTP 未就绪时先验证 IM 通道可达 | 受阻（待应用后台放行） | 流程已走通至授权环节：应用 cli_aa5b63edaeb95c0f 配置成功，bot 身份就绪；但**应用权限被租户「数据安全策略」拦截（错误码 21001，bot 校验与 API 调用均报同一错误）**，im 域用户授权轮询未生效。需在飞书开发者后台/管理后台放行：① 开发者后台 → 版本管理与发布 → 创建版本并发布（自建应用权限需发布版本后才生效）；② 权限管理确认 im:message:send_as_bot、im:chat 等已开通；③ 管理后台 → 安全设置检查数据安全策略。放行后重走最小范围授权（im 域）即可发送测试简报并以 message_id 留证 |
| A77 | 多智能体数据模型与迁移 | `agent_runs` 表 + 迁移 0009 可用 | 已验证 | [agent.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/agent.py) + [0009_agent_runs.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_0900_0009_agent_runs.py)；`alembic upgrade head` 在 SQLite 实库执行成功（0008 → 0009） |
| A78 | 多智能体用例 | 路由/协作/失败落账/权限/越权/统计全覆盖 | 已验证 | [test_agents.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_agents.py) 14 条用例；图谱实体/锁定/映射用例见 [test_domain_graph.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_domain_graph.py)；全量 `pytest tests/` **372 passed** |
| A79 | 真实大模型多智能体实测 | DeepSeek 路由 + 汇总答复端到端可用 | 已验证 | 实测：`POST /agents/route` 对中文任务返回 `agent=domain`（模型 deepseek-flash）并给出可解释理由；`POST /agents/run` 自动路由到 `compliance` 并生成带真实数据的中文汇总（审计 2611 条、TOP 操作、6 项基线自检、下一步建议），耗时 5848 ms；协作链 `library → progress` 成功（2 步全成功） |
| A80 | 开发/测试环境可运行 | 前后端可启动并可供人工测试 | 已验证 | 后端 `uvicorn`（SQLite 实库 `D:\WEIA\scia-dev.sqlite3`，2538 篇真实文献）+ 前端 `vite` 均已启动；管理员 boss@example.com 与会员 member@imut.edu.cn 账号可用；`/agents/catalog` 返回 10 个 Agent |
| A81 | 图谱实体模块与双向链接 | 实体 CRUD/合并、正反链接与双向标记可用，写审计 | 已验证 | [graph.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/domain/graph.py) 新增 `entity_detail/entity_links/backlinks/create_entity/update_entity/delete_entity/merge_entities/create_relation/delete_relation`；[domain.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/domain.py) 9 个新路由（`/domain/graph/*` 共 17 条路径/21 个方法）；审计动作 `domain.entity.*` / `domain.relation.*`；[test_domain_graph.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_domain_graph.py) 用例（含双向标记、合并去重、越权 403） |
| A82 | 实体双向链接实测（实库） | 两端均标 `bidirectional=true` 且可互相跳转 | 已验证 | 实库对「扫描速度 ↔ 球化」建立反向链接后：`/links` 返回 forward 30 条 / backward 11 条、`bidirectional_count=2`，正反两侧对应边均 `bidirectional=true`；`/backlinks` 按来源聚合 11 个实体；`/entities/{id}` 计数 out=30 / in=11 / bi=1 / degree=34 |
| A83 | 人工锁定（实体/关系）跨重建保留 | 锁定后重建图谱保留人工成果，未锁定被清理；丢弃项如实汇报 | 已验证 | 实体 `locked/lock_note`、关系 `locked`（迁移 [0010](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_1100_0010_graph_lock_merge.py)）；重建时锁定实体预置进构建缓存（不产生重复行）、锁定关系按「端点类型+归一化名」重新挂载。**实库实测（2538 篇）**：锁定「扫描速度」「球化」两实体 + 1 条人工双向关系后重建，返回 `locked_entities_preserved=2`、`locked_relations_restored=1`、`locked_relations_dropped=0`，实体总数 180（178 新建 + 2 保留，无重复）；锁定关系重建后仍 `locked=true` 且 `bidirectional_count=2` 保持。单测覆盖「未锁定实体被清理」「只锁关系不锁端点 → 计入 dropped（不留悬空边）」「状态未变化 400」「会员 403」 |
| A84 | 合并映射跨重建生效 | 语料重抽同名 source 时重建自动并回目标；映射可取消 | 已验证 | 新表 `graph_merge_mappings`（按「类型+归一化名」记录，避免重建后 id 失配）；合并自动 upsert 映射并锁定目标；重建后统一套用（目标缺失计入 skipped，不静默丢失）。单测用真实语料驱动：抽出 `Ti-6Al-4V` → 并入人工规范名实体 → 重建后 `merge_mappings_applied=1` 且重抽出的 source 消失；取消映射后重建不再合并。**实库实测**：合并「Ti-6Al-4V ELI」→「Ti-6Al-4V」（映射已登记，目标自动锁定），重建后 `merge_mappings_applied=1` |

---

## 变更记录

| 日期 | 迭代 | 变更 | 操作人 |
|---|---|---|---|
| 2026-10-16 | Sprint 0 | 建立矩阵基线；完成仓库骨架、后端探针、部署件与文档；A1/A2/A4/A5 已验证；NFR1/NFR4 标为进行中 | AI 技术负责人 |
| 2026-10-16 | Sprint 1 | 交付认证与权限底座：users/audit_logs 表 + 首个迁移 + 注册审核闭环 + JWT 登录 + RBAC 越权拦截留痕 + 管理员审核/审计接口；FR1.6、FR2.4、NFR4 转「部分满足」；A9—A14 已验证 | AI 技术负责人 |
| 2026-10-16 | Sprint 2 | 交付前端骨架（Vue3+TS+Vite+Element Plus 中文界面）：登录/注册申请/工作台/会员审核/审计日志五页 + 路由 RBAC 守卫 + 前后端联通；前端容器化（Dockerfile+nginx 反代）并接入 compose；新增 DATABASE_URL 覆盖能力；A7/A15/A16/A17 已验证，NFR1/NFR7 更新 | AI 技术负责人 |
| 2026-10-16 | Sprint 3 | 交付文献库基础能力（FR2.1/FR2.2）：documents 表 + 迁移 0002、元数据抽取管线（BibTeX/PDF/DOI-Crossref/链接）、本地文件存储、三级自动去重与手动合并、标签/星标/可见性隔离与审计、文献库前端页面；A18—A23 已验证；FR2.1/FR2.2/FR2.4 转「部分满足」；修复 4 个缺陷（PDF 页眉误判、DOI 转义、摘要空白、测试环境耦合）+ 1 个互操作缺陷（UTF-8 charset） | AI 技术负责人 |
| 2026-10-16 | Sprint 4 | 交付检索配置与多源接入（FR1.1/FR1.2）：keyword_groups/search_runs/search_hits 表 + 迁移 0003、四源官方 API 适配器（Crossref/S2/arXiv/PubMed）与需授权源登记、查询构造（布尔/同义词/作者/期刊/年份）与按源能力如实裁剪、可解释相关性评分、逐源检索日志与字段完整率、命中导入文献库、前端检索配置页；A24—A30 已验证；FR1.1/FR1.2 转「部分满足」；修复 1 个语义缺陷（`only_new` 未排除已导入命中） | AI 技术负责人 |
| 2026-10-16 | Sprint 5 | 交付简报闭环（FR1.4/FR1.5）+ 定时任务（关 R24）：briefs/brief_items/brief_deliveries 表 + 迁移 0004、Celery Beat/Worker 与两个周期任务、简报生成（规则化推荐理由、跨源去重、排除已推送）、强制审核状态机、投递通道（站内 + 可选 SMTP，未配置记为 skipped）、投递统计、前端简报页、compose 增加 worker/beat 服务；A31—A38 已验证；FR1.4/FR1.5 转「部分满足」；修复 1 个 PostgreSQL 外键冲突缺陷 | AI 技术负责人 |
| 2026-10-17 | Sprint 6 | 交付 RAG 分块检索与 AI 综述（FR2.3 基础 / FR2.5）：document_chunks/reviews 表 + 迁移 0005、文档分块（带字符区间锚点）、片段级可溯源检索、OpenAI 兼容大模型客户端（未配置明确拒绝）、提示词版本化、**引用校验（可溯源率 + 章节支撑度）**、综述结构化产出与前端综述页；A39—A47 已验证；FR2.3/FR2.5 转「部分满足」；修复 1 个分块超限缺陷（D14）；实链 34/34 通过（含注入坏引用被识别） | AI 技术负责人 |
| 2026-10-17 | Sprint 7 | 交付科研 Idea 生成与推送（FR3）：ideas/idea_feedbacks/idea_subscriptions/idea_pushes 表 + 迁移 0006、**四维可解释评分**、可溯源相关文献（chunk 锚点）、订阅偏好与按订阅推送（逐条留痕、不推送作者本人）、收藏/评分/评论、Markdown/JSON 导出、前端科研 Idea 页；A48—A57 已验证；FR3.2 转「已验证」、FR3.1/FR3.3/FR3.4 转「部分满足」；修复 1 个测试可复现缺陷（D16）；实链 33/33 通过 | AI 技术负责人 |
| 2026-10-17 | Sprint 8 | 交付闭环反馈与迭代学习（FR4）：feedback_items/preferences/iteration_logs/ab_experiments/ab_variants/ab_assignments/interventions/runtime_overrides 表 + 迁移 0007、统一反馈入口（5 类目标幂等）、**结构化偏好库**、迭代日志、**A/B 实验（稳定分流 + 可复算指标 + 10% 采纳门槛）**、采纳落地运行时配置与回滚、人工干预（标签修正/重建索引/**权重再校准**/样本导出）与回滚；A58—A72 已验证；FR4.2 转「已验证」、FR4.1/FR4.3/FR4.4 转「部分满足」；修复 1 个偏好撤回缺陷（D17）；实链 42/42 通过 | AI 技术负责人 |
| 2026-10-17 | Sprint 9 | 交付领域专属能力（FR5.1—FR5.4）：process_parameters/defect_annotations/graph_entities/graph_relations/experiment_plans 表 + 迁移 0008、受控词表抽取（单位归一化/区间/否定语境/锚点溯源/越界标记）、知识图谱（幂等建图/邻居/画像/路径/影响聚合）、实验方案推荐（证据不足 409）与人工评估、16 个 `/domain/*` 接口 + 前端领域知识页；A75 已验证、FR5.1—FR5.4 转「部分满足」；35 项领域测试全绿。**追加（用户指示）**：A73 DeepSeek 真实评测（FR2.5 引用可溯源率 100%/157，FR3.1 五条 Idea 达标，修复推理模型 JSON 截断缺陷 D18）、A74 OpenSearch 编排 profile、A76 飞书推送通道（进行中） | AI 技术负责人 |
| 2026-10-17 | Sprint 10 / 10.5 | 交付**多智能体协作**（agent_runs 表 + 迁移 0009、10 个专职 Agent、主控路由与链式协作、6 个接口、前端工作台；A77—A80 已验证）与**图谱实体模块 + 双向链接**（实体详情/属性/度数、正向链接与反向链接 backlinks、双向标记与互相跳转+浏览历史、按来源聚合；管理员实体 CRUD/合并、关系增删、一键建反向链接；审计动作 `domain.entity.*`/`domain.relation.*`；9 个新路由、前端实体模块 UI；A81—A82 已验证）。全量 **372 passed**、前端构建通过；实链 `alembic upgrade head`（0008→0009）、领域分析 2538 篇（1975 参数/1261 缺陷）、建图 180 实体/535 关系、双向链接实测通过 | AI 技术负责人 |
| 2026-10-17 | Sprint 10.6 | 交付**图谱人工锁定与合并映射**（让「重建图谱」不再抹掉人工成果）：迁移 0010（`graph_entities.locked/lock_note`、`graph_relations.locked`、新表 `graph_merge_mappings`）、`set_entity_lock/set_relation_lock/list_merge_mappings/delete_merge_mapping/apply_merge_mappings` 与重建时的快照-恢复逻辑（锁定实体预置进构建缓存不产生重复行、锁定关系按端点名称重新挂载、端点消失如实计入 dropped）、4 个新路由（图谱共 17 条路径）+ 前端锁定/解锁、关系锁定、合并映射列表与取消；审计新增 `domain.entity.lock/unlock`、`domain.relation.lock/unlock`、`domain.merge_mapping.delete`；A83—A84 已验证；实库重建实测保留 2 实体 + 1 锁定关系且映射生效 | AI 技术负责人 |
| 2026-10-17 | Sprint 11 | 交付**知识库问答助手（RAG 文档问答 Agent，用户追加需求）**：`qa_sessions`/`qa_messages` 表 + 迁移 0011、会话级知识范围（指定文献/标签/年份/全库）、`[K编号]` 引用校验（不可溯源标记剔除并统计）、检索无命中即「资料不足」且不调模型、未配置模型如实报错、**新入库文献有界兜底补分块**（修复缺陷 D20）、5 个 `/qa/*` 接口 + `qa` 子 Agent（Agent 总数 11）、前端独立问答页（克莱因蓝 `#002FA7` + 液态玻璃功能按键）；QA1—QA7 已验证；全量 `pytest` **386 条 0 失败**、前端构建通过、实库 + DeepSeek 真实问答实测通过 | AI 技术负责人 |
| 2026-10-17 | Sprint 11.5 | 交付**问答助手三源证据增强（用户追加需求）**：① **附件上传与「基于文件作答」**（迁移 0012 新增 `qa_attachments`/`qa_attachment_chunks`，复用文献分块策略与字符锚点，附件只服务本会话；上传/列表/删除 3 个接口，415/422 明确报错，越权 404，删会话级联清理）；② **联网检索兜底**（`qa_websearch`，仅官方开放接口 arXiv/Crossref/Semantic Scholar，两道闸门：库内+附件 0 命中先联网再答、模型判定依据不足则联网后重新作答；中文问题由大模型改写英文检索词；命中做相关性过滤/重排修复缺陷 D22；逐源失败如实上报）；③ **会话零输入 + AI 自动标题**（`title_source` pending/llm/fallback）、**补充与建议**（`supplements`，提示词 `qa-v2`）；前端独立页改为「一键新建会话 + 附件上传 + 联网开关 + 来源徽标引用卡 + 补充建议区块」；QA8—QA11 已验证；全量 `pytest` **400 条 0 失败**、前端构建通过、实库 + DeepSeek 附件问答与联网兜底实测通过 | AI 技术负责人 |
| 2026-10-17 | Sprint 11.8 | **RAG 知识库体检 + 检索质量修复（用户要求「检测 RAG 搭建情况和效果」）**：① 体检实测——分块覆盖 2538/2538、无孤儿分块、引用锚点回溯 100%、`text_search` 镜像一致、检索 p50 6—121 ms；同时如实暴露内容与能力缺口（100% 分块来源为 `metadata`、1712/2538 篇无摘要、0 篇有 PDF 全文、0 篇有标签、`RETRIEVAL_BACKEND=keyword`、中文查英文库召回 0）；② **修复缺陷 D23**：检索候选改为两段式（词项区分度过滤 + IDF 式加权候选排序 + 2000 段窗口），并新增 `RETRIEVAL_CANDIDATE_LIMIT / RETRIEVAL_COMMON_TERM_RATIO / RETRIEVAL_COMMON_TERM_MIN_CORPUS` 配置项与 4 条回归用例；**对照实测整条标题作查询 Hit@8 2% → 95%、MRR 0.025 → 0.879**；③ 同步更新能力自述（`/rag/capabilities` notes 与 extra 如实说明候选机制与参数）。A85 已验证、FR2.3 证据更新；全量 `pytest` **414 条 0 失败** | AI 技术负责人 |
| 2026-10-17 | Sprint 11.9 | 交付**RAG 跨语言检索（中文提问 → 英文语料，用户要求「接着做跨语言检索或补摘要/全文这类数据侧增强」）**：新增 [query_expansion.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/query_expansion.py)——**领域受控词表**（复用 `domain/ontology` 中英别名 + 学术表达补充表，最长优先匹配）+ **大模型改写**（词表未命中时，不可用则如实降级）；**先按原查询检索、命中不足才扩展**，扩展命中排在原命中之后，扩展说明写入问答 retrieval / 综述 content / Idea 与 Agent 审计；接入 QA、综述、Idea、检索 Agent 四处检索入口；前端问答页在检索元信息里显示「已中英扩展」。**实库实测**：6 条中文查询中 5 条由 **0 段 → 8 段**命中（词表路径零模型调用），中文真实问答改为「来源仅 library、引用 5 条未溯源 0、insufficient=false」（此前必触发「资料不足」或联网兜底）；A86 已验证、FR2.3 跨语言缺口关闭；全量 `pytest` **424 条 0 失败**（耗时 54s，另修复测试桩导致的连接超时拖慢） | AI 技术负责人 |
| 2026-10-17 | Sprint 11.10 | 交付**语料摘要补齐能力（数据侧，承接 Sprint 11.8 体检暴露的「67% 无摘要」缺口）**：新增运维脚本 [backfill_abstracts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/scripts/backfill_abstracts.py)——多源依次尝试 arXiv 官方 Atom / Crossref `works/{doi}` / **OpenAlex**（倒排索引还原），**幂等且不覆盖**、质量门槛、**补完自动重建分块**、失败与「上游确实没有」分类统计（不把限流伪装成没有）；新增配置 `OPENALEX_API_URL` 与纯函数用例 4 条；**实跑 150 篇补全 48 篇（32%）**，库内摘要覆盖率 33% → 34%、分块 3942 → 4124。A87 已验证；全量 `pytest` **428 条 0 失败** | AI 技术负责人 |
| 2026-10-17 | Sprint 11.11 | 交付**原文补挂（数据侧，承接 Sprint 11.8 体检暴露的「0 篇有全文」缺口）**：定位根因（重复上传的 PDF 被直接 `storage.delete` → 全文永远进不了检索）；新增 [library.attach_fulltext()](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/library.py)（只接受 PDF、无文本层 422、抽文后立即重建分块、替换清旧）+ 接口 `POST /api/v1/library/documents/{id}/fulltext`（本人/管理员；403/404；失败回滚 + 失败审计）+ 批量脚本 [attach_fulltext.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/scripts/attach_fulltext.py)（DOI → 标题匹配，不新建文献）+ 审计动作 `document.fulltext.attach` + 用例 8 条；**实库端到端实测**（补挂 → 检索排名第 2 且命中 `55 J` → 事后还原库内状态），本机无本方向可用全文源，如实登记「批量实挂待课题组提供原文」。A88 已验证；全量 `pytest` **436 条 0 失败** | AI 技术负责人 |
| 2026-10-17 | Sprint 11.6 / 11.7 | 交付**问答附件支持 Word（.docx）+ 回答流式输出与交互顺序调整（同批用户追加需求）**：**（一）Word 附件**：新增 [metadata/docx.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/docx.py)（python-docx 抽取正文段落与表格；表格以 `[表格 n]` + 行内 `|` 分隔；不含页眉/页脚/脚注与批注等噪声），`QA_ATTACHMENT_SUFFIXES` 默认加入 `.docx`，`python-docx>=1.1,<2.0` 写入 requirements；错误口径明确：旧版 `.doc` 415（提示列出支持类型）、纯图片/空 Word 422 `ATTACHMENT_TEXT_EMPTY`、损坏 docx 422 `ATTACHMENT_PARSE_FAILED`（均清理落盘文件）；前端空态文案与能力自述同步（`accept` 由能力接口驱动，自动包含 .docx）。QA8/QA6 已更新；全量 `pytest` **410 条 0 失败**、前端构建通过；**真实 Word 实测**（70.6 KB 实验方案）抽取 30,247 字 / 45 片段，提问得到 8 条附件引用且可回溯文件内字符区间；**（二）流式输出与交互顺序**：① 后端新增 `chat_stream`（OpenAI 兼容 SSE 增量）与 `extract_partial_answer`（从未闭合 JSON 中容错提取正文），服务层新增 `answer_question_stream` / `ask_stream` 并抽出 `_prepare_evidence` / `_finalize` 与一次性作答共用（结果口径完全一致）；接口 `POST /qa/sessions/{id}/ask/stream` 以 `text/event-stream` 下发 `user`→`delta`*→(`status`)→`done`→(`title`)，**用户消息先落库下发**、**标题生成不阻塞回答交付**；② 前端改为「先出提问气泡 + 提问下方显示『模型思考中…』→ 逐字显示回答」（fetch + ReadableStream 解析 SSE，占位气泡在 `done` 时整体替换为服务端消息）；③ 精简页面文案（移除能力说明长段、冗余副标题与元信息，仅保留模型/联网状态胶囊与命中统计）。QA12 已验证；全量 `pytest` **406 条 0 失败**、前端构建通过、实机真实流式实测（首个 delta 1284ms、90 个增量、落库正文与拼接一致） | AI 技术负责人 |

## 验证记录

### Sprint 0（2026-10-16）

- 环境：Windows + Python 3.12.8（本地验证）；Docker 镜像固定 Python 3.11，版本偏差登记为风险 R6
- 依赖安装：`pip install -r backend/requirements-dev.txt` → 成功（fastapi 0.143.2 / SQLAlchemy 2.0.54 / pydantic 2.14.1 / alembic 1.20.0 / pytest 8.4.2）
- 单元测试：`cd backend; pytest -v` → **9 passed, 1 warning in 0.22s**

| 用例 | 结果 |
|---|---|
| `test_healthz_returns_ok` | passed |
| `test_readyz_reports_each_dependency` | passed |
| `test_readyz_returns_503_when_dependency_down` | passed |
| `test_api_v1_prefix_works` | passed |
| `test_config.py`（4 条，含密钥自检与连接串转义） | passed |

- 运行时冒烟测试：`uvicorn app.main:app --port 8010` 实际启动后
  - `GET /healthz` → 200 `{"status":"ok","app":"科研辅助 Agent 系统","version":"0.1.0","env":"dev"}`
  - `GET /readyz` → **503**（本机无 PostgreSQL/Redis，符合「依赖不可用即不就绪」预期）
  - `GET /api/v1/ping` → 200 `{"pong":true}`
- 迁移脚手架：`alembic upgrade head --sql` → 生成空迁移事务，`Context impl PostgresqlImpl`，配置读取正常
- 复测：`docker --version` → **命令不存在**，Docker 相关项（A3 / A8）无法在本机验证，登记为风险 R5

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D1 | `alembic upgrade head --sql` 抛 `UnicodeDecodeError: 'gbk' codec can't decode byte 0xb1` | Alembic 在 Windows 上以系统 locale（GBK）读取 `alembic.ini`，而文件含中文注释 | 将 [alembic.ini](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic.ini) 注释改为纯 ASCII，并加注「keep this file ASCII-only」 |

**本轮未完成（转入下一迭代）**

- 前端骨架（A7 / NFR7）全部未开始
- Celery、MinIO 客户端、OpenSearch/Neo4j 客户端尚未引入
- 首个业务表（用户/角色/审核）与首个迁移脚本未创建

### Sprint 1（2026-10-16）—— 认证与权限底座

**交付范围**

- 数据模型：[user.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/user.py)（角色 admin/member/guest，状态 pending/approved/rejected/disabled）、[audit.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/audit.py)
- 安全层：[security.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/core/security.py)（Argon2id 口令 + HS256 令牌）、[errors.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/core/errors.py)（统一错误格式）
- 接口层：[auth.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/auth.py)（注册/登录/me）、[admin.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/admin.py)（用户审核/审计查询）、[deps.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/deps.py)（RBAC）
- 迁移：[20261016_1200_0001_init_users_and_audit.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261016_1200_0001_init_users_and_audit.py)
- 引导脚本：[create_admin.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/scripts/create_admin.py)（密码交互输入，脚本内无任何默认口令）

**测试执行**

| 命令 | 结果 |
|---|---|
| `pytest -v` | **32 passed, 1 warning in 2.28s**，exit code = 0 |
| `alembic upgrade head --sql` | 成功生成 `users` / `audit_logs` 建表语句与全部索引（PostgreSQL 方言，UUID + TIMESTAMPTZ） |
| 实机 `uvicorn app.main:app --port 8011` | `/healthz` → 200；`/api/v1/auth/me`（无令牌）→ **401**；`/docs` → 200 |

用例分布：`test_config.py` 7 条、`test_health.py` 5 条、`test_auth.py` 9 条、`test_admin_review.py` 11 条。
测试使用 SQLite 内存库并通过依赖覆盖接入，**不依赖任何外部服务**。

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D2 | PyJWT 发出 `InsecureKeyLengthWarning: The HMAC key is 18 bytes long`，低于 SHA256 建议的 32 字节 | 默认密钥 `CHANGE_ME_DEV_ONLY` 过短，签名强度不足 | [config.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/core/config.py) 增加 `SECRET_KEY_MIN_BYTES=32` 并在非 dev 环境拒绝启动；测试用密钥独立设置，不再产生告警 |
| D3 | starlette 告警：`HTTP_422_UNPROCESSABLE_ENTITY` 已废弃 | 引用了上游正在改名的常量 | [errors.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/core/errors.py) 改用字面量 422，规避上游版本差异 |

**已知缺口（不影响本轮验收，已登记）**

- 令牌无法主动吊销（JWT 无黑名单）；当前靠「状态每次请求查库」实现停用即时失效（风险 R13）
- 登录失败次数限制与验证码（防暴力破解）未实现
- PostgreSQL 实库迁移与 readyz 连通性未实测（环境无 Docker，R5）

### Sprint 2（2026-10-16）—— 前端骨架与 B/S 打通

**交付范围**

- 前端工程：`frontend/`（Vue 3.5 + TypeScript 5.7 + Vite 6 + Element Plus 2，全中文界面）
- 页面：[LoginView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/LoginView.vue)、[RegisterView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/RegisterView.vue)、[HomeView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/HomeView.vue)、[UserReviewView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/admin/UserReviewView.vue)、[AuditLogView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/admin/AuditLogView.vue)、[ForbiddenView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/ForbiddenView.vue)
- 基础设施：[router/index.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/router/index.ts)（路由 RBAC 守卫）、[api/http.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/http.ts)（令牌注入 + 统一错误 + 401 回登录）、[stores/auth.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/stores/auth.ts)
- 容器化：[frontend/Dockerfile](file:///d:/AI/IMUT_LLM_DsRAG/frontend/Dockerfile)（多阶段构建）、[frontend/nginx.conf](file:///d:/AI/IMUT_LLM_DsRAG/frontend/nginx.conf)（静态资源 + `/api` 与探针反代）、compose 新增 `frontend` 服务
- 后端配合：新增 `DATABASE_URL` 单连接串覆盖能力（便于 CI / 无 Docker 环境验收，生产仍为 PostgreSQL + pgvector）

**测试执行**

| 命令 | 结果 |
|---|---|
| `pytest -v` | **33 passed, 1 warning**，exit code = 0（新增 1 条 DATABASE_URL 覆盖用例） |
| `npm run build` | vue-tsc 严格模式类型检查通过 + `vite build` 成功（1696 modules，dist 产物含各页面按需分包） |
| `alembic upgrade head`（SQLite 实库） | 建表成功，`alembic current` → `0001 (head)` |
| 代理联通 | 经 vite 代理访问 `/healthz` → `{"status":"ok",...}`；`/api/v1/ping` → `{"pong":true}` |

**浏览器端到端实测（真实浏览器，8 步全流程）**

| 步骤 | 实测结果 |
|---|---|
| 1 访问根路径 | 自动跳转 `/login?redirect=/`，标题 `登录 · 科研辅助 Agent 系统`，含邮箱/密码框与「提交注册申请」 |
| 2 提交注册申请 | 成功提示「注册申请已提交，等待管理员审核通过后即可登录」 |
| 3 未审核账号登录 | 被拒，提示「账号未通过管理员审核，暂时无法登录」，停留登录页 |
| 4 管理员登录 | 进入工作台，顶栏显示「系统管理员（管理员）」；后端服务状态 存活=ok、就绪=ok、database=正常、redis=正常 |
| 5 会员审核 | 待审核队列出现该申请者；点击「通过」并授予「会员」；成功提示后队列清空 |
| 6 审计日志 | 5 条记录，动作依次为 审核通过 / 登录成功 / 登录被拦截（结果=被拒绝，原因「账号状态：pending」）/ 会员注册申请 / 管理员初始化 |
| 7 会员登录 | 登录成功，左侧菜单仅「工作台」，**无**会员审核与审计日志入口 |
| 8 越权直达后台 | 直达 `/admin/users` 被拦截并重定向 `/forbidden`，显示「403 无权访问…本次尝试已记录到审计日志」 |

- 浏览器控制台：**无任何 Error 级信息**；68 条网络请求中无 5xx、无资源加载失败。
- 附带结论：本机存在 Redis 8.10.2（实测 `ping=True`、`version=8.10.2`），因此 `readyz` 中 `redis=true` 为真实结果。

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D4 | `npm run build` 类型检查失败：`Argument of type 'DefaultRow' is not assignable to parameter of type 'UserPublic'`（2 处） | Element Plus 表格插槽的 `row` 类型为通用 `DefaultRow`，未收敛到业务类型 | 在 [UserReviewView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/admin/UserReviewView.vue#L167-L174) 的插槽表达式中显式 `row as UserPublic`，把类型收敛点放在模板边界 |

**已知缺口（转入下一迭代）**

- 未接入 vite/前端单元测试（Vitest）与端到端回归自动化（当前浏览器验证为人工/子代理执行，不可重复跑）
- 前端未做 401 之外的全局错误边界；无 i18n（当前仅中文，符合 NFR7）
- 生产构建主包 1.1 MB（gzip 370 KB），后续需按需引入 Element Plus 组件优化体积
- Docker 相关项（A3/A8、PostgreSQL 实库、nginx 生产路径）仍未实测（R5）

### Sprint 3（2026-10-16）—— 文献库基础能力（FR2.1 / FR2.2 / FR2.4）

**交付范围**

- 数据模型：[document.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/document.py)（元数据、文件指纹、去重键/标题键/标签文本键、可见性）+ 迁移 [0002_documents](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261016_1800_0002_documents.py)
- 元数据抽取：[bibtex.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/bibtex.py)（自研解析器）、[crossref.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/crossref.py)（官方 API）、[pdf.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/pdf.py)（启发式 + 置信度）、[link.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/link.py)（仅结构解析）、[dedup.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/dedup.py)
- 存储与业务：[storage.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/storage.py)（流式写入 + 指纹 + 穿越防护）、[library.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/library.py)（可见性、判重、合并）
- 接口：[library.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/library.py)（上传/导入/列表/详情/编辑/合并/删除）
- 前端：[LibraryView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/LibraryView.vue) + [api/library.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/library.ts)

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest -v` | **92 passed, 1 warning in 7.48s**，exit code = 0 |
| `alembic upgrade head`（实库） | `Running upgrade 0001 -> 0002`，`alembic current` → `0002 (head)` |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（1700 modules，LibraryView 13.18 kB） |

用例分布：`test_config.py` 8、`test_health.py` 6、`test_auth.py` 9、`test_admin_review.py` 11、`test_metadata.py` 21、`test_storage.py` 4、`test_library_api.py` 21 → 合计 92 条。

**真实接口实测（26/26 通过，含真实 Crossref 调用）**

| 验证项 | 实测结果 |
|---|---|
| DOI 导入（真实网络调用 Crossref） | created=1；doi=10.1038/s41586-020-2649-2；confidence=0.95；authors=26；year=2020；venue=Nature |
| 中文往返 | 中文标签 `DOI测试` 与中文提示均正常，未乱码 |
| 自动去重 | 二次导入同 DOI → created=0、duplicates=1、reason=doi |
| 疑似重复 | 同标题无 DOI 可共存，并在 possible_duplicates 中提示 1 条 |
| BibTeX 批量 | created=2；作者归一化 `San Zhang｜Si Li`；中文标题长度 17 未乱码 |
| 手动合并 | merged=1；目标字段保留；标签并集 `DOI测试,Nature,疑似`；来源查询返回 404 |
| 星标与筛选 | 星标生效；`?starred=true` → 1 条；`?q=NumPy` → 1 条；`?tag=重点` → 1 条 |
| 审计留痕 | 含 document.create / document.update / document.merge / auth.login.success |

**浏览器端到端实测（8 步全部符合预期，控制台零 Error）**

登录 → 文献库（共 3 条，中文表头齐全）→ 手工录入导入成功（列表升至 4 条）→ 星标 + 「仅看星标」筛选（2 条）→ 重复导入提示「成功录入 0 篇文献；自动跳过重复 1 篇（DOI 相同）」→ 编辑摘要保存并回显成功 → 删除确认后记录消失（降回 3 条）。

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D5 | PDF 首页的期刊引用行「Additive Manufacturing 88 (2024) 104000」被误判为标题 | 噪声正则未覆盖「括号年份 + 文章编号」的页眉形态 | [pdf.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/pdf.py) 新增 `_CITATION_LINE_RE` 并纳入过滤 |
| D6 | 请求 Crossref 时 DOI 中的 `/` 被转义为 `%2F` | `quote(safe="")` 过度转义 | 改为 `safe="/"`，与 Crossref 官方示例一致 |
| D7 | Crossref JATS 摘要去标签后出现连续双空格（`This review  covers  LPBF.`） | 标签替换为空格后未压缩空白 | 增加空白归一化 |
| D8 | 设置 `DATABASE_URL` 环境变量后 `test_database_url_is_built_from_parts` 失败 | 用例未隔离外部环境变量 | 用例显式传 `DATABASE_URL=None`，保证与运行环境无关 |
| D9 | PowerShell 客户端读取接口中文返回乱码（`成功录入 1 篇文献` → mojibake） | FastAPI 默认 JSON 响应未声明 charset，部分客户端按 Latin-1 解码 | 新增 [responses.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/core/responses.py)，全局 `default_response_class` 与错误响应统一声明 `charset=utf-8`，并加回归用例 |

**已知缺口（转入下一迭代）**

- FR2.1/FR2.2 的**准确率与重复识别率指标尚无标注集评测**（风险 R19）——当前只有可复现的功能性验证，不能声称达到 ≥95%/≥90%
- 版本管理、主题分类、文件夹（FR2.2 子项）未实现
- MinIO/S3 适配器未实现，`STORAGE_BACKEND=minio` 会在启动自检中直接失败（风险 R18）；文件目前落在本机 D 盘单份，无冗余
- 团队粒度隔离依赖后续团队模型；建议与 FR5 领域库一起设计
- 标签输入在浏览器实测中需「输入 + 方向键 + 回车」才能创建（轻微易用性问题，风险 R21）
- 列表关键词过滤不等于 FR2.3 的混合检索；≤2 秒与 Top10 相关性均未评测

### Sprint 4（2026-10-16）—— 检索配置与多源接入（FR1.1 / FR1.2）

**交付范围**

- 数据模型：关键词组 / 检索日志 / 检索命中（[search.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/search.py)）+ 迁移 [0003_search](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261016_2100_0003_search.py)
- 检索源：[sources/](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/sources/registry.py)（crossref / semantic_scholar / arxiv / pubmed 适配器 + 能力矩阵 + 注册表 + 连接测试；WoS/Scopus/CNKI/万方/微信公众号 仅登记为需授权）
- 检索编排：[query_builder.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/search/query_builder.py)、[scoring.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/search/scoring.py)、[runner.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/search/runner.py)
- 接口：[api/v1/search.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/search.py)（源清单/连接测试/关键词组 CRUD/立即检索/检索日志/命中/导入）
- 前端：[SearchView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/SearchView.vue)（四张卡片：源与连接测试、关键词组、检索日志、命中记录）

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest -v` | **147 passed, 1 warning in 9.66s**，exit code = 0 |
| `alembic upgrade head`（实库） | `Running upgrade 0002 -> 0003`，`alembic current` → `0003 (head)` |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（1704 modules，SearchView 20.23 kB） |

用例分布：test_config 8、test_health 6、test_auth 9、test_admin_review 11、test_metadata 21、test_storage 4、test_library_api 21、test_query_builder 15、test_sources 12、test_search_api 20 → 合计 147 条。

**真实链路实测（真实发起 HTTPS 请求，29 项检查中 28 项通过）**

| 验证项 | 实测结果 |
|---|---|
| 四源连接测试 | Crossref ✔、arXiv ✔、PubMed ✔ 各返回 1 条；Semantic Scholar 首次 ✔、后续触发 **HTTP 429 限流**（系统正确记为 `rate_limited` 并给出中文提示，未崩溃）——见 R22 |
| 逐源真实检索 | 3 源并行（crossref / arxiv / pubmed）各返回 50 条（合计 150），耗时 1.12 s / 1.15 s / 1.70 s |
| 查询串与生效过滤 | Crossref 查询串为关键词空格拼接、布尔不支持（✗布尔、✓年份）；arXiv/PubMed 支持布尔（✓）——按源如实记录 |
| 字段完整率（汇总） | title 100%、doi 100%、url 100%、venue 86%、year 72%、authors 42%、abstract 8% |
| 相关性评分 | 首条 1.0，说明文字含「标题命中「laser」」；列表按得分倒序 |
| 命中导入 | created=3，文献库列表同步出现；审计含 `search.import` |
| 审计留痕 | 含 `search.source.test`（每源连接测试）、`search.run`（含 batch_id/各源状态/结果数） |

**浏览器端到端实测（8 步，控制台无应用自身 Error）**

检索配置页四卡片渲染正确 → 源表 9 行（4 可用 + 5 需授权，需授权行显示「未授权，不提供采集」）→ Crossref 连接测试显示「正常」→ 新建关键词组（关键词 `laser`、仅选 Crossref）→ 立即检索提示「共 1 个源执行完成；全部成功；字段完整率：abstract 8%…」并新增日志行（结果 50、新增 50、耗时 1953 ms、生效条件 ✓关键词 ✗布尔 ✗作者 ✗期刊 ✗年份）→ 点击日志查看命中（50 条，首条相关性 100%、说明「标题命中「laser」」）→ 勾选未入库命中导入成功（状态转为「已导入」）→ 文献库核验出现该文献。

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D10 | 「仅看未入库」勾选后列表条数不变，已导入的命中仍显示 | 后端 `only_new` 只过滤「检索时文献库中不存在」（`library_duplicate`），未排除「此后已导入」（`state=imported`），与界面语义不一致 | [api/v1/search.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/search.py#L499-L502) 增加 `state == new` 条件；补回归用例；实链复测 `hits_total=50 → only_new_total=49` |
| D11 | arXiv 同义词组表达式的 AND/OR 优先级歧义（`A AND B OR C`） | 词组内部 OR 未加括号 | [arxiv.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/sources/arxiv.py) 对多词词组加括号，并在源说明中记录「官方语法对括号分组支持有限，建议人工抽检」 |

**已知缺口（转入下一迭代）**

- **定时检索未接入**（FR1.1「按计划检索」）：`schedule` 字段已落库，但 Celery Beat 未接入 → R24
- **字段完整率未达 ≥95%**：abstract 仅 8%（Crossref 多数不返回摘要；PubMed 摘要需 efetch 二次调用）→ R23，需明确统计口径或补齐摘要抓取（仍走官方接口）
- WoS / Scopus / CNKI / 万方 未接入：等待甲方授权（R1），当前为合规的显式拒绝而非抓取
- 召回率 ≥90%、检索 ≤2 秒、Top10 相关性均未评测（需标注集与压测，R10/R19）
- 简报链路（FR1.4/FR1.5）与订阅（FR1.7）未开始；微信公众号合规通道（FR1.3）待甲方确认形态（R2）
- 前端关键词/标签下拉的可访问性不足（无可见名称），影响自动化测试与无障碍使用（R25）

### Sprint 5（2026-10-16）—— 简报闭环与定时任务（FR1.4 / FR1.5 / 关 R24）

**交付范围**

- 数据模型：[brief.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/brief.py)（简报 / 条目 / 投递记录）+ 迁移 [0004_briefs](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261016_2300_0004_briefs.py)
- 业务服务：[briefing.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/briefing.py)（生成/提交/修改/通过/驳回/发送/收件人）、[delivery.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/delivery.py)（站内 + SMTP 通道与统计）、[scheduler.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/scheduler.py)（到期判定与批量执行）、[keyword_groups.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/keyword_groups.py)（可见性规则集中化）
- 定时任务：[celery_app.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/tasks/celery_app.py)（Beat 两个周期任务）、[jobs.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/tasks/jobs.py)（薄封装）
- 接口/前端：[api/v1/briefs.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/briefs.py)、[BriefView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/BriefView.vue)
- 部署：[docker-compose.yml](file:///d:/AI/IMUT_LLM_DsRAG/docker-compose.yml) 新增 `worker` 与 `beat` 服务（beat 仅单实例，避免重复调度）

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest -v` | **187 passed, 1 warning in 34.72s**，exit code = 0 |
| 实库迁移 | `Running upgrade 0003 -> 0004`，`alembic current` → **0004 (head)** |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（BriefView 14.06 kB） |
| Celery Worker | 启动成功并注册两个任务；transport 为 `redis://127.0.0.1:6379/0` |

用例分布（新增 40 条）：test_briefing 24、test_brief_api 16；累计 187 条。

**真实链路实测（21 项检查全部通过）**

| 验证项 | 实测结果 |
|---|---|
| 数据准备 | 关键词组 + **真实 Crossref 检索**产生 50 条命中 |
| 简报生成（FR1.4） | 10 条条目、`generation_ms=11`（HTTP 往返 60 ms），条目含链接与 103 字推荐理由 |
| 强制审核（FR1.5） | 未审核直接发送 → **HTTP 409 `BRIEF_NOT_APPROVED`** |
| 审核队列 | 提交后 `status=pending_review` 可在队列中查到 |
| **定时自动发送** | 审核通过后由 **Celery Beat 周期任务在 40 秒**发出（要求 ≤5 分钟）；Worker 日志：`Task app.tasks.jobs.dispatch_due_briefs[...] succeeded in 0.45s: {'due_briefs': 1, 'sent_briefs': 1}` |
| 投递记录 | `inbox:success`、`email:skipped`（未配置 SMTP，附原因），未伪装成功 |
| 投递统计 | `success=1 skipped=1 attempted=1 success_rate=1.0` |
| 定时检索 | 手动触发扫描正常返回；服务层到期判定与失败隔离有单测覆盖 |
| 审计留痕 | `brief.generate` / `brief.approve` / `brief.send` / `search.scheduled_run` 均存在 |

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D12 | 删除关键词组时，在 PostgreSQL 上会因外键约束失败（briefs/search_runs/search_hits 引用该组） | 删除逻辑只清理了 runs/hits，未处理 briefs 的引用；SQLite 默认不校验外键所以本地未暴露 | [api/v1/search.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/search.py#L322-L350) 先解除 briefs 引用再删 runs/hits/group；补回归用例（简报保留、引用置空） |
| D13 | `app/tasks/__init__.py` 导出 `celery_app` 实例会遮蔽同名子模块，`from app.tasks import celery_app` 取到实例而非模块 | 包属性与子模块名冲突 | 移除该导出并加注统一入口，避免后续踩坑 |

**已知缺口（转入下一迭代）**

- **邮件通道未实测**：未配置 SMTP，故邮件投递恒为 `skipped`；FR1.4「发送成功率 ≥98%」需真实通道与样本才能证明（R26）
- 微信公众号通道未定（R2），FR1.3 未开始
- daily/weekly 的**真实长周期**触发未观察（仅单测 + 手动触发）；建议在内测期放置 24 小时观察
- 简报内容为规则化推荐（可解释），**LLM 语义摘要/推荐理由增强**未接入（依赖模型选型 R3），FR4.3 的 A/B 对照需先有基线
- 简报订阅管理（FR1.7：频率、接收时段、退订）未开始
- Beat 目前为单实例部署；多副本需引入分布式锁（如 redbeat）

### Sprint 6（2026-10-17）—— RAG 分块检索与 AI 综述（FR2.3 基础 / FR2.5）

**交付范围**

- 数据模型：[chunk.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/chunk.py)、[review.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/review.py) + 迁移 [0005_chunks_and_reviews](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_0100_0005_chunks_and_reviews.py)
- 服务：[chunking.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/chunking.py)（分块与字符锚点）、[rag.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/rag.py)（可溯源片段检索）、[llm.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/llm.py)（OpenAI 兼容客户端）、[prompts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/prompts.py)（版本化提示词）、[review.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/review.py)（生成 + **引用校验**）
- 接口/前端：[api/v1/rag.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/rag.py)、[api/v1/reviews.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/reviews.py)、[ReviewView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/ReviewView.vue)

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest -v` | **232 passed, 1 warning in 15.50s**，exit code = 0 |
| 实库迁移 | `Running upgrade 0004 -> 0005`，`alembic current` → **0005 (head)** |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（ReviewView 17.08 kB） |

用例分布（新增 45 条）：test_chunking_rag 20、test_review 25；累计 232 条。

**真实链路实测（两阶段共 34 项检查全部通过）**

阶段一（未配置模型，异常路径验证）：

| 验证项 | 实测结果 |
|---|---|
| 能力如实披露 | `backend=keyword, vector_search=false, hybrid_search=false`（并在 notes 中指明 R28） |
| 文献导入与分块 | 3 篇导入成功；`reindex` 各生成 1 块；来源标注 `metadata`（无 PDF 原文，未伪装成全文本） |
| 分块可定位 | range=0–265（字符区间与原文一致） |
| 片段检索 | 命中 2 条，含 `citation_key=<doc>#0`、字符区间、score=43.5 |
| **未配置模型拒绝生成** | HTTP **422 `MODEL_NOT_CONFIGURED`**，失败记录落库含原因（未编造任何内容） |

阶段二（指向本地**桩模型服务**，验证完整生成与引用校验的 HTTP 边界）：

| 验证项 | 实测结果 |
|---|---|
| 综述生成 | status=completed，耗时 **305 ms**；sections=3、对比表 2 列、时间线 1 条、研究空白 1 条 |
| **引用可溯源率** | **6/6 = 100%**；每条引用带 `chunk_id` 与字符区间（如 doc《扫描速度与激光功率对致密度的影响》range=0–265），可定位回原文 |
| 章节引用标记 | 3 个章节均带引用标记 |
| 提示词版本 | `prompt_version=review-v1` 落库 |
| 检索模式标注 | `retrieval_mode=relevance`（主题词命中；无命中时会标为 `fallback_first_chunks`） |
| **坏引用被识别** | 桩模型注入不存在引用 [K99] → `traceable_rate=0.8571`（6/7）、`untraceable_sections=1`、章节「不可溯源的结论」被标出 |
| 审计留痕 | `review.generate` / `rag.search` / `document.reindex` 均存在 |

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D14 | 带重叠时块长度超出设定上限（`CHUNK_SIZE=150` 实测出 152），且硬切场景为 110 | 打包逻辑用 `cursor + take` 计算块右边界，未以「块起点 + size」为上限，重叠区被重复计入容量 | [chunking.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/chunking.py#L130-L142) 改为 `next_end = min(span_end, current_start + size)`；补断言「块长 ≤ size 且全文被覆盖」；实测 150/150/…/89 覆盖 0–1409（原文 1409，无内容丢失） |
| D15 | 前端综述页类型检查失败（模板内联对象类型字面量与可空收窄） | 模板表达式中 `(row as { cells: string[] })` 与重复属性访问无法被 vue-tsc 正确解析 | 改为脚本内 `computed` 派生行数据 + `rateTagType()` 辅助函数；构建通过 |

**已知缺口（转入下一迭代）**

- **未接入真实大模型**：本轮用本地桩模型服务验证链路（真实 HTTP 边界），但综述的**内容质量**（章节合理性、研究空白价值）与「20 篇文献下引用可溯源率 ≥95%」需真实模型 + 人工评审（R29）
- **引用校验的边界**：当前以「引用编号是否对应真实片段 + 章节词面支撑度」判定，能抓住「引用不存在/张冠李戴」，但**不能证明语义蕴含**（模型可能用相似词汇表达相反结论）→ R30，需人工复核 + 后续接入 NLI 式校验
- **混合检索未实现**：BM25 与向量检索需 OpenSearch + pgvector（Docker，R28）；当前为关键词后端，响应时间与 Top10 相关性未评测
- **分块粒度单一**：目前按字符数 + 段落切分，未做语义分块；PDF 全文本轮未实测（演示用文献为元数据+摘要，来源已如实标注）
- 综述订阅/推送与 FR4 反馈闭环（收藏、评论、A/B 对照）未开始

### Sprint 7（2026-10-17）—— 科研 Idea 生成与推送（FR3.1—FR3.4）

**交付范围**

- 数据模型：[idea.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/idea.py)（Idea / IdeaFeedback / IdeaSubscription / IdeaPush）+ 迁移 [0006_ideas](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_0300_0006_ideas.py)
- 业务服务：[ideas.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/ideas.py)（生成 + 四维可解释评分 + 订阅匹配推送 + 反馈聚合 + Markdown 渲染）、[prompts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/prompts.py)（新增 `idea-v1` 系统/用户提示词，硬约束「只依据片段、必须标注 [K编号]、禁止编造数据」）、[rag.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/rag.py)（抽出共享 `select_documents`，避免综述与 Idea 出现可见性分叉）
- 接口/前端：[api/v1/ideas.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/ideas.py)、[schemas/idea.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/schemas/idea.py)、[IdeaView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/IdeaView.vue) + [api/ideas.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/ideas.ts)
- 配置：`IDEA_MAX_DOCUMENTS` / `IDEA_MAX_CHUNKS` / `IDEA_WEIGHTS` / `IDEA_DOMAIN_KEYWORDS` / `IDEA_BLOCKLIST`

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest` | **264 passed, 1 warning in 19.52s**，exit code = 0 |
| 实库迁移 | `Running upgrade 0005 -> 0006`，`alembic current` → **0006 (head)**；`downgrade 0005` 与再次 `upgrade head` 均成功 |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（IdeaView 24.07 kB） |

用例分布（新增 32 条）：test_ideas 32；累计 264 条。

**真实链路实测（真实 uvicorn 进程 + 本地桩模型服务，33/33 通过）**

| 验证项 | 实测结果 |
|---|---|
| 迁移与管理员引导 | `upgrade head` → 0006；`create_admin.py` 创建课题组长成功 |
| 注册与审核闭环 | 3 位用户注册（作者/订阅者/访客）→ 管理员分别授予 member/member/**guest** |
| 文献与分块 | 手工导入 2 篇（可见性 team）→ 各 1 块 |
| Idea 生成（FR3.1） | 201；综合分 **0.96**；四维分齐备且均在 [0,1] |
| 评分可解释（FR3.3） | `score_reason` 含 weights/novelty/feasibility/impact/compliance/total_formula/llm_self_score/related_docs_source |
| 相关文献可溯源（FR3.2） | **2/2** 条含 `chunk_id` 与 `char_start < char_end` 且有片段文本 |
| 版本与模型落账 | `model=stub-idea-1`、`prompt_version=idea-v1` |
| 发布与推送（FR3.3） | 匹配 1 位订阅会员；生成 **2** 条推送（`inbox:success` + `email:skipped`）；作者本人不在推送列表 |
| 未配置通道不伪装 | 无 `email:success`，只有 `email:skipped` |
| 可见性与越权（FR3.4） | 会员读已发布 200；**访客 404**；非创建者改 **403**；重复发布 **409** |
| 反馈（FR3.4） | 收藏=1、评分=1、评论=1（计数实时刷新） |
| 统计 | `total=1 published=1 useful=1 useful_rate=1.0 rating_avg=4.0`，口径说明随响应给出 |
| 导出（FR3.4） | Markdown 1267 字符（含评分与字符区间，带 attachment 文件名）；JSON 含 1 条反馈 |
| 未配置模型（FR3.1） | 独立实例（无 LLM 配置）→ **HTTP 422 `MODEL_NOT_CONFIGURED`** |

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D16 | 在仅安装 `requirements-dev.txt` 的机器上 `pytest` 无法收集：先报 `ImportError: no pq wrapper available`，改指 SQLite 后又报 `Invalid argument(s) 'max_overflow' sent to create_engine()` | ① [conftest.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/conftest.py) 未覆盖 `DATABASE_URL`，导入期 `create_engine` 加载 psycopg 方言并要求 libpq；② [session.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/db/session.py) 无条件传入连接池参数，而 SQLite 使用 SingletonThreadPool 不接受 `pool_size/max_overflow` | conftest 显式 `DATABASE_URL=sqlite+pysqlite:///:memory:`；session 按方言给出引擎参数（SQLite 省略池参数）。修复后 **264 passed**，测试真正离线可复现 |

**已知缺口（转入下一迭代）**

- **Idea 内容质量与可用率未评估**：「每需求 ≥5 条」「可用率 ≥60%」需真实大模型多次采样 + ≥10 名试点用户人工评审（R29/R31）
- **评分权重未标定**：当前权重为初始经验值（0.30/0.30/0.25/0.15），需按试点反馈调整；模型自评分已单列保存，为 FR4.3 的 A/B 对照准备好基线
- **分享功能未实现**（FR3.4 子项），形态待甲方确认（R2）
- **推送渠道仅站内 + 可选邮件**，微信/企业微信未接入（R2/R26）
- **Idea 与简报共用规则/提示词基线**：FR4（闭环反馈、偏好库、迭代日志、A/B、人工干预）尚未开始，本轮仅提供了反馈数据与自评分基线
- 「可用数」口径为「被收藏过或人工评分均值 ≥3.5」，需试点期复核该口径是否合理

### Sprint 8（2026-10-17）—— 闭环反馈与迭代学习（FR4.1—FR4.4）

**交付范围**

- 数据模型：[feedback.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/feedback.py)（FeedbackItem / Preference / IterationLog / ABExperiment / ABVariant / ABAssignment / Intervention）、[override.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/override.py)（运行时覆盖，白名单键）+ 迁移 [0007_feedback_iteration](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_0500_0007_feedback_iteration.py)
- 业务服务：[feedback.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/feedback.py)（统一反馈 + 偏好库聚合与撤回 + 覆盖率/统计 + 样本导出）、[iteration.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/iteration.py)（迭代日志 + A/B 分流与评估 + 采纳/回滚）、[intervention.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/intervention.py)（标签修正/重建索引/权重再校准/样本导出/回滚）、[overrides.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/overrides.py)（运行时覆盖读写与校验）
- 与既有模块打通：[ideas.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/ideas.py) 的评分优先采用运行时权重覆盖（采纳/再校准**真实生效**并记入 `score_reason.weights`）
- 接口/前端：[api/v1/feedback.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/feedback.py)、[schemas/feedback.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/schemas/feedback.py)、[FeedbackView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/FeedbackView.vue)、[api/feedback.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/feedback.ts)、Idea 详情抽屉内「闭环反馈」入口

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest` | **299 passed, 1 warning in 60.59s**，exit code = 0 |
| 实库迁移 | `Running upgrade 0006 -> 0007`，`alembic current` → **0007 (head)**；`downgrade 0006` 与再次 `upgrade head` 均成功 |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（FeedbackView 25.79 kB、IdeaView 26.50 kB） |

用例分布（新增 35 条）：test_feedback_iteration 35；累计 299 条。

**真实链路实测（真实 uvicorn + 桩模型服务，42/42 通过）**

| 验证项 | 实测结果 |
|---|---|
| 反馈入口（FR4.1） | 提交 201；`component=prompt` 自动归因；`context.prompt_version=idea-v1` 留存；同目标二次提交返回同一 id |
| 结构化（FR4.2） | `structured_rate=1.0`；偏好库写入 `reason/缺少数据`；负反馈不产生主题偏好 |
| 覆盖率（FR4.1） | Idea 覆盖率 **1/1 = 100%** |
| 鉴权 | 会员访问 `/feedback/stats` → **403**；创建实验 → 403；查看干预记录 → 403 |
| A/B 分流（FR4.3） | 10 名成员分流 **6 对照 / 5 实验**，每人两次调用结果一致（确定性哈希） |
| 实验评估（FR4.3） | 对照组有用率 **0.1667**、实验组 **1.0**，提升 **4.9988**；`adopt_recommended=true`，推荐变体与实验组一致 |
| 采纳落地（FR4.3/FR4.4） | 采纳后新生成 Idea 的 `score_reason.weights` = **{0.4,0.3,0.2,0.1}**（覆盖真实生效） |
| 迭代日志（FR4.3） | `component=prompt`、`v1 → v2`，`evidence` 含完整评估结论 |
| 回滚 | 回滚后新生成 Idea 权重恢复 **{0.3,0.3,0.25,0.15}** |
| 标签修正（FR4.4） | 文档标签 `["激光"] → ["增材制造"]` 落库；回滚后恢复 `["激光"]` |
| 重建索引（FR4.4） | 重建成功（1 块），`reversible=false`（如实标注幂等不可回滚） |
| 权重再校准（FR4.4） | 权重 `[0.25,0.25,0.25,0.25]`（桩模型输出无差异时区分度为 0，属正确结果）；新 Idea 采用新权重；回滚恢复 |
| 样本导出（FR4.4） | 导出 **12 条**反馈样本，供二期真实微调 |
| 干预记录 | 含全部 7 类动作：fix_tags / reindex / recalibrate / export_samples / adopt_variant / rollback_variant / revert |
| 实验总览 | `total=1`、`by_status={rolled_back:1}` |

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D17 | 修改反馈后偏好库计数只增不减：旧反馈的「正向主题偏好」`positive_count` 仍为 1，权重虽为 0 但条目未清除 | 撤回逻辑把「撤销一次正反馈」实现成「给负计数 +1」，两个计数器都增大，无法真正回到零 | [feedback.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/feedback.py#L202-L257) 改为按极性对**同一个**计数器增减；正负计数归零时直接删除该偏好条目，避免残留零权重空记录 |

**已知缺口（转入下一迭代）**

- **「A/B 推荐采纳率提升 ≥10%」是门槛逻辑，不是线上实测指标**：需真实模型与真实流量下验证（R29/R31）
- **反馈覆盖率依赖使用量**：接口已支持 idea/review/brief/document 四类统计，但「100%」需内测期推动用户对每类产出物都给出结论
- **「重训模型」在一期明确降级**为「权重再校准 + 样本导出」，真实微调需 GPU 与标注集（R3/R29）
- **检索与排序组件的迭代缺前置条件**：检索策略与排序模型的可调参数需先接入混合检索（R28）
- 实验样本量提示阈值为 20，属经验值，需内测期校准
- 偏好权重采用「正负计数比值」这一简单口径，未做时间衰减与置信区间

### Sprint 9（2026-10-17）—— 领域专属能力（FR5.1—FR5.4）+ 真实大模型接入（用户指示追加）

**交付范围**

- 数据模型：[domain.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/domain.py)（ProcessParameter / DefectAnnotation / GraphEntity / GraphRelation / ExperimentPlan）+ 迁移 [0008_domain](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_0700_0008_domain.py)
- 领域服务：[services/domain/](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/domain)（ontology 受控词表 / extraction 参数抽取 / defects 缺陷标注 / analysis 全库分析 / graph 知识图谱 / recommend 实验方案）
- 接口：[api/v1/domain.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/domain.py)（16 个 `/domain/*` 路由，管理员/成员权限分离）
- 前端：[DomainView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/DomainView.vue) + [api/domain.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/domain.ts)
- 追加（用户三项指示）：DeepSeek 云 API 接入与真实评测（A73）、compose OpenSearch profile（A74）、飞书推送通道（A76，进行中）

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest tests/` | **334 passed**，exit code = 0（含 35 项领域测试） |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（DomainView 27.26 kB） |

**真实大模型评测（DeepSeek deepseek-flash / V4.1-Flash 云 API，2026-10-16）**

| 验证项 | 实测结果 |
|---|---|
| 端点连通 | GET /models → 200；chat/completions JSON mode 正常 |
| 数据集 | D:\AI\tmp\scia_fr5_chain.sqlite3（2538 篇真实 arXiv/Crossref 文献、2790 分块） |
| FR2.5 综述 | 20 篇 LPBF 文献、relevance 检索命中 14 片段、生成 23.2s |
| **FR2.5 引用可溯源率** | **100%（157/157）≥95% 达标**（词面校验口径，R30 边界不变） |
| FR3.1 Idea | 同一需求连续 **5 条全部成功**（≥5 条达标）；字段完整 5/5；相关文献 5—6 条/条带 chunk 锚点；总评分 0.9994—0.9998；单条 19—27s |
| 评分口径如实披露 | 四维评分为词面规则，「中文 Idea vs 英文语料」跨语言场景新颖性虚高，权重待试点标定（R31/R35 关联） |

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D18 | DeepSeek 真实模型综述返回 200 但 JSON 解析失败（「内容中没有 `{`」） | deepseek-flash 为**推理型模型**：先输出推理 token（实测 1060）再输出正文，默认 `max_tokens=3000` 被截断（`finish_reason=length`），JSON 断裂 | [review.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/review.py) 综述 `max_tokens=8000`、[ideas.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/ideas.py) Idea `max_tokens=6000`；`LLM_TIMEOUT_SECONDS` 放宽至 240s（.env）。修复后同参数复测通过 |
| D19 | 开发者本地配置 `backend/.env` 的 LLM 后，6 个「未配置模型」用例失败 | conftest 仅 `setdefault`，pydantic-settings 仍读到本地 `.env` 的 LLM 配置 | [conftest.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/conftest.py) 显式置空 `LLM_BASE_URL/LLM_MODEL/LLM_API_KEY`（环境变量优先级高于 .env 文件），测试与开发者本地配置解耦 |

**已知缺口（转入下一迭代）**

- **FR5 正式验收口径待甲方确认**：标注集规模、评委人数、F1 基线确认（R35 新增）
- **真实文献 ≥1000 实体建图**待 Docker/PostgreSQL 实机环境（R28；compose 已备 opensearch profile，本机无 docker 命令）
- **FR2.5 人工评审合格 / FR3 可用率 ≥60%** 需试点用户评审（R31）
- **飞书通道**：授权待用户扫码确认；「发送成功率 ≥98%」需通道投递统计（R26）
- 章节级词面支撑度在「中文综述 vs 英文语料」场景偏低，属预期现象；语义蕴含校验（NLI）二期

### Sprint 11（2026-10-17）—— 知识库问答助手（RAG QA，用户追加需求）

**交付范围**

- 数据模型与迁移：[qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/qa.py)（QASession / QAMessage）+ [0011_qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_1300_0011_qa.py)
- 服务与提示词：[qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa.py)（检索 → 提示词 → 引用校验 → 落库）、[prompts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/prompts.py) 新增 `qa-v1`（`QA_SYSTEM` / `QA_USER_TEMPLATE`）
- 接口：[api/v1/qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/qa.py)（5 条：`capabilities`、会话增查删、`ask`）+ 审计动作 `qa.session.create` / `qa.session.delete` / `qa.ask`
- 子 Agent：[registry.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/agents/registry.py) 新增 `qa`「文档问答 Agent」，[tools.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/agents/tools.py) 新增 `run_qa`
- 前端：[QaView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/QaView.vue) + [api/qa.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/qa.ts) + 路由 `/qa` + 菜单「知识库问答」

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest tests/test_qa.py` | 14 passed |
| `pytest`（全量） | **386 条，0 失败 / 0 错误 / 0 跳过**，42.58s（junitxml 统计） |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（QaView 15.21 kB、QaView CSS 11.84 kB） |
| 实库迁移 | `alembic upgrade head`（0010 → 0011）；`alembic current` = 0011 (head) |
| 实机接口 | `GET /api/v1/qa/capabilities`（无令牌）→ **401**；`GET /healthz` → 200 |
| 前端实机 | vite dev（`127.0.0.1:5174`，5173 被其他项目占用自动顺延）请求 `/src/views/QaView.vue` → 200 |

**真实语料 + 真实模型实测（SQLite 实库 2538 篇 / 3942 片段 + DeepSeek deepseek-flash）**

| 验证项 | 实测结果 |
|---|---|
| 能力自述 | `visible_chunk_total=3942`（`boss@example.com`）；`member@imut.edu.cn` 为 **0**（2538 篇均属他人 private，可见性生效 → 该账号提问一律「资料不足」） |
| 英文问题（语料可支撑） | 「What in-situ melt pool monitoring methods are used in LPBF?」命中 8 片段、引用 5 条、**未溯源标记 0**、耗时 5425 ms；回答按方法分类并逐条带 `[K1]…[K8]`，引用含标题/年份/chunk#/字符区间 |
| 英文问题（语料不足支撑） | 「How does scan speed affect porosity and densification in LPBF?」命中 8 片段但模型判定依据不足 → 明确输出「**资料不足**」并列出缺失信息，未编造结论（引用 4 条仍可溯源） |
| 中文提问 | 实库为英文 arXiv/AM 语料，中文问句命中 0 → 如实返回「资料不足」（**登记为语料语言限制**，非缺陷） |
| 引用可回溯 | 引用项含 `document_id` / `chunk_id` / `chunk_index` / `char_start`-`char_end`（实测 0–800、680–1364、1360–2160），可定位回原文区间 |

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D20 | 库内文献「尚未分块」时，全库问答**永远返回「资料不足」**（新上传文献检索不到） | 检索只查 `document_chunks`，而新入库文献的分块依赖人工触发重建索引，问答链路未兜底 | [qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa.py) 新增 `_ensure_recent_chunks`：**仅在检索无命中时**对「可见范围内最近入库且无分块」的文献**有界补建**（≤20 篇）后重试一次，补建篇数写入 `retrieval.auto_chunked_documents` 如实呈现；前端在元信息中展示 |
| D21 | `ask` 传入非法 `doc_ids`（非 UUID）返回 **422 VALIDATION_ERROR**，与「文献非法/不可见」的 400 `INVALID_DOC_ID` 口径不一致 | 请求模型 `QAScope.doc_ids` 声明为 `list[uuid.UUID]`，非法值在请求校验阶段即被拒 | [schemas/qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/schemas/qa.py) 改为 `list[str]`，由服务层 `_resolve_scope_documents` 统一校验并抛 400 `INVALID_DOC_ID`（与文献不可见口径一致） |

**已知缺口（转入下一迭代）**

- **检索为关键词后端（非向量语义检索）**：能力自述与前端卡片均如实披露；BM25 + 向量混合检索待 Docker 实机（R28）
- **实库语料为英文**，中文提问命中率低（当前表现为「资料不足」，可用联网兜底缓解）；跨语言检索/翻译改写属二期增强
- **会话不支持跨账号共享**：`get_session` 对非本人（含管理员）一律 404，问答内容默认不对外可见（如需课题组共享需另行授权设计）
- 问答未做答案级人工评分（有用率）统计，二期可复用 FR4 反馈闭环

### Sprint 11.5（2026-10-17）—— 附件问答 + 联网兜底 + AI 自动标题（用户追加需求）

**交付范围**

- 数据模型与迁移：[qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/models/qa.py) 新增 `QAAttachment` / `QAAttachmentChunk`，`QASession` 新增 `title_source`；迁移 [0012](file:///d:/AI/IMUT_LLM_DsRAG/backend/alembic/versions/20261017_1400_0012_qa_attachments.py)
- 附件服务：[qa_attachments.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa_attachments.py)（抽取 → 分块 → 检索，复用 `chunking`/`rag.score_chunk`/`storage`；`storage.save_stream` 增加 `prefix` 以区分文献与附件目录）
- 联网服务：[qa_websearch.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa_websearch.py)（官方接口、相关性过滤与重排、逐源失败明细）
- 服务编排：[qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa.py)（三源合并 + 附件保底 + 两道联网闸门 + AI 自动标题 + `supplements`）、提示词升级 `qa-v2` + 标题/检索词改写提示词（[prompts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/prompts.py)）
- 接口：[api/v1/qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/qa.py) 新增 3 条附件路由、`ask` 支持 `web_search` 开关；审计新增 `qa.attachment.upload/delete`
- 前端：[QaView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/QaView.vue)（一键新建会话、附件上传/卡片/移除、联网开关、来源徽标、补充与建议）、[api/qa.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/qa.ts)、[types/api.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/types/api.ts)

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest tests/test_qa.py` | 28 passed（新增附件/联网/自动标题/相关性过滤等 14 条） |
| `pytest`（全量） | **400 条，0 失败 / 0 错误 / 0 跳过**，62.44s（junitxml 统计） |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（QaView 15.54 kB） |
| 实库迁移 | `alembic upgrade head`（0011 → 0012）；`alembic current` = 0012 (head) |
| 前端实机 | vite dev 请求 `/src/views/QaView.vue` → 200；后端 `/api/v1/qa/*` 新增路由实机返回 401（存在且需鉴权） |

**真实链路实测（SQLite 实库 2538 篇 / 3942 片段 + DeepSeek deepseek-flash + 真实联网）**

| 验证项 | 实测结果 |
|---|---|
| 附件上传 | 上传 `SPEC-7701-实验记录.md`：抽取 177 字 → 切分 1 片段，`status=ready`，文件落在 `qa-attachments/<owner>/…` |
| **基于附件作答** | 提问「SPEC-7701 的孔隙率和致密度分别是多少？」→ 文献库命中 0、附件命中 1，DeepSeek 答出 **0.8% / 99.2%**，引用 `origin=attachment`、`char_start=0`/`char_end=176`、`document_id=None`；给出 3 条补充建议（口径互补勿重复计数、参数窗口不宜外推、未说明测量方法），耗时 2866 ms |
| **AI 自动标题** | 同一会话首问后标题自动变为「SPEC-7701 孔隙率与致密度」，`title_source=llm` |
| **联网兜底** | 中文提问「飞秒激光烧蚀铜的阈值通量大概是多少？」（英文语料库，文献库命中 0）→ 模型先判不足 → 联网（检索词由大模型改写为 `femtosecond laser ablation copper threshold fluence`，`web_query_source=llm`）→ **重新作答一次**（`web_search_rounds=2`）；arXiv/Crossref 各返回 4 条并命中引用（`origin=web`，带 DOI/URL），Semantic Scholar 触发限流 429 被如实记录在 `web_attempts`；模型仍如实说明「缺铜的具体阈值数值」并给出可核查路径，未编造 |
| 引用可回溯 | 附件引用给出文件内字符区间（0–176）；联网引用给出 `source`/`url`/`doi`；文献库引用给出 `chunk_id`/`chunk_index`/`char_start`-`char_end` |

**本轮发现并修复的缺陷**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D22 | 联网兜底引入大量无关结果（实测 8 条命中里有 4 条为扩散模型缓存、机器人世界模型、生菜采摘强化学习等 ML 论文） | 官方接口是「任一关键词命中」的宽召回，arXiv 还按投稿时间倒序；ML 论文里的 "ablation study" 会命中 `ablation` 词项 | [qa_websearch.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa_websearch.py) 新增 `_rank`：按查询词项命中数重排，多词查询要求命中 ≥2 个词项（不足则放宽到 ≥1，再不足则保留原结果由模型判断），并按「有摘要 → 年份」次排序。修复后同参数复测：命中 8 → **4 条且全部与飞秒激光烧蚀相关** |

**已知缺口（转入下一迭代）**

- 联网检索仅覆盖**官方开放学术接口**（arXiv/Crossref/Semantic Scholar）：Semantic Scholar 免费额度易触发 429 限流（已如实记录并降级），如需更高配额需申请 API Key（配置项 `SEMANTIC_SCHOLAR_API_KEY`）
- 联网证据为**标题 + 摘要级**，不含全文；模型据此判断「依据不足」时不会强行给出数值（这是刻意的诚实行为），如需全文需接入机构订阅源（R28 / 需授权源）
- 附件支持 PDF 与文本类文件；**扫描版 PDF 与 Office 二进制（.docx/.xlsx）暂不支持**（抽不出文本时返回 422 并说明），如需支持需引入解析依赖
- 附件与联网证据未纳入 FR4 反馈闭环（评价/有用率）

### Sprint 11.6（2026-10-17）—— 流式输出与交互顺序（用户追加需求）

**交付范围**

- 模型客户端：[llm.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/llm.py) 新增 `chat_stream`（`stream=true` 的 OpenAI 兼容 SSE 增量解析）与 `extract_partial_answer`（从未闭合 JSON 中容错提取 `answer` 正文）
- 问答服务：[qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa.py) 抽出 `_Evidence` / `_prepare_evidence` / `_append_web_evidence` / `_finalize` / `_error_result`（一次性与流式共用），新增 `answer_question_stream`（`delta`/`status`/`result` 事件）与 `ask_stream`（`user`/`delta`/`status`/`done`/`title` 事件并负责落库、审计、标题）
- 接口：[api/v1/qa.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/qa.py) 新增 `POST /qa/sessions/{id}/ask/stream`（`StreamingResponse` + `text/event-stream`，含 `X-Accel-Buffering: no`）
- 前端：[api/qa.ts](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/api/qa.ts) 新增 `apiQaAskStream`（fetch + `ReadableStream` 解析 SSE，401 与 axios 拦截器同口径处理）；[QaView.vue](file:///d:/AI/IMUT_LLM_DsRAG/frontend/src/views/QaView.vue) 改为乐观插入提问气泡 + 助手占位气泡（「模型思考中…」呼吸点动画）→ 逐字追加 → `done` 整体替换；标题事件到达后刷新侧栏；同时精简页面文案

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest tests/test_qa.py` | 34 passed（新增 6 条：提取器边界、SSE 事件顺序与落库、无据不出 delta、未配置模型不出 delta、401、越权 404） |
| `pytest`（全量） | **406 条，0 失败 / 0 错误 / 0 跳过**，63.77s（junitxml 统计） |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（QaView 16.45 kB） |
| 接口实机 | `POST /api/v1/qa/sessions/{id}/ask/stream`（无令牌）→ **401**（路由存在且需鉴权） |
| 前端实机 | vite dev 请求 `/src/views/QaView.vue` → 200（编译无错） |

**真实流式实测（SQLite 实库 + DeepSeek deepseek-flash，附件问答场景）**

| 观测点 | 实测结果 |
|---|---|
| 事件顺序 | `user` +10 ms → `delta` ×90 → `done` +3344 ms → `title` +4253 ms |
| **首字延迟** | **1284 ms**（模型开始输出正文即到达，而非等整段生成完） |
| 增量正确性 | 90 个 delta 拼接出的正文与 `done` 中落库正文**完全一致**（均 140 字），且是最终正文的前缀 |
| 引用与来源 | `[K1] origin=attachment`（附件卡片可回溯到文件字符区间） |
| 标题 | 回答交付 0.9 s 后补发「SPEC-7701 孔隙率与致密度」（`title_source=llm`），期间回答已可读 |

**说明（设计取舍，非缺陷）**

- 模型仍以 JSON 输出（保留引用/建议等结构化字段），后端从增量中提取 `answer` 正文后再下发，因此前端收到的是**纯文本增量**；这也是「流式只影响展示、不改变结构化产出」的实现方式
- 该方案下**首字延迟 ≈ 模型开始写 `answer` 字段的时间**：若模型先输出 `citation_keys` 等前置字段或长时间“思考”（推理型模型先产出推理 token），首字会相应推迟；此时前端显示「模型思考中…」，不会出现空白等待
- 联网兜底的二轮作答会先发 `status`（`reset=true`）让前端清空首轮正文，避免两轮内容串在一屏

### Sprint 11.7（2026-10-17）—— Word（.docx）附件支持（用户追加需求）

**交付范围**

- 抽取器：[metadata/docx.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/metadata/docx.py)（`extract_docx_text`，python-docx）——正文段落按序拼接，表格以 `[表格 n]` + 行内 `|` 分隔保留；**不含**页眉/页脚、脚注/尾注与批注（检索噪声）；失败统一抛 `DocxExtractionError`（继承 PDF 侧的 `MetadataExtractionError`，错误口径一致）
- 接入：[qa_attachments.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/qa_attachments.py) 新增 `DOCX_SUFFIXES` 分派与类型提示常量 `SUFFIX_LIST_HINT`（415 提示中列出支持类型）；422 文案补充「纯图片 Word」情形
- 配置与依赖：`QA_ATTACHMENT_SUFFIXES` 默认值加入 `.docx`；`requirements.txt` 新增 `python-docx>=1.1,<2.0`
- 前端：附件 `accept` 由 `/qa/capabilities` 驱动（自动包含 `.docx`，无需改前端逻辑）；空态文案改为「PDF / Word / 文本」

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest tests/test_qa.py` | 38 passed（新增 4 条：docx 上传并据其作答 + 段落/表格抽取断言、空 docx 422、损坏 docx 422、旧版 `.doc` 415） |
| `pytest`（全量） | **410 条，0 失败 / 0 错误 / 0 跳过** |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过（QaView 16.46 kB） |
| 能力自述实机 | `/qa/capabilities` 的 `attachment_suffixes` 已含 `.docx`（单测断言） |

**真实 Word 文件实测（`实验方案_语义保真度测评.docx`，70.6 KB，真实 Word 产出）**

| 观测点 | 实测结果 |
|---|---|
| 抽取规模 | `text_source=docx`、30,247 字、45 个片段、`status=ready` |
| 抽取质量 | 首个片段即文档标题与 RQ1—RQ3 正文（段落顺序正确、中文无乱码） |
| 基于文档作答 | 提问「这份文档的主题与主要结论是什么？」→ 附件命中 8、**8 条引用全部 `origin=attachment`** 且带文件内字符区间（如 13600–14400、0–800、29920–30244） |
| 诚实性 | 回答主动指出「该文档是实验方案而非结果论文，**未报告任何实测数值**」——未把方案当结论、未编造数据 |

**已知边界（如实登记）**

- 旧版二进制 **`.doc` 不支持**（格式与 `.docx` 完全不同，需先另存为 `.docx`）：上传返回 415 并在提示中列出支持类型
- **纯图片 Word（扫描件）与嵌入图片中的文字不支持**（无文本层）：返回 422 并说明「请改用含文本层的文件」；如需 OCR 需引入识别依赖，属二期
- 页眉/页脚、脚注/尾注、批注与修订痕迹（`w:delText`）**不纳入抽取**：这些多为页码与编辑痕迹，纳入会污染检索与引用

### Sprint 11.8（2026-10-17）—— RAG 知识库体检 + 检索质量修复（用户要求「检测 RAG 搭建情况和效果」）

**体检方法（只读，不改数据）**

临时只读脚本直连开发库（`D:\WEIA\scia-dev.sqlite3`，2538 篇 / 3942 段）：① 统计入库与索引状况；② 校验分块锚点能否在正文中精确定位；③ 以「文献自身分块能否被检索到」为 ground truth，用 40 篇随机抽样做检索基准（标题查询、部分匹配、含/不含区分度词、字段过滤、跨语言）；④ 检索引用片段的锚点与摘要有效性。**口径：衡量可检索性（Hit@k / MRR），不等价于人工相关性判定；抽样 40 篇、单次运行。**

**一、搭建与索引状况（全部为实库实测）**

| 检查项 | 实测 | 判定 |
|---|---|---|
| 文献 / 分块 | 2538 篇 / 3942 段（平均 1.55 段/篇） | ✅ 全量已建索引 |
| 未建分块文献 / 孤儿分块 | 0 / 0 | ✅ 无遗漏、无残留 |
| 分块来源 | 100% `metadata`（**无 PDF 全文**） | ⚠️ 题录+摘要级语料 |
| 内容覆盖 | **无摘要 1712/2538（67%）**；有标签 0、有关键词 0、有 PDF 原文 0 | ⚠️ 2/3 文献仅标题可检索 |
| 分块长度 | 最短 30 / 中位 354 / 最长 800；无超短块 | ✅ |
| 引用锚点 | 抽样 30 篇 41 段：区间长度全部自洽，**在正文中精确定位成功率 100%** | ✅ 引用可回溯可信 |
| `text_search` 镜像一致性 | 不一致 0 | ✅ |
| 检索后端 | `RETRIEVAL_BACKEND=keyword`（词面匹配 + 词频打分） | ⚠️ 非向量/混合检索（R28） |

**二、检索效果基准（40 篇随机抽样，修复前 vs 修复后）**

| 查询构造 | Hit@1 | Hit@5 | Hit@8 | MRR | 延迟 p50 |
|---|---|---|---|---|---|
| 整条标题（**修复前**） | 2% | 2% | 2% | 0.025 | 6 ms |
| 整条标题（**修复后**） | **82%** | **95%** | **95%** | **0.879** | 121 ms |
| 近似真实提问（修复前 / 修复后） | 78% / 78% | 88% / **92%** | 88% / **92%** | 0.821 / **0.840** | 11 ms / 25 ms |
| 摘要随机 3 词（弱信号，修复前） | 18% | 36% | 45% | 0.245 | 14 ms |
| 引用可追溯（top-8 锚点校验） | **100%** | | | | |

**三、缺陷 D23（严重）与修复**

| 编号 | 现象 | 根因 | 修复 |
|---|---|---|---|
| D23 | 常见学术词查询下长尾相关文献**完全检索不到**：整条标题作查询 Hit@8 = 2%、MRR 0.025（98% 的查询粗筛超窗） | `rag.search_chunks` 的候选粗筛为「任取前 `limit×20`=160 段」，**无排序**；而 `laser powder bed fusion porosity` 在库内命中 2531 段、`laser` 命中 1997 段 → 目标文献的分块大概率落不进窗口，连打分机会都没有 | 改为两段式检索：① **词项区分度过滤**（片段命中占比 ≥ `RETRIEVAL_COMMON_TERM_RATIO`=0.4 的常见词丢弃，至少保留 1 个最低频词项；且仅当可见片段数 ≥ `RETRIEVAL_COMMON_TERM_MIN_CORPUS`=200 时启用，避免小范围综述降召回——该门槛由 3 条综述用例回归发现）；② **加权候选排序**（权重 1/(1+命中数)，IDF 式近似）后按 `RETRIEVAL_CANDIDATE_LIMIT`=2000 截断。同时把机制与参数写入 `/rag/capabilities` 与 QA 能力自述（如实披露） |

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest tests/test_chunking_rag.py` | 22 passed（新增 4 条：常见词淹没长尾、全高频词不返空、小范围不降召回、词项缺失返空） |
| `pytest`（全量） | **414 条，0 失败 / 0 错误 / 0 跳过**（65.1s） |
| 真实问答冒烟（DeepSeek，修复后检索） | 命中 8 段、引用 8 条、**未溯源标记 0**，引用文献与问题高度相关（孔隙率/致密度）并带字符区间 |

**体检暴露的缺口（如实登记，未在本次改动范围内）**

- **跨语言检索不可用**：中文提问对英文语料召回 0（三条实测全为 0）；当前仅靠问答侧「联网兜底 + 模型判断依据不足」缓解，**已由 A86 / Sprint 11.9 的查询扩展解决**（中文提问 0 段 → 命中）
- **语料深度不足**：0 篇有 PDF 全文、67% 无摘要 → 检索证据质量受限于题录+摘要；**已交付补齐能力（A87 / Sprint 11.10）**：多源（arXiv/Crossref/OpenAlex）批量补摘要并自动重建分块，实测可补全约 30% 的无摘要文献（其余为上游确实不提供摘要），剩余需机构订阅源或人工补录
- **无标签/关键词数据**：`tag` 过滤条件实际无数据可过滤（逻辑本身有效，已验证 `year` 过滤正常）
- **74 组完全重复的分块文本**：来自不同记录的同文摘要，会轻微稀释排序
- 人工相关性评估（Top10 相关率 ≥85%）仍未做，需要评审人（R10/R19），见 FR2.3 缺口

### Sprint 11.9（2026-10-17）—— RAG 跨语言检索（中文提问 → 英文语料）

**背景（来自 Sprint 11.8 体检）**：库内语料 100% 为英文题录+摘要，而用户用中文提问——中文查询的词面检索召回为 **0**，中文问答只能靠「资料不足 + 联网兜底」。

**交付范围**

- 新增 [query_expansion.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/query_expansion.py)：
  - **词表路径**（离线、确定性）：从 `domain/ontology` 的 PARAMETERS / DEFECTS / MATERIALS / PROPERTIES / PROCESSES 中提取「中文别名 → 英文表述」（如 扫描速度→scan speed, scanning speed），并补一张常用学术表达表（致密度、孔隙率、熔池、原位监测、残余应力、微观组织…）；**最长优先匹配**避免「密度」抢占「致密度」；进程内缓存；
  - **大模型路径**：词表未命中时把中文问题改写为英文关键词（提示词 `QUERY_EXPANSION_*`）；模型不可用则如实降级为 `mode=none` 并带上说明；
- 检索合并规则（`search_with_expansion`）：**先按原查询检索，只有命中不足 `limit` 时才扩展**，扩展命中追加在原始命中之后（原始语义优先），合并去重后取 top-k；
- 接入四处检索入口：问答、AI 综述、科研 Idea、检索 Agent；扩展结果写入问答 `retrieval.query_expansion`、综述 `content.query_expansion`、Idea 审计 detail 与 Agent 返回，前端问答页在检索元信息中显示「已中英扩展」；
- 测试：[test_query_expansion.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_query_expansion.py) 10 条（词表一致性/最长优先/LLM 路径与降级/中文查询 0→命中/命中充足不扩展/扩展不越权）。

**实测（实库 2538 篇英文语料）**

| 中文查询 | 修复前命中 | 现在命中 | 扩展路径 | 扩展词（节选） |
|---|---|---|---|---|
| 扫描速度对致密度的影响机理是什么？ | 0 | **8** | ontology | scan speed、scanning speed、relative density、densification、effect、influence |
| 熔池原位监测方法有哪些？ | 0 | **8** | ontology | in-situ monitoring、online monitoring、melt pool、molten pool |
| 激光功率与孔隙率的关系如何？ | 0 | **8** | ontology | laser power、porosity、relationship、correlation |
| 残余应力与热处理对疲劳性能的影响 | 0 | **8** | ontology | residual stress、heat treatment、HIP、fatigue、fatigue life |
| Ti-6Al-4V 的微观组织演变 | 8 | 8 | 未扩展 | —（原查询已命中且已达 limit） |
| 这套新奇说法站不站得住脚 | 0 | **8** | llm | novel claim、scientific validity、reproducibility… |

**真实问答（DeepSeek，中文提问）**：文献库命中 8、**来源仅 `library`**（联网轮次 0，此前必走「资料不足 / 联网兜底」）、引用 5 条、**未溯源标记 0**、`insufficient=false`；`retrieval.query_expansion` 如实记录 `mode=ontology`、`matched_terms=[扫描速度, 致密度, 影响, 机理]` 与 note。

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest tests/test_query_expansion.py` | 10 passed |
| `pytest`（全量） | **424 条，0 失败 / 0 错误 / 0 跳过**，54.0s |
| `npm run build` | vue-tsc 严格模式 + vite 构建通过 |

**说明与边界**

- 词表路径**不消耗模型调用**（离线映射），只有词表未覆盖的中文表述才走大模型改写；
- 扩展**不改变**原查询的排序语义（原命中优先），也不会绕过可见性（单测覆盖：他人私有文献仍不可见）；
- 词表覆盖有限（取决于 `ontology` 与补充表）：词表外表述依赖大模型；两者都不可用时保持原行为并如实说明；
- 同义/近义的中文表达（如「致密性」「密实度」）仍需人工补词表，属持续维护项（与 R35「词表覆盖」同源）。

### Sprint 11.10（2026-10-17）—— 语料摘要补齐（数据侧）

**背景**：Sprint 11.8 体检显示 1712/2538 篇（67%）无摘要，这些文献只有标题可检索，是检索效果的主要瓶颈。

**交付范围**

- 运维脚本 [backfill_abstracts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/scripts/backfill_abstracts.py)：按 **arXiv 官方 Atom → Crossref `works/{doi}` → OpenAlex**（`abstract_inverted_index` 还原）依次尝试补齐摘要；
- 安全约束：**幂等不覆盖**（只补空/过短摘要）、**质量门槛**（短于 40 字或非摘要内容丢弃，实测上游会返回「25.030」这类噪声）、**补完自动重建分块**（分块是检索最小单位）、有界限速与分批续跑；
- 统计口径：补全成功 / 上游确实无摘要 / 请求失败分别计数，失败原因逐类汇总（**不把限流超时伪装成「上游没有」**），纯函数用例 [test_backfill_abstracts.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/tests/test_backfill_abstracts.py) 4 条；
- 新增配置 `OPENALEX_API_URL`（官方开放学术图谱，遵守 polite pool 的 mailto 约定）。

**实测**

| 步骤 | 结果 |
|---|---|
| 待补摘要总量与构成 | 1713 篇，**全部是 DOI 记录（0 篇 arXiv 标识）**；抽样 12 篇 DOI 直查：**Crossref 有摘要 0 篇**、OpenAlex 有摘要 4 篇（Elsevier/Wiley 图书章节普遍不提供摘要） |
| 随机 40 篇 `--dry-run` 探测 | 可补全 **12 篇（30%）**、上游确实无摘要 28、失败 0 |
| 实跑 150 篇（`--random --delay 0.2`） | 补全 **48 篇（32%）**、上游确实无摘要 102、失败 0；补全内容为正常学术摘要（Ti-6Al-4V 规范、SLM 溅射去除、铁基骨支架、残余应力代理模型等） |
| 库内效果 | 摘要覆盖率 826/2538 → **874/2539（33% → 34%）**；分块 3942 → **4124**（证实补完即重建）；抽查新补摘要文献的摘要词可直接检索到（3 篇中 2 篇命中） |
| 回归 | `pytest` **428 条 0 失败** |

**说明与后续**

- 覆盖率提升有限的原因是**上游本身缺少摘要**（28/40 为「上游确实无摘要」），不是脚本能力问题；若要继续提升需引入机构订阅源或让课题组补录摘要（人类工作）；
- 脚本可分批续跑：`python scripts/backfill_abstracts.py --limit 300`（每次都从未补全的文献继续），全量 1713 篇预计补全 ~510 篇；建议按 300—500 篇分批执行以便中断；
- 摘要补全不影响任何既有排序语义，只增加可检索内容（分块重建幂等）。

### Sprint 11.11（2026-10-17）—— 原文补挂（数据侧，承接 Sprint 11.8 体检暴露的「0 篇有全文」缺口）

**背景**：Sprint 11.8 体检显示实库 2538 篇 **0 篇有 PDF 全文**，检索证据只剩题录+摘要。追根因：文献经 DOI/链接/BibTeX 导入后再补传原文，会被判为重复并**直接丢弃文件**（[library.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/library.py) 中 `if not result.created: storage.delete(stored.key)`），全文永远进不了检索。

**交付范围**

- 服务层 [library.attach_fulltext()](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/services/library.py)：只接受 PDF；抽取文本短于 `MIN_FULLTEXT_CHARS`=200 视为**无文本层**（扫描版/图片）拒绝入库；抽文后**立即 `build_chunks` 重建分块**；已有原文时替换并**清理旧文件**；返回 `(文献, 分块数, 是否替换)`；
- 接口 [POST /api/v1/library/documents/{id}/fulltext](file:///d:/AI/IMUT_LLM_DsRAG/backend/app/api/v1/library.py)（multipart）：仅上传者本人或管理员（他人 403、不可见 404）；失败即回滚并写**失败审计**，**不改变文献已有状态、不留残留文件**；成功写 `document.fulltext.attach` 审计；
- 批量脚本 [attach_fulltext.py](file:///d:/AI/IMUT_LLM_DsRAG/backend/scripts/attach_fulltext.py)：扫描用户**已合法持有的 PDF 目录**，按 `DOI 归一化 → title_key` 匹配到库内文献；**匹配不到如实报出、绝不新建文献**；支持 `--dir/--limit/--dry-run/--overwrite/--verbose`，统计区分 `attached / skipped_has_fulltext / unmatched / failed`；
- Schema `DocumentFulltextResult`、审计动作 `document.fulltext.attach`。

**实测（真实库端到端，含事后还原）**

| 步骤 | 结果 |
|---|---|
| 补挂前基线 | 有原文的文献=1；分块来源 `{'metadata': 4229, 'pdf': 105}`；有摘要文献=1015 |
| `--dry-run` 匹配 | 可补挂（title）`matched.pdf` → On the effect of geometrical and processing conditions…；未匹配 `unrelated.pdf` |
| 真跑补挂 | 补挂成功=1；`file_name=matched.pdf`、分块来源=`{'pdf'}` |
| 补挂即时检索 | 「cubic millimetre keyhole」命中 8 段、**目标文献排名第 2**、命中块含 `55 J`=True；（泛词查询「volumetric energy density porosity」在竞争中被挤出 top-8，如实记录） |
| 事后还原 | 删除补挂文件 → 分块来源回落 `{'metadata'}`、库内「有原文文献=1」（不污染真实库） |

**测试执行**

| 命令 / 验证 | 结果 |
|---|---|
| `pytest tests/test_fulltext_attach.py` | 8 passed（当场可检索、替换清旧、扫描版 422 不改状态、非 PDF 415、403/404/401、批量匹配规则） |
| `pytest`（全量） | **436 条，0 失败 / 0 错误 / 0 跳过** |

**说明与边界**

- **本机 `D:\AI` 的 219 个 PDF 均为其他领域**（地球物理/LLM），**无本方向可用全文源**，故「补全文」能力已交付但**批量实挂需等课题组提供原文 PDF 目录**；已如实登记，不伪造覆盖率；
- 补挂入口只认 PDF（扫描版 422）：图片型原文需先 OCR，属后续增强；
- 补挂不改变任何排序语义，只把原文纳入分块；重复补挂幂等（替换清旧）。







