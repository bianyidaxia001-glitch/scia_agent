# 接口文档基线

> **时效说明（2026-12-08）**：本文件的人工章节写于各 Sprint，**按模块解释设计**；
> 「实验记录与执行步骤接口」一节是 2026-12-07 补的（此前完全没有）。
> **接口存在性以下面的分节清单为准** —— 数字由 `app.openapi()` 实测，`npm run verify:numbers` 会核（别手改）。

> 在线文档：`http://127.0.0.1:8000/docs`（Swagger UI）、`http://127.0.0.1:8000/redoc`
> OpenAPI JSON：`/api/v1/openapi.json`

## 约定

| 项 | 约定 |
|---|---|
| 版本前缀 | 业务接口统一挂在 `/api/v1` 下 |
| 探针 | `/healthz`、`/readyz` 不带版本前缀，便于负载均衡探测 |
| 认证 | 一期为 JWT（`Authorization: Bearer <token>`），后续支持会话 Cookie（前端同源部署） |
| 错误格式 | 统一 `{"code": "字符串错误码", "message": "中文提示", "detail": {...}}` |
| 时间格式 | ISO 8601 带时区，例如 `2026-10-16T10:30:00+08:00` |
| 分页 | `page` / `page_size`，响应含 `total`、`items` |

## 已实现接口

### GET /healthz — 存活探针

不依赖任何外部组件，进程存活即返回 200。

```json
{"status": "ok", "app": "科研辅助 Agent 系统", "version": "2.0.0", "env": "dev"}
```

### GET /readyz — 就绪探针

逐项检查依赖，任一不可用返回 503。匿名请求的 `checks` 含 `database / redis /
redis_enabled / storage` 四项；带**有效登录令牌**时多一项 `llm_key`
（2026-12-21 起，`llm_key` 不再对未登录者暴露）；判断是否就绪只看前三项硬依赖。

```json
{"status": "ok", "checks": {"database": true, "redis": true}}
```

### GET /api/v1/ping — 连通性自检

```json
{"pong": true}
```

### POST /api/v1/auth/register — 注册申请（需管理员审核）

请求：

```json
{"email": "student@imut.edu.cn", "username": "student", "password": "Passw0rd123", "full_name": "张三"}
```

响应 `201`：

```json
{
  "user": {"id": "…", "email": "student@imut.edu.cn", "username": "student", "full_name": "张三",
           "role": "member", "status": "pending", "created_at": "…", "last_login_at": null},
  "message": "注册申请已提交，等待管理员审核通过后即可登录"
}
```

错误：`409 EMAIL_ALREADY_REGISTERED` / `409 USERNAME_TAKEN` / `422 VALIDATION_ERROR`（口令长度或复杂度不足）。
限流（2026-12-21）：同一 IP 每小时最多成功提交 `REGISTER_MAX_PER_IP`（默认 10）次，
超出返回 `429 REGISTER_RATE_LIMITED`（带 `Retry-After` 与 `detail.retry_after_seconds`）。

### POST /api/v1/auth/login — 登录

请求：`{"email": "student@imut.edu.cn", "password": "Passw0rd123"}`

响应 `200`：

```json
{"access_token": "…", "token_type": "bearer", "expires_in": 43200,
 "user": {"id": "…", "role": "member", "status": "approved", "…": "…"}}
```

错误：`401 INVALID_CREDENTIALS`（账号不存在与密码错误返回同一提示，防账号枚举）、
`403 ACCOUNT_NOT_APPROVED`（待审核/已驳回/已停用，**禁止绕过审核**）。

### GET /api/v1/auth/me — 当前用户

请求头：`Authorization: Bearer <token>`

错误：`401 UNAUTHENTICATED` / `401 TOKEN_EXPIRED` / `401 TOKEN_INVALID` / `403 ACCOUNT_NOT_APPROVED`。

### GET /api/v1/admin/users — 用户列表（管理员）

查询参数：`status`（pending/approved/rejected/disabled）、`page`、`page_size`（≤100）。

响应 `200`：`{"total": 1, "page": 1, "page_size": 20, "items": [ …UserPublic… ]}`

### POST /api/v1/admin/users/{user_id}/approve — 通过审核（管理员）

请求：`{"role": "member", "reason": "课题组新成员"}`（`role` 可为 admin/member/guest，默认 member）

错误：`404 USER_NOT_FOUND`、`409 ALREADY_APPROVED`。

### POST /api/v1/admin/users/{user_id}/reject — 驳回申请（管理员）

请求：`{"reason": "非本课题组人员"}`（**必填**）

错误：`422 REASON_REQUIRED`、`409 ALREADY_APPROVED`。

### GET /api/v1/admin/audit-logs — 审计日志（管理员，只读）

查询参数：`action`（如 `permission.denied`）、`result`（success/failure/denied）、`page`、`page_size`。
不提供 PUT/PATCH/DELETE（删除返回 `405`）。

### 鉴权与越权约定

- 管理员接口要求角色为 `admin`；会员/访客访问返回 `403 PERMISSION_DENIED`，**同时写入 `permission.denied` 审计记录**；
- 令牌只携带用户 id，角色与账号状态每次请求从数据库读取 → 停用账号、调整角色立即生效；
- 审计动作枚举：`user.register`、`user.approve`、`user.reject`、`auth.login.success`、`auth.login.failed`、`auth.login.blocked`、`permission.denied`、`admin.bootstrap`。

## 文献库接口（FR2.1 / FR2.2 / FR2.4）

所有文献接口要求登录；返回数据严格按可见范围过滤（`private` 仅本人 / `team` 已审核会员 / `public` 含访客），
不可见与不存在统一返回 `404 DOCUMENT_NOT_FOUND`，避免通过响应差异探测他人私有文献。

### POST /api/v1/library/documents/upload — 上传文件（multipart）

表单字段：`file`（PDF ≤50MB 或 .bib/.bibtex/.txt ≤5MB）、`visibility`、`tags`（英文逗号分隔）

- PDF：流式落盘后从首页文本启发式推断标题/年份/DOI，置信度 0.35—0.5，需人工复核；
- BibTeX：解析全部条目批量录入。

错误：`415 UNSUPPORTED_FILE_TYPE`、`413 FILE_TOO_LARGE`、`422 METADATA_INSUFFICIENT`（无法识别标题时要求改用手工录入）。

### POST /api/v1/library/documents/import — 按来源导入（JSON）

```json
{"source_type": "doi", "value": "10.1038/s41586-020-2649-2", "visibility": "team", "tags": ["激光"]}
```

`source_type` 取值：

| 取值 | value 内容 | 元数据来源 | 置信度 |
|---|---|---|---|
| `doi` | DOI | **Crossref 官方 API** | 0.95 |
| `link` | 链接 | 仅结构解析（识别 DOI / arXiv 编号），**不抓取网页** | 0.3—0.4 或需手工补全 |
| `bibtex` | BibTeX 文本（可多条） | 自研解析器 | 0.7 |
| `manual` | 用 `items` 传完整元数据 | 用户提供 | 1.0 |

错误：`422 METADATA_INSUFFICIENT`、`422 METADATA_FETCH_FAILED`（DOI 非法/不存在）、
`502 METADATA_FETCH_FAILED`（Crossref 不可达，可重试）。

### 响应（upload 与 import 共用，状态码 201）

```json
{
  "created": [ { "id": "…", "title": "…", "authors": ["…"], "year": 2020, "doi": "…",
                 "tags": ["激光"], "is_starred": false, "visibility": "team",
                 "source_type": "doi", "metadata_confidence": 0.95, "file_name": null,
                 "created_at": "…", "updated_at": "…" } ],
  "duplicates": [ { "id": "…", "title": "…", "year": 2020, "reason": "doi",
                    "owner_display_name": "张三", "is_owned_by_requester": true } ],
  "possible_duplicates": [],
  "message": "成功录入 1 篇文献；自动跳过重复 1 篇"
}
```

判重依据 `reason`：`file_hash`（文件 sha256 相同）/ `doi` / `title_year`。
**重复条目不静默丢弃**，一律在 `duplicates` 中显式返回；跨用户的疑似重复在 `possible_duplicates` 中提示（不暴露邮箱）。

### GET /api/v1/library/documents — 列表

查询参数：`q`（标题/摘要/期刊/DOI 关键词）、`tag`（精确标签）、`starred`、`year`、`visibility`、`page`、`page_size`（≤100）。
排序：星标优先，其次按录入时间倒序。

### GET /api/v1/library/documents/{id} — 详情

### PATCH /api/v1/library/documents/{id} — 编辑（仅上传者本人或管理员）

可改字段：`title`、`authors`、`year`、`venue`、`doi`、`abstract`、`keywords`、`url`、`tags`、`visibility`、`is_starred`。
修改标题/年份/DOI 会同步重算去重键。越权返回 `403 PERMISSION_DENIED` 并写审计。

### POST /api/v1/library/documents/{id}/merge — 手动合并（仅上传者本人或管理员）

```json
{"source_ids": ["…", "…"]}
```

合并规则：目标保留自身非空字段、补全缺失字段、标签/关键词取并集、星标取或、目标无原文时采用来源文件，随后**删除来源条目**。
响应含 `target` 与 `merged_ids`；合并明细写入审计（`document.merge`）。注意：**合并不可逆**（仅审计留痕）。

### DELETE /api/v1/library/documents/{id} — 删除

删除记录并清理原文文件，返回 `204`。

### POST /api/v1/library/documents/{id}/fulltext — 给已有文献补挂原文 PDF

表单字段：`file`（原文 PDF，≤50MB，需含文本层）。

给「只有题录+摘要」的文献补挂原文，抽取全文并**立即重建分块**，使全文**当场可被检索**。
典型场景：文献经 DOI/链接/BibTeX 导入，之后拿到原文 PDF——直接重新上传会被判为重复并丢弃文件，故提供本入口。

- 权限：仅上传者本人或管理员；他人文献 `403 PERMISSION_DENIED`，不可见文献 `404`（不泄露存在性）；
- 失败即回滚：扫描版/无文本层 PDF 返回 `422 PDF_NO_TEXT_LAYER`，损坏文件 `422 PDF_PARSE_FAILED`，
  非 PDF `415 UNSUPPORTED_FILE_TYPE`，超大 `413 FILE_TOO_LARGE`；**均不改动文献已有状态、不留残留文件**；
- 已有原文时替换并**清理旧文件**；成功与失败均写审计 `document.fulltext.attach`。

响应（200）：

```json
{ "document": { "id": "…", "file_name": "原文.pdf", "...": "…" },
  "chunks": 128, "replaced": false }
```

> 批量补挂请用运维脚本 `python scripts/attach_fulltext.py --dir <PDF 目录>`，按 DOI 归一化 → 标题匹配到库内文献（不新建文献、匹配不到如实报出）。

## 检索配置与日志接口（FR1.1 / FR1.2）

### GET /api/v1/search/sources — 检索源清单

返回 9 个源：4 个可用（`crossref`、`semantic_scholar`、`arxiv`、`pubmed`，均 `enabled=true`）
与 5 个需授权（`web_of_science`、`scopus`、`cnki`、`wanfang`、`wechat`，均 `enabled=false`、`requires_auth=true`）。
每项附带能力矩阵 `capabilities`（keywords / booleans / authors / venues / year_range），用于判断哪些过滤条件真正生效。

### POST /api/v1/search/sources/{source}/test — 连接测试

对指定源发起最小查询探活，返回 `{source, label, ok, message}`；结果写入审计（`search.source.test`，成功/失败均留痕）。
需授权源返回 `404 SOURCE_UNAVAILABLE`（附需授权说明）。

### GET /api/v1/search/keyword-groups — 关键词组列表

可见范围：本人创建的 + 管理员共享的（管理员可见全部）。查询参数：`q`、`mine`、`enabled`、`page`、`page_size`。
每项返回 `query_preview`（规范化查询表达式），例如 `(激光) AND (增材制造) AND (LPBF OR laser powder bed fusion)`。

### POST /api/v1/search/keyword-groups — 新建

