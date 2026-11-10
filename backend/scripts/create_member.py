"""创建组员账号（member 角色，已审核通过）。

## 为什么单独一个脚本，不用 create_admin.py

`create_admin.py` 把 `Role.admin` 写死了，只用于首次建管理员。
硬改成参数会让「建管理员」这个高危操作多一条误用路径，所以分开。

## 为什么状态直接给 approved

新注册的用户默认是 `pending`，要管理员在后台点通过才能登录。
组员拿到账号应当立刻能用，让他等审批等于给今晚的试探加一道无谓的等待。

## 用法（在 backend 目录下执行）

    python scripts/create_member.py --email member-a@imut.edu.cn --full-name "组员A" --password "Scia-A-2026"

密码策略与注册接口一致：长度 ≥8，且同时包含字母与数字（见 core/security.py）。
重复执行同一个邮箱是幂等的：已存在则只更新密码与状态，不会建出两个账号。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.security import (
    PasswordPolicyError,
    hash_password,
    normalize_email,
    validate_password_strength,
)
from app.db.session import SessionLocal
from app.models.user import User, UserRole, UserStatus


def main() -> int:
    parser = argparse.ArgumentParser(description="创建组员账号（member 角色）")
    parser.add_argument("--email", required=True, help="登录邮箱")
    parser.add_argument("--full-name", default="组员", help="显示姓名")
    parser.add_argument("--password", required=True, help="登录密码")
    args = parser.parse_args()

    email = normalize_email(args.email)
    username = email.split("@")[0]

    try:
        validate_password_strength(args.password)
    except PasswordPolicyError as exc:
        print(f"[失败] 密码不符合要求：{exc}")
        return 1

    db = SessionLocal()
    try:
        existing = db.scalar(select(User).where(User.email == email))
        if existing is not None:
            # 幂等：已存在就重置密码与状态，方便临时改口令
            existing.hashed_password = hash_password(args.password)
            existing.status = UserStatus.approved.value
            existing.role = UserRole.member.value
            existing.full_name = args.full_name
            db.commit()
            print(f"[更新] {email}（role=member status=approved），密码已重置")
            return 0

        user = User(
            email=email,
            username=username,
            full_name=args.full_name,
            hashed_password=hash_password(args.password),
            role=UserRole.member.value,
            status=UserStatus.approved.value,
        )
        db.add(user)
        db.commit()
        print(f"[成功] 已创建 {email}（role=member status=approved）")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
