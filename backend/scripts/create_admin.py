"""创建或提升首个管理员账号。

密码通过命令行参数或交互式输入提供，脚本内不含任何默认口令。

用法（在 backend 目录下执行）：
    python scripts/create_admin.py --email admin@example.com --full-name 张三
    python scripts/create_admin.py --email admin@example.com --password '<自定义强口令>'
"""

import argparse
import getpass
import sys
from pathlib import Path

# 允许以 `python scripts/create_admin.py` 方式运行时导入 app 包
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import (
    PasswordPolicyError,
    hash_password,
    normalize_email,
    validate_password_strength,
)
from app.db.session import SessionLocal
from app.models.audit import AuditAction
from app.models.user import User, UserRole, UserStatus
from app.services.audit import record_audit


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="创建或提升管理员账号")
    parser.add_argument("--email", required=True, help="管理员邮箱（登录账号）")
    parser.add_argument("--full-name", default="系统管理员", help="姓名")
    parser.add_argument(
        "--password",
        default=None,
        help="密码；不传则交互式输入（推荐，避免密码进入命令历史）",
    )
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    email = normalize_email(args.email)

    password = args.password or getpass.getpass("请输入管理员密码（至少 8 位，含字母与数字）：")
    try:
        validate_password_strength(password)
    except PasswordPolicyError as exc:
        print(f"[失败] {exc}")
        return 1

    db: Session = SessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(
                email=email,
                username=email.split("@")[0][:32],
                full_name=args.full_name,
                hashed_password=hash_password(password),
                role=UserRole.admin.value,
                status=UserStatus.approved.value,
            )
            db.add(user)
            action = "创建"
        else:
            user.role = UserRole.admin.value
            user.status = UserStatus.approved.value
            user.full_name = args.full_name
            # 显式传入 --password 时同步重置口令（本地开发/测试环境找回管理员入口）
            if args.password:
                user.hashed_password = hash_password(password)
            action = "提升为管理员"

        db.commit()
        db.refresh(user)

        record_audit(
            db,
            action=AuditAction.admin_bootstrap,
            actor=None,
            actor_email="cli",
            target_type="user",
            target_id=user.id,
            detail={"mode": action, "target_email": user.email},
        )
        print(f"[成功] 已{action}：{user.email}（role={user.role} status={user.status}）")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
