# 部署说明（初版）

## 1. 环境要求

| 组件 | 版本 | 说明 |
|---|---|---|
| Docker Desktop / Docker Engine | ≥ 24 | Windows 需开启 WSL2 后端 |
| Docker Compose | ≥ v2.20 | 使用 `docker compose`（非 docker-compose） |
| Python（本地直跑后端） | 3.11 | 契约要求；3.12 亦可运行 |
| Node.js（前端，后续迭代） | ≥ 20 LTS | — |

> 数据卷使用 Docker 命名卷（`pg_data` / `redis_data` / `minio_data` / `scia_files` 等，
> 见 docker-compose.yml 末尾）。实体位置用 `docker volume inspect scia_pg_data` 查询。
>
> 文献原文默认存本地目录（`STORAGE_DIR`，相对路径以 `backend/` 为基准，默认 `./storage`）；
> 若要启用对象存储需先实现 MinIO 适配器（当前配置 `STORAGE_BACKEND=minio` 会拒绝启动，见风险 R18）。
>
> `SECRET_KEY` 在非 `dev` 环境必须是长度 ≥32 字节的随机串，否则服务拒绝启动（见 `.env.example`）。

## 2. 首次部署

```powershell
# 1) 进入项目根目录
cd d:\AI\IMUT_LLM_DsRAG

# 2) 生成本地配置（.env 已被 git 忽略，不会入库）
Copy-Item .env.example .env

# 3) 生成真实密钥并填入 .env（替换 SECRET_KEY 与各 CHANGE_ME）
python -c "import secrets;print(secrets.token_urlsafe(48))"

# 4) 启动全部服务（postgres / redis / minio / backend / frontend / worker / beat）
docker compose up -d --build

# 5) 验证
docker compose ps
curl http://127.0.0.1:8000/healthz    # 后端存活探针
curl http://127.0.0.1:8000/readyz     # 后端就绪探针（依赖连通性）
```

预期：

| 地址 | 说明 |
|---|---|
| <http://127.0.0.1:8080> | 前端界面（nginx 静态资源 + `/api` 反代到后端） |
| <http://127.0.0.1:8000/docs> | 后端接口文档 |
| `http://127.0.0.1:8000/healthz` | 返回 `{"status":"ok",...}` |
| `http://127.0.0.1:8000/readyz` | 返回 `{"status":"ok","checks":{"database":true,"redis":true}}` |

> **定时任务**：`worker` 与 `beat` 由 compose 自动拉起。`beat` **必须只运行一个实例**
> （多实例会导致周期任务被重复调度，见风险 R27）；K8s 化时请固定 `replicas: 1` 或改用 redbeat。

## 3. 数据库迁移

```powershell
# 容器内执行（推荐：保证 Python 版本一致）
docker compose exec backend alembic upgrade head

# 或本地执行（需已 pip install -r backend/requirements-dev.txt）
cd backend
alembic upgrade head
```

新增模型后生成迁移：

```powershell
alembic revision --autogenerate -m "add users and roles"
# 生成后必须人工复核脚本，再执行 upgrade
```

> 首个迁移（`0001_init_users_and_audit`）为手工编写（开发机无 PostgreSQL 实例，无法 autogenerate），
> 已通过 `alembic upgrade head --sql` 校验生成的 PostgreSQL DDL。

### 3.1 初始化首个管理员

系统**不预置任何默认账号与默认口令**，首个管理员需显式创建：

```powershell
# 容器内执行（推荐）
docker compose exec backend python scripts/create_admin.py --email you@imut.edu.cn

# 或本地执行
cd backend
python scripts/create_admin.py --email you@imut.edu.cn
```

脚本会交互式要求输入密码（至少 8 位且含字母与数字），不会把密码写入命令历史。
已存在的邮箱会被提升为管理员并置为「已审核」。

之后的成员流程：本人调用 `/api/v1/auth/register` 提交申请（状态 `pending`）→
管理员调用 `/api/v1/admin/users?status=pending` 查看队列 → `/approve` 或 `/reject`。
**未审核账号无法登录**，且所有审核与越权操作均写入 `audit_logs`。

## 4. 本地开发（不用 Docker 跑前后端）

