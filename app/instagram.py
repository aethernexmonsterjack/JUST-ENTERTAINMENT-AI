import logging

import httpx

from app.config import settings
from app.meta_api import MetaAPIError, graph_base

logger = logging.getLogger(__name__)


def _messages_url() -> str:
    try:
        return f"{graph_base()}/{settings.instagram_account_id}/messages"
    except MetaAPIError:
        logger.error("Instagram messaging disabled: unsupported Meta Graph API host")
        return ""



async def send_text(recipient: str, text: str) -> bool:
    if not (settings.meta_page_access_token or settings.meta_access_token) or not settings.instagram_account_id:
        return False

    url = _messages_url()
    if not url:
        return False
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=8)) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {settings.meta_page_access_token or settings.meta_access_token}"},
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
    except (httpx.HTTPError, MetaAPIError) as exc:
        logger.warning("Instagram send request failed: %s", exc.__class__.__name__)
        return False


async def send_attachment(recipient: str, media_type: str, media_url: str) -> bool:
    """Send a publicly hosted image, video or audio attachment through Instagram Messaging."""
    if media_type not in {"image", "video", "audio"}:
        return False
    if not (settings.meta_page_access_token or settings.meta_access_token) or not settings.instagram_account_id:
        return False
    url = (
        f"https://{settings.meta_api_host}/{settings.meta_graph_version}/"
        f"{settings.instagram_account_id}/messages"
    )
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=8)) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {settings.meta_page_access_token or settings.meta_access_token}"},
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


async def send_reaction(recipient: str, message_id: str, emoji: str | None = None) -> bool:
    """React to or remove a reaction from a specific Instagram DM message."""
    if not (settings.meta_page_access_token or settings.meta_access_token) or not settings.instagram_account_id or not recipient or not message_id:
        return False
    url = _messages_url()
    if not url:
        return False
    payload = {"message_id": message_id}
    body = {"recipient": {"id": recipient}, "sender_action": "react" if emoji else "unreact", "payload": payload}
    if emoji:
        payload["reaction"] = emoji
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=8)) as client:
            response = await client.post(url, headers={"Authorization": f"Bearer {settings.meta_page_access_token or settings.meta_access_token}"}, json=body)
            if not response.is_success:
                logger.warning("Instagram reaction failed: status=%s body=%s", response.status_code, response.text[:500])
                return False
            return True
    except httpx.HTTPError as exc:
        logger.warning("Instagram reaction request failed: %s", exc.__class__.__name__)
        return False


async def send_typing_action(recipient: str, action: str = "typing_on") -> bool:
    """Best-effort Instagram typing indicator sender."""
    if action not in {"typing_on", "typing_off"} or not (settings.meta_page_access_token or settings.meta_access_token) or not settings.instagram_account_id:
        return False
    url = f"https://{settings.meta_api_host}/{settings.meta_graph_version}/{settings.instagram_account_id}/messages"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=5)) as client:
            response = await client.post(url, headers={"Authorization": f"Bearer {settings.meta_page_access_token or settings.meta_access_token}"}, json={"recipient": {"id": recipient}, "sender_action": action})
            if not response.is_success:
                logger.info("Instagram typing action unavailable: status=%s", response.status_code)
                return False
            return True
    except httpx.HTTPError as exc:
        logger.info("Instagram typing action unavailable: %s", exc.__class__.__name__)
        return False
