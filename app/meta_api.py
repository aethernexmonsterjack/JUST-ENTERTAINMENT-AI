import asyncio
import ipaddress
from urllib.parse import urlparse

import httpx

from app.config import settings


ALLOWED_GRAPH_HOSTS = {"graph.facebook.com", "graph.instagram.com"}
ACCOUNT_METRICS = {
    "reach", "follower_count", "profile_views", "website_clicks",
    "accounts_engaged", "total_interactions", "likes", "comments",
    "shares", "saves", "replies", "views", "follows_and_unfollows",
    "profile_links_taps", "active_follower_count",
}


class MetaAPIError(RuntimeError):
    pass


def graph_base():
    host = settings.meta_api_host.strip().lower()
    if host not in ALLOWED_GRAPH_HOSTS:
        raise MetaAPIError("META_API_HOST must be graph.facebook.com or graph.instagram.com")
    return f"https://{host}/{settings.meta_graph_version}"


def is_public_https_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower().rstrip(".")
        if (
            parsed.scheme != "https"
            or not host
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
            or host in {"localhost", "localhost.localdomain"}
            or host.endswith((".local", ".internal", ".localhost", ".test"))
        ):
            return False
        try:
            address = ipaddress.ip_address(host)
            return address.is_global
        except ValueError:
            return "." in host
    except ValueError:
        return False


def operational_meta_token() -> str:
    """Prefer the linked Facebook Page token; keep META_ACCESS_TOKEN as legacy fallback."""
    return (settings.meta_page_access_token or settings.meta_access_token or "").strip()


async def graph_request(method: str, path: str, *, params=None, data=None):
    token = operational_meta_token()
    if not token:
        raise MetaAPIError("META_PAGE_ACCESS_TOKEN (or legacy META_ACCESS_TOKEN) is not configured")
    url = graph_base() + "/" + path.lstrip("/")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(45, connect=10)) as client:
            response = await client.request(
                method,
                url,
                headers={"Authorization": f"Bearer {token}"},
                params=params,
                data=data if data is not None else None,
            )
            try:
                payload = response.json() if response.content else {}
            except ValueError as exc:
                raise MetaAPIError(f"Meta returned a non-JSON response (HTTP {response.status_code})") from exc
            if not isinstance(payload, dict):
                raise MetaAPIError("Meta returned an unexpected response format")
            if not response.is_success:
                error = payload.get("error") or {}
                message = error.get("message") if isinstance(error, dict) else str(error)
                message = message or f"Meta returned HTTP {response.status_code}"
                raise MetaAPIError(str(message)[:500])
            if payload.get("error"):
                raise MetaAPIError(str(payload["error"].get("message", "Meta API error"))[:500])
            return payload
    except httpx.HTTPError as exc:
        raise MetaAPIError(f"Meta request failed: {exc.__class__.__name__}") from exc


async def get_publishing_quota():
    if not settings.instagram_account_id:
        raise MetaAPIError("INSTAGRAM_ACCOUNT_ID is not configured")
    result = await graph_request(
        "GET",
        f"{settings.instagram_account_id}/content_publishing_limit",
        params={"fields": "quota_usage,config"},
    )
    rows = result.get("data") or []
    if not rows:
        raise MetaAPIError("Meta did not return publishing quota information")
    row = rows[0]
    usage = int(row.get("quota_usage", 0))
    config = row.get("config") or {}
    total = int(config.get("quota_total", 0))
    duration = int(config.get("quota_duration", 86400))
    if total < 1:
        raise MetaAPIError("Meta did not return the publishing quota limit")
    return {"used": usage, "limit": total, "remaining": max(0, total - usage), "window_seconds": duration}


async def _wait_for_container(container_id: str, label: str):
    for attempt in range(10):
        if attempt:
            await asyncio.sleep(15)
        status = await graph_request(
            "GET", str(container_id), params={"fields": "status_code"}
        )
        state = str(status.get("status_code", "")).upper()
        if state == "FINISHED":
            return
        if state in {"ERROR", "EXPIRED"}:
            raise MetaAPIError(f"{label} processing ended with status {state}")
    raise MetaAPIError(f"{label} is still processing at Meta. Try again later.")


def parse_carousel_items(media_url: str):
    import json

    try:
        items = json.loads(media_url)
    except (TypeError, ValueError) as exc:
        raise MetaAPIError("Carousel media list is invalid") from exc
    if not isinstance(items, list) or not 2 <= len(items) <= 10:
        raise MetaAPIError("Carousel must contain between 2 and 10 images/videos")
    normalized = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise MetaAPIError(f"Carousel item {index} format is invalid")
        item_type = str(item.get("media_type", "IMAGE")).upper()
        item_url = str(item.get("media_url", ""))
        if item_type not in {"IMAGE", "VIDEO"} or not is_public_https_url(item_url):
            raise MetaAPIError(f"Carousel item {index} must be an IMAGE or VIDEO with a public HTTPS URL")
        normalized.append({"media_type": item_type, "media_url": item_url})
    return normalized


