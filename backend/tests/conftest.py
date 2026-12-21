"""pytest 全局夹具。

- 所有用例使用 SQLite 内存库，不依赖外部 PostgreSQL / Redis，CI 可离线运行；
- 通过依赖覆盖把应用的 get_db 指向测试会话，接口层行为与生产保持一致；
- 涉及 PostgreSQL 专有能力的用例（如 pgvector、部分索引）另在集成测试中覆盖。
"""

import os
import tempfile
import uuid as uuid_module

# 必须在导入应用前设置：保证测试用的签名密钥长度合规（≥32 字节），
# 避免 PyJWT 的不安全密钥告警。此为测试专用常量，不是任何环境的真实密钥。
os.environ.setdefault("ENV", "dev")
os.environ.setdefault("SECRET_KEY", "tests-only-secret-key-0123456789abcdefghijklmnop")
# 测试期把文件存储指向临时目录，避免污染真实数据盘（一个与本机无关的临时目录）
os.environ.setdefault("STORAGE_DIR", tempfile.mkdtemp(prefix="scia-test-storage-"))
# 单测全程使用 SQLite：必须显式覆盖 DATABASE_URL，否则默认拼装 PostgreSQL 连接串，
# 导入期 create_engine 会加载 psycopg 方言并要求 libpq，令无 libpq 的机器无法离线跑测试。
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
# 测试默认「未配置大模型」：真实环境变量优先于 backend/.env，这里强制置空，
# 保证「未配置时明确拒绝」等用例不依赖开发者本地 .env 的状态；
# 需要模型行为的用例自行 monkeypatch settings（如 test_review.py 的桩客户端）。
os.environ["LLM_BASE_URL"] = ""
os.environ["LLM_MODEL"] = ""
os.environ["LLM_API_KEY"] = ""
# 多 provider（2026-11-15 加）必须一并清掉。
# 只清上面三个是不够的：`LLM_PROVIDERS` 会让 provider 层绕过它们，
# 去读 `LLM_<ID>_BASE_URL` —— 那份配置若存在于开发者本地 .env，
# 「未配置时明确拒绝」的用例就会全部变成「调成功了」，症状看起来像功能坏了。
os.environ["LLM_PROVIDERS"] = ""
# 内置定时调度必须在测试期关掉（2026-11-27）。
# 只靠配置默认值不够：演示环境会在 backend/.env 里设 SCHEDULER_ENABLED=true，
# 而 get_settings() 会读到那份 .env —— 于是每个用例的 TestClient 都会拖一条
# 后台线程去扫库，产生难以归因的日志与竞态。环境变量优先级高于 .env，这里强制关。
os.environ["SCHEDULER_ENABLED"] = "false"
# 测试期把日志文件也指到临时目录（2026-12-21，全面检查 P3-10）。
# `setup_logging` 默认写 backend/logs/scia.log；单测里模拟故障的用例
# （如 test_local_scheduler 的「模拟数据库断连」）会往里灌 ERROR 堆栈 ——
# 每天 2-3 MB 的日志里混着测试噪音，排查真实故障时会误判。
# LOG_DIR 是环境变量，优先级高于 backend/.env，这里强制覆盖。
os.environ.setdefault("LOG_DIR", tempfile.mkdtemp(prefix="scia-test-logs-"))

#: 与 `alembic/versions/20261213_1600_0053_organizations.py` 里的默认机构保持一致。
#: 两处都要改（测试会核对 id 与名字）。
DEFAULT_ORG_ID = "00000000-0000-4000-8000-000000000001"
DEFAULT_ORG_NAME = "内蒙古财经大学"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.models  # noqa: E402,F401  确保 ORM 元数据完整注册
from app.core.security import create_access_token, hash_password  # noqa: E402
from app.db.session import Base, enable_sqlite_foreign_keys, get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.search import KeywordGroup, SearchHit, SearchRun  # noqa: E402
from app.models.user import User, UserRole, UserStatus, utcnow  # noqa: E402
from app.services.metadata.dedup import tags_to_text, title_key  # noqa: E402

_group_seq = 0


@pytest.fixture
def engine():
    """每个用例一套独立的内存库，保证用例之间互不污染。"""
    eng = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    # 与生产环境对齐：SQLite 默认关闭外键，不显式开启的话
    # 「删除父行不级联」这类缺陷在测试里永远暴露不出来
    enable_sqlite_foreign_keys(eng)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def session_factory(engine):
    """测试用会话工厂。"""
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )


@pytest.fixture
def db(session_factory) -> Session:
    """直连测试库的会话，用于构造前置数据与断言。

    **建好之后立刻种一个默认机构**：测试库走的是 `Base.metadata.create_all`，
    不跑迁移，所以 `0053` 里那句 `INSERT INTO organizations` 不会执行。
    不种的话，`make_user` 拿不到 `org_id` → `org_condition` 返回恒假 →
    所有按可见性过滤的用例都会"什么都查不到"，看起来像权限功能坏了。
    """
    session = session_factory()
    _seed_default_org(session)
    yield session
    session.close()


