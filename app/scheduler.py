import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select, update

from app.db import SessionLocal
from app.meta_api import publish_image_or_reel
from app.models import ScheduledPost

logger = logging.getLogger(__name__)

MAX_PUBLISH_ATTEMPTS = 5
PUBLISH_LEASE_SECONDS = 3600


def utc_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def recover_expired_processing_posts(now: datetime | None = None) -> int:
    """Move expired/legacy processing rows to failed for owner review, never blind republish."""
    instant = now or utc_naive()
    stale_lease = or_(
        and_(
            ScheduledPost.locked_until.is_not(None),
            ScheduledPost.locked_until <= instant,
        ),
        and_(
            ScheduledPost.locked_until.is_(None),
            ScheduledPost.updated_at <= instant - timedelta(hours=1),
        ),
    )
    with SessionLocal() as db:
        result = db.execute(
            update(ScheduledPost)
            .where(
                ScheduledPost.status == "processing",
                stale_lease,
            )
            .values(
                status="failed",
                locked_until=None,
                next_attempt_at=None,
                error=(
                    "Publishing worker lease expired before local completion. "
                    "Check the Instagram account for this post before using Retry; "
                    "Meta may have accepted the publish before the process stopped."
                ),
                updated_at=instant,
            )
        )
        db.commit()
        return int(result.rowcount or 0)


async def process_scheduled_post(post_id: int) -> bool:
    """Atomically claim one due post, then publish with bounded retry/backoff."""
    now = utc_naive()
    lease_until = now + timedelta(seconds=PUBLISH_LEASE_SECONDS)
    due_condition = and_(
        ScheduledPost.status == "scheduled",
        ScheduledPost.scheduled_for <= now,
        or_(
            ScheduledPost.next_attempt_at.is_(None),
            ScheduledPost.next_attempt_at <= now,
        ),
    )
    with SessionLocal() as db:
        claim = db.execute(
            update(ScheduledPost)
            .where(ScheduledPost.id == post_id, due_condition)
            .values(
                status="processing",
                attempts=ScheduledPost.attempts + 1,
                locked_until=lease_until,
                updated_at=now,
            )
        )
        if claim.rowcount != 1:
            db.rollback()
            return False
        post = db.get(ScheduledPost, post_id)
        attempts = int(post.attempts or 1)
        media_type, media_url, caption = post.media_type, post.media_url, post.caption
        db.commit()

    try:
        published = await publish_image_or_reel(media_type, media_url, caption)
    except Exception as exc:
        retry_at = utc_naive() + timedelta(
            seconds=min(3600, 30 * (2 ** max(0, attempts - 1)))
        )
        terminal = attempts >= MAX_PUBLISH_ATTEMPTS
        with SessionLocal() as db:
            db.execute(
                update(ScheduledPost)
                .where(
                    ScheduledPost.id == post_id,
                    ScheduledPost.status == "processing",
                    ScheduledPost.locked_until == lease_until,
                )
                .values(
                    status="failed" if terminal else "scheduled",
                    next_attempt_at=None if terminal else retry_at,
                    locked_until=None,
                    error=(exc.__class__.__name__ + ": " + str(exc))[:1000],
                    updated_at=utc_naive(),
                )
            )
            db.commit()
        logger.warning(
            "Scheduled post %s failed on attempt %s/%s: %s",
            post_id, attempts, MAX_PUBLISH_ATTEMPTS, exc.__class__.__name__,
        )
        return True

    with SessionLocal() as db:
        result = db.execute(
            update(ScheduledPost)
            .where(
                ScheduledPost.id == post_id,
                ScheduledPost.status == "processing",
                ScheduledPost.locked_until == lease_until,
            )
            .values(
                status="published",
                container_id=str(published.get("container_id") or ""),
                published_media_id=str(published.get("media_id") or ""),
                permalink=str(published.get("permalink") or ""),
                error=str(published.get("config_issue") or "")[:1000],
                next_attempt_at=None,
                locked_until=None,
                updated_at=utc_naive(),
            )
        )
        db.commit()
        if result.rowcount != 1:
            logger.error("Scheduled post %s publish result could not be committed after its lease changed", post_id)
    return True


async def process_due_posts(limit: int = 3):
    now = utc_naive()
    recover_expired_processing_posts(now)
    with SessionLocal() as db:
        candidates = db.scalars(
            select(ScheduledPost.id)
            .where(
                ScheduledPost.status == "scheduled",
                ScheduledPost.scheduled_for <= now,
                or_(
                    ScheduledPost.next_attempt_at.is_(None),
                    ScheduledPost.next_attempt_at <= now,
                ),
            )
            .order_by(ScheduledPost.scheduled_for.asc())
            .limit(min(max(int(limit), 1), 20))
        ).all()
    for post_id in candidates:
        await process_scheduled_post(int(post_id))


async def scheduler_loop():
    while True:
        try:
            await process_due_posts()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Publishing scheduler tick failed")
        await asyncio.sleep(15)
