import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select, update

from app.db import SessionLocal
from app.meta_api import MetaAPIError, publish_image_or_reel
from app.models import ScheduledPost

logger = logging.getLogger(__name__)


def utc_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def process_due_posts():
    with SessionLocal() as db:
        candidates = db.scalars(
            select(ScheduledPost)
            .where(
                ScheduledPost.status == "scheduled",
                ScheduledPost.scheduled_for <= utc_naive(),
            )
            .order_by(ScheduledPost.scheduled_for.asc())
            .limit(3)
        ).all()
        ids = [item.id for item in candidates]

    for post_id in ids:
        with SessionLocal() as db:
            now = utc_naive()
            result = db.execute(
                update(ScheduledPost)
                .where(ScheduledPost.id == post_id, ScheduledPost.status == "scheduled")
                .values(status="processing", updated_at=now)
            )
            db.commit()
            if result.rowcount != 1:
                continue
            post = db.get(ScheduledPost, post_id)
            media_type, media_url, caption = post.media_type, post.media_url, post.caption

        try:
            published = await publish_image_or_reel(media_type, media_url, caption)
            with SessionLocal() as db:
                post = db.get(ScheduledPost, post_id)
                if post:
                    post.status = "published"
                    post.container_id = published["container_id"]
                    post.published_media_id = published["media_id"]
                    post.permalink = published["permalink"]
                    post.error = published.get("config_issue", "")
                    post.updated_at = utc_naive()
                    db.commit()
        except Exception as exc:
            logger.warning("Scheduled post %s failed: %s", post_id, exc.__class__.__name__)
            with SessionLocal() as db:
                post = db.get(ScheduledPost, post_id)
                if post:
                    post.status = "failed"
                    post.error = str(exc)[:1000]
                    post.updated_at = utc_naive()
                    db.commit()


async def scheduler_loop():
    while True:
        try:
            await process_due_posts()
        except Exception:
            logger.exception("Publishing scheduler tick failed")
        await asyncio.sleep(15)