```powershell
# 建议虚拟环境放在 D 盘，避免占用系统盘
python -m venv D:\WEIA\venvs\scia-backend
D:\WEIA\venvs\scia-backend\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt

# 若只需基础设施，可先起 postgres/redis/minio
docker compose up -d postgres redis minio

# 后端
cd backend
uvicorn app.main:app --reload --port 8000

# 定时任务（另开两个终端；Windows 下 worker 必须用 --pool=solo）
celery -A app.tasks.celery_app:celery_app worker -l info --pool=solo
celery -A app.tasks.celery_app:celery_app beat -l info

# 前端（另开终端；vite 已配置 /api 与 /healthz、/readyz 代理到 127.0.0.1:8000）
cd frontend
npm install
npm run dev      # http://127.0.0.1:5173
```

后端接口文档：<http://127.0.0.1:8000/docs>

### 4.1 无 PostgreSQL 时的临时体验模式

仅当需要快速演示且暂无 Docker 时使用，**不可用于生产**（生产必须 PostgreSQL + pgvector）：

```powershell
$env:DATABASE_URL="sqlite+pysqlite:///../data/scia_demo.sqlite3"
cd backend
alembic upgrade head
python scripts/create_admin.py --email you@imut.edu.cn
uvicorn app.main:app --port 8000
```

> `DATABASE_URL` 为完整连接串覆盖项（12-factor 风格），生产环境接入 K8s Secret 时同样可用。
> 该模式已验证可用于注册/登录/审核/审计全流程；但后续检索功能依赖 pgvector，须切回 PostgreSQL。

### 4.2 启用 OpenSearch（可选，混合检索 BM25）

OpenSearch 为**可选 profile**，默认不启动（省内存；单节点约 1GB）：

```powershell
# 1) 启动（数据落命名卷 opensearch_data）
docker compose --profile opensearch up -d opensearch

# 2) 在 .env 中切换检索后端并指向本机端口
#    RETRIEVAL_BACKEND=opensearch
#    OPENSEARCH_HOST=127.0.0.1
#    OPENSEARCH_PORT=9200

# 3) 重启 backend / worker 生效；GET /readyz 可验证依赖状态
```

说明：

- 该编排为**单节点 + 关闭安全插件**，仅限本机开发/演示；生产必须启用 TLS 与认证，或改用托管集群；
- 容器内 backend 访问 OpenSearch 需在 compose 的 backend 服务 environment 中加 `OPENSEARCH_HOST: opensearch`（与 postgres/redis 同理）；
- 切换后 `/rag/capabilities` 的 `hybrid_search` 才会为 true；未启动 OpenSearch 却配置 `RETRIEVAL_BACKEND=opensearch` 时，后端启动自检会**直接失败**（不静默降级）。

## 5. 测试

```powershell
# 后端：372 条用例，全部使用 SQLite 内存库，不依赖外部服务
cd backend
pytest
pytest -v           # 查看每条用例

# 前端：TypeScript 严格模式类型检查 + 生产构建
cd frontend
npm run type-check
npm run build       # 产物在 frontend/dist
```

## 6. 常用运维命令

```powershell
docker compose ps                 # 状态
docker compose logs -f backend    # 后端日志
docker compose restart backend    # 重启后端
docker compose down               # 停止（保留数据卷）
```

## 7. 备份与恢复（NFR4，待完善）

当前基线为目录级备份，正式版将补齐自动化脚本与演练记录。需要备份的对象有两类：

1. **数据库**：文献元数据、用户、审计日志；
2. **文献原文**：`STORAGE_DIR`（默认 `./storage`，容器内挂载为 `/data/scia-files`）。

```powershell
# 逻辑备份（推荐，配合计划任务）
docker compose exec postgres pg_dump -U scia -d scia -F c -f /tmp/scia.dump
docker compose cp postgres:/tmp/scia.dump D:\WEIA\backup\scia_$(Get-Date -Format yyyyMMdd).dump

# 原文目录备份（示例；生产建议同步到独立磁盘或对象存储）
robocopy D:\WEIA\scia-files D:\WEIA\backup\scia-files /MIR
```

恢复目标：RTO ≤30 分钟、RPO = 最近一次备份（对应 NFR3 / NFR4）。
注意：原文目录与数据库需**成对恢复**，否则会出现「有记录无文件」或「有文件无记录」。见风险 R20。

## 8. 生产部署要点（K8s，M4 交付）

- 全部镜像锁定 digest，禁用 `latest`；
- 敏感配置改用 K8s Secret，禁止明文 `.env` 入集群；
- 探针使用 `/healthz`（liveness）+ `/readyz`（readiness）；
- 接入 Prometheus / Grafana / Loki（NFR3 证据）；
- Ingress 强制 HTTPS，配置 HSTS 与请求体大小限制；
- 备份使用 CronJob + 对象存储，每季度做一次恢复演练。
