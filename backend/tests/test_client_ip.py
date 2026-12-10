"""客户端 IP 取值与不可伪造性（2026-12-10 验收修）。

## 这条守的是一个实测确认的漏洞

原来 `_client_ip()` 取 `X-Forwarded-For` 的**第一段**，而两个 nginx 配置都用
`$proxy_add_x_forwarded_for`（**追加**语义）。于是：

    客户端发 X-Forwarded-For: 203.0.113.99
    → 到后端变成 "203.0.113.99, <真实 IP>"
    → 取第一段 = 203.0.113.99（伪造值）

实测证据（修之前，本机直连打一次错密码的登录）：

    audit_logs.ip_address = 203.0.113.99

两层后果：审计日志的 IP 不可信（那是追溯攻击来源的唯一凭据）；
IP 维度登录限流可被绕过（换个假 IP 就是新的计数桶）。

## 三个层次都要测

1. **单元**：`_client_ip()` 在四种头组合下的返回值；
2. **集成**：真打一次登录失败，看审计表里落的 IP；
3. **反退化**：伪造 XFF 时，落库的**不能**是伪造值 ——
   这条是核心，前两条只是它的分解。

## 为什么要专门测「取最后一段」这个退路

`XFF` 的语义是「跳过的代理链路」。真实客户端在最左，最后一个是你自己
信任的那个 nginx 写的。取左边任意一段都等于让客户端决定自己是谁；
只有最右一段是代理盖章的。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.services.audit import _client_ip


def _req(headers: dict[str, str], client_host: str = "10.0.0.5") -> Request:
    """造一个带指定请求头的 Request（不经过网络）。"""
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": raw,
            "client": (client_host, 12345),
            "query_string": b"",
            "server": ("testserver", 80),
        }
    )


# ---------------------------------------------------------------------------
# 一、单元：四种头组合
# ---------------------------------------------------------------------------


def test_prefers_x_real_ip_over_xff() -> None:
    """`X-Real-IP` 优先 —— nginx 用 `$remote_addr` 覆盖写它，客户端伪造不了。"""
    req = _req({"X-Real-IP": "198.51.100.7", "X-Forwarded-For": "203.0.113.99"})
    assert _client_ip(req) == "198.51.100.7"


def test_xff_uses_last_segment_not_first() -> None:
    """只有 XFF 时取**最后一段**。

    伪造链：客户端自己发 `203.0.113.99`，nginx 追加真实 IP，
    变成 `203.0.113.99, 10.0.0.5`。最后一段才是代理盖章的那个。
    """
    req = _req({"X-Forwarded-For": "203.0.113.99, 10.0.0.5"})
    assert _client_ip(req) == "10.0.0.5"


def test_xff_single_value_still_works() -> None:
    """单段 XFF（无反代、或反代直接覆盖）也取它 —— 不要把正常情况判错。"""
    req = _req({"X-Forwarded-For": "10.0.0.5"})
    assert _client_ip(req) == "10.0.0.5"


def test_falls_back_to_direct_peer() -> None:
    """两个头都没有 → 直连地址。"""
    req = _req({}, client_host="10.0.0.5")
    assert _client_ip(req) == "10.0.0.5"


def test_none_request_and_no_client() -> None:
    """`request=None` 与「无 client」都不能崩 —— 它们出现在后台任务与测试里。"""
    assert _client_ip(None) is None
    bare = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
    assert _client_ip(bare) is None


def test_empty_header_values_are_ignored() -> None:
    """空白的头不能当成有效值返回（否则 IP 会是空串，限流分桶全归一处）。"""
    assert _client_ip(_req({"X-Real-IP": "   ", "X-Forwarded-For": "10.0.0.5"})) == "10.0.0.5"
    assert _client_ip(_req({"X-Forwarded-For": " , "}, client_host="10.0.0.5")) == "10.0.0.5"


# ---------------------------------------------------------------------------
# 二、反退化（核心）：伪造的 IP 不许进审计
# ---------------------------------------------------------------------------


def test_forged_xff_is_not_recorded_in_audit(client: TestClient, db) -> None:
    """伪造的 XFF **排在真实 IP 前面**时，审计里落的必须是真实对端。

    ## 这条模拟的是真实代理链路

    客户端发 `X-Forwarded-For: 203.0.113.99`，nginx 用
    `$proxy_add_x_forwarded_for` **追加**真实 IP，到后端是

        203.0.113.99, <真实 IP>

    取第一段 = 拿到伪造值（旧实现的漏洞）；取最后一段 = 拿到代理盖章的那个。

    ## 为什么不能直接发单段伪造值来测

    发单段时后端看到的就是 `203.0.113.99` 一个值 —— **无法区分**
    「客户端伪造」与「反代直接覆盖」这两种情况。只有多段才有区别，
    而多段正是真实 nginx 的形态。测试要照着真实链路造条件。
    """
    from sqlalchemy import select

    from app.models.audit import AuditLog

    forged = "203.0.113.99"
    real = "10.1.2.3"
    r = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@imut.edu.cn", "password": "wrong-password-for-test"},
        headers={"X-Forwarded-For": f"{forged}, {real}"},
    )
    assert r.status_code == 401

    rows = list(
        db.scalars(
            select(AuditLog).where(AuditLog.action == "auth.login.failed")
        ).all()
    )
    assert rows, "登录失败没有写审计 —— 说明这条断言的前提不成立"
    latest = rows[-1]
    assert latest.ip_address != forged, (
        f"伪造的那一段被写进了审计日志（ip={latest.ip_address}）—— "
        f"IP 维度限流可绕过，且审计追溯失效"
    )
    assert latest.ip_address == real, (
        f"应取最后一段（代理追加的真实 IP）；实际 {latest.ip_address!r}"
    )


def test_forged_x_real_ip_is_actually_trusted(client: TestClient, db) -> None:
    """`X-Real-IP` 会被采信 —— 这是**已知边界**，不是缺陷。

    后端无法自己判断"这个头是谁写的"。生产部署必须让后端只监听回环地址
    （`deploy_server.sh` 按 `127.0.0.1:8010` 部署）、由 nginx 覆盖写入该头。
    否则客户端可以任意指定它。

    这条用例把这件事写成**可执行的事实**，而不是埋在注释里 ——
    将来有人把后端直接暴露到公网时，这条会提醒他风险在哪。
    """
    from sqlalchemy import select

    from app.models.audit import AuditLog

    claimed = "198.51.100.7"
    r = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody2@imut.edu.cn", "password": "wrong-password-for-test"},
        headers={"X-Real-IP": claimed},
    )
    assert r.status_code == 401

    rows = list(
        db.scalars(select(AuditLog).where(AuditLog.action == "auth.login.failed")).all()
    )
    assert rows[-1].ip_address == claimed


# ---------------------------------------------------------------------------
# 三、两个 nginx 配置必须用覆盖语义（配错则上面的修法失效）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "conf",
    ["deploy_nginx.conf", "frontend/nginx.conf"],
)
def test_nginx_sets_x_real_ip(conf: str) -> None:
    """两个 nginx 配置都必须设置 `X-Real-IP $remote_addr`。

    后端优先读它就是基于这个前提。配置里删掉这行 → 后端退到 XFF 最后一段，
    虽然仍比"取第一段"安全，但少了一道保障。
    """
    from pathlib import Path

    # tests/ 的父目录是 backend/，nginx 配置在仓库根 —— 所以是 parents[1]
    repo_root = Path(__file__).resolve().parents[1].parent
    path = repo_root / conf.lstrip("./")
    if not path.exists():
        pytest.skip(f"{conf} 不存在（找的是 {path}）")
    text = path.read_text(encoding="utf-8")
    assert "X-Real-IP" in text and "$remote_addr" in text, (
        f"{conf} 没有 `proxy_set_header X-Real-IP $remote_addr;` —— "
        f"后端的可信 IP 来源会退化为 XFF 最后一段"
    )
