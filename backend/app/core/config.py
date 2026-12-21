"""全局配置：统一从环境变量 / .env 读取，禁止在代码中硬编码任何真实密钥。"""

import logging
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote, quote_plus

from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录
BACKEND_DIR = Path(__file__).resolve().parents[2]
# 项目根目录
PROJECT_ROOT = BACKEND_DIR.parent

# 开发占位密钥：非 dev 环境使用它会被拒绝启动
DEV_SECRET_PLACEHOLDER = "CHANGE_ME_DEV_ONLY"

# HMAC-SHA256 建议的最小密钥长度（字节）。低于该值 PyJWT 会给出不安全告警
SECRET_KEY_MIN_BYTES = 32

# 随项目分发的演示数据库（86 篇文献 / 254 个分块 / 3 个关键词组）。
# 放在项目根 data/ 下，跟着文件夹一起拷走；未配置 DATABASE_URL 时自动使用它。
DEMO_DB_FILE = PROJECT_ROOT / "data" / "scia_demo.sqlite3"


def _resolve_sqlite_relative_path(url: str) -> str:
    """把 SQLite 连接串里的相对库路径锚定到 backend/ 目录。

    原因：SQLite 的 `sqlite+pysqlite:///./data/x.sqlite3` 由 SQLAlchemy 交给 sqlite3 处理，
    相对路径按**进程当前工作目录**解析。于是同一份 .env，
    在 backend/ 下执行 `uvicorn app.main:app` 与在项目根执行 `python -m uvicorn ...`
    会连到两个不同的库文件——表现是「明明导了数据，页面却是空的」，且只在换目录启动时才暴露。
    .env 的位置是固定的，库路径也应相对 .env 所属的 backend/ 固定下来。

    绝对路径、`:memory:`、`file:` URI 一律原样返回（测试用内存库不会被改写）。
    """
    prefix, sep, path = url.partition(":///")
    if not sep or not prefix.startswith("sqlite"):
        return url
    # 已经是绝对路径（C:/... 或 /home/...）或内存库：不处理
    if not path or path == ":memory:" or path.startswith(("file:", "/")):
        return url
    if len(path) > 1 and path[1] == ":":  # Windows 盘符，如 C:/data/x.sqlite3
        return url
    return f"{prefix}:///{(BACKEND_DIR / path).as_posix()}"