```json
{
  "name": "激光增材制造缺陷",
  "keywords": ["激光", "增材制造"],
  "synonyms": [["LPBF", "laser powder bed fusion"]],
  "boolean_logic": "AND",
  "authors": [], "venues": [],
  "year_from": 2020, "year_to": 2025,
  "sources": ["crossref", "arxiv", "pubmed"],
  "schedule": "manual", "is_shared": false, "enabled": true
}
```

语义：`keywords` 每项各成一个词项组；`synonyms` 每个子数组是一个同义词组（组内 OR）；词项组之间按 `boolean_logic` 组合。
错误：`409 KEYWORD_GROUP_EXISTS`（同创建者重名）、`422 VALIDATION_ERROR`（含需授权源时提示「需获得授权」）、
`403 PERMISSION_DENIED`（非管理员设置 `is_shared`）。

### GET / PATCH / DELETE /api/v1/search/keyword-groups/{id}

仅创建者或管理员可改；共享组对其他会员只读（越权修改返回 403 并写 `permission.denied` 审计）。删除会级联清理该组的检索日志与命中。

### POST /api/v1/search/keyword-groups/{id}/run — 立即检索

```json
{"sources": ["crossref", "arxiv"]}
```

`runs` 为逐源执行结果（每源一条日志），单源失败不影响其它源：

```json
{
  "batch_id": "…",
  "query_preview": "(激光) AND (增材制造)",
  "runs": [ { "source": "crossref", "status": "success", "query_text": "激光 增材制造 | years=2020-2025",
              "applied_filters": {"keywords": true, "booleans": false, "year_range": true},
              "result_count": 50, "new_count": 47, "duration_ms": 1194,
              "field_completeness": {"title": 1.0, "doi": 1.0, "abstract": 0.08} } ],
  "aggregate_completeness": {"title": 1.0, "abstract": 0.08},
  "message": "共 2 个源执行完成；失败源：arxiv"
}
```

错误：`409 KEYWORD_GROUP_DISABLED`、`422 SOURCES_REQUIRED`、`422 SOURCE_UNAVAILABLE`（需授权源）。
注意：`applied_filters` 如实反映哪些过滤条件在该源生效——不支持的条件不会被静默忽略。

### GET /api/v1/search/runs — 检索日志

按源记录；仅返回可见关键词组下的执行记录。过滤：`group_id`、`source`、`status`。

### GET /api/v1/search/runs/{run_id}/hits — 命中记录

按相关性得分倒序。过滤：`min_score`（0—1）、`state`、`only_new`（仅看尚未入库：检索时库中不存在**且**未被导入）。

### POST /api/v1/search/hits/import — 命中导入文献库

```json
{"hit_ids": ["…"], "tags": ["检索导入"], "visibility": "team"}
```

已在库中的命中会被跳过并在 `skipped` 中返回；成功导入的命中状态变为 `imported` 并写 `document_id`。
不能导入他人私有关键组下的命中（返回 404）。

## 简报接口（FR1.4 / FR1.5）

状态机：`draft → pending_review → approved → sent`，另有 `rejected`（可修改后重新提交）。
**只有 `approved` 才能发送**，接口层不提供任何绕过审核的路径。

可见性：简报仅本人与管理员可见；修改/提交需本人或管理员；**审核（通过/驳回）仅管理员**。

### POST /api/v1/briefs/generate — 生成简报（草稿）

```json
{"group_id": null, "period": "manual", "lookback_hours": 72, "max_items": 20, "min_score": 0.5}
```

数据来源为 `search_hits`：只取当前用户可见关键词组下、时间窗内、得分达标、且未被既往简报引用过的命中
（跨源同一文献按 dedup_key 去重，保留得分更高者）。响应含 `generation_ms`。
错误：`422 NO_BRIEF_CANDIDATES`（无达标命中，提示先检索或放宽阈值）。

条目字段覆盖 FR1.4 全部要求：`title`、`authors`、`source`、`abstract_snippet`、
`relevance_score`、`recommend_reason`（由命中关键词 + 来源/刊名/年份构成，可复核）、`url`/`doi`。

### GET /api/v1/briefs — 简报列表

查询参数：`status`（管理员可用 `pending_review` 看待办队列）、`group_id`、`mine`、`page`、`page_size`。

### GET /api/v1/briefs/{id} — 详情（含条目）

### PATCH /api/v1/briefs/{id} — 修改（仅 draft/pending_review）

```json
{"title": "人工修订标题", "remove_item_ids": ["…"]}
```

移除条目后自动重新编号并更新 `items_count`/`top_score`。审核通过后修改返回 `409`。

### POST /api/v1/briefs/{id}/submit — 提交审核

### POST /api/v1/briefs/{id}/approve — 审核通过（管理员）

```json
{"reason": "内容合规", "scheduled_send_at": null}
```

`scheduled_send_at` 留空表示立即进入发送队列（由 60 秒周期的 Beat 任务发出，满足「审核通过后 ≤5 分钟发送」）。

### POST /api/v1/briefs/{id}/reject — 驳回（管理员，原因必填）

### POST /api/v1/briefs/{id}/send — 立即发送

未通过审核返回 `409 BRIEF_NOT_APPROVED`。响应含逐条 `deliveries`（通道/收件人/结果/原因）。

### GET /api/v1/briefs/{id}/deliveries — 投递记录

### GET /api/v1/briefs/delivery-stats — 投递统计（管理员）

成功率的统计口径：`success / (success + failed)`；**通道未配置的 `skipped` 不计入分母**，
避免用「跳过」抬高成功率。

### 运维接口（管理员）

| 接口 | 用途 |
|---|---|
| `POST /api/v1/briefs/scheduler/run-searches` | 手动触发一次「到期关键词组扫描」（等价于 Beat 一个周期） |
| `POST /api/v1/briefs/scheduler/dispatch` | 手动触发一次「待发送简报扫描」（等价于 Beat 一个周期） |

### 投递通道

| 通道 | 触发条件 | 未就绪时的行为 |
|---|---|---|
| `inbox`（站内） | 始终启用 | — |
| `email` | 配置了 `SMTP_HOST` 且 `SMTP_FROM` | 记为 `skipped` 并写明原因，**不伪装成功** |

## RAG 检索与分块接口（FR2.3 基础 / FR2.5 引用来源）

### GET /api/v1/rag/capabilities — 能力说明（如实披露）

返回当前检索后端与能力边界，**不把关键词检索包装成混合检索**：

```json
{
  "backend": "keyword",
  "keyword_search": true,
  "vector_search": false,
  "hybrid_search": false,
  "notes": "当前为关键词后端（子串匹配 + 词频打分）…BM25 与向量混合检索需 OpenSearch + pgvector（待 Docker 环境，见风险 R28）",
  "chunk_size": 800,
  "chunk_overlap": 120
}
```

### POST /api/v1/rag/search — 片段级检索（可溯源）

```json
{"query": "扫描速度 致密度", "document_ids": [], "tag": "激光", "year": 2024, "limit": 10}
```

返回按得分倒序的片段，**每条都可定位回原文**：

```json
{
  "query": "扫描速度 致密度",
  "backend": "keyword",
  "total": 2,
  "items": [
    {
      "citation_key": "<文档ID>#0",
      "chunk_id": "…", "chunk_index": 0,
      "document_id": "…", "document_title": "扫描速度与激光功率对致密度的影响",
      "authors": ["San Zhang"], "year": 2024, "venue": "Additive Manufacturing",
      "char_start": 0, "char_end": 265,
      "snippet": "…", "snippet_start": 0,
      "score": 43.5, "matched_terms": ["扫描", "致密"]
    }
  ]
}
```

检索严格按文献可见范围过滤（FR2.4）；打分口径：命中词频（上限 5）× 覆盖率，标题命中额外加权 2。

**候选窗口（决定召回的关键，见验收矩阵 A85 / 缺陷 D23）**

检索分两段执行，配置项均可通过环境变量调整：

1. **词项区分度过滤**（`RETRIEVAL_COMMON_TERM_RATIO=0.4`）：统计每个查询词项在可见片段中的命中占比，丢弃占比 ≥ 阈值的「常见词」（如 `laser`、`fusion`）；但至少保留 1 个最低频词项（避免查询词都很常见时返回空），且**仅当可见片段数 ≥ `RETRIEVAL_COMMON_TERM_MIN_CORPUS`（默认 200）时才启用**——小范围检索（如只对 1—3 篇文献做综述）占比统计无意义，此时不做丢弃以保证召回。
2. **加权候选排序 + 截断**（`RETRIEVAL_CANDIDATE_LIMIT=2000`）：候选按「词项区分度加权命中数」（权重 1/(1+命中数)，IDF 式近似）降序取前 N 段，再在 Python 层精确打分取 top-k。

历史实现的候选是「按任意顺序取 limit×20 段」，在真实库（常见词命中 2000+ 段）里长尾相关文献会被挤在窗口外、连打分机会都没有：**实库 2538 篇实测，整条标题作查询的 Hit@8 从 2% 提升到 95%、MRR 从 0.025 提升到 0.879**；代价是常见词查询的延迟上升（p50 6 ms → 121 ms，仍远低于 FR2.3 的 2 秒要求）。

**跨语言 / 同义查询扩展（见验收矩阵 A86）**

库内语料几乎全为英文，而用户常用中文提问——中文查询的词面检索召回为 0。为此在检索前加一层**查询侧**扩展（不改索引、不动打分）：

1. **领域受控词表**（离线、确定性）：复用 `domain/ontology` 的中英文别名（工艺参数 / 缺陷 / 材料 / 性能 / 工艺）与一张常用学术表达补充表，把中文术语映射为英文检索词（如 扫描速度→scan speed、致密度→relative density/densification、熔池→melt pool），最长优先匹配；
2. **大模型改写**（需配置模型）：词表未命中时把中文问题改写为英文关键词。

触发与合并规则：**先按原查询检索，只有命中不足 `limit` 时才扩展**，且扩展命中排在原始命中之后（原始语义优先）；中文查询会返回 `query_expansion`（`mode` = `ontology`/`llm`/`none`、`added_terms`、`matched_terms`、`note`）写入问答检索元信息、综述 `content.query_expansion` 与 Idea/Agent 审计，**如实呈现是否用了扩展**。

### GET /api/v1/rag/documents/{id}/chunks — 查看分块

返回分块文本、`char_start`/`char_end` 与 `source`（`pdf` 原文 / `metadata` 元数据+摘要 / `manual`）。

### POST /api/v1/rag/documents/{id}/reindex — 重建分块

有 PDF 原文则抽取全文切分，否则退化为「标题+作者+刊名+年份+摘要」并**如实标注来源**。
错误：`422 NO_CHUNKS`（既无原文也无摘要）。

## 文献综述接口（FR2.5）

### GET /api/v1/reviews/meta/model — 模型配置状态

```json
{"llm_configured": false, "model": null, "prompt_version": "review-v1",
 "message": "未配置大模型：请在 .env 中设置 LLM_BASE_URL 与 LLM_MODEL（本地 vLLM/Ollama 的 OpenAI 兼容端点）"}
```

### POST /api/v1/reviews — 生成综述（含引用校验）

```json
{"topic": "激光选区熔化工艺参数对致密度的影响", "doc_ids": [], "tag": "激光", "year": null,
 "max_documents": 30, "max_chunks": 24}
```

流程：选文献 → 补建分块 → 以主题检索片段（无命中时回退按序取块并标注 `retrieval_mode=fallback_first_chunks`）
→ 调大模型（OpenAI 兼容，`response_format=json_object`）→ **引用校验** → 落库 + 审计。

响应要点（`ReviewDetail`）：

| 字段 | 说明 |
|---|---|
| `sections[]` | 章节标题、正文、引用编号 |
| `comparison_table` | 对比表（columns/rows） |
| `timeline[]` / `research_gaps[]` | 时间线与研究空白 |
| `citations[]` | 引用列表：`chunk_id`、`document_title`、`char_start/char_end`、片段，可定位回原文 |
| `citation_total` / `citation_traceable` / `traceable_rate` | **引用可溯源率**（能对应到真实片段的引用 / 引用总数） |
| `citation_check.sections[]` | 章节级校验：有效引用、词面支撑度、是否可溯源、未支撑词示例 |
| `prompt_version` | 产出该综述的提示词版本（可追溯、便于 A/B） |
| `retrieval_mode` | `relevance` 或 `fallback_first_chunks` |

