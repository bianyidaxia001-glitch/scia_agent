# 系统架构设计（M1 交付物 · 初版）

> 状态：**已实现并交付**（2026-12-08）。下文描述的选型全部已落地；
> 凡与代码不一致处，以代码为准（本文件写于 11 月，部分细节未跟进后续批次）。

## 1. 总体架构

```mermaid
graph TB
    subgraph 客户端
        B[浏览器 Vue3 + TypeScript + Element Plus]
        W[微信渠道<br/>任务提醒 / 简报推送]
    end

    subgraph 接入层
        NG[反向代理 / K8s Ingress]
    end

    subgraph 应用层
        API[FastAPI 应用<br/>RBAC · 审计 · 限流]
        CEL[Celery Worker + Beat<br/>定时检索 / 简报 / 逾期提醒]
    end

    subgraph Agent 编排层
        ORCH[主控 Agent<br/>任务规划与路由]
        A1[检索 Agent]
        A2[解析 Agent]
        A3[知识库/RAG Agent]
        A4[综述 Agent]
        A5[Idea Agent]
        A6[领域 Agent<br/>激光加工 / 增材制造]
        A7[简报 Agent]
        A8[反馈 Agent]
        A9[进度 Agent]
        A10[合规安全 Agent]
    end

    subgraph 数据层
        PG[(PostgreSQL + pgvector<br/>业务数据 + 向量)]
        OS[(OpenSearch<br/>BM25 + 向量混合检索)]
        NEO[(知识图谱<br/>Neo4j / NebulaGraph)]
        RD[(Redis<br/>缓存 / 队列 / 分布式锁)]
        S3[(MinIO / S3<br/>PDF 原文与附件)]
    end

    subgraph 模型层
        LLM[本地 vLLM / Ollama<br/>OpenAI 兼容接口]
        EMB[Embedding 服务<br/>bge-m3 等]
    end

    subgraph 可观测
        PROM[Prometheus] --> GRAF[Grafana]
        LOKI[Loki]
    end

    B --> NG --> API
    API --> ORCH
    ORCH --> A1 & A2 & A3 & A4 & A5 & A6 & A7 & A8 & A9 & A10
    API --> PG
    API --> OS
    API --> NEO
    API --> RD
    API --> S3
    CEL --> RD
    CEL --> A1 & A7 & A9
    A3 --> OS
    A3 --> PG
    A6 --> NEO
    ORCH --> LLM
    A3 --> EMB
    W -.通知.-> CEL
    API -.指标.-> PROM
    API -.日志.-> LOKI
```

## 2. 技术选型与决策记录

| 项 | 选型 | 状态 | 决策理由 / 备注 |
|---|---|---|---|
| 后端框架 | Python 3.11–3.13 + FastAPI | 已定 | 契约约束；Docker 固定 3.11-slim，开发机实测 3.13 |
| ORM / 迁移 | SQLAlchemy 2.0（同步）+ Alembic | 已定 | 同步引擎便于 Celery 任务与 ORM 复用；并发靠多 worker + 连接池满足 NFR2，若压测不达标再评估 asyncpg |
| 数据库 | PostgreSQL 16 + pgvector | 已定 | 向量与业务数据同库，降低运维成本；镜像 `pgvector/pgvector:pg16` |
| 检索引擎 | OpenSearch（BM25 + kNN 混合检索） | 已定 | 满足 FR2.3 全文 + 语义 + 字段组合检索 |
| 文献源接入 | 官方开放 API 适配器（Crossref / Semantic Scholar / arXiv / PubMed） | 已实现 | 每个源一个适配器 + 能力矩阵；**WoS / Scopus / CNKI / 万方 / 微信公众号 仅登记为「需授权」，不实现抓取**（合规硬约束） |
| 检索结果评分 | 规则化可解释评分（标题 1.0 / 摘要刊名 0.5，输出命中说明） | 已实现 | 先建立可复核基线；后续接入 LLM 语义评分时用于 A/B 对照（FR4.3） |
| 文档分块 | 字符区间锚点（char_start/char_end）+ 重叠切分 | 已实现 | 引用可溯源的最小单位：任何引用都能定位回原文偏移 |
| 大模型接入 | OpenAI 兼容协议（本地 vLLM/Ollama 优先），提示词版本化 | 已实现（未接入真实模型） | 未配置时明确拒绝（422），不使用规则拼凑内容冒充模型输出 |
| 引用校验 | 引用编号有效性 + 章节词面支撑度 | 已实现 | 能识别引用不存在/张冠李戴；**不构成语义蕴含证明**（R30） |
| 知识图谱 | Neo4j（默认） | **待确认** | 可与 NebulaGraph 互换，抽象在 `GraphStore` 接口后；FR5.3 需 ≥1000 实体 |
| Agent 框架 | LangGraph（默认） | **待确认** | 与 LlamaIndex 相比更适合多智能体状态图；RAG 解析环节可复用 LlamaIndex 组件 |
| 任务队列 | Celery + Redis | 已定 | FR1.4 定时检索、FR4.3 A/B、进度管理逾期提醒 |
| 对象存储 | MinIO（S3 兼容） | 已定 | PDF 原文、导出文件 |
| 模型 | 本地 vLLM / Ollama 优先，合规 API 兜底 | 已定 | 接口统一走 OpenAI 兼容协议，便于切换 |
| 前端 | Vue3 + TS + Vite + Element Plus | 已定 | 中文界面（NFR7） |
| 监控 | Prometheus + Grafana + Loki | 已定 | NFR3 可用率与故障恢复证据 |
| 部署 | Docker Compose（一期）→ K8s | 已定 | NFR1 |

