"""Redis 连接串与密码（R8，2026-12-03）。

## 为什么要测这个

`docker-compose.yml` 里的 redis 从 2026-12-03 起用 `--requirepass` 启动，
连接串拼错的表现是**后端启动时连不上 Redis**，而 `.env` 里看起来哪都对。

最容易错的两处：

1. **密码里的特殊字符没转义**。`redis://:p@ssw0rd@127.0.0.1` 会被解析成
   「主机名 = 127.0.0.1」还是「密码 = p」取决于解析器 —— 实际上
   `@` 之后的第一个 `@` 才分隔 host，所以这串会被读成
   密码 `p`、host `ssw0rd@127.0.0.1` → 连接失败，报错指向 DNS。

2. **空密码时多一个 `:`**。`redis://:@host` 在某些客户端被当成
   「用户名为空、密码为空」而不是「无密码」。

这两类都不会在本地演示环境暴露 —— 因为演示环境 `REDIS_ENABLED=false`，
根本不连 Redis。
"""

from urllib.parse import quote

from app.core.config import Settings


def _s(**kwargs) -> Settings:
    base = {"ENV": "dev", "LLM_API_KEY": "", "SECRET_KEY": "x" * 40}
    base.update(kwargs)
    return Settings(**base)


def test_no_password_produces_plain_url():
    """没配密码时不能出现多余的 `:@`。"""
    url = _s(REDIS_HOST="10.0.0.5", REDIS_PORT=6380, REDIS_DB=2).redis_url
    assert url == "redis://10.0.0.5:6380/2"
    assert "@" not in url


def test_password_is_embedded():
    url = _s(REDIS_PASSWORD="simplepass123").redis_url
    assert url.startswith("redis://:simplepass123@")
    assert url.endswith("/0")


def test_special_characters_are_percent_encoded():
    """`@` `:` `/` 是 URI 的保留字符，不转义会把连接串切断。"""
    raw = "p@ss:w/rd"
    url = _s(REDIS_PASSWORD=raw).redis_url
    assert raw not in url, "明文特殊字符必须被转义"
    assert quote(raw, safe="") in url
    # 转义后整串里只应有一个 `@`（就是分隔凭据与主机的那个）
    assert url.count("@") == 1


def test_db_index_is_respected():
    assert _s(REDIS_DB=5).redis_url.endswith("/5")
    # Celery 的 result backend 用 db+1，不能与业务库撞
    assert _s(REDIS_DB=0).celery_result_backend.endswith("/1")
    assert _s(REDIS_DB=3).celery_result_backend.endswith("/4")


def test_result_backend_keeps_password():
    """结果后端不能丢密码（2026-12-03 实测到的真 bug）。

    它原来是手拼 `redis://host:port/db+1`，加 REDIS_PASSWORD 之后
    这条路径仍然不带认证 —— 表现是 Celery worker 一直 NOAUTH，
    而 backend 本身正常（走的是 `redis_url`）。
    两处各拼一份连接串，加字段必然漏一处。
    """
    s = _s(REDIS_PASSWORD="resultpass777")
    assert "resultpass777" in s.celery_result_backend
    assert s.celery_result_backend.endswith("/1")


def test_celery_broker_falls_back_to_redis_url_including_password():
    """Celery 复用 redis_url 时，密码不能丢。

    丢掉的表现：worker 容器起来了但一直报 NOAUTH，而 backend 正常 ——
    因为 backend 走 get_redis_client()，worker 走 broker url。
    """
    s = _s(REDIS_PASSWORD="workerpass999")
    assert "workerpass999" in s.celery_broker_url


def test_celery_broker_explicit_url_wins():
    s = _s(REDIS_PASSWORD="pw", CELERY_BROKER_URL="redis://other:6379/9")
    assert s.celery_broker_url == "redis://other:6379/9"