def _seed_default_org(session: Session) -> None:
    """与迁移 `0053` 的默认机构保持**同一份定义**（名字与 id 都要一致）。

    复制而不是 import 迁移模块：迁移文件不是应用代码，不能在生产运行时被导入。
    一致性由 `test_organizations.py::test_default_org_matches_migration` 守住 ——
    两边名字或 id 改了一边忘了另一边，那条会红。
    """
    from app.models.organization import Organization
    from app.models.user import utcnow

    exists = session.execute(text("SELECT 1 FROM organizations LIMIT 1")).first()
    if exists:
        return
    now = utcnow()
    session.add(
        Organization(
            id=uuid_module.UUID(DEFAULT_ORG_ID),
            name=DEFAULT_ORG_NAME,
            slug="imufe",
            is_default=True,
            created_at=now,
            updated_at=now,
        )
    )
    session.commit()


@pytest.fixture
def client(session_factory, monkeypatch) -> TestClient:
    """FastAPI 测试客户端（get_db 已指向测试内存库）。

    ## 为什么还要 patch `job_runner.SessionLocal`

    `with TestClient(app)` 会触发 lifespan，lifespan 里有一步「任务扫尾」
    （`reap_orphans()`，B2-6）。它**不走 `dependency_overrides`** ——
    那是给 HTTP 请求用的，扫尾在启动阶段没有请求上下文，只能自己开会话：

        db = SessionLocal()        # job_runner.py:682

    模块级的 `SessionLocal` 是**应用自己的** sessionmaker，绑在上面的
    `DATABASE_URL=sqlite+pysqlite:///:memory:`。而建表只发生在 `engine`
    fixture 里（`Base.metadata.create_all`）—— 那是**另一个 engine、另一条
    内存连接**。于是扫尾连到一个从未建表的空库：

        sqlite3.OperationalError: no such table: jobs

    异常被 lifespan 的 `except Exception: logger.exception(...)` 吞掉，
    **测试照常全绿**，但代价是两条：

    1. **扫尾逻辑在测试里一次都没真正执行过** —— 盲区。
       它真正的测试是 `test_jobs_api.py` 直接调函数，绕过了 lifespan；
       「启动时会调它」这件事没人守。
    2. 一条用例往日志写一条 ERROR。全量跑一次 2408 条 / 7.3 MB，
       真实错误会被淹进去（2026-12-09 体检时第一次就误判成启动故障）。

    patch 之后：扫尾连到测试库（有表）→ 正常返回 0 条 → 无异常无日志，
    且 `test_lifespan_reaps_on_startup` 能真正验证「启动时确实扫了」。
    """
    app = create_app()

    def _override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db

    from app.services import job_runner

    monkeypatch.setattr(job_runner, "SessionLocal", session_factory)

    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def make_user(db):
    """构造用户。默认是「已审核通过的会员」。"""

    def _make(
        *,
        email: str = "member@imut.edu.cn",
        password: str = "Passw0rd123",
        role: UserRole = UserRole.member,
        status: UserStatus = UserStatus.approved,
        username: str | None = None,
        full_name: str = "测试成员",
        # 默认落到「迁移内置的默认机构」。**必须给** —— 没有机构的用户在
        # `org_scope.org_condition` 里拿到的是恒假条件，什么都看不到
        # （这是刻意的安全默认：宁可看不到，也不能因为字段缺失放开全部）。
        # 要测跨机构隔离时显式传另一个 org_id（见 `make_org`）。
        org_id: uuid_module.UUID | None = None,
    ) -> User:
        user = User(
            email=email,
            username=username or email.split("@")[0],
            full_name=full_name,
            hashed_password=hash_password(password),
            role=role.value,
            status=status.value,
            org_id=org_id if org_id is not None else default_org_id(db),
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user

    return _make


def default_org_id(db) -> uuid_module.UUID:
    """取迁移 `0053` 内置的默认机构 id。

    `alembic upgrade head` 会在空库上建好这一行，所以测试不需要自己造。
    但如果哪支迁移改了默认机构（名字或 id），这里**要报错而不是兜底造一个** ——
    兜底会让「默认机构丢了」这种真问题被测试掩盖。
    """
    row = db.execute(text("SELECT id FROM organizations WHERE is_default = 1")).first()
    if row is None:
        raise AssertionError(
            "迁移 0053 没有建出默认机构（is_default=1）。"
            "检查 20261213_1600_0053_organizations.py 的 upgrade。"
        )
    raw = row[0]
    if isinstance(raw, uuid_module.UUID):
        return raw
    # SQLite 存 32 位 hex，转回 UUID 才能与 ORM 的值比较
    return uuid_module.UUID(str(raw))


@pytest.fixture
def make_org(db):
    """造一个额外机构（测跨机构隔离用）。"""

    def _make(name: str = "另一所大学", slug: str | None = None):
        from app.models.organization import Organization
        from app.models.user import utcnow

        org = Organization(
            name=name,
            slug=slug,
            is_default=False,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        db.add(org)
        db.commit()
        db.refresh(org)
        return org

    return _make


@pytest.fixture
def bearer():
    """直接签发访问令牌，便于构造鉴权/越权请求。"""

    def _bearer(user: User) -> dict[str, str]:
        token, _ = create_access_token(str(user.id))
        return {"Authorization": f"Bearer {token}"}

    return _bearer


@pytest.fixture
def login(client):
    """调用登录接口。"""

    def _login(email: str, password: str):
        return client.post("/api/v1/auth/login", json={"email": email, "password": password})

    return _login


@pytest.fixture
def seed_search_hits(db):
    """造「关键词组 + 检索批次 + 命中」数据，供简报与定时任务用例复用。

    直接构造数据而非走完整检索流程，是为了让简报/调度用例聚焦自身逻辑，
    检索流程本身已由 test_search_api.py 覆盖。
    """

    def _seed(
        *,
        owner: User,
        count: int = 3,
        top_score: float = 0.9,
        schedule: str = "manual",
        enabled: bool = True,
        is_shared: bool = False,
        group: KeywordGroup | None = None,
    ) -> tuple[KeywordGroup, SearchRun, list[SearchHit]]:
        global _group_seq
        _group_seq += 1

        if group is None:
            group = KeywordGroup(
                owner_id=owner.id,
                name=f"测试关键词组{_group_seq}",
                keywords=["laser"],
                synonyms=[],
                boolean_logic="AND",
                authors=[],
                venues=[],
                sources=["crossref"],
                schedule=schedule,
                is_shared=is_shared,
                enabled=enabled,
            )
            db.add(group)
            db.commit()
            db.refresh(group)

        batch_id = uuid_module.uuid4()
        run = SearchRun(
            batch_id=batch_id,
            group_id=group.id,
            triggered_by=owner.id,
            source="crossref",
            query_text="laser",
            applied_filters={"keywords": True},
            status="success",
            result_count=count,
            new_count=count,
            duration_ms=120,
            field_completeness={"title": 1.0},
            started_at=utcnow(),
            finished_at=utcnow(),
        )
        db.add(run)
        db.commit()
        db.refresh(run)

        hits: list[SearchHit] = []
        for index in range(count):
            hit = SearchHit(
                run_id=run.id,
                group_id=group.id,
                source="crossref",
                external_id=f"10.1000/hit{index}",
                doi=f"10.1000/hit{index}",
                title=f"激光增材制造文献 {index}",
                authors=["San Zhang"],
                year=2024,
                venue="Additive Manufacturing",
                abstract=f"第 {index} 篇的摘要内容",
                url=f"https://doi.org/10.1000/hit{index}",
                relevance_score=round(top_score - index * 0.1, 4),
                score_reason="标题命中「laser」",
                dedup_key=f"doi:10.1000/hit{index}",
                library_duplicate=False,
                state="new",
            )
            db.add(hit)
            hits.append(hit)
        db.commit()
        for hit in hits:
            db.refresh(hit)
        return group, run, hits

    return _seed


SAMPLE_PARAGRAPHS = [
    "第1段：激光选区熔化（LPBF）工艺中，扫描速度与激光功率共同决定熔池形貌，进而影响成形件的致密度与力学性能。",
    "第2段：当扫描速度提高时，熔池体积减小、冷却速率上升，容易出现球化与未熔合缺陷，使致密度显著下降。",
    "第3段：与此相对，降低扫描速度会增加热输入，虽有利于致密化，但可能引起飞溅与尺寸精度下降。",
    "第4段：已有研究通过高速摄像监测熔池辐射强度，将辐射信号与孔隙率关联，从而实现原位质量预测。",
    "第5段：综上，扫描速度与激光功率的协同优化仍是提升致密度的关键，需要更多面向不同粉末材料的系统实验。",
]


@pytest.fixture
def make_document(db):
    """直接构造文献（带可切分的摘要文本），供分块/检索/综述用例复用。"""

    def _make(
        *,
        owner: User,
        title: str = "激光选区熔化工艺参数与致密度关系研究",
        abstract: str | None = None,
        authors: list[str] | None = None,
        year: int = 2024,
        venue: str = "Additive Manufacturing",
        tags: list[str] | None = None,
        visibility: str = "private",
        paragraphs: int = 5,
    ) -> Document:
        text = abstract or "\n\n".join(SAMPLE_PARAGRAPHS[:paragraphs])
        document = Document(
            title=title,
            authors=authors if authors is not None else ["San Zhang", "Wei Chen"],
            year=year,
            venue=venue,
            doi=None,
            abstract=text,
            keywords=[],
            url=None,
            source_type="manual",
            metadata_confidence=1.0,
            file_key=None,
            file_name=None,
            file_size=None,
            file_sha256=None,
            dedup_key=f"test:{uuid_module.uuid4()}",
            title_key=title_key(title),
            tags=tags or [],
            tags_text=tags_to_text(tags or []),
            owner_id=owner.id,
            visibility=visibility,
        )
        db.add(document)
        db.commit()
        db.refresh(document)
        return document

    return _make
