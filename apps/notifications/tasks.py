"""Celery tasks for notification evaluation, delivery, Web Push, and Telegram."""

import logging
from typing import Any

from celery import shared_task
from django.contrib.auth import get_user_model

from apps.notifications.services import evaluate_alerts
from apps.notifications.telegram import send_telegram_alert
from apps.notifications.webpush import PushNotificationService

logger = logging.getLogger(__name__)
User = get_user_model()


@shared_task(name="apps.notifications.tasks.evaluate_alerts_task")
def evaluate_alerts_task() -> dict[str, int]:
    """Celery task to evaluate all active user alerts against latest market prices."""
    logger.info("Starting evaluate_alerts_task...")
    result = evaluate_alerts()
    logger.info("Finished evaluate_alerts_task: %s", result)
    return result


@shared_task(name="apps.notifications.tasks.send_push_notification_task")
def send_push_notification_task(
    user_id: int,
    title: str,
    body: str,
    icon: str = "/icon-192x192.png",
    badge: str = "/icon-192x192.png",
    data: dict[str, Any] | None = None,
    tag: str | None = None,
) -> dict[str, int]:
    """Celery task to dispatch Web Push notifications asynchronously without blocking caller."""
    try:
        user = User.objects.get(pk=user_id)
    except User.DoesNotExist:
        logger.warning("User %s not found for push notification task.", user_id)
        return {"sent": 0, "failed": 0, "deactivated": 0}

    return PushNotificationService.send_push_to_user(
        user=user,
        title=title,
        body=body,
        icon=icon,
        badge=badge,
        data=data,
        tag=tag,
    )


@shared_task(name="apps.notifications.tasks.send_telegram_notification_task")
def send_telegram_notification_task(
    user_id: int,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> int:
    """Celery task to dispatch Telegram alert notifications asynchronously."""
    try:
        user = User.objects.get(pk=user_id)
    except User.DoesNotExist:
        logger.warning("User %s not found for Telegram notification task.", user_id)
        return 0

    return send_telegram_alert(
        user=user,
        title=title,
        body=body,
        data=data,
    )


@shared_task(name="apps.notifications.tasks.send_daily_rebound_digest_task")
def send_daily_rebound_digest_task() -> dict[str, int]:
    """Send daily top Rebound Radar dip-buy candidates to all active Telegram subscribers."""
    import html as html_lib

    from apps.notifications.models import TelegramSubscription
    from apps.notifications.telegram import send_telegram_raw_message
    from apps.technical_analysis.views_rebound import compute_rebound_radar

    subs = list(TelegramSubscription.objects.filter(is_active=True))
    if not subs:
        return {"subscribers": 0, "sent": 0}

    radar = compute_rebound_radar(stage_filter="rebounding", min_score=58, min_volume=1000, limit=5)
    picks = radar["results"]
    if len(picks) < 3:
        radar = compute_rebound_radar(stage_filter="all", min_score=55, min_volume=1000, limit=5)
        picks = radar["results"]

    if not picks:
        return {"subscribers": len(subs), "sent": 0}

    lines = [
        "📈 <b>NEPSE REBOUND RADAR — Daily Digest</b>",
        f"<i>As of {html_lib.escape(str(radar.get('price_date') or radar.get('as_of_date') or ''))}</i>",
        "",
    ]
    for idx, p in enumerate(picks, start=1):
        sym = html_lib.escape(str(p["symbol"]))
        rsi_str = f"{p['rsi_14']:.1f}" if p.get("rsi_14") is not None else "—"
        sigs = html_lib.escape(", ".join(p.get("signals", [])[:2]))
        lines.append(
            f"{idx}. <b><code>{sym}</code></b> · Score <b>{int(round(p['rebound_score']))}</b>\n"
            f"   LTP Rs. {p['ltp']:.2f} | RSI {rsi_str} | -{p['drawdown_from_high_pct']:.0f}% from 52W High\n"
            f"   Support Rs. {p['support_zone_low']:.0f} → Target Rs. {p['bounce_target']:.0f} (+{p['upside_to_target_pct']}%)\n"
            f"   <i>{sigs}</i>"
        )

    lines.append("")
    lines.append("🔎 Open <b>Rebound Radar</b> on NEPSE Platform for full scanner &amp; 1-click bracket alerts.")
    msg = "\n".join(lines)

    sent = 0
    for sub in subs:
        if send_telegram_raw_message(sub.chat_id, msg):
            sent += 1

    logger.info("Daily Rebound Radar digest sent to %d/%d Telegram subscribers.", sent, len(subs))
    return {"subscribers": len(subs), "sent": sent}