class Settings(BaseSettings):
    """全局配置对象。字段名即环境变量名（大小写不敏感）。"""

    model_config = SettingsConfigDict(
        # 依次加载 项目根/.env、backend/.env，后者优先级更高
        env_file=(PROJECT_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---------------- 基础 ----------------
    ENV: Literal["dev", "test", "prod"] = "dev"
    APP_NAME: str = "科研辅助 Agent 系统"
    APP_VERSION: str = "2.0.0"
    API_V1_PREFIX: str = "/api/v1"
    SECRET_KEY: str = DEV_SECRET_PLACEHOLDER
    LOG_LEVEL: str = "INFO"
    # 日志文件目录；留空则用 backend/logs。写不进去会退化为仅 stdout，不阻断启动
    LOG_DIR: str = ""
    CORS_ORIGINS: str = "http://localhost:5173"

    # ---------------- 认证与令牌 ----------------
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 720

    # ---------------- 登录失败限流（R14，2026-12-03）----------------
    #
    # 背景：演示账号 `admin@imut.edu.cn / Scia2026demo` 写在 README 里，
    # 而仓库是公开的。没有限流 = 任何人拿到地址就能慢慢试。
    #
    # 账号与 IP 分开计数，阈值不同（理由见 services/login_guard.py）：
    #   · 账号维度防定向爆破 —— 5 次够用，太小会误伤记错密码的人
    #   · IP 维度防撞库喷洒   —— 取 4 倍，因为学校/公司出口是共享 NAT，
    #     卡太紧会一个人连错就把全实验室锁在门外
    #
    # 设成 0 表示关闭该项（不推荐，仅用于压测与排障）。
    LOGIN_MAX_FAILURES: int = 5
    LOGIN_MAX_FAILURES_PER_IP: int = 20
    # 统计窗口也是锁定时长：窗口内失败数达阈值 → 从最后一次失败起锁这么久。
    LOGIN_FAILURE_WINDOW_MINUTES: int = 15

    # ---------------- 注册申请限流（2026-12-21，全面检查 P2-4）----------------
    #
    # `/auth/register` 是公开接口（不登录也能调），此前没有任何频率限制：
    # 公网部署时可被脚本批量提交 pending 账号，把会员审核列表灌满。
    # 按来源 IP 统计窗口内**成功提交**的注册申请数（数据源同登录限流：audit_logs
    # 里的 `user.register` 记录，不需要新表/新迁移）。
    #
    # 阈值取 10 次/小时：一个办公室/实验室共用出口 IP 也够 10 个人注册；
    # 设成 0 表示关闭（仅用于压测与排障）。
    REGISTER_MAX_PER_IP: int = 10
    REGISTER_WINDOW_MINUTES: int = 60

    # ---------------- 调用配额（M3-2，2026-12-13）----------------
    #
    # 登录限流挡的是暴力破解；这三项挡的是**把服务打挂 / 把 LLM 额度烧光**。
    # 按用户计数，超管豁免（要跑评测与批量导入），校管不豁免。
    #
    # 取值依据：
    # - 检索 60 次/分钟：正常用户一分钟最多点十来次，60 留足余量；脚本刷会被挡住
    # - 导入 100 次/小时：单次最多 200 条，100 次 = 最多 2 万条，远超任何真实批量
    # - 生成 30 次/小时：一次选题/综述/PPT 各算 1 次，30 次够一整天正常使用
    #
    # **设成 0 表示该类不限**（压测/排障用，别在生产关）。
    QUOTA_SEARCH_PER_MINUTE: int = 60
    QUOTA_IMPORT_PER_HOUR: int = 100
    QUOTA_GENERATE_PER_HOUR: int = 30

    # ---------------- PostgreSQL + pgvector ----------------
    POSTGRES_HOST: str = "127.0.0.1"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "scia"
    POSTGRES_USER: str = "scia"
    POSTGRES_PASSWORD: str = "CHANGE_ME"

    # 可选：完整连接串覆盖（便于 CI、临时演示、K8s 注入单一 Secret）。
    # 生产环境必须使用 PostgreSQL + pgvector，置空则按上面的分项配置拼装。
    DATABASE_URL: str | None = None

    # ---------------- Redis ----------------
    # 是否启用 Redis。默认关闭：演示环境（SQLite 单机）不需要 Redis，
    # 而 REDIS_HOST 有默认值 127.0.0.1，无法用「为空」判断是否启用 ——
    # 只能靠显式开关。生产用 docker-compose 时置 true。
    # 影响面：/readyz 的 redis 项；以及 cache.py 的连接逻辑（未启用时不连）。
    REDIS_ENABLED: bool = False
    REDIS_HOST: str = "127.0.0.1"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0
    # Redis 密码（R8，2026-12-03 加）。
    #
    # 原来没有这一项：docker-compose 里的 redis 也没设 `requirepass`，
    # 任何人能连上就能读写 Celery 队列 —— 投一个任务进去就能让服务端执行。
    # 虽然端口只绑 127.0.0.1，但同机其它进程（含容器、其它用户）都能访问。
    #
    # **默认空串**：单机演示环境不开 Redis（REDIS_ENABLED=false），
    # 留空才不会让老配置一升级就报「密码错」。
    # docker-compose 部署时由 .env 提供，compose 里同名传给 redis 容器。
    REDIS_PASSWORD: str = ""

    # ---------------- MinIO / S3 ----------------
    MINIO_ENDPOINT: str = "127.0.0.1:9000"
    MINIO_ACCESS_KEY: str = "CHANGE_ME"
    MINIO_SECRET_KEY: str = "CHANGE_ME"
    MINIO_BUCKET: str = "scia-files"
    MINIO_SECURE: bool = False

    # 存储后端：一期实现 local（私有化单机部署足够）；minio 适配器随 Docker 环境补齐
    STORAGE_BACKEND: Literal["local", "minio"] = "local"
    # 本地存储根目录。相对路径以 backend/ 为基准（见 storage_dir_path），
    # 默认落在项目内，避免把项目拷到别的机器后因 D 盘不存在而启动失败。
    STORAGE_DIR: str = "./storage"

    # ---------------- 官方元数据 API（Crossref） ----------------
    # 仅调用官方公开 API 获取元数据，不做任何抓取式采集
    CROSSREF_API_URL: str = "https://api.crossref.org"
    # Crossref 建议提供联系邮箱以进入 polite pool（提升限流额度），留空则匿名访问
    CROSSREF_MAILTO: str = ""
    # OpenAlex（官方开放学术图谱）：用于补齐 Crossref 未收录的摘要（`abstract_inverted_index`）
    OPENALEX_API_URL: str = "https://api.openalex.org"
    HTTP_TIMEOUT_SECONDS: float = 10.0
    # 单次检索每源最大返回条数（防止上游超量抓取，同时满足 NFR2 响应要求）
    SEARCH_MAX_RESULTS_PER_SOURCE: int = 50
    # Semantic Scholar API Key（可选，仅用于提升免费额度限额）
    SEMANTIC_SCHOLAR_API_KEY: str = ""
    # 定时检索后是否把命中自动导入文献库。
    # 默认关闭：自动写入属于"无人值守的副作用"，演示与首次部署都不应默认发生。
    SEARCH_AUTO_IMPORT_ENABLED: bool = False
    # 自动入库的相关性阈值；低于该分数的命中只留在 search_hits 里供人工挑选
    SEARCH_AUTO_IMPORT_MIN_SCORE: float = 0.6
    # 单次自动入库的命中上限，防止一次误配把整批结果灌进文献库
    SEARCH_AUTO_IMPORT_MAX_HITS: int = 50

    # ---------------- Celery / 定时任务 ----------------
    # 留空则复用 redis_url
    CELERY_BROKER_URL: str = ""
    CELERY_RESULT_BACKEND: str = ""
    # 定时检索的扫描间隔（分钟）；是否到期由 daily/weekly 与 last_run_at 判定
    SCHEDULED_SEARCH_SCAN_MINUTES: int = 15
    # 待发送简报的扫描间隔（秒）；用于保证「审核通过后 ≤5 分钟发送」
    BRIEF_DISPATCH_INTERVAL_SECONDS: int = 60
    # ---------------- 内置定时调度（2026-11-27）----------------
    # 上面那三个间隔是"多久扫一次"，本开关是"到底扫不扫"。
    #
    # 为什么需要它：Celery 那套依赖 Redis，单机演示环境没装，导致
    # 「按计划检索」与「定时发送简报」在代码/测试里成立、在真机上从不触发。
    # 打开这个开关会用内置线程跑同一批业务函数（见 tasks/local_scheduler.py）。
    #
    # **默认 False**：测试、CI、以及任何不想要后台线程的场景都不该被影响。
    # 演示环境在 backend/.env 里显式设 true。
    SCHEDULER_ENABLED: bool = False
    # 启动后第一轮延迟（秒）：让 uvicorn 完成启动、连接池预热之后再动。
    # 设为 0 会和启动流程抢资源，日志也会混在一起。
    SCHEDULER_INITIAL_DELAY_SECONDS: int = 20

    # ---------------- 简报（FR1.4 / FR1.5） ----------------
    BRIEF_MAX_ITEMS: int = 20
    BRIEF_MIN_SCORE: float = 0.5
    BRIEF_LOOKBACK_HOURS: int = 72

    # ---------------- 邮件发送（可选通道） ----------------
    SMTP_HOST: str = ""
    SMTP_PORT: int = 465
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    SMTP_USE_SSL: bool = True

    # ---------------- 大模型（RAG 综述 / Idea 生成） ----------------
    # 本地 vLLM / Ollama 优先，统一走 OpenAI 兼容协议；未配置时相关功能明确拒绝而不编造内容
    LLM_BASE_URL: str = ""
    LLM_API_KEY: str = ""
    LLM_MODEL: str = ""
    # 单次模型调用的超时。定在 90 秒是权衡：
    # 太短（<30s）会让正常的深度推理被误杀；太长（>180s）则失败反馈来得太晚——
    # 用户会在"思考中"干等，体验比立刻失败更差。配合一次重试，最坏等待约 90+1.5+90。
    LLM_TIMEOUT_SECONDS: float = 90.0
    PROMPT_VERSION: str = "v1"

    # ---------------- 分块与检索（FR2.3 / FR2.5） ----------------
    CHUNK_SIZE: int = 800
    CHUNK_OVERLAP: int = 120
    CHUNK_MAX_PER_DOCUMENT: int = 400
    RETRIEVAL_BACKEND: Literal["keyword", "opensearch", "pgvector"] = "keyword"
    # 未实现的检索后端是否允许降级为 keyword 而非启动失败。
    # 默认 False（保持"未实现就快速失败"的既有语义）；设为 True 时降级并打印显著警告，
    # 便于在只有 SQLite 的环境里验证上层链路，而不会误以为混合检索已生效。
    RETRIEVAL_BACKEND_FALLBACK_TO_KEYWORD: bool = False
    RETRIEVAL_SNIPPET_LENGTH: int = 400
    # 候选粗筛窗口上限：常见学术词（laser / fusion 等）在库内命中面极广，
    # 候选集必须按「词项区分度加权命中数」排序后再截断，否则长尾相关文献会被挡在窗口外
    # （实库 2538 篇实测：整条标题作查询 Hit@8 由 0% 提升到 88%）。
    RETRIEVAL_CANDIDATE_LIMIT: int = 2000
    # 片段命中占比 ≥ 该值的词项视为区分度过低，粗筛时丢弃（至少保留 1 个最低频词项）
    RETRIEVAL_COMMON_TERM_RATIO: float = 0.4
    # 只有在可见片段数 ≥ 该门槛时才启用上面的区分度过滤：
    # 小范围检索（如只对 1—3 篇文献做综述）里占比统计没有意义，过滤反而降低召回，此时不做丢弃。
    RETRIEVAL_COMMON_TERM_MIN_CORPUS: int = 200

    # 生成时是否注入「偏好库」（B6-6，2026-12-08）。
    #
    # ## 默认 False，这是一个**刻意的**决定
    #
    # `preferences` 表一直在写（每条反馈都会更新权重），但从来没有生成路径读过它。
    # 接上读取之后，同样的输入会产出不同的内容 —— 而在没有 A/B 数据之前，
    # 无法判断它让结果变好还是变差。
    #
    # 一个现实的风险：用户连续否掉 3 条「增材制造」相关的建议，系统把这个方向压下去，
    # 而他否的其实是「质量不高」不是「方向不对」。
    #
    # 所以代码路径建好、开关默认关。要上线先打开它跑 A/B（`ab_experiments` 表已有）。
    # 详见 `app/services/preference_hint.py` 的模块说明。
    RAG_USE_PREFERENCES: bool = False

    # ---------------- 综述与引用校验（FR2.5） ----------------
    # 11.13 需求方的原话是「出来东西很少」。2026-11-16 复核：这一组值自最初版本起
    # 一字未改（24/30），而库里金融方向已有 894 个分块可用 —— 24 个片段只能覆盖
    # 十来篇文献，写不出有层次的综述。放到 40 个片段，配合提示词里的「不少于 5 节、
    # 每节 300 字」，上下文与产出才匹配。
    #
    # 为什么不是更大：单片段均值约 800 字，40 个已接近 3.2 万字上下文，
    # 再大就会挤掉输出额度，也容易把弱相关片段带进来稀释引用准确率。
    REVIEW_MAX_CHUNKS: int = 40
    REVIEW_MAX_DOCUMENTS: int = 40
    # 章节内容词项中被引用片段覆盖的最低比例，低于该值判为「不可溯源」
    CITATION_SUPPORT_THRESHOLD: float = 0.5

    # ---------------- 知识库问答助手（RAG QA） ----------------
    # 会话附件：允许的类型与单文件大小上限（附件只服务本会话，不入文献库）
    # 说明：.docx 走 python-docx 抽取正文；旧版二进制 .doc 与扫描版 PDF（无文本层）不支持，
    # 上传时会返回明确的 415 / 422 而不是静默失败。
    QA_ATTACHMENT_SUFFIXES: str = (
        ".pdf,.docx,.txt,.md,.markdown,.csv,.json,.log,.yaml,.yml"
    )
    QA_ATTACHMENT_MAX_BYTES: int = 20 * 1024 * 1024
    # 单个附件的最大分块数（防止超长文件把一次问答的上下文撑爆）
    QA_ATTACHMENT_MAX_CHUNKS: int = 200
    # 联网检索：仅使用官方开放接口的源（不抓取网页），用于知识库/附件无据时的补充
    QA_WEB_SOURCES: str = "arxiv,crossref,semantic_scholar"
    QA_WEB_RESULTS_PER_SOURCE: int = 4
    QA_WEB_MAX_RESULTS: int = 8
    # 联网检索的超时（秒）；联网失败如实降级为「资料不足」，不影响库内问答
    QA_WEB_TIMEOUT_SECONDS: float = 12.0

    # ---------------- 科研 Idea（FR3） ----------------
    # 同 REVIEW_MAX_CHUNKS：16 个片段只够铺开「现状」，写不出完整的方法路线与风险分析。
    # 放到 28 个，配合提示词里 method ≥200 字 / feasibility ≥150 字的要求。
    IDEA_MAX_DOCUMENTS: int = 24
    IDEA_MAX_CHUNKS: int = 28
    # 四维评分权重，顺序固定为 新颖性,可行性,影响面,合规
    IDEA_WEIGHTS: str = "0.30,0.30,0.25,0.15"
    # 领域关键词（用于影响面维度打分；激光加工 / 增材制造）
    IDEA_DOMAIN_KEYWORDS: str = (
        "激光,增材制造,选区熔化,LPBF,熔池,粉末床,缺陷,孔隙,致密度,"
        "工艺参数,扫描速度,激光功率,材料,热处理,残余应力"
    )
    # 明显违规表述（命中则合规维度记 0；仅为最低限度筛查，不替代人工合规审查）
    IDEA_BLOCKLIST: str = "绕过审核,未授权爬取,伪造数据,编造实验数据,规避权限"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url(self) -> str:
        """SQLAlchemy 连接串：优先使用 DATABASE_URL 覆盖，否则由分项配置拼装。

        注意：这里刻意**不做**「自动使用随包演示库」的隐式兜底。
        该属性必须只看显式配置，否则同一个 Settings 在不同机器上会得出不同连接串，
        排查问题时无法预期（已有用例 test_database_url_is_built_from_parts 固化此语义）。
        「开箱即用」由启动脚本负责：start-demo.ps1 在检测到没有 .env 时，
        会用 backend/.env.example 自动生成一份指向演示库的配置。
        """
        if self.DATABASE_URL:
            return _resolve_sqlite_relative_path(self.DATABASE_URL)
        user = quote_plus(self.POSTGRES_USER)
        password = quote_plus(self.POSTGRES_PASSWORD)
        return (
            f"postgresql+psycopg://{user}:{password}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def redis_url(self) -> str:
        """Redis 连接串。

        有密码时拼成 `redis://:密码@host:port/db`（用户名位留空 ——
        Redis 6 起的 ACL 需要一个用户名，但默认用户 `default` 可以直接省略，
        写成 `redis://default:密码@...` 也行；留空更兼容老版本）。

        ⚠️ 密码里有 `@` `/` `:` 等字符时必须百分号编码，否则连接串会被截断成
        错误的 host。`quote(..., safe="")` 保证这些字符都被转义。
        """
        auth = ""
        if self.REDIS_PASSWORD:
            auth = f":{quote(self.REDIS_PASSWORD, safe='')}@"
        return f"redis://{auth}{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"

    @property
    def cors_origin_list(self) -> list[str]:
        """允许跨域的前端地址列表。"""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def celery_broker_url(self) -> str:
        """Celery Broker（默认复用 Redis）。"""
        return self.CELERY_BROKER_URL or self.redis_url

    @property
    def celery_result_backend(self) -> str:
        """Celery 结果后端（默认复用 Redis，独立 DB 以避免与缓存混用）。

        ⚠️ 不手写拼接，改为「取 redis_url 后换 DB 号」——
        手拼的话会漏掉密码（2026-12-03 实测：加了 REDIS_PASSWORD 之后
        这里仍然是 `redis://host:port/db`，Celery worker 一直 NOAUTH，
        而 backend 正常，因为后者走 `get_redis_client()` 用的是 `redis_url`）。
        手拼一份等于把连接串规则写了两遍，加一个字段就要改两处。
        """
        if self.CELERY_RESULT_BACKEND:
            return self.CELERY_RESULT_BACKEND
        base = self.redis_url.rsplit("/", 1)[0]
        return f"{base}/{self.REDIS_DB + 1}"

    @property
    def email_channel_ready(self) -> bool:
        """邮件通道是否可用（未配置则不尝试发送，也不会假装成功）。"""
        return bool(self.SMTP_HOST and self.SMTP_FROM)

    @property
    def llm_configured(self) -> bool:
        """是否配置了可用的大模型端点（未配置时综述/Idea 明确拒绝而非编造内容）。"""
        return bool(self.LLM_BASE_URL and self.LLM_MODEL)

    @property
    def idea_weights(self) -> list[float]:
        """四维评分权重（新颖性, 可行性, 影响面, 合规）。配置异常时回退到默认值。"""
        try:
            values = [float(item) for item in self.IDEA_WEIGHTS.split(",")]
        except ValueError:
            return [0.30, 0.30, 0.25, 0.15]
        if len(values) != 4 or sum(values) <= 0:
            return [0.30, 0.30, 0.25, 0.15]
        return values

    @property
    def idea_domain_keywords(self) -> list[str]:
        """领域关键词列表。"""
        return [item.strip() for item in self.IDEA_DOMAIN_KEYWORDS.split(",") if item.strip()]

    @property
    def idea_blocklist(self) -> list[str]:
        """明显违规表述列表。"""
        return [item.strip() for item in self.IDEA_BLOCKLIST.split(",") if item.strip()]

    @property
    def storage_dir_path(self) -> Path:
        """本地存储根目录（自动创建）。

        相对路径与 DATABASE_URL 同理：统一锚定到 backend/，避免从不同目录启动时
        原文落进两处不同的 storage 目录。
        """
        path = Path(self.STORAGE_DIR)
        if not path.is_absolute():
            path = BACKEND_DIR / path
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def effective_retrieval_backend(self) -> str:
        """实际生效的检索后端：配置了未实现的后端但允许降级时，真实值是 keyword。

        `/rag/capabilities` 与审计都应读这个值，而不是读原始配置——否则会对外宣称
        用了 pgvector，实际却在跑 LIKE 子串匹配。
        """
        if self.RETRIEVAL_BACKEND == "keyword":
            return "keyword"
        if self.RETRIEVAL_BACKEND_FALLBACK_TO_KEYWORD:
            return "keyword"
        return self.RETRIEVAL_BACKEND

    def validate_runtime(self) -> None:
        """启动自检：拦截密钥误用，并对未实现的配置快速失败。"""
        if self.STORAGE_BACKEND == "minio":
            raise RuntimeError(
                "STORAGE_BACKEND=minio 的适配器尚未实现（需在具备 Docker 的环境验证），"
                "请先使用 local；对象存储切换见 docs/risk-register.md R18"
            )

        if self.RETRIEVAL_BACKEND != "keyword":
            message = (
                f"RETRIEVAL_BACKEND={self.RETRIEVAL_BACKEND} 尚未实现（需 Docker 提供 "
                "OpenSearch/pgvector 环境）。当前可用后端为 keyword；"
                "混合检索实现计划见 docs/risk-register.md R28"
            )
            if not self.RETRIEVAL_BACKEND_FALLBACK_TO_KEYWORD:
                raise RuntimeError(message)
            # 显式允许降级时才放行，且必须留痕：否则会出现"配了 pgvector 但实际跑关键词"
            # 却无人知道的隐性偏差，能力披露随之失真。
            logging.getLogger(__name__).warning(
                "%s —— 已按 RETRIEVAL_BACKEND_FALLBACK_TO_KEYWORD=true 降级为 keyword，"
                "实际检索能力仍为词面匹配",
                message,
            )

        # 数据库配置必须在**任何环境**下校验，包括 dev。
        # 真实场景（2026-11-07 复现）：把项目拷给别人时 backend/.env 因 .gitignore 不会被带上，
        # DATABASE_URL 为 None 会静默回退到拼装的 PostgreSQL 连接串，
        # 于是「启动成功、第一个请求才报连不上 localhost:5432」，排查成本极高。
        # 未配置时给出明确的修复动作；若随包演示库在，直接指向它。
        if not self.DATABASE_URL:
            demo_hint = (
                "  DATABASE_URL=sqlite+pysqlite:///../data/scia_demo.sqlite3\n"
                "  （相对路径以 backend/ 为基准，也可写绝对路径）"
            )
            if DEMO_DB_FILE.exists():
                demo_hint = (
                    "  随包演示库已就位，直接复制模板即可：\n"
                    "    copy .env.example .env      （在 backend 目录下执行）\n"
                    "  或手写：DATABASE_URL=sqlite+pysqlite:///../data/scia_demo.sqlite3"
                )
            raise RuntimeError(
                "缺少 DATABASE_URL。当前将回退到 PostgreSQL "
                f"({self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB})，"
                "本地演示环境通常并不存在该数据库。\n"
                f"修复：{demo_hint}"
            )

        # SQLite 库文件缺失：SQLAlchemy 会「自动新建一个空库」，于是应用启动正常、
        # 登录却报账号不存在——症状与「配置错误」完全不同，排查成本极高。
        # 这里在启动期直接把原因说清楚。
        url = self.database_url
        if url.startswith("sqlite") and ":memory:" not in url:
            db_file = Path(url.split("///", 1)[1])
            if not db_file.exists():
                raise RuntimeError(
                    f"SQLite 数据库文件不存在：{db_file}\n"
                    "说明：SQLAlchemy 遇到不存在的 SQLite 路径会静默新建空库，"
                    "导致「服务能起、但登录提示账号不存在」。\n"
                    "修复（二选一）：\n"
                    "  1) 使用随项目附带的演示库：\n"
                    "     DATABASE_URL=sqlite+pysqlite:///../data/scia_demo.sqlite3\n"
                    "  2) 要一个全新空库（需自行注册账号并建表，仅开发者使用）：\n"
                    "     alembic upgrade head"
                )

        if not Path(self.STORAGE_DIR).parent.exists() and self.STORAGE_DIR.startswith(("D:/", "D:\\")):
            # 仅提示性检查：盘符不存在时给出明确线索，避免 create 时的 PermissionError 难以理解
            drive = self.STORAGE_DIR[:2]
            raise RuntimeError(
                f"STORAGE_DIR 指向的盘符 {drive} 不存在：{self.STORAGE_DIR}\n"
                "该默认值是为原开发机写死的，换机器后请在 .env 中改为项目内路径，例如\n"
                "  STORAGE_DIR=./storage"
            )

        if self.ENV == "dev":
            # dev 允许弱密钥以便本地起步，但要留痕：否则「本地能跑、换环境就崩」的
            # 密钥问题会一直藏着。这里只提示不阻断，避免影响本地开发。
            if len(self.SECRET_KEY.encode("utf-8")) < SECRET_KEY_MIN_BYTES:
                logging.getLogger(__name__).warning(
                    "当前 SECRET_KEY 仅 %d 字节（建议 ≥%d 字节），仅适用于本地开发；"
                    '部署前请重新生成：python -c "import secrets;'
                    'print(secrets.token_urlsafe(48))"',
                    len(self.SECRET_KEY.encode("utf-8")),
                    SECRET_KEY_MIN_BYTES,
                )
            return

        if self.SECRET_KEY == DEV_SECRET_PLACEHOLDER:
            raise RuntimeError(
                f"ENV={self.ENV} 时禁止使用占位符 SECRET_KEY，"
                "请通过环境变量注入真实随机密钥（见 .env.example）"
            )

        if len(self.SECRET_KEY.encode("utf-8")) < SECRET_KEY_MIN_BYTES:
            raise RuntimeError(
                f"ENV={self.ENV} 时 SECRET_KEY 长度不足 {SECRET_KEY_MIN_BYTES} 字节，"
                "请重新生成：python -c \"import secrets;print(secrets.token_urlsafe(48))\""
            )


@lru_cache
def get_settings() -> Settings:
    """获取配置单例。"""
    return Settings()
