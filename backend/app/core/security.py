"""密码哈希与访问令牌。

安全约定：
- 密码使用 Argon2id 哈希，任何位置都不出现明文密码或明文存储；
- 令牌使用 HS256 签名，密钥来自环境变量（SECRET_KEY），禁止硬编码；
- 令牌载荷只放用户 id，角色与状态每次请求从数据库读取，保证「停用即失效」。
"""

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings

# 单例，避免每次哈希重复初始化
_password_hasher = PasswordHasher()

MIN_PASSWORD_LENGTH = 8


class PasswordPolicyError(ValueError):
    """密码不符合强度要求。"""


def hash_password(raw_password: str) -> str:
    """生成 Argon2id 哈希。"""
    return _password_hasher.hash(raw_password)


def verify_password(raw_password: str, hashed_password: str) -> bool:
    """校验密码；哈希损坏或格式非法时返回 False，不抛异常。"""
    try:
        return _password_hasher.verify(hashed_password, raw_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def validate_password_strength(raw_password: str) -> None:
    """密码强度校验：长度 ≥8 且同时包含字母与数字。"""
    if len(raw_password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"密码长度不得少于 {MIN_PASSWORD_LENGTH} 位")
    if not re.search(r"[A-Za-z]", raw_password) or not re.search(r"\d", raw_password):
        raise PasswordPolicyError("密码必须同时包含字母和数字")


def normalize_email(email: str) -> str:
    """邮箱归一化为小写去空格，避免大小写造成重复账号。"""
    return email.strip().lower()


def create_access_token(subject: str, expires_minutes: int | None = None) -> tuple[str, datetime]:
    """签发访问令牌，返回 (token, 过期时间)。"""
    settings = get_settings()
    minutes = expires_minutes if expires_minutes is not None else settings.ACCESS_TOKEN_EXPIRE_MINUTES
    issued_at = datetime.now(UTC)
    expires_at = issued_at + timedelta(minutes=minutes)

    payload: dict[str, Any] = {
        "sub": subject,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": str(uuid.uuid4()),
        "typ": "access",
    }
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token, expires_at


def decode_access_token(token: str) -> dict[str, Any]:
    """解码并校验令牌。过期或非法会抛 jwt 异常，由调用方转换为业务错误。"""
    settings = get_settings()
    return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
