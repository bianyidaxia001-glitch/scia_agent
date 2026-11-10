"""简报投递通道（FR1.4 发送成功率）。

两个通道，语义明确、不造假：
- **站内（inbox）**：简报生成后即对本人可见，因此按「已送达」记录；
- **邮件（email）**：仅在配置了 SMTP（SMTP_HOST + SMTP_FROM）时才尝试发送；
  未配置时记为 `skipped`（带原因），**不计入成功率分母**，也绝不伪装成发送成功。

邮件发送函数可注入（`email_sender`），便于测试成功/失败两条路径而无需真实 SMTP。
"""

import logging
import smtplib
from collections.abc import Callable, Iterable
from email.message import EmailMessage

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.brief import (
    Brief,
    BriefDelivery,
    BriefItem,
    DeliveryChannel,
    DeliveryStatus,
)
from app.models.user import User, utcnow

logger = logging.getLogger(__name__)

# (收件人邮箱, 主题, 正文) -> None；抛异常即视为投递失败
EmailSender = Callable[[str, str, str], None]


def smtp_sender(to_email: str, subject: str, body: str) -> None:
    """通过 SMTP 发送纯文本邮件。仅在 email_channel_ready 为真时调用。"""
    settings = get_settings()
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.SMTP_FROM
    message["To"] = to_email
    message.set_content(body)

    if settings.SMTP_USE_SSL:
        with smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
            if settings.SMTP_USER:
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.send_message(message)
    else:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
            if settings.SMTP_USER:
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.send_message(message)


def render_brief_text(brief: Brief, items: list[BriefItem]) -> str:
    """把简报渲染为纯文本（站内与邮件共用，避免两份渲染逻辑漂移）。"""
    lines = [brief.title, "=" * 24, ""]
    for item in items:
        authors = "、".join(item.authors or []) or "作者未知"
        link = item.url or (f"https://doi.org/{item.doi}" if item.doi else "—")
        lines.append(f"{item.rank}. {item.title}")
        lines.append(f"   作者：{authors}")
        lines.append(f"   来源：{item.source}｜{item.venue or '—'}（{item.year or '—'}）")
        lines.append(
            f"   相关性：{round(item.relevance_score * 100)}%｜推荐理由：{item.recommend_reason or '—'}"
        )
        if item.abstract_snippet:
            lines.append(f"   摘要：{item.abstract_snippet}")
        lines.append(f"   链接：{link}")
        lines.append("")
    return "\n".join(lines)


def deliver_brief(
    db: Session,
    *,
    brief: Brief,
    recipients: Iterable[User],
    items: list[BriefItem],
    email_sender: EmailSender | None = None,
) -> list[BriefDelivery]:
    """按通道投递简报并返回投递记录（调用方负责 commit）。"""
    settings = get_settings()
    body = render_brief_text(brief, items)
    recipients = list(recipients)
    deliveries: list[BriefDelivery] = []

    for user in recipients:
        deliveries.append(
            BriefDelivery(
                brief_id=brief.id,
                channel=DeliveryChannel.inbox.value,
                recipient_id=user.id,
                recipient_email=user.email,
                status=DeliveryStatus.success.value,
                detail={"note": "简报在系统内对本人可见"},
                sent_at=utcnow(),
            )
        )

    if not settings.email_channel_ready:
        for user in recipients:
            deliveries.append(
                BriefDelivery(
                    brief_id=brief.id,
                    channel=DeliveryChannel.email.value,
                    recipient_id=user.id,
                    recipient_email=user.email,
                    status=DeliveryStatus.skipped.value,
                    error="未配置 SMTP（SMTP_HOST/SMTP_FROM），已跳过邮件投递",
                )
            )
        return deliveries

    sender = email_sender or smtp_sender
    for user in recipients:
        try:
            sender(user.email, brief.title, body)
        except Exception as exc:  # noqa: BLE001 - 单收件人失败不应影响其他人
            logger.warning("简报邮件投递失败 brief=%s to=%s error=%s", brief.id, user.email, exc)
            deliveries.append(
                BriefDelivery(
                    brief_id=brief.id,
                    channel=DeliveryChannel.email.value,
                    recipient_id=user.id,
                    recipient_email=user.email,
                    status=DeliveryStatus.failed.value,
                    error=str(exc)[:500],
                )
            )
        else:
            deliveries.append(
                BriefDelivery(
                    brief_id=brief.id,
                    channel=DeliveryChannel.email.value,
                    recipient_id=user.id,
                    recipient_email=user.email,
                    status=DeliveryStatus.success.value,
                    sent_at=utcnow(),
                )
            )
    return deliveries


def delivery_stats(db: Session) -> dict[str, object]:
    """投递统计。

    成功率口径：success / (success + failed)；`skipped`（通道未配置）不计入分母。
    """
    rows = db.execute(
        select(BriefDelivery.channel, BriefDelivery.status, func.count()).group_by(
            BriefDelivery.channel, BriefDelivery.status
        )
    ).all()

    by_channel: dict[str, dict[str, int]] = {}
    success = 0
    failed = 0
    skipped = 0
    for channel, status_value, count in rows:
        by_channel.setdefault(channel, {})[status_value] = count
        if status_value == DeliveryStatus.success.value:
            success += count
        elif status_value == DeliveryStatus.failed.value:
            failed += count
        elif status_value == DeliveryStatus.skipped.value:
            skipped += count

    attempted = success + failed
    return {
        "by_channel": by_channel,
        "success": success,
        "failed": failed,
        "skipped": skipped,
        "attempted": attempted,
        "success_rate": round(success / attempted, 4) if attempted else None,
        "note": "skipped 表示通道未配置，不计入成功率分母",
    }
