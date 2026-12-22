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


async def graph_request(method: str, path: str, *, params=None, data=None):
    if not settings.meta_access_token:
        raise MetaAPIError("META_ACCESS_TOKEN is not configured")
    url = graph_base() + "/" + path.lstrip("/")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(45, connect=10)) as client:
            response = await client.request(
                method,
                url,
                headers={"Authorization": f"Bearer {settings.meta_access_token}"},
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


async def publish_image_or_reel(media_type: str, media_url: str, caption: str):
    kind = media_type.upper()
    if kind not in {"IMAGE", "REELS"}:
        raise MetaAPIError("Supported publishing types are IMAGE and REELS")
    if not is_public_https_url(media_url):
        raise MetaAPIError("Media URL must be a public HTTPS URL")
    if not settings.instagram_account_id:
        raise MetaAPIError("INSTAGRAM_ACCOUNT_ID is not configured")

    payload = {"caption": caption[:2200]}
    if kind == "IMAGE":
        payload["image_url"] = media_url
    else:
        payload.update({"media_type": "REELS", "video_url": media_url, "share_to_feed": True})

    container = await graph_request("POST", f"{settings.instagram_account_id}/media", data=payload)
    container_id = container.get("id")
    if not container_id:
        raise MetaAPIError("Meta did not return a media container ID")

    # Meta processes video containers asynchronously. Poll at a restrained interval.
    ready = False
    for _ in range(10):
        await asyncio.sleep(15)
        status = await graph_request("GET", str(container_id), params={"fields": "status_code"})
        state = str(status.get("status_code", "")).upper()
        if state == "FINISHED":
            ready = True
            break
        if state in {"ERROR", "EXPIRED"}:
            raise MetaAPIError(f"Meta media processing ended with status {state}")
    if not ready:
        raise MetaAPIError("Media is still processing at Meta. Try scheduling it again later.")

    result = await graph_request(
        "POST",
        f"{settings.instagram_account_id}/media_publish",
        data={"creation_id": container_id},
    )
    media_id = result.get("id")
    if not media_id:
        raise MetaAPIError("Meta did not return a published media ID")

    details = await graph_request(
        "GET", str(media_id), params={"fields": "id,permalink,media_type,timestamp"}
    )
    return {
        "container_id": str(container_id),
        "media_id": str(media_id),
        "permalink": details.get("permalink", ""),
        "media_type": details.get("media_type", kind),
        "timestamp": details.get("timestamp", ""),
        "config_issue": result.get("config_issue", ""),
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