## 3. 后端分层

```
backend/
├── app/
│   ├── main.py            # 应用工厂（CORS、路由装配、启动自检）
│   ├── core/              # 配置、日志、缓存等基础设施
│   ├── db/                # 引擎、会话、声明式基类
│   ├── models/            # ORM 模型（业务表，逐迭代登记）
│   ├── schemas/           # Pydantic 请求/响应模型
│   ├── api/               # health.py 探针、deps.py 鉴权、v1/ 业务路由
│   ├── services/          # audit / library / storage / metadata / sources / search / briefing / delivery / scheduler / chunking / rag / llm / prompts / review / ideas / feedback / iteration / intervention / overrides（已建）
│   ├── agents/            # 多智能体（待建）
│   └── tasks/             # Celery：celery_app.py（Beat 调度）+ jobs.py（任务封装）
├── alembic/               # 迁移脚本
└── tests/                 # pytest 用例
```

## 4. 前端分层

```
frontend/
├── src/
│   ├── main.ts             # 应用装配（Pinia / Router / Element Plus 中文语言包）
│   ├── api/                # http.ts 统一封装（令牌注入、错误归一、401 回登录）
│   ├── stores/             # Pinia：登录态与当前用户
│   ├── router/             # 路由 + RBAC 守卫（登录校验、角色校验）
│   ├── layouts/            # 主框架（侧边菜单按角色渲染）
│   ├── views/              # 登录 / 注册申请 / 工作台 / 文献库 / 检索配置 / 文献简报 / RAG 检索与综述 / 科研 Idea / 反馈与迭代 / 会员审核 / 审计日志 / 403
│   ├── constants/          # 角色与审计动作的中文标签映射
│   └── utils/              # 时间等展示格式化
├── nginx.conf              # 生产：静态资源 + /api、/healthz、/readyz 反代
└── Dockerfile              # 多阶段：node 构建 → nginx 运行
```

前端权限仅用于**体验优化**（隐藏菜单、路由拦截），权威判定始终在后端 RBAC。

## 5. 安全与合规设计（NFR4 / NFR5）

| 措施 | 实现方式 | 状态 |
|---|---|---|
| 密钥管理 | 全部经环境变量注入；`.env` 被 git 忽略；非 dev 环境禁止占位密钥启动，并要求长度 ≥32 字节 | 已实现 |
| RBAC | 角色：管理员 / 会员 / 访客；接口级 `require_roles` 依赖注入；令牌只存用户 id，角色与状态每次查库 | 已实现（Sprint 1） |
| 数据范围隔离 | 文献按 团队 / 个人 / 公开 三级可见性过滤；Idea 按「本人全部 + 已发布对已审核会员可见（访客除外）」过滤；拒绝按「是否可见」两段判：**看不见 → 404**（`get_visible` 先拦，不泄露存在性），**看得见但不是本人的 → 403**（`can_modify` 再拦），两者都写审计 | 已实现（Sprint 3 文献 / Sprint 7 Idea）。2026-12-13 实测：删别人私有文献得 404、删别人 team 文献得 403 |
| 审计日志 | 登录、注册、审核、越权全量留痕（只追加，接口不提供改删） | 已实现（Sprint 1） |
| 敏感数据加密 | 传输 HTTPS；手机号/邮箱等字段应用层加密；口令 Argon2id 哈希 | 部分实现（口令已哈希；传输 HTTPS 待部署侧配置） |
| 合规采集 | 仅使用 Crossref/S2/arXiv/PubMed 官方 API、授权源 RSS、用户转发；不绕过任何平台限制 | 待实现（FR1.3 需合规说明） |
| 数据用途 | 用户数据不用于任何未授权训练或商业用途 | 章程已定 |
| 网络暴露面 | 基础设施端口仅绑定 127.0.0.1；容器内非 root 运行 | 已实现 |