错误：

| 状态码 | code | 场景 |
|---|---|---|
| `422` | `MODEL_NOT_CONFIGURED` | 未配置大模型——**不会用规则拼凑内容冒充模型输出**，失败记录仍落库含原因 |
| `502` | `LLM_CALL_FAILED` | 模型调用失败（网络/响应不合法），可重试 |
| `422` | `NO_DOCUMENTS` / `NO_CHUNKS` | 无可用文献或片段 |
| `404` | `DOCUMENT_NOT_FOUND` | 指定了不可见/不存在的文献 |

> 引用校验的边界：它校验「引用编号是否对应真实片段 + 章节内容与所引片段的词面支撑度」，
> 能识别引用不存在或张冠李戴，但**不构成语义蕴含证明**（见风险 R30）。

### GET /api/v1/reviews — 综述列表

可见范围：本人 + 管理员；过滤 `status`、`mine`、分页。

### GET /api/v1/reviews/{id} — 详情 ／ DELETE /api/v1/reviews/{id} — 删除

## 科研 Idea 接口（FR3.1—FR3.4）

### POST /api/v1/ideas — 生成 Idea（201）

```json
{"topic": "激光选区熔化工艺参数与缺陷抑制", "doc_ids": [], "tag": "激光", "year": null,
 "category": null, "max_documents": 20, "max_chunks": 16}
```

流程：选文献（与综述共用可见性规则）→ 补建分块 → 片段检索 → 调大模型（`response_format=json_object`）
→ 解析 `related_citation_keys`（全部无效时退回最相关片段并把 `related_docs_source` 标为 `top_chunks`）
→ **四维确定性评分** → 落库 + 审计。

响应要点（`IdeaPublic`）：

| 字段 | 说明 |
|---|---|
| `title` / `summary` / `problem` / `method` / `innovation` / `feasibility` / `resources` / `risks` | Idea 正文（FR3.2 字段完整率 100%，由 Schema 约束） |
| `category` / `tags[]` | 分类与主题标签（用于订阅推送匹配） |
| `related_docs[]` | 相关文献：`citation_key`、`chunk_id`、`document_id`、`char_start/char_end`、片段——**可定位回原文** |
| `score_novelty` / `score_feasibility` / `score_impact` / `score_compliance` / `score_total` | 四维与综合评分（0—1） |
| `score_reason` | 评分依据：各维度命中证据、权重、合成公式、模型自评分（`llm_self_score`）、`related_docs_source` |
| `status` | `draft` / `published` / `archived` |
| `model` / `prompt_version` / `generation_ms` | 产出该 Idea 的模型、提示词版本（`idea-v1`）与耗时 |

错误：

| 状态码 | code | 场景 |
|---|---|---|
| `422` | `MODEL_NOT_CONFIGURED` | 未配置大模型——**不会用规则拼凑内容冒充模型输出**，失败记录落库含原因 |
| `502` | `LLM_CALL_FAILED` | 模型调用失败（网络/响应不合法） |
| `422` | `NO_DOCUMENTS` / `NO_CHUNKS` | 无可用文献或片段 |

### GET /api/v1/ideas — 列表

参数：`q`（标题/概述/问题）、`category`、`tag`、`status`、`mine`、`favorites`（仅看我收藏）、`min_score`、`page`、`page_size`。
可见范围：管理员全部；创建者本人全部；**已发布**的对已审核会员可见（访客仅见自己创建的）。
排序：综合评分倒序 → 创建时间倒序。

### GET /api/v1/ideas/{id} — 详情

不可见按 `404 IDEA_NOT_FOUND` 处理（不泄露存在性）。

### PATCH /api/v1/ideas/{id} — 人工修订

可改 `title/summary/problem/method/innovation/feasibility/resources/risks/category/tags`。
仅创建者或管理员；越权返回 `403 PERMISSION_DENIED` 并写审计；已归档不可改（`409`）。

### POST /api/v1/ideas/{id}/publish — 发布并按订阅推送

```json
{"idea": {...}, "pushes": [{"channel": "inbox", "status": "success", "matched_tags": ["激光选区熔化"]}],
 "message": "已发布；按订阅匹配 1 位会员，生成 2 条推送记录（其中 1 条邮件推送因未配置 SMTP 被跳过）"}
```

匹配规则：订阅标签交集或分类命中；**创建者本人不推送给自己**；仅向已审核会员推送。
邮件通道未配置 SMTP 时记为 `skipped`（**不伪装成功**）。重复发布返回 `409 ALREADY_PUBLISHED`。

### POST /api/v1/ideas/{id}/feedback — 收藏 / 评分 / 评论

```json
{"is_favorite": true, "rating": 4, "comment": "方向明确，实验设计可执行"}
```

三者可分别提交（至少一项，否则 `422 NOTHING_TO_UPDATE`）；同一用户幂等 upsert，并实时刷新
`favorites_count` / `comments_count` / `rating_count` / `rating_avg`。

### GET /api/v1/ideas/{id}/feedbacks ／ GET /api/v1/ideas/{id}/pushes

反馈列表（含用户显示名）与推送记录（通道、结果、命中标签、原因）。

### GET /api/v1/ideas/stats — 统计

`scope=mine|all`（`all` 仅管理员）。口径：**「可用」= 被收藏过或人工评分均值 ≥3.5**（仅人工反馈，不含模型自评）。

### GET / PATCH /api/v1/ideas/subscription — 我的订阅偏好

```json
{"tags": ["激光选区熔化", "熔池监测"], "categories": ["过程监测"], "enabled": true}
```

读取时不存在会自动创建（含空偏好）。

### GET /api/v1/ideas/{id}/export?format=markdown|json — 导出

Markdown：含评分依据、正文与引用字符区间，响应带 `Content-Disposition: attachment`；
JSON：含 `feedbacks` 明细。导出动作写审计（`idea.export`）。

## 闭环反馈与迭代学习接口（FR4.1—FR4.4）

### POST /api/v1/feedback — 提交反馈（201，幂等）

```json
{"target_type": "idea", "target_id": "…", "verdict": "useful",
 "reason_tags": ["方法可执行"], "comment": "参数区间明确，可直接复现",
 "context": {"prompt_version": "idea-v1", "model": "qwen2.5", "component": "prompt"}}
```

- `target_type`：`idea` / `review` / `brief` / `document` / `search_hit`（五类产出物统一入口）；
- `verdict`：`useful` / `useless` / `infeasible` / `misunderstood` / `outdated` / `off_topic` / `other`；
- **原因标签与自由文本至少填其一**，否则 `422 FEEDBACK_EMPTY`（保证结构化存储率 100%）；
- 同一用户对同一目标只有一条记录（幂等 upsert）；目标不可见按 `404 TARGET_NOT_FOUND`（不泄露存在性）；
- 提交后自动聚合到偏好库；`component` 由 `context.component` 指定，未指定时按目标类型默认
  （idea/review → `prompt`，brief → `briefing`，document → `retrieval`，search_hit → `ranking`）。

### GET /api/v1/feedback ／ GET /api/v1/feedback/stats ／ GET /api/v1/feedback/coverage

| 接口 | 权限 | 说明 |
|---|---|---|
| `GET /feedback` | 登录 | 反馈列表；普通用户仅本人，管理员可查全部；支持 `target_type`/`target_id`/`verdict`/`component`/`mine` 过滤 |
| `GET /feedback/stats` | 管理员 | `useful_rate`（有用率）与 `structured_rate`（结构化存储率，恒为 1.0，口径随响应给出） |
| `GET /feedback/coverage` | 管理员 | 按目标类型给出覆盖率 = 有明确结论的目标数 / 目标总数 |

### GET /api/v1/preferences ／ GET /api/v1/preferences/summary

当前用户的结构化偏好库：`dimension`（`topic`/`reason`/`tag`/`category`/`source`/`method`/`venue`）、
`value`、`weight`（=(正−负)/(正+负)，范围 [-1,1]）、正/负计数与最近原因。
正反馈沉淀**主题偏好**（目标标签/分类/主题 + 自由文本词），负反馈沉淀**原因偏好**（原因标签 + 自由文本词）。

### POST /api/v1/iterations ／ GET /api/v1/iterations

记录与查看迭代：`component`（`prompt`/`retrieval`/`ranking`/`scoring`/`briefing`）、
`version_from` → `version_to`、`change_summary`、`evidence`。写入需管理员；**查看对所有登录用户开放**（迭代透明）。

### POST /api/v1/experiments — 创建 A/B 实验（管理员，201）

```json
{"name": "提示词 v1 vs v2", "component": "prompt", "min_improvement": 0.1,
 "variants": [
   {"name": "对照组", "is_control": true, "config": {"version": "v1"}},
   {"name": "实验组", "config": {"version": "v2",
     "override": {"key": "idea.weights", "value": [0.4, 0.3, 0.2, 0.1]}}}]}
```

至少 2 个变体、必须且仅有一个对照组（未指定则第一个为对照组）。
`config.override` 为可选：**采纳该变体时会把该配置真正写入运行时覆盖**（白名单键），从而改变系统行为。

| 接口 | 权限 | 说明 |
|---|---|---|
| `GET /experiments`、`GET /experiments/{id}` | 登录 | 列表与详情（含变体与已落库指标） |
| `GET /experiments/overview` | 管理员 | 各状态数量与采纳率 |
| `POST /experiments/{id}/start` | 管理员 | 仅 `draft` 可开始 |
| `POST /experiments/{id}/assign` | 登录 | 返回当前用户分流（`sha256(experiment:user)` 确定性，稳定不变） |
| `POST /experiments/{id}/evaluate` | 管理员 | 按分流与反馈**复算**各变体有用率与相对提升，落库并给出是否达门槛 |
| `POST /experiments/{id}/adopt` | 管理员 | 采纳变体：写迭代日志、（如有）落地 override、留可回滚快照 |
| `POST /experiments/{id}/rollback` | 管理员 | 回滚：恢复被覆盖配置并写反向迭代日志 |

评估响应要点（`ExperimentEvaluation`）：各变体 `sample_size`/`metric_value`/`improvement`/`sufficient_sample`、
`recommended_variant_id`、`adopt_recommended`（提升 ≥ `min_improvement` 才为 true）、`reason` 与 `notes`
（样本不足时明确提示「建议继续观察」，不给伪结论）。

### 人工干预（管理员，FR4.4）

| 接口 | 说明 |
|---|---|
| `POST /interventions/tags` | 修正文献 / Idea 标签（同步维护检索用 `tags_text`），可回滚 |
| `POST /interventions/reindex` | 重建文献分块；**幂等，故 `reversible=false`** 并在响应中如实标注 |
| `POST /interventions/recalibrate` | 按反馈中正负样本的维度区分度**再校准 Idea 四维权重**并立即生效（一期「重训」的规则侧实现） |
| `POST /interventions/export-samples` | 导出「上下文 + 结论 + 原因」样本供二期微调；不生成任何伪造指标 |
| `GET /interventions` | 干预记录（before/after 快照、是否可回滚、是否已回滚） |
| `POST /interventions/{id}/revert` | 回滚某条可回滚干预；不可回滚项返回 `409 NOT_REVERSIBLE` |

## 领域专属接口（FR5.1—FR5.4，Sprint 9）

激光加工 / 增材制造专属能力。所有抽取/标注/图谱关系均带**证据锚点**（`chunk_id` + `char_start/char_end`）可回溯原文；管理动作（分析、建图）写审计。

### 抽取与分析（FR5.1 / FR5.2）

| 接口 | 权限 | 说明 |
|---|---|---|
| `GET /domain/ontology` | 登录 | 受控词表全量（12 类工艺参数 + 缺陷/材料/性能/工艺/气氛，含别名），供核对覆盖范围 |
| `POST /domain/analyze` | 管理员 | 全库领域分析：抽取工艺参数 + 标注缺陷，幂等落库；响应 `{documents, parameters, defects, message}`（大库较慢，前端已放宽超时） |
| `GET /domain/parameters/quality` | 登录 | 抽取质量概览：总数/带值率/越界值/低置信度（人工抽检抓手） |
| `GET /domain/parameters` | 登录 | 参数列表：`document_id`/`canonical`/`min_confidence`/`outliers_only`/`limit` 过滤；含归一化值、区间、限定词、材料、原文句子 |
| `GET /domain/defects` | 登录 | 缺陷标注列表：`document_id`/`canonical`/`evidence_kind`（observed/negated/suppressed）过滤；否定语境（「未见裂纹」）不计为存在 |

