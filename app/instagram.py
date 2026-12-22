import logging

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


async def send_text(recipient: str, text: str) -> bool:
    if not settings.meta_access_token or not settings.instagram_account_id:
        return False

    url = (
        f"https://{settings.meta_api_host}/{settings.meta_graph_version}/"
        f"{settings.instagram_account_id}/messages"
    )
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=8)) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {settings.meta_access_token}"},
                json={
                    "recipient": {"id": recipient},
                    "message": {"text": text[:1000]},
                    "messaging_type": "RESPONSE",
                },
            )
            if not response.is_success:
                logger.warning("Instagram send failed: status=%s body=%s", response.status_code, response.text[:500])
                return False
            return True
    except httpx.HTTPError as exc:
        logger.warning("Instagram send request failed: %s", exc.__class__.__name__)
        return False


async def send_attachment(recipient: str, media_type: str, media_url: str) -> bool:
    """Send a publicly hosted image, video or audio attachment through Instagram Messaging."""
    if media_type not in {"image", "video", "audio"}:
        return False
    if not settings.meta_access_token or not settings.instagram_account_id:
        return False
    url = (
        f"https://{settings.meta_api_host}/{settings.meta_graph_version}/"
        f"{settings.instagram_account_id}/messages"
    )
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=8)) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {settings.meta_access_token}"},
                json={
                    "recipient": {"id": recipient},
                    "message": {
                        "attachment": {
                            "type": media_type,
                            "payload": {"url": media_url, "is_reusable": True},
                        }
                    },
                    "messaging_type": "RESPONSE",
                },
            )
            if not response.is_success:
                logger.warning("Instagram attachment send failed: status=%s body=%s", response.status_code, response.text[:500])
                return False
            return True
    except httpx.HTTPError as exc:
        logger.warning("Instagram attachment request failed: %s", exc.__class__.__name__)
        return False