## 6. 关键数据流

**RAG 问答（可溯源）**

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as API
    participant R as 检索 Agent
    participant H as 混合检索(OpenSearch+pgvector)
    participant L as LLM
    U->>A: 提问
    A->>R: 请求（含用户可见范围）
    R->>H: BM25 + 向量召回 → 融合重排
    H-->>R: Top-K 片段（带 doc_id/chunk_id/页码）
    R->>L: 提示词 + 片段
    L-->>R: 答案（含 [n] 引用标记）
    R-->>U: 答案 + 引用列表（可点击跳原文）；无依据时明确提示「知识库无相关内容」
```

**引用可溯源是硬约束**：任何综述 / Idea / 问答结果必须能映射回具体文档段落；映射失败则拒绝输出或显式标注「无来源」。

**科研 Idea 生成与推送（FR3）**

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as API(/ideas)
    participant S as Idea Service
    participant R as 片段检索
    participant L as LLM(OpenAI 兼容)
    participant D as 订阅/推送
    U->>A: POST /ideas {topic, 过滤条件}
    A->>S: generate_idea（可见范围由共享 select_documents 决定）
    S->>R: 补建分块 + 片段检索 → Top-K 片段（K1..Kn）
    S->>L: idea-v1 提示词（硬约束：只依据片段、必须标注 [K编号]）
    L-->>S: 结构化 JSON（含 related_citation_keys 与 self_score）
    S->>S: 引用键校验（失效则退回 top_chunks 并如实标注）+ 四维确定性评分
    S-->>A: Idea（草稿）——相关文献带 chunk_id 与字符区间
    U->>A: POST /ideas/{id}/publish
    A->>D: 按订阅标签交集/分类命中匹配（作者本人不推送给自己）
    D-->>U: 推送记录（inbox:success / email:skipped，逐条留痕）
```

Idea 的评分**不采用模型自评作为最终分**：四维分由确定性规则计算并给出依据（`score_reason`），
模型自评分单列保存，用于后续 FR4.3 的 A/B 对照。

**闭环反馈 → 迭代 → 生效 → 可回滚（FR4）**

```mermaid
flowchart LR
    A[用户对产出物反馈<br/>结论 + 原因标签 + 自由文本] --> B[(feedback_items)]
    B --> C[偏好库聚合<br/>Preference 按维度计权重]
    B --> D[A/B 分流用户<br/>ABAssignment 确定性哈希]
    D --> E[实验评估<br/>按分流+反馈复算有用率与提升]
    E -->|提升 ≥ 门槛| F[采纳变体]
    E -->|未达门槛/样本不足| G[给出原因与观察建议<br/>不给伪结论]
    F --> H[IterationLog 留证]
    F --> I[RuntimeOverride 真正改变行为<br/>如 idea.weights]
    I --> J[评分/检索实际使用新配置<br/>并记入 score_reason]
    F --> K[(Intervention before/after 快照)]
    K -->|回滚| L[恢复上一配置 + 反向迭代日志]
    M[管理员人工干预<br/>标签修正/重建索引/权重再校准] --> K
```

**不空转原则**：采纳若只写日志而不改变系统行为视为无效；因此采纳会落地到 `runtime_overrides`
（键白名单 + 值校验），并在评分/检索结果中可见，同时保留可回滚快照与反向迭代日志。

## 7. 一期待确认事项（阻塞后续迭代）

1. 知识图谱选型：Neo4j 还是 NebulaGraph？
2. Agent 框架：LangGraph 还是 LlamaIndex？
3. 算力与模型：本地 GPU 规格、可用模型、是否需要 Embedding 服务独立部署？
4. 微信通道形态：企业微信应用 / 公众号模板消息 / 群机器人（决定 PG1—PG4 与 FR1.4 的推送实现与合规边界）。
5. 授权文献源清单：WoS / Scopus / CNKI / 万方 是否有机构授权及 API 权限。
6. 知识图谱 1000 实体的数据来源与评测基线（FR5.1 的 F1 基线需双方确认）。