### 知识图谱（FR5.3）

| 接口 | 权限 | 说明 |
|---|---|---|
| `POST /domain/graph/build` | 管理员 | 基于抽取结果整体重建图谱（幂等）；返回新增/总量与耗时 |
| `GET /domain/graph/stats` | 登录 | 规模统计：按类型实体数、按谓词关系数、`entity_target=1000` 口径 |
| `GET /domain/graph/entities` | 登录 | 实体检索：`keyword`/`entity_type`/`limit` |
| `GET /domain/graph/entities/{id}/neighbors` | 登录 | 邻居关系（出入边带谓词/极性/支持数/置信度） |
| `GET /domain/graph/entities/{id}/profile` | 登录 | 材料画像：关联工艺/参数/缺陷/性能 |
| `GET /domain/graph/effects?keyword=扫描速度` | 登录 | 参数影响聚合：对缺陷与性能的正反向影响（文献冲突时标记） |
| `GET /domain/graph/paths?source_id=&target_id=&max_hops=3` | 登录 | 图谱推理：≤3 跳（默认）路径，返回节点序列与边谓词 |

### 实体模块与双向链接（FR5.3 增强）

| 接口 | 权限 | 说明 |
|---|---|---|
| `GET /domain/graph/entities/{id}` | 登录 | 实体详情：属性、正向/反向/双向链接计数、度数 |
| `GET /domain/graph/entities/{id}/links` | 登录 | **正向链接（出边）+ 反向链接（入边）**，每条带 `bidirectional` 标记与证据 |
| `GET /domain/graph/entities/{id}/backlinks` | 登录 | 反向链接视图：按来源实体聚合，标注是否构成双向链接 |
| `POST /domain/graph/entities` | 管理员 | 人工新建实体；同类型同名返回 **409** 并给出已有实体 id（不静默合并） |
| `PATCH /domain/graph/entities/{id}` | 管理员 | 更新名称/属性；同名冲突 409，空请求体 400 |
| `DELETE /domain/graph/entities/{id}` | 管理员 | 删除实体并级联清理其关系，返回被清理关系数 |
| `POST /domain/graph/entities/{id}/merge` | 管理员 | 合并实体（`source_id` 并入路径上的目标实体）；仅同类型；重复三元组与自环去重并并入支持度 |
| `POST /domain/graph/relations` | 管理员 | 人工新增关系（构建双向链接）；重复三元组 409、自环 400 |
| `DELETE /domain/graph/relations/{id}` | 管理员 | 删除关系；不存在 404 |

### 人工锁定与合并映射（FR5.3 增强：人工成果跨重建存活）

| 接口 | 权限 | 说明 |
|---|---|---|
| `POST /domain/graph/entities/{id}/lock` | 管理员 | 锁定/解锁实体（`{locked, note?}`）；锁定后重建图谱保留其**存在与人工名称/属性**（提及/文献计数按新语料重新累计）；状态未变化返回 400 |
| `POST /domain/graph/relations/{id}/lock` | 管理员 | 锁定/解锁关系（`{locked}`）；锁定关系重建时按「端点类型+归一化名」重新挂载后保留 |
| `GET /domain/graph/merges` | 管理员 | 合并映射列表（每次人工合并登记一条 source→target） |
| `DELETE /domain/graph/merges/{id}` | 管理员 | 取消映射；取消后重建不再自动合并（已合并的关系不自动还原） |

**重建图谱时的保留语义**（`POST /domain/graph/build` 返回值与消息中如实给出计数）：

1. `locked_entities_preserved`：锁定实体不被删除，并预置进构建缓存（同类型同名不会产生重复行）；
2. `locked_relations_restored` / `locked_relations_dropped`：锁定关系按端点名称重新挂载；端点已消失的计入 dropped（不保留悬空边）；
3. `merge_mappings_applied`：重建后统一套用合并映射，使「语料重新抽出同名 source」时自动并回目标；目标缺失则跳过并计入 skipped（不静默丢失映射）。

`POST /domain/graph/entities/{id}/merge` 会自动：写入/更新映射（同一 source 再合并时覆盖）、**锁定目标实体**（保证重建后映射有落点）。

**双向链接定义**：两个实体间存在方向相反的关系对（A→B 与 B→A），两端渲染时均标 `bidirectional=true`，可在实体模块内互相跳转（前端保留浏览历史，支持「返回上一实体」与面包屑回退）。所有人工维护动作写审计（`domain.entity.*` / `domain.relation.*`）；**未锁定**的人工内容在重建图谱时会被派生数据替换，锁定与合并映射见上一节。

### 实验方案推荐（FR5.4）

| 接口 | 权限 | 说明 |
|---|---|---|
| `POST /domain/plans` | 登录 | 按目标性能（+可选材料/目标值）推荐参数组合；附文献证据、支持计数、置信度、注意事项；**证据不足 409 拒绝，不编造参数** |
| `GET /domain/plans` | 登录 | 方案列表（`mine=true` 仅本人） |
| `GET /domain/plans/{id}` | 登录 | 方案详情（组合与证据完整结构） |
| `POST /domain/plans/{id}/evaluate` | 登录 | 人工可行性评估：`feasibility_score` 1—5（≥4 计可行）+ 说明；留痕评估人与时间 |
| `GET /domain/plans/stats` | 管理员 | 可行率 vs 目标 70% 统计 |

## 多智能体协作接口（Sprint 10）

主控 Agent 路由 → 专职 Agent 执行 → 全过程落库（`agent_runs`）并写审计。**失败不隐藏**：`status=failed` 时 `error` 明确指出第几步、哪个 Agent、什么原因；`steps` 保留已完成步骤。

| 接口 | 权限 | 说明 |
|---|---|---|
| `GET /agents/catalog` | 登录 | 子 Agent 目录（11 个）：key、名称、职责、触发关键词、是否仅管理员 |
| `POST /agents/route` | 登录 | **仅预览路由**（不执行）：返回 `agent/name/reason/model`；大模型不可用时回退规则路由并如实标注 |
| `POST /agents/run` | 登录 | 下发任务：`{task, agent?, chain?, params?}`。`chain` 非空时按序执行多 Agent（前序结果作为后续上下文）；`agent` 留空则由主控 Agent 路由 |
| `GET /agents/runs` | 登录 | 运行历史（会员仅本人；管理员可见全部）；每条带 `steps_count`（I3-3：>1 即协作链） |
| `GET /agents/runs/{id}` | 登录 | 运行详情：`route_reason/steps/result/answer/error/model/duration_ms`；越权访问按 404 处理 |
| `GET /agents/stats` | 登录 | 成功/失败数、成功率、平均耗时、各 Agent 调用分布、大模型是否已配置 |

**13 个专职 Agent**

| key | 名称 | 职责 | 权限 |
|---|---|---|---|
| `search` | 检索 Agent | 库内片段检索；指定 `group_id` 时走多源在线检索 | 登录 |
| `parse` | 解析 Agent | `doi` / `url` / `bibtex` → 结构化元数据（缺参数则明确失败） | 登录 |
| `library` | 知识库 Agent | 文献库规模、来源与标签分布、分块、疑似重复 | 登录 |
| `review` | 综述 Agent | 生成带引用可溯源校验的综述（需配置大模型） | 登录 |
| `idea` | Idea Agent | 生成 Idea 并四维评分（需配置大模型） | 登录 |
| `domain` | 领域 Agent | 图谱规模、参数/缺陷 Top、材料画像（`params.material`） | 登录 |
| `brief` | 简报 Agent | 生成简报**草稿**（送审后由定时任务发送，不跳过审核） | 登录 |
| `feedback` | 反馈 Agent | 闭环反馈统计、偏好库、A/B 实验概览 | 登录 |
| `progress` | 进度 Agent | 待办与阻塞项盘点（审核队列、草稿简报、失败检索、我的产出） | 登录 |
| `compliance` | 合规安全 Agent | 审计统计、越权拦截、安全基线自检 | **仅管理员** |
| `qa` | 文档问答 Agent | 就本人可见文献库提问（RAG 检索 + 大模型作答 + `[K编号]` 引用溯源；需配置大模型） | 登录 |
| `experiment` | 实验 Agent | 按目标性能从图谱推荐参数组合，产出对照组/自变量/因变量/评价方式四要素（2026-11-20 新增） | 登录 |
| `mcp` | 外部工具 Agent | 调用外部 MCP server 的工具，默认只读；写操作需显式 `allow_write=true`（2026-11-20 新增） | 登录 |

`params` 常用键：`doc_ids`（UUID 数组）、`tag`、`year`、`max_documents`、`max_chunks`、`group_id`、`doi`、`url`、`bibtex`、`material`、`category`、`limit`、`question`。

## 知识库问答助手接口（Sprint 11 / 11.5）

面向「基于 RAG 知识库的文档问答助手」：**证据来自三处** —— ① 用户可见文献库片段；② 会话内上传的附件（PDF / 文本）；③ 库内无据时自动触发的**联网检索**（仅官方开放学术接口）。三者统一编号 `[K1..Kn]`，引用一律可溯源并**标注来源类型**。

会话无需用户填写标题与范围：**标题由 AI 依据对话主题自动生成**（`title_source` 如实标注 `llm` / `fallback`）。

**诚实性约束**：只有三处来源都无据时才写「资料不足」并说明缺什么；未命中的引用编号会被剔除并如实统计；未配置大模型时明确报错，不编造内容。

| 接口 | 权限 | 说明 |
|---|---|---|
| `GET /qa/capabilities` | 登录 | 能力自述：`llm_configured`、`model`、`prompt_version`(qa-v2)、`retrieval_backend`、`visible_chunk_total`、`default_top_k`(8)、`max_top_k`(20)、`auto_title`、`attachment_suffixes`、`attachment_max_bytes`、`web_search_sources`、`web_search_enabled`、`note` |
| `POST /qa/sessions` | 登录 | 新建会话（201）。`body` 可全空：`{title?, scope?}`；标题留空则由 AI 在首问后自动生成，范围留空即「可见文献库 + 本轮附件」 |
| `GET /qa/sessions` | 登录 | 我的会话列表（按更新时间倒序，`limit` 1—100） |
| `GET /qa/sessions/{id}` | 登录 | 会话详情（含 `messages` 与 `attachments`） |
| `DELETE /qa/sessions/{id}` | 登录 | 删除会话（级联删除消息、附件记录与附件文件；写审计） |
| `POST /qa/sessions/{id}/attachments` | 登录 | **上传附件**（multipart，201）：抽取文本 → 按与文献一致的分块策略切分（含字符区间）→ 落库；返回 `file_name / size_bytes / text_source / char_count / chunk_count / status` |
| `GET /qa/sessions/{id}/attachments` | 登录 | 会话附件列表 |
| `DELETE /qa/attachments/{id}` | 登录 | 删除附件（含分块与文件；写审计） |
| `POST /qa/sessions/{id}/ask` | 登录 | 提问（一次性返回）：`{question (2—2000 字), top_k? (1—20), scope?, web_search? (默认 true)}`；返回 `{session, user_message, assistant_message}` |
| `POST /qa/sessions/{id}/ask/stream` | 登录 | **流式提问（SSE，`text/event-stream`）**：事件顺序 `user`（用户消息**已落库并下发**，提问气泡立刻可见）→ `delta`*（回答正文增量，边生成边显示）→（`status`：如「已联网补充检索，重新作答中」，带 `reset=true` 表示此前流出的正文作废）→ `done`（完整助手消息，含引用与检索元信息）→（`title`：AI 标题生成完成后补发，不阻塞回答交付）。模型仍以 JSON 输出并保留结构化字段，后端从增量里提取 `answer` 正文后下发，因此前端收到的是**纯文本增量而非 JSON 片段**；未登录/越权在开始推流前按 401/404 返回标准 JSON |