async def publish_image_or_reel(media_type: str, media_url: str, caption: str):
    kind = media_type.upper()
    supported = {"IMAGE", "REELS", "CAROUSEL", "STORY_IMAGE", "STORY_VIDEO"}
    if kind not in supported:
        raise MetaAPIError("Unsupported publishing type")
    if not settings.instagram_account_id:
        raise MetaAPIError("INSTAGRAM_ACCOUNT_ID is not configured")

    items = parse_carousel_items(media_url) if kind == "CAROUSEL" else None
    if kind != "CAROUSEL" and not is_public_https_url(media_url):
        raise MetaAPIError("Media URL must be a public HTTPS URL")

    quota = await get_publishing_quota()
    if quota["remaining"] < 1:
        raise MetaAPIError(
            f"Meta publishing quota reached ({quota['used']}/{quota['limit']} "
            f"within {quota['window_seconds']} seconds). Wait for the rolling quota to reset."
        )

    caption = caption[:2200]
    if kind == "CAROUSEL":
        child_ids = []
        for index, item in enumerate(items, start=1):
            item_type = item["media_type"]
            item_url = item["media_url"]
            child_payload = {"is_carousel_item": "true"}
            if item_type == "IMAGE":
                child_payload["image_url"] = item_url
            else:
                child_payload.update({"media_type": "VIDEO", "video_url": item_url})
            child = await graph_request(
                "POST", f"{settings.instagram_account_id}/media", data=child_payload
            )
            child_id = child.get("id")
            if not child_id:
                raise MetaAPIError(f"Meta did not create carousel item {index}")
            await _wait_for_container(str(child_id), f"Carousel item {index}")
            child_ids.append(str(child_id))
        container = await graph_request(
            "POST",
            f"{settings.instagram_account_id}/media",
            data={
                "media_type": "CAROUSEL",
                "children": ",".join(child_ids),
                "caption": caption,
            },
        )
    else:
        payload = {}
        if kind == "IMAGE":
            payload.update({"image_url": media_url, "caption": caption})
        elif kind == "REELS":
            payload.update({
                "media_type": "REELS",
                "video_url": media_url,
                "caption": caption,
                "share_to_feed": "true",
            })
        elif kind == "STORY_IMAGE":
            payload.update({"media_type": "STORIES", "image_url": media_url})
        elif kind == "STORY_VIDEO":
            payload.update({"media_type": "STORIES", "video_url": media_url})
        container = await graph_request(
            "POST", f"{settings.instagram_account_id}/media", data=payload
        )

    container_id = container.get("id")
    if not container_id:
        raise MetaAPIError("Meta did not return a media container ID")
    await _wait_for_container(str(container_id), kind)

    result = await graph_request(
        "POST",
        f"{settings.instagram_account_id}/media_publish",
        data={"creation_id": container_id},
    )
    media_id = result.get("id")
    if not media_id:
        raise MetaAPIError("Meta did not return a published media ID")

    details = await graph_request(
        "GET", str(media_id), params={"fields": "id,permalink,media_type,media_product_type,timestamp"}
    )
    return {
        "container_id": str(container_id),
        "media_id": str(media_id),
        "permalink": details.get("permalink", ""),
        "media_type": details.get("media_product_type") or details.get("media_type", kind),
        "timestamp": details.get("timestamp", ""),
        "config_issue": result.get("config_issue", ""),
        "quota_before_publish": quota,
    }


async def get_account_insights(metrics: list[str], period: str = "day"):
    selected = list(dict.fromkeys(metric for metric in metrics if metric in ACCOUNT_METRICS))
    if not selected:
        raise MetaAPIError("No supported insight metrics were requested")
    if period not in {"day", "week", "days_28", "month", "lifetime", "total_over_range"}:
        raise MetaAPIError("Invalid insights period")
    return await graph_request(
        "GET",
        f"{settings.instagram_account_id}/insights",
        params={"metric": ",".join(selected), "period": period},
    )


async def list_recent_media(limit: int = 20):
    return await graph_request(
        "GET",
        f"{settings.instagram_account_id}/media",
        params={
            "fields": "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count",
            "limit": min(max(limit, 1), 50),
        },
    )


async def list_recent_stories(limit: int = 20):
    return await graph_request(
        "GET",
        f"{settings.instagram_account_id}/stories",
        params={
            "fields": "id,caption,media_type,media_product_type,permalink,timestamp,thumbnail_url,media_url",
            "limit": min(max(limit, 1), 50),
        },
    )


MEDIA_METRICS = {
    "reach", "views", "likes", "comments", "saved", "shares", "total_interactions",
    "follows", "profile_visits", "profile_activity", "ig_reels_avg_watch_time",
    "ig_reels_video_view_total_time", "reels_skip_rate", "reposts",
    "crossposted_views", "facebook_views", "navigation", "replies", "link_clicks",
}


async def get_media_insights(media_id: str, metrics: list[str]):
    selected = list(dict.fromkeys(metric for metric in metrics if metric in MEDIA_METRICS))
    if not selected:
        raise MetaAPIError("No supported media insight metrics were requested")
    return await graph_request(
        "GET", f"{media_id}/insights", params={"metric": ",".join(selected)}
    )


async def list_media_comments(media_id: str, limit: int = 50):
    return await graph_request(
        "GET",
        f"{media_id}/comments",
        params={"fields": "id,text,username,timestamp,from", "limit": min(max(limit, 1), 100)},
    )


async def reply_to_comment(comment_id: str, message: str):
    if not message.strip():
        raise MetaAPIError("Reply message is required")
    return await graph_request(
        "POST",
        f"{comment_id}/replies",
        data={"message": message.strip()[:1000]},
    )