**附件约束**

- 支持类型由 `QA_ATTACHMENT_SUFFIXES` 决定：**PDF（`.pdf`）**、**Word（`.docx`）** 与文本类（`.txt/.md/.markdown/.csv/.json/.log/.yaml/.yml`）；单文件上限 `QA_ATTACHMENT_MAX_BYTES`（默认 20 MB）；
- 抽取口径：PDF 用 `pypdf` 取全文本；**`.docx` 用 `python-docx` 取正文段落与表格**（表格以 `[表格 n]` + 行内 `|` 分隔保留，便于模型区分；**不含**页眉/页脚、脚注与批注，避免页码等噪声）；提取出的文本按与文献一致的分块策略切分并保留字符区间；
- **不支持**旧版二进制 `.doc`（格式不同，需先转存为 `.docx`）、扫描版 PDF 与纯图片 Word——不支持的类型返回 415 `UNSUPPORTED_FILE_TYPE`，抽不出文本（含损坏文件）返回 422 `ATTACHMENT_TEXT_EMPTY` / `ATTACHMENT_PARSE_FAILED` 并说明原因，**不静默入库空附件、不留残留文件**；
- 附件**只服务所在会话**：不进入文献库、不参与去重与图谱；删除会话时一并清理；
- 引用来源为附件时给出 `attachment_id` / `attachment_name` 与文件内字符区间（`char_start`/`char_end`）。

**联网兜底（两道闸门）**

1. 文献库与附件**均无命中** → 先联网检索，再把联网摘要作为证据作答（`web_search_rounds=1`）；
2. 库内/附件有命中但**模型判定依据不足** → 联网补充后**重新作答一次**（`web_search_rounds=2`）；
3. 检索词构造：英文问题直接取拉丁词项（不额外消耗模型调用）；纯中文问题用大模型改写成英文关键词（`web_query_source=llm`），模型不可用时回退为原问题（`question_raw`）并如实标注；
4. 只调用 **arXiv / Crossref / Semantic Scholar** 等官方开放接口（`QA_WEB_SOURCES`），**不做任何网页抓取**；需授权源不在其中；
5. 命中结果按查询词项做**相关性过滤与重排**（多词查询要求命中 ≥2 个词项，避免 arXiv 宽召回把 ML 论文里的 "ablation study" 当成激光烧蚀）；
6. 某个源失败（限流/网络）不影响其它源，失败原因逐源写入 `retrieval.web_attempts`；全部失败时回答中会明确写出「联网检索未成功」及原因，而不是伪装成「没有相关资料」。

**`retrieval` 字段（便于复核）**

`top_k`、`mode`、`hit_count`（文献库）、`attachment_hit_count`、`attachment_chunk_total`、`visible_chunk_total`、`auto_chunked_documents`、`web_search_enabled`、`web_search_rounds`、`web_query`、`web_query_source`、`web_hit_count`、`web_attempts`、`sources`（本次实际用到的来源）、`citation_total`、`untraceable_marks`/`untraceable_count`、`insufficient`/`insufficient_reason`、`followups`（追问建议）、`supplements`（**基于证据的补充与建议**，如适用边界、口径差异、下一步验证）。

## 实验记录与执行步骤接口（B5-19 ~ B5-21，2026-12-07）

> 菜单「实验对比辅助」。一条实验记录的生命周期：
> **建记录 → 从文献方案生成步骤 → 勾选（留完成时间）→ 填指标 → 与文献对比 → 出图 → 进论文**。
> 这张表是这条链的接口面。三个字段承载它：
> `steps`（执行步骤）、`sections`（结构化区块）、`experiment_attachments`（原始文件）。

### 记录本身

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/experiment-records` | 登录 | 列表（分页）。普通用户只看自己的，管理员看全部；可按 `status` / `project_id` / `uncategorized` 过滤 |
| `POST` | `/experiment-records` | 登录 | 新建。`metrics` 里的非数值指标（如「未测」）不进 `metrics_key`，避免与文献数值误匹配 |
| `GET` | `/experiment-records/{id}` | 登录 | 详情（读口径：管理员可读他人） |
| `PATCH` | `/experiment-records/{id}` | **仅 owner** | 编辑。只改传上来的字段；`conditions` / `metrics` / `steps` / `sections` 均为整份替换 |
| `DELETE` | `/experiment-records/{id}` | **仅 owner** | 删除。**同时清理该记录的图表与附件文件**（磁盘目录按 record_id 分层） |

### 执行步骤（B5-19）

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/experiment-records/{id}/steps:from-plan` | 由 `experiment_plans` 一键生成 5 条步骤（材料 / 参数装调 / 试制 / 测量 / 回填对比）。**整份替换**现有步骤；方案没给参数取值时如实写「需人工补齐」，不编数字 |
| `PATCH` | `/experiment-records/{id}/steps` | 整份替换步骤列表 |

**步骤对象的三个约定**（改之前先读）：

| 字段 | 约定 |
|---|---|
| `id` | 匹配键。勾选按 id 对上「哪一步」——按下标匹配会在删步骤后错位，把上一步的完成时间安到下一步头上 |
| `done_at` | **只由服务端写**：`false→true` 打当前时间（UTC ISO），`true→true` 保留旧时间，`false` 清空。前端传了也覆盖 |
| `text` | 上限 300 字；空文本的行会被丢弃（那是「清空的行」） |

### 结构化区块（B5-20）

`sections` 是记录的一个字段，读写走 `PATCH /experiment-records/{id}`，**不单独开端点**。

| 字段 | 取值 |
|---|---|
| `tab` | `overview` / `process` / `results` / `files`（四页签） |
| `type` | `text` / `table` / `metrics` / `files` |
| `content` | `{text, columns[], rows[][]}`，按类型只用其中一部分 |

两类区块的区别是这条设计的关键：

- `text` / `table` **自带内容**，存在 `content` 里；
- `metrics` / `files` 是**系统块**，`content` 永远为空 —— 它们只是「在这个位置渲染记录自身的 `metrics` / `figure_refs`」。
  存副本会造出两个真相（`metrics` 已被对比页、差距分析、图表回传三处消费）。
  因此每页最多一个系统块；写错 `tab` 时服务端**改归位而不是丢弃**。

### 附件（B5-21）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/experiment-records/{id}/attachments` | 附件列表（读口径：管理员可读他人） |
| `POST` | `/experiment-records/{id}/attachments` | 上传（multipart，201）。白名单 `.csv/.xlsx/.pdf/.txt/.zip`；单文件 ≤50 MB；每记录 ≤20 个 |
| `DELETE` | `/experiment-records/{id}/attachments/{attachment_id}` | 删除（仅 owner）。行与磁盘文件一起删 |
| `GET` | `/experiment-records/{id}/attachments/{attachment_id}/file` | **强制下载** |

**下载端点的三个响应头是安全红线，缺一不可**：

| 响应头 | 值 | 缺了会怎样 |
|---|---|---|
| `Content-Disposition` | `attachment; filename*=UTF-8''…` | 浏览器按类型渲染：`text/html` 变页面、`image/svg+xml` 变图，其中的 `<script>` 在**本站域下执行**（存储型 XSS） |
| `X-Content-Type-Options` | `nosniff` | 旧版浏览器按内容嗅探类型，绕过上面的声明 |
| `Content-Type` | `application/octet-stream` | 暴露真实类型等于把上面的 `attachment` 架空 |

**不可复用 `/pdf_images/{key}`**：那个端点是内联返回，正是上表第一条要避免的。

**`.zip` 只存不解压**：落盘后只读**中央目录**（不解压任何 member），判两条 ——
解压总体积 ≤500 MB、压缩比 ≤100:1。只看一条会漏：小体积高比例（100 KB 解出 100 MB）
与低比例大体积（全零数据 store 打包）是两类不同的炸弹。判定失败时**连已落盘的文件一起删掉**，
否则「上传→被拒→再传」会一点点把磁盘填满。

### 对比与分析

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/experiment-records/{id}/compare` | 与文献同指标数值对比。抽不到就返回空行 + `notes` 说明原因，**不编造数值** |
| `POST` | `/experiment-records/{id}/advice` | 差距分析与调整方向。无可比数据时 `skipped=true` 且**不调用大模型** |

---

## 规划中接口（按里程碑分批交付）

| 模块 | 规划路径 | 关联需求 | 状态 |
|---|---|---|---|
| 认证与审核 | `/api/v1/auth/*`、`/api/v1/admin/users` | FR1.6 | **已实现（Sprint 1）** |
| 运维审计 | `/api/v1/admin/audit-logs` | NFR4 | **已实现（Sprint 1）** |
| 订阅管理 | `/api/v1/subscriptions` | FR1.7 |
| 文献源与检索 | `/api/v1/search/*`（源清单/连接测试/关键词组/检索日志/命中） | FR1.1、FR1.2 | **部分实现（Sprint 4）**：四源接入 + 连接测试 + 逐源日志 + 字段完整率；待补定时调度、WoS/Scopus/CNKI/万方授权接入 |
| 混合检索 | `/api/v1/rag/search` | FR2.3 | **部分实现（Sprint 6）**：文档分块 + 片段级关键词检索（可溯源）；BM25/向量混合检索待 Docker（R28） |
| AI 综述与引用溯源 | `/api/v1/reviews/*` | FR2.5 | **部分实现（Sprint 6）**：生成 + 引用校验 + 结构化产出；真实模型接入待甲方（R29） |
| 简报 | `/api/v1/briefs/*` | FR1.4、FR1.5 | **部分实现（Sprint 5）**：生成/审核队列/驳回/修改/定时发送/投递统计；待补真实邮件与微信通道 |
| 文献库（上传/导入/整理） | `/api/v1/library/documents` | FR2.1、FR2.2 | **部分实现（Sprint 3）**：五类来源、去重、标签、星标、合并、编辑、删除；待补版本管理/主题分类/文件夹 |
| 综述 | `/api/v1/reviews` | FR2.5 |
| Idea | `/api/v1/ideas`、`/api/v1/ideas/{id}/feedback`、`/api/v1/ideas/{id}/publish`、`/api/v1/ideas/subscription` | FR3.1—FR3.4 | **部分实现（Sprint 7）**：生成 + 四维可解释评分 + 可溯源相关文献 + 订阅推送 + 收藏/评分/评论 + Markdown/JSON 导出；待补「分享」与微信通道，真实模型下可用率待评测 |
| 反馈与偏好 | `/api/v1/feedback`、`/api/v1/preferences` | FR4.1、FR4.2 | **已实现（Sprint 8）**：五类目标统一反馈、结构化偏好库、覆盖率与有用率；覆盖率需内测期累积 |
| 迭代与 A/B | `/api/v1/iterations`、`/api/v1/experiments/*` | FR4.3 | **已实现（Sprint 8）**：迭代日志、稳定分流、指标复算、10% 采纳门槛、采纳落地与回滚 |
| 人工干预 | `/api/v1/interventions/*` | FR4.4 | **部分实现（Sprint 8）**：标签修正/重建索引/权重再校准/样本导出与回滚；真实模型微调待 GPU 与标注集（R3/R29） |
| 领域专属 | `/api/v1/domain/*`（词表/分析/参数/缺陷/图谱/方案） | FR5.1—FR5.4 | **已实现（Sprint 9，见上方领域专属接口章节）**：16 个路由 + 前端领域知识页；正式验收口径待甲方确认（R35），真实文献 ≥1000 实体建图待 Docker 实机（R28） |
| 多智能体协作 | `/api/v1/agents/*` | 交付物 3 | **已实现（Sprint 10/11 + 2026-11-20 扩展，见上方多智能体协作接口章节）**：13 个专职 Agent + 主控路由 + 链式协作 + 运行落账 + 前端工作台 |
| 知识库问答助手 | `/api/v1/qa/*` | FR2.3 / FR2.5（RAG 问答） | **已实现（Sprint 11 / 11.5，见上方知识库问答助手接口章节）**：文献库 + 附件 + 联网三源证据、引用溯源、AI 自动标题、独立问答页；混合检索与跨语言检索待二期 |
| 进度管理 | `/api/v1/tasks`、`/api/v1/tasks/{id}/submit` | PG1—PG4 |
| 运维审计 | `/api/v1/audit-logs`、`/api/v1/admin/interventions` | FR4.4、NFR4 |

路径在实现时可能微调，调整后同步更新本文件。
（原要求「同步更新 acceptance-matrix」—— 该台账已于 2026-12-02 删除，接口口径以本文件为准。）

---

## 附：全量接口清单（2026-12-07 由 `app.openapi()` 自动生成）

> 本表由后端运行时的 OpenAPI 文档生成，**是接口存在性的唯一权威**：`app.openapi()['paths']` 共 **281 条路径 / 350 个操作**（按 `(路径, 方法)` 计数，不重复计多标签；改接口后跑 `npm run verify:numbers -- --update` 同步）。
> 上文的按模块章节是人工写的，解释「为什么这样设计」；本表只保证「有哪些、叫什么」。两者冲突时以本表为准（它是从代码里读出来的）。

| 分组 | 接口数 |
|---|---:|
| 文献库 | 34 |
| 领域专属（FR5） | 33 |
| 闭环反馈与迭代（FR4） | 23 |
| 论文撰写与修改（菜单 #9） | 20 |
| 成果展示与 PPT（菜单 #11） | 17 |
| experiment-records | 17 |
| 投稿台账（菜单 #10） | 15 |
| 科研 IDR（FR3） | 14 |
| 检索配置与日志 | 13 |
| 简报（FR1.4 / FR1.5） | 13 |
| 文献综述（FR2.5） | 13 |
| 知识库问答助手 | 11 |
| 导师与学生交互 | 9 |
| 管理员 | 7 |
| 文献标注 | 6 |
| 大模型 | 6 |
| 多智能体协作 | 6 |
| 文献翻译处理 | 6 |
| 科研绘图导出 | 6 |
| 科研绘图 | 6 |
| 多模态（图片理解） | 6 |
| 示例笔记（G08 样板页） | 5 |
| 保存的检索（B3-6） | 4 |
| RAG 检索与分块 | 4 |
| 认证 | 3 |
| 异步任务 | 3 |
| PDF图片提取 | 3 |
| 健康检查 | 2 |
| topics | 2 |
| (未分组) | 1 |
| 我的操作历史（C2） | 1 |
| 引用网络 | 1 |
| 全局搜索（C1） | 1 |
| PDF导出 | 1 |

### 文献库

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/library/attachments/{attachment_id}/file` | 读取附件文件（下载） |
| `GET` | `/library/collections` | 我的集合树（嵌套，带文献数；M1-1） |
| `GET` | `/library/documents` | 文献列表（按可见范围过滤；`collection_id` 参数按集合筛） |
| `GET` | `/library/documents/stats` | 文献库存量统计（总数 / 有全文 / 星标 / 我导入的） |
| `GET` | `/library/documents/trend` | 文献入库趋势（最近 N 个自然月，按月计数） |
| `GET` | `/library/documents/{document_id}` | 文献详情 |
| `GET` | `/library/documents/{document_id}/attachments` | 文献附件清单 |
| `GET` | `/library/documents/{document_id}/file` | 读取原文文件（供阅读器内嵌显示） |
| `GET` | `/library/documents/{document_id}/notes` | 某篇文献下的我的笔记 |
| `GET` | `/library/duplicates/scan` | 全库疑似重复扫描（B3） |
| `GET` | `/library/notes` | 我的全部笔记（跨文献，按时间倒序） |
| `GET` | `/library/projects` | 研究方向列表（含各方向文献数） |
| `GET` | `/library/suggest` | 检索框自动补全（B3-11） |
| `GET` | `/library/topics` | 按标签共现做主题聚类（A-3） |
| `POST` | `/library/citation-expand` | 按引文关系扩展候选文献（A-2，只产出候选不入库） |
| `POST` | `/library/citation-expand/import` | 把引文扩展的候选入库（B3-12，服务端重取元数据） |
| `POST` | `/library/citations/export` | 导出参考文献（GB/T 7714 / APA / IEEE / BibTeX） |
| `POST` | `/library/collections` | 新建集合（`parent_id` 可空 = 根；M1-1） |
| `POST` | `/library/collections/{collection_id}/documents` | 把文献加入集合（幂等；M1-1） |
| `POST` | `/library/documents/batch-project` | 批量设置文献归属方向 |
| `POST` | `/library/documents/import` | 按 DOI / 链接 / BibTeX 文本 / 手工录入导入文献 |
| `POST` | `/library/documents/upload` | 上传 PDF 或 BibTeX 文件 |
| `POST` | `/library/documents/{document_id}/attachments` | 给文献挂一个附件（补充材料 / 数据集 / 录用函） |
| `POST` | `/library/documents/{document_id}/fulltext` | 给已有文献补挂原文 PDF（全文检索用） |
| `POST` | `/library/documents/{document_id}/merge` | 合并重复文献（手动合并） |
| `POST` | `/library/documents/{document_id}/notes` | 新建文献笔记 |
| `POST` | `/library/export/dossier` | 导出阅读材料包（文献 + 摘录 + 领域标注，C3） |
| `POST` | `/library/notes/from-message` | 把问答回答沉淀为文献笔记（含引用快照） |
| `POST` | `/library/projects` | 新建研究方向 |
| `PATCH` | `/library/collections/{collection_id}` | 改名 / 移动集合（`parent_id: null` = 移到根；M1-1） |
| `PATCH` | `/library/documents/{document_id}` | 编辑文献 |
| `PATCH` | `/library/notes/{note_id}` | 修改文献笔记的批注与标题 |
| `PATCH` | `/library/projects/{project_id}` | 修改研究方向 |
| `DELETE` | `/library/collections/{collection_id}` | 删除集合（含子集合；文献不删；M1-1） |
| `DELETE` | `/library/collections/{collection_id}/documents` | 把文献移出集合（幂等；M1-1） |
| `DELETE` | `/library/documents/{document_id}` | 删除文献 |
| `DELETE` | `/library/documents/{document_id}/attachments/{attachment_id}` | 删除一个附件（原文除外） |
| `DELETE` | `/library/notes/{note_id}` | 删除文献笔记 |
| `DELETE` | `/library/projects/{project_id}` | 删除研究方向（产出退回未分类） |

### 领域专属（FR5）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/domain/defects` | 查询缺陷标注（含否定语境标记） |
| `GET` | `/domain/expand` | 查询扩展词（图谱给知识库检索供货的取词口） |
| `GET` | `/domain/graph/effects` | 参数影响聚合（对缺陷/性能的净极性与支持度） |
| `GET` | `/domain/graph/entities` | 检索图谱实体 |
| `GET` | `/domain/graph/entities/{entity_id}` | 实体详情（含链接规模与属性） |
| `GET` | `/domain/graph/entities/{entity_id}/backlinks` | 反向链接 / 双向链接视图（按来源实体聚合） |
| `GET` | `/domain/graph/entities/{entity_id}/links` | 实体链接（正向链接 + 反向链接，含双向标记与证据） |
| `GET` | `/domain/graph/entities/{entity_id}/neighbors` | 邻居查询 |
| `GET` | `/domain/graph/entities/{entity_id}/profile` | 材料画像（工艺/参数/缺陷/性能聚合） |
| `GET` | `/domain/graph/merges` | 合并映射列表（管理员） |
| `GET` | `/domain/graph/paths` | 路径查询（图谱推理，最多 3 跳） |
| `GET` | `/domain/graph/stats` | 图谱规模统计 |
| `GET` | `/domain/graph/subgraph` | 取可视化子图（D-1，规模封顶） |
| `GET` | `/domain/graph/years` | 图谱年份分布（B7-5，时间轴滑块的刻度） |
| `GET` | `/domain/ontology` | 领域本体（材料 + 金融两套受控词表） |
| `GET` | `/domain/parameters` | 查询工艺参数抽取结果（可溯源） |
| `GET` | `/domain/parameters/quality` | 抽取质量概览（越界值与低置信度优先复核） |
| `GET` | `/domain/plans` | 方案列表 |
| `GET` | `/domain/plans/stats` | 推荐方案可行性统计（管理员） |
| `GET` | `/domain/plans/{plan_id}` | 方案详情 |
| `POST` | `/domain/analyze` | 分析文献：抽取工艺参数并标注缺陷（管理员） |
| `POST` | `/domain/graph/build` | 重建知识图谱（管理员，整体重建派生数据） |
| `POST` | `/domain/graph/entities` | 人工新建实体（管理员） |
| `POST` | `/domain/graph/entities/{entity_id}/lock` | 锁定/解锁实体（管理员，锁定后重建图谱保留） |
| `POST` | `/domain/graph/entities/{entity_id}/merge` | 合并实体（管理员）：payload.source_id 并入路径上的实体 |
| `POST` | `/domain/graph/relations` | 人工新增关系（管理员，构建双向链接） |
| `POST` | `/domain/graph/relations/{relation_id}/lock` | 锁定/解锁关系（管理员，锁定后重建图谱保留） |
| `POST` | `/domain/plans` | 按目标性能推荐参数组合（FR5.4） |
| `POST` | `/domain/plans/{plan_id}/evaluate` | 记录人工可行性评估（5 分制，≥4 视为可行） |
| `PATCH` | `/domain/graph/entities/{entity_id}` | 更新实体名称或属性（管理员） |
| `DELETE` | `/domain/graph/entities/{entity_id}` | 删除实体及其关系（管理员） |
| `DELETE` | `/domain/graph/merges/{mapping_id}` | 取消合并映射（管理员） |
| `DELETE` | `/domain/graph/relations/{relation_id}` | 删除关系（管理员） |

### 闭环反馈与迭代（FR4）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/experiments` | 实验列表 |
| `GET` | `/experiments/overview` | 实验总览（管理员） |
| `GET` | `/experiments/{experiment_id}` | 实验详情 |
| `GET` | `/feedback` | 反馈列表 |
| `GET` | `/feedback/coverage` | 反馈覆盖率（管理员） |
| `GET` | `/feedback/stats` | 反馈统计（管理员） |
| `GET` | `/interventions` | 干预记录（管理员） |
| `GET` | `/iterations` | 迭代日志（可查） |
| `GET` | `/preferences` | 我的结构化偏好库 |
| `GET` | `/preferences/summary` | 偏好库概览 |
| `POST` | `/experiments` | 创建 A/B 实验（管理员） |
| `POST` | `/experiments/{experiment_id}/adopt` | 采纳变体（管理员） |
| `POST` | `/experiments/{experiment_id}/assign` | 获取我在此实验中的分流 |
| `POST` | `/experiments/{experiment_id}/evaluate` | 评估实验（管理员） |
| `POST` | `/experiments/{experiment_id}/rollback` | 回滚已采纳实验（管理员） |
| `POST` | `/experiments/{experiment_id}/start` | 开始实验（管理员） |
| `POST` | `/feedback` | 提交反馈（有用/无用/不可行/理解错误等） |
| `POST` | `/interventions/export-samples` | 导出反馈样本（管理员） |
| `POST` | `/interventions/recalibrate` | 按反馈再校准评分权重（管理员） |
| `POST` | `/interventions/reindex` | 重建文献索引（管理员） |
| `POST` | `/interventions/tags` | 修正标签（管理员） |
| `POST` | `/interventions/{intervention_id}/revert` | 回滚干预（管理员） |
| `POST` | `/iterations` | 记录一次迭代（管理员） |

### 论文撰写与修改（菜单 #9）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/papers` | 论文草稿列表 |
| `GET` | `/papers/meta/section-kinds` | 可生成章节类型与顺序 |
| `GET` | `/papers/sections/{section_id}` | 单章详情（含正文） |
| `GET` | `/papers/sections/{section_id}/versions` | 章节版本历史（新→旧） |
| `GET` | `/papers/templates` | 可选版式模板（B4-9） |
| `GET` | `/papers/{draft_id}` | 论文草稿详情 |
| `GET` | `/papers/{draft_id}/export/availability` | Word 导出能力自检 |
| `GET` | `/papers/{draft_id}/export/word` | 导出 Word（.docx） |
| `GET` | `/papers/{draft_id}/sections` | 论文全部章节（含正文） |
| `POST` | `/papers` | 新建论文草稿 |
| `POST` | `/papers/sections/{section_id}/versions/{version_id}/restore` | 回滚到某个历史版本 |
| `POST` | `/papers/{draft_id}/citations` | 把文献加入引用池并刷新参考文献章 |
| `POST` | `/papers/{draft_id}/citations/renumber` | 按正文首次出现顺序重编号 |
| `POST` | `/papers/{draft_id}/generate-all` | 一键生成多章（默认全部可生成章；支持异步） |
| `POST` | `/papers/{draft_id}/rewrite` | 选中段落改写（润色 / 缩写 / 扩写 / 换学术语气） |
| `POST` | `/papers/{draft_id}/sections/generate` | 生成单个章节 |
| `PUT` | `/papers/sections/{section_id}` | 保存章节正文 |
| `PATCH` | `/papers/{draft_id}` | 修改论文草稿 |
| `DELETE` | `/papers/{draft_id}` | 删除论文草稿 |
| `DELETE` | `/papers/{draft_id}/citations/{document_id}` | 从引用池移除文献 |

### 成果展示与 PPT（菜单 #11）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/achievements` | 成果列表（可按类型筛） |
| `GET` | `/achievements/board` | 成果看板（按类型分组） |
| `GET` | `/achievements/ppt/availability` | PPT 导出能力自检 |
| `GET` | `/achievements/ppt/options` | PPT 主题与学术模板清单（B5-26 / B5-29，前端下拉用） |
| `GET` | `/achievements/scripts` | 讲解稿历史版本（不含正文） |
| `GET` | `/achievements/scripts/{script_id}` | 讲解稿某一版全文 |
| `GET` | `/achievements/{achievement_id}` | 成果详情 |
| `POST` | `/achievements` | 提名一条成果 |
| `POST` | `/achievements/ppt/export` | 导出组会 PPT（.pptx） |
| `POST` | `/achievements/ppt/inspect` | 读取上传的 PPT 结构（改之前先看有什么） |
| `POST` | `/achievements/ppt/outline` | 按大纲制作 PPT（.pptx） |
| `POST` | `/achievements/ppt/revise` | 修改 PPT 并下载（.pptx） |
| `POST` | `/achievements/reorder` | 按给定顺序重排成果 |
| `POST` | `/achievements/script` | 生成组会讲解稿（可直接照读，每次生成存为一个版本） |
| `PATCH` | `/achievements/{achievement_id}` | 修改成果 |
| `DELETE` | `/achievements/scripts/{script_id}` | 删除讲解稿某一版 |
| `DELETE` | `/achievements/{achievement_id}` | 删除成果 |

### experiment-records

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/experiment-records` | 我的实验记录列表 |
| `GET` | `/experiment-records/{record_id}` | 实验记录详情 |
| `GET` | `/experiment-records/{record_id}/attachments` | 实验记录的附件列表 |
| `GET` | `/experiment-records/{record_id}/attachments/{attachment_id}/file` | 下载一个附件（强制下载） |
| `POST` | `/experiment-records` | 新增实验记录 |
| `POST` | `/experiment-records/{record_id}/advice` | 差距分析与参数调整建议 |
| `POST` | `/experiment-records/{record_id}/attachments` | 给实验记录上传一个附件 |
| `POST` | `/experiment-records/{record_id}/compare` | 与文献同指标数值对比 |
| `POST` | `/experiment-records/{record_id}/figures` | 给实验记录上传一张图表 |
| `POST` | `/experiment-records/{record_id}/steps:from-plan` | 把实验方案转成执行步骤 |
| `PATCH` | `/experiment-records/{record_id}` | 编辑实验记录 |
| `PATCH` | `/experiment-records/{record_id}/steps` | 整份替换执行步骤 |
| `DELETE` | `/experiment-records/{record_id}` | 删除实验记录 |
| `DELETE` | `/experiment-records/{record_id}/attachments/{attachment_id}` | 删除一个附件 |
| `DELETE` | `/experiment-records/{record_id}/figures` | 删除实验记录的一张图表 |

### 科研 IDR（FR3）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/ideas` | Idea 列表 |
| `GET` | `/ideas/stats` | Idea 与反馈统计 |
| `GET` | `/ideas/subscription` | 我的 Idea 订阅偏好 |
| `GET` | `/ideas/{idea_id}` | Idea 详情 |
| `GET` | `/ideas/{idea_id}/export` | 导出 Idea（Markdown / JSON） |
| `GET` | `/ideas/{idea_id}/feedbacks` | 反馈列表 |
| `GET` | `/ideas/{idea_id}/pushes` | 推送记录 |
| `POST` | `/ideas` | 生成科研 IDR（含可解释评分与可溯源相关文献） |
| `POST` | `/ideas/{idea_id}/feedback` | 收藏/评分/评论 |
| `POST` | `/ideas/{idea_id}/publish` | 发布并按订阅推送 |
| `POST` | `/ideas/{idea_id}/to-plan` | 由 Idea 生成实验方案草稿（C-3） |
| `PATCH` | `/ideas/subscription` | 更新订阅偏好 |
| `PATCH` | `/ideas/{idea_id}` | 人工修订 Idea |
| `DELETE` | `/ideas/{idea_id}` | 删除 Idea |

### 开题报告组装（P3，2026-12-16）

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/proposals` | 组装一份开题报告：`{topic_plan_id, idea_id?, review_id?, schedule_text?, title?}` → 6 章 + 参考文献；**同步、不调模型** |
| `GET` | `/proposals` | 我的开题报告列表（仅本人可见） |
| `GET` | `/proposals/{report_id}` | 详情：`sections[] = {key, heading, content, status(ok|missing), hint}` + `references[] = {document_id, text}` |
| `DELETE` | `/proposals/{report_id}` | 删除 |
| `GET` | `/proposals/{report_id}/export` | 导出 Word（docx，7 个标题：6 章 + 参考文献；缺章写「【待补充】」） |

6 章固定顺序：`background` 研究背景 · `review` 文献综述 · `question` 研究问题 · `method` 研究方法 · `innovation` 创新点 · `schedule` 进度安排。
`status=missing` 的章 `hint` 写明去哪补；综述与 idea 正文里的 `[K]` 重编号为 `[n]`，与 `references` 一致。

### 组会一页纸（P6，2026-12-16）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/me/activity/weekly?days=7|30` | 近 N 天（1–90）的 读 / 记 / 生成 / 实验 + 新入库；返回 `reading{documents,notes,annotations}`、`generated{reviews,topic_plans,ideas,paper_drafts,doc_matrices,defense_sets,proposal_reports}`、`experiments{touched,by_status}`、`empty`、`text`（可直接复制的纯文本）、`note`（「读」按笔记/标注算） |

**纯查询**：只统计当前用户自己的记录。「读了几篇」= 窗口内有笔记或标注的文献数（系统无「打开过」记录）。

### 全局研究助理（P8，2026-12-16）

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/assistant/ask` | 一句话 `{task}` → 主控路由 → 三条支持路由真跑（`search` / `qa` / `review`），其余返回 `kind=unsupported` 不执行。返回 `agent`、`agent_name`、`reason`、`route_model`、`supported`、`executed`、`run_id`、`run_status`、`outcome{kind,headline,text,total,items[],link}`、`log_id` |
| `GET` | `/assistant/routes?limit=20` | 我的路由日志（含没执行的，`supported=false`），按时间倒序 |

**路由日志**表 `assistant_routes`（迁移 0058）：每次提问一条 —— 用户问了什么、判给谁、为什么、支不支持、`run_id`（真跑了才有）。
**失败也 200**：`kind=failed` + `text` 写原因。「未执行」是 `kind=unsupported` 另一种卡。

### 趋势雷达（P7，2026-12-16）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/library/trends?years=5&top_terms=15` | 近 N 年（3–10，默认 5）× 6 个方向的文献数 + 标题热词迁移；返回 `years[]`、`directions[]{subject,total,by_year,peak_year,peak_count}`、`window_total`、`total_visible`、`no_year`、`older`、`no_subject`、`hot_terms[]{term,total,by_year,early,recent,delta,trend}`、`min_term_docs`、`note` |

**纯查询、不做预测**：年份为空 / 早于窗口的文献单列（`no_year` / `older`），不混入任何一年。窗口内为 0 的方向也列（total=0）。热词来自标题（中文 2–5 字 n-gram 去停用字、英文词与相邻双词，同文档集子串只留最长），反映「标题措辞」不是「研究热度」。

### 研究空白候选（P5，2026-12-16）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/domain/graph/gaps` | 研究空白候选：`limit`（1–50，默认 10）+ `min_common`（1–10，默认 2）。返回 `candidates[]`（`left`/`right` 实体 + `common_count` + `common_neighbors[]` + `document_total` + `reason`）、`total_candidates`（截断前）、`note` |

**纯查询、不写库、不调模型**：读 `graph_relations` 在内存里算「两个实体有共同邻居、彼此没有直接边」。只出候选不下结论（`note` 原样回给前端）。

### 答辩模拟（P2，2026-12-16）

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/defense-sets` | 新建模拟：`{source_type: paper|review, source_id, concepts[]}` → 推演 15 个答辩问题；`?async=true` → 202 + `job_id`（`kind=defense`） |
| `GET` | `/defense-sets` | 我的题集列表（仅本人可见） |
| `GET` | `/defense-sets/{set_id}` | 详情：`questions[]` = `{question, why_asked, answer_points[3], risk_level, todo}` |
| `PATCH` | `/defense-sets/{set_id}/questions/{index}` | 切换某条「加入待办」`{todo: bool}` |
| `DELETE` | `/defense-sets/{set_id}` | 删除 |
| `GET` | `/defense-sets/{set_id}/export` | 导出 Markdown（`text/markdown`）；未生成完返回 409 `DEFENSE_NOT_READY` |

`risk_level` 三档：`high` / `medium` / `low`（未知值归 `medium`）。空内容（所选稿件各章都是空的）→ 422 `NO_CONTENT`。

### 文献矩阵（P1，2026-12-16）

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/matrices` | 新建一份矩阵（勾 `doc_ids`，最多 20 篇）；`?async=true` → 202 + `job_id`（`kind=matrix`） |
| `GET` | `/matrices` | 我的矩阵列表（只本人可见，管理员也不看别人的） |
| `GET` | `/matrices/{matrix_id}` | 详情：`dimensions`（5 个内容列）+ `rows`（每行 = 一篇：题录 + `cells` × 5） |
| `PATCH` | `/matrices/{matrix_id}/cells` | 改一格 `{document_id, dimension, text}`（覆盖语义，status → `edited`） |
| `DELETE` | `/matrices/{matrix_id}` | 删除 |
| `GET` | `/matrices/{matrix_id}/export` | 导出 Word（docx，7 列表格）；未生成完返回 409 `MATRIX_NOT_READY` |

单元格 `status` 四态：`ok`（模型抽到）/ `not_reported`（摘要未提）/ `no_source`（这篇没有摘要，未参与抽取）/ `edited`（人工改过）。

### 文献综述（FR2.5）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/reviews` | 综述列表 |
| `GET` | `/reviews/meta/model` | 模型配置状态（前端据此提示是否可生成） |
| `GET` | `/reviews/{review_id}` | 综述详情 |
| `GET` | `/reviews/{review_id}/export` | 导出综述（Word / LaTeX） |
| `GET` | `/reviews/{review_id}/extraction/edits` | 抽取表修改记录（B4-2） |
| `GET` | `/reviews/{review_id}/extraction/export` | 导出抽取表 CSV（B4-3） |
| `GET` | `/reviews/{review_id}/versions` | 整篇版本历史（B4-7） |
| `POST` | `/reviews` | 生成文献综述（含引用校验） |
| `POST` | `/reviews/{review_id}/versions/{version_id}/restore` | 回滚到某一版（B4-7） |
| `PUT` | `/reviews/{review_id}` | 整篇保存（B4-7） |
| `PUT` | `/reviews/{review_id}/sections/{index}` | 保存一节正文（B4-5） |
| `PATCH` | `/reviews/{review_id}/extraction/cells` | 改抽取表的一格（B4-2） |
| `DELETE` | `/reviews/{review_id}` | 删除综述 |

### 检索配置与日志

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/search/auto-import/status` | 检索命中的自动入库状态（只读） |
| `GET` | `/search/batches/{batch_id}/hits` | 一次检索的多源合并命中（按去重键归并） |
| `GET` | `/search/keyword-groups` | 关键词组列表 |
| `GET` | `/search/keyword-groups/{group_id}` | 关键词组详情 |
| `GET` | `/search/runs` | 检索日志（按源记录） |
| `GET` | `/search/runs/{run_id}/hits` | 某次检索的命中记录 |
| `GET` | `/search/sources` | 检索源清单（含需授权源） |
| `POST` | `/search/hits/import` | 把命中记录导入文献库 |
| `POST` | `/search/keyword-groups` | 新建关键词组 |
| `POST` | `/search/keyword-groups/{group_id}/run` | 立即执行检索（逐源记录日志） |
| `POST` | `/search/sources/{source_name}/test` | 检索源连接测试 |
| `PATCH` | `/search/keyword-groups/{group_id}` | 更新关键词组 |
| `DELETE` | `/search/keyword-groups/{group_id}` | 删除关键词组 |

### 简报（FR1.4 / FR1.5）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/briefs` | 简报列表 |
| `GET` | `/briefs/delivery-stats` | 投递统计（管理员，发送成功率） |
| `GET` | `/briefs/{brief_id}` | 简报详情（含条目） |
| `GET` | `/briefs/{brief_id}/deliveries` | 简报投递记录 |
| `POST` | `/briefs/generate` | 生成简报（草稿，需提交审核后才能发送） |
| `POST` | `/briefs/scheduler/dispatch` | 手动触发简报发送扫描（管理员，运维/验收用） |
| `POST` | `/briefs/scheduler/run-searches` | 手动触发定时检索扫描（管理员，运维/验收用） |
| `POST` | `/briefs/{brief_id}/approve` | 审核通过（管理员） |
| `POST` | `/briefs/{brief_id}/reject` | 驳回（管理员） |
| `POST` | `/briefs/{brief_id}/send` | 发送简报 |
| `POST` | `/briefs/{brief_id}/submit` | 提交审核 |
| `PATCH` | `/briefs/{brief_id}` | 修改简报（仅草稿/待审核） |
| `DELETE` | `/briefs/{brief_id}` | 删除简报 |

### 知识库问答助手

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/qa/capabilities` | 问答能力自述 |
| `GET` | `/qa/citations/{chunk_id}/context` | 引用片段的原文回溯（B-1） |
| `GET` | `/qa/sessions` | 我的会话列表 |
| `GET` | `/qa/sessions/{session_id}` | 会话详情（含消息与附件） |
| `GET` | `/qa/sessions/{session_id}/attachments` | 会话附件列表 |
| `POST` | `/qa/sessions` | 新建问答会话（标题与范围可不填，标题由 AI 自动生成） |
| `POST` | `/qa/sessions/{session_id}/ask` | 在会话中提问（文献库 + 附件 + 联网兜底，返回引用溯源） |
| `POST` | `/qa/sessions/{session_id}/ask/stream` | 流式提问（SSE：先出提问气泡，回答边生成边显示） |
| `POST` | `/qa/sessions/{session_id}/attachments` | 上传会话附件（基于文件内容作答，支持 PDF 与文本类文件） |
| `DELETE` | `/qa/attachments/{attachment_id}` | 删除附件 |
| `DELETE` | `/qa/sessions/{session_id}` | 删除会话 |

### 导师与学生交互

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/mentor/attachments/{attachment_id}` | 下载 / 预览附件 |
| `GET` | `/mentor/inbox` | 我收到的导师留言 |
| `GET` | `/mentor/students/{student_id}/feedback` | 某个学生的历史留言 |
| `POST` | `/mentor/feedback/{feedback_id}/attachments` | 给留言加附件（导师与学生都能传） |
| `POST` | `/mentor/inbox/read-all` | 全部标记已读 |
| `POST` | `/mentor/inbox/{feedback_id}/reply` | 学生回复导师留言 |
| `POST` | `/mentor/students/{student_id}/feedback` | 导师给学生写留言 |
| `PATCH` | `/mentor/inbox/{feedback_id}` | 标记已读 / 已办 |
| `DELETE` | `/mentor/attachments/{attachment_id}` | 删除附件（仅上传者本人） |

### 投稿台账（菜单 #10）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/submissions` | 投稿记录列表 |
| `GET` | `/submissions/stats` | 投稿统计 |
| `GET` | `/submissions/{record_id}` | 投稿记录详情 |
| `POST` | `/submissions` | 新建投稿记录 |
| `POST` | `/submissions/{record_id}/transition` | 状态流转（写历史） |
| `PATCH` | `/submissions/{record_id}` | 修改投稿记录元信息 |
| `DELETE` | `/submissions/{record_id}` | 删除投稿记录 |
| `POST` | `/submissions/journals/suggest` | 按标题/摘要推候选期刊（B5-33，Crossref 推断，仅供参考） |
| `GET` | `/submissions/{submission_id}/comments` | 审稿意见列表（B5-34） |
| `POST` | `/submissions/{submission_id}/comments/parse` | 预览审稿意见的切分结果，**不入库**（B5-34） |
| `POST` | `/submissions/{submission_id}/comments/import` | 导入审稿意见（默认追加，`replace=true` 先清空） |
| `PATCH` | `/submissions/{submission_id}/comments/{comment_id}` | 改一条意见（正文/回复/状态/编号） |
| `DELETE` | `/submissions/{submission_id}/comments/{comment_id}` | 删一条意见 |
| `GET` | `/submissions/{submission_id}/response-letter` | 导出回复信 .docx（B5-35，提示走 `X-Letter-Hints`） |
| `GET` | `/submissions/{submission_id}/review-progress` | 审稿意见处理进度（一句摘要 + 各状态条数） |

### 管理员

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/admin/audit-logs` | 审计日志（只读） |
| `GET` | `/admin/mentor/overview` | 导师工作台：名下学生统计 |
| `GET` | `/admin/mentor/students/{student_id}` | 导师工作台：单个学生明细 |
| `GET` | `/admin/users` | 用户列表（可按审核状态筛选） |
| `POST` | `/admin/users/{user_id}/approve` | 通过审核并授予角色 |
| `POST` | `/admin/users/{user_id}/assign-mentor` | 给学生指定 / 更换 / 解除导师 |
| `POST` | `/admin/users/{user_id}/reject` | 驳回注册申请 |

### 多智能体协作

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/agents/catalog` | 子 Agent 目录 |
| `GET` | `/agents/runs` | 我的运行历史 |
| `GET` | `/agents/runs/{run_id}` | 运行详情 |
| `GET` | `/agents/stats` | 运行统计 |
| `POST` | `/agents/route` | 路由预览（不执行） |
| `POST` | `/agents/run` | 下发多智能体任务 |

### 大模型

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/llm/prompts` | 提示词模板清单（**仅管理员**） |
| `GET` | `/llm/prompts/{task}` | 某个任务的提示词正文（**仅管理员**） |
| `GET` | `/llm/providers` | 可用模型列表（任意登录用户） |
| `POST` | `/llm/compare` | 同一问题多模型对比（任意登录用户；「我的助手」试运行也在用） |
| `POST` | `/llm/compare-prompts` | 同一模型对比两套提示词（**仅管理员**） |
| `POST` | `/llm/prompts/reload` | 清空提示词缓存（**仅管理员**） |

> 「大模型对比」页（`/llm-compare`）是**开发/管理员工具**（2026-12-17）：对比各模型性能、决定系统内置哪个模型。
> 路由 `meta.roles=["admin"]`、侧栏 `FOOTER_NAV.roles=["admin"]`；学生直接开地址 → `/forbidden`。

### 文献标注

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/library/documents/{document_id}/annotations` | 某篇文献下我的标注（B3-14） |
| `GET` | `/library/documents/{document_id}/annotations/export` | 导出标注为 Markdown（B3-16） |
| `POST` | `/library/documents/{document_id}/annotations` | 新建标注（B3-14） |
| `POST` | `/library/documents/{document_id}/annotations/to-note` | 把标注汇总存为文献笔记（B3-16） |
| `PATCH` | `/library/annotations/{annotation_id}` | 改标注的颜色 / 备注（B3-14） |
| `DELETE` | `/library/annotations/{annotation_id}` | 删除标注（B3-14） |

### 文献翻译处理

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/translate/segments/{document_id}` | 取文献的对照段落（逐段对照翻译左栏） |
| `POST` | `/translate/bilingual-docx` | 导出双语对照 Word（左原文右译文） |
| `POST` | `/translate/keywords` | Api Keywords |
| `POST` | `/translate/segments` | 批量翻译若干段（逐段对照翻译右栏） |
| `POST` | `/translate/summary` | Api Summarize |
| `POST` | `/translate/text` | Api Translate Text |

### 科研绘图导出

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/figures` | 我的图库（按时间倒序） |
| `GET` | `/figures/{figure_id}/file` | 读取图库里的图（下载） |
| `POST` | `/figures` | 把一张图存进图库 |
| `POST` | `/figures/export/png` | 给导出的 PNG 写入物理尺寸（B5-11） |
| `PATCH` | `/figures/{figure_id}` | 改名 / 改备注 / 换课题 |
| `DELETE` | `/figures/{figure_id}` | 从图库删除（不可撤销） |

### 示例笔记（G08 样板页）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/demo-samples` | 我的笔记列表 |
| `GET` | `/demo-samples/{sample_id}` | 笔记详情 |
| `POST` | `/demo-samples` | 新建笔记 |
| `PATCH` | `/demo-samples/{sample_id}` | 修改笔记 |
| `DELETE` | `/demo-samples/{sample_id}` | 删除笔记 |

### RAG 检索与分块

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/rag/capabilities` | 检索与分块能力说明 |
| `GET` | `/rag/documents/{document_id}/chunks` | 查看文献分块 |
| `POST` | `/rag/documents/{document_id}/reindex` | 重建文献分块（上传新文件或抽取失败后使用） |
| `POST` | `/rag/search` | 片段级检索（可溯源） |

### 保存的检索（B3-6）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/library/saved-searches` | 我的全部保存分类 |
| `POST` | `/library/saved-searches` | 保存当前筛选为一组分类 |
| `PATCH` | `/library/saved-searches/{search_id}` | 改名 / 更新筛选条件 |
| `DELETE` | `/library/saved-searches/{search_id}` | 删除分类 |

### PDF图片提取

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/pdf_images/list/{document_id}` | 列出某篇文献已提取的配图 |
| `GET` | `/pdf_images/{image_key}` | Api Get Image |
| `POST` | `/pdf_images/extract` | Api Extract Images |

### 异步任务

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/jobs` | 任务列表 |
| `GET` | `/jobs/{job_id}` | 任务状态 |
| `POST` | `/jobs/{job_id}/cancel` | 取消任务 |

### 认证

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/auth/me` | 当前登录用户信息 |
| `POST` | `/auth/login` | 登录 |
| `POST` | `/auth/register` | 注册申请（提交后需管理员审核） |

### topics

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/topics/plans` | 历史选题方案（按批次分组） |
| `POST` | `/topics/plan` | 根据研究方向生成选题方案 |

### 健康检查

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/healthz` | 存活探针 |
| `GET` | `/readyz` | 就绪探针 |

### 多模态（图片理解）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/vision/capabilities` | 图片理解能力说明 |
| `POST` | `/vision/ask` | 就一张文献配图提问 |
| `POST` | `/vision/save-note` | 把图片解读存成文献笔记（B6-7） |

### (未分组)

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/ping` | 连通性自检 |

### PDF导出

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/pdf_export/export-word` | Export Pdf To Word |

### 全局搜索（C1）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/global-search` | 跨模块按标题搜索 |

### 引用网络

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/library/documents/{document_id}/citation-graph` | 以这篇文献为中心的引用网络（B3-23） |

### 我的操作历史（C2）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/me/activity` | 我最近做过什么 |
