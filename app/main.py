import asyncio
import base64
from contextlib import asynccontextmanager
import hashlib
import hmac
import json
import logging
import random
import secrets
import re
import time
import uuid
import mimetypes
import httpx
from datetime import datetime, timedelta, timezone
from html import escape as html_escape
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field
from typing import Literal
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai import answer
from app.ai_diagnostics import verify_ai_chat_access, verify_ai_image_generation_access, verify_ai_vision_and_transcription_access, verify_ai_image_edit_access
from app.config import settings
from app.db import engine, get_db
from app.entertainment import reply as fun_reply
from app.instagram import send_attachment, send_reaction, send_text, send_typing_action
from app.media import cleanup_voice_uploads, download_media, inspect_image, inspect_video, normalize_voice_audio, safe_media_url, transcribe_audio, voice_extension_for_mime
from app.meta_api import (
    MetaAPIError,
    operational_meta_token,
    get_account_insights,
    get_media_insights,
    get_publishing_quota,
    is_public_https_url,
    list_media_comments,
    list_recent_media,
    list_recent_stories,
    publish_image_or_reel,
    reply_to_comment,
)
from app.scheduler import scheduler_loop
from app.meta_diagnostics import diagnose_meta_configuration
from app.models import (
    AdminUser,
    BillingSubscription,
    AuditEvent,
    Contact,
    DataDeletionRequest,
    FAQEntry,
    MediaAsset,
    Message,
    ProcessedWebhookEvent,
    InstagramWebhookJob,
    QuickReply,
    Setting,
    ScheduledPost,
    SafepayWebhookEvent,
)

from app.migrations import run_migrations

logger = logging.getLogger(__name__)


async def media_cleanup_loop():
    while True:
        try:
            result = await asyncio.to_thread(
                cleanup_voice_uploads, VOICE_UPLOAD_DIR, settings.media_retention_days
            )
            if result["deleted_files"]:
                logger.info(
                    "Voice retention cleanup removed %s files (%s bytes)",
                    result["deleted_files"], result["deleted_bytes"],
                )
        except Exception:
            logger.exception("Voice retention cleanup failed")
        await asyncio.sleep(86400)


@asynccontextmanager
async def lifespan(application: FastAPI):
    security_issues = production_security_issues()
    if security_issues:
        # /health is a liveness probe, not a substitute for refusing unsafe production
        # credentials. Do not start a public admin service with forgeable sessions or
        # a guessable bootstrap owner password.
        raise RuntimeError("Unsafe production configuration: " + " ".join(security_issues))
    scheduler_task = asyncio.create_task(scheduler_loop())
    cleanup_task = asyncio.create_task(media_cleanup_loop())
    webhook_task = asyncio.create_task(instagram_webhook_queue_loop())
    safepay_task = asyncio.create_task(safepay_webhook_queue_loop())
    application.state.post_scheduler_task = scheduler_task
    application.state.media_cleanup_task = cleanup_task
    application.state.instagram_webhook_task = webhook_task
    application.state.safepay_webhook_task = safepay_task
    try:
        yield
    finally:
        for task in (scheduler_task, cleanup_task, webhook_task, safepay_task):
            task.cancel()
        for task in (scheduler_task, cleanup_task):
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title=settings.app_name, version="2.0.0", lifespan=lifespan)


@app.middleware("http")
async def apply_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
    response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    path = request.url.path
    if path == "/admin" or path == "/login" or path.startswith("/api/") or path == "/deletion-status":
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    if request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


run_migrations(engine)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
VOICE_UPLOAD_DIR = Path(settings.media_upload_dir)
VOICE_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
VOICE_UPLOAD_MAX_BYTES = 20 * 1024 * 1024

signer = URLSafeTimedSerializer(settings.secret_key, salt="je-admin-session")
LOGIN_WINDOW_SECONDS = 300
LOGIN_MAX_ATTEMPTS = 5
_login_attempts: dict[str, list[float]] = {}


class AdminUserCreatePayload(BaseModel):
    username: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=128)
    role: Literal["admin", "operator", "viewer"] = "operator"


class AdminUserUpdatePayload(BaseModel):
    role: Literal["admin", "operator", "viewer"] | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=128)


class AdminPasswordChangePayload(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class BillableDiagnosticPayload(BaseModel):
    confirm_cost: bool = False


class SafepayCheckoutPayload(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class ImageGenerationPayload(BaseModel):
    prompt: str = Field(min_length=4, max_length=2000)
    size: Literal["auto", "1024x1024", "1536x1024", "1024x1536"] = "1024x1024"
    quality: Literal["auto", "low", "medium", "high", "xhigh", "max"] = "high"
    output_format: Literal["png", "jpeg", "webp"] = "png"
    count: int = Field(default=1, ge=1, le=4)


class ControlPayload(BaseModel):
    bot_enabled: bool | None = None
    human_takeover: bool | None = None


class ChatStylePayload(BaseModel):
    style: Literal["long_flirty", "dark_flirty", "dark_rage", "mature_chat", "dark_mode", "villain_mode", "gojo_vibe", "sukuna_vibe", "denji_vibe", "sebastian_vibe", "dazai_vibe", "nanami_vibe", "kaneki_vibe", "roast", "sigma_aura", "mixed", "friendly"]


class MessagePayload(BaseModel):
    message: str = Field(min_length=1, max_length=1500)


class ReactionPayload(BaseModel):
    emoji: str | None = Field(default=None, max_length=32)


class MessageFlagsPayload(BaseModel):
    model_config = {"extra": "forbid"}
    pinned: bool | None = None
    saved: bool | None = None


class ForwardPayload(BaseModel):
    recipient_id: str = Field(min_length=1, max_length=160)
    note: str = Field(default="", max_length=500)


class TypingPayload(BaseModel):
    action: Literal["typing_on", "typing_off"]


class AttachmentPayload(BaseModel):
    media_type: Literal["image", "video", "audio"]
    media_url: str = Field(min_length=12, max_length=2000)


class BulkMessageFlagsPayload(BaseModel):
    model_config = {"extra": "forbid"}
    message_ids: list[int] = Field(min_length=1, max_length=100)
    pinned: bool | None = None
    saved: bool | None = None


class BulkContactActionPayload(BaseModel):
    user_ids: list[str] = Field(min_length=1, max_length=100)
    action: Literal["bot_on", "bot_off", "reactions_on", "reactions_off", "delay_on", "delay_off", "block", "unblock", "opt_out", "allow_messages", "add_tag", "remove_tag", "priority_low", "priority_normal", "priority_high", "priority_urgent", "snooze_24h", "unsnooze", "mark_read", "mark_unread"]
    tag: str | None = Field(default=None, min_length=1, max_length=40)


class ContactPayload(BaseModel):
    display_name: str | None = Field(default=None, max_length=160)
    note: str | None = Field(default=None, max_length=3000)
    tags: str | None = Field(default=None, max_length=500)
    blocked: bool | None = None
    opted_out: bool | None = None
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    snoozed_until: datetime | None = None
    follow_up_at: datetime | None = None
    bot_enabled: bool | None = None
    auto_reactions_enabled: bool | None = None
    delay_enabled: bool | None = None
    delay_min_seconds: int | None = Field(default=None, ge=0, le=120)
    delay_max_seconds: int | None = Field(default=None, ge=0, le=120)
    memory_summary: str | None = Field(default=None, max_length=5000)
    chat_style: Literal["long_flirty", "dark_flirty", "dark_rage", "mature_chat", "dark_mode", "villain_mode", "gojo_vibe", "sukuna_vibe", "denji_vibe", "sebastian_vibe", "dazai_vibe", "nanami_vibe", "kaneki_vibe", "roast", "sigma_aura", "mixed", "friendly"] | Literal["global"] | None = None


class QuickReplyPayload(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=1000)


class FAQPayload(BaseModel):
    keywords: str = Field(min_length=1, max_length=500)
    response: str = Field(min_length=1, max_length=2000)
    enabled: bool = True


class CarouselItemPayload(BaseModel):
    media_type: Literal["IMAGE", "VIDEO"] = "IMAGE"
    media_url: str = Field(min_length=12, max_length=2000)


class CreatorAssistantPayload(BaseModel):
    task: Literal["caption", "hashtags", "reel_script", "story_ideas", "content_calendar"]
    brief: str = Field(min_length=2, max_length=1500)
    tone: Literal["funny", "friendly", "professional", "emotional", "trendy"] = "friendly"


class ScheduledPostPayload(BaseModel):
    media_type: Literal["IMAGE", "REELS", "CAROUSEL", "STORY_IMAGE", "STORY_VIDEO"]
    media_url: str = Field(default="", max_length=2000)
    media_items: list[CarouselItemPayload] = Field(default_factory=list, max_length=10)
    caption: str = Field(default="", max_length=2200)
    scheduled_for: datetime


def production_security_issues():
    """Return only security-critical startup blockers for a public production service."""
    if settings.environment.strip().lower() != "production":
        return []
    issues = []
    if len((settings.secret_key or "").strip()) < 32 or settings.secret_key in (
        "change-me", "replace-with-long-random-secret"
    ):
        issues.append("SECRET_KEY must be a private random value of at least 32 characters.")
    password = settings.admin_password or ""
    if password == "change-this-password" or len(password) < 12:
        issues.append("ADMIN_PASSWORD must be a private password of at least 12 characters.")
    if not (settings.admin_username or "").strip():
        issues.append("ADMIN_USERNAME must not be empty.")
    return issues


def config_issues():
    issues = []
    if settings.environment.lower() == "production":
        if len(settings.secret_key) < 32 or settings.secret_key in ("change-me", "replace-with-long-random-secret"):
            issues.append("Set SECRET_KEY to a random value of at least 32 characters.")
        if settings.admin_password == "change-this-password" or len(settings.admin_password) < 12:
            issues.append("Set ADMIN_PASSWORD to a unique password of at least 12 characters.")
        if not settings.meta_app_secret:
            issues.append("Set META_APP_SECRET before accepting Instagram webhooks.")
        if not operational_meta_token():
            issues.append("Set META_PAGE_ACCESS_TOKEN (recommended) before enabling Instagram messaging.")
        if not settings.meta_app_id:
            issues.append("Set META_APP_ID so the token's owning Meta app can be verified.")
        if not settings.meta_page_id:
            issues.append("Set META_PAGE_ID so the linked Instagram Page and webhook subscription can be checked.")
        if not settings.instagram_account_id:
            issues.append("Set INSTAGRAM_ACCOUNT_ID for the professional Instagram account.")
        if not settings.meta_verify_token or settings.meta_verify_token == "change-this-token":
            issues.append("Set a private META_VERIFY_TOKEN.")
        if settings.meta_api_host != "graph.facebook.com":
            issues.append("META_API_HOST must be graph.facebook.com for this Facebook Login integration.")
    return issues


ADMIN_ROLE_PERMISSIONS = {
    "owner": {"read", "operate", "manage"},
    "admin": {"read", "operate", "manage"},
    "operator": {"read", "operate"},
    "viewer": {"read"},
}


def hash_admin_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    rounds = 310000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
    return "pbkdf2_sha256$" + str(rounds) + "$" + base64.urlsafe_b64encode(salt).decode() + "$" + base64.urlsafe_b64encode(digest).decode()


def verify_admin_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds_text, salt_text, digest_text = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        rounds = int(rounds_text)
        if rounds < 100000 or rounds > 1000000:
            return False
        salt = base64.urlsafe_b64decode(salt_text.encode())
        expected = base64.urlsafe_b64decode(digest_text.encode())
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def session_claims(req: Request):
    try:
        data = signer.loads(req.cookies.get("je_session", ""), max_age=43200)
    except (BadSignature, SignatureExpired, AttributeError):
        return None
    username = str(data.get("u") or "")
    if not username:
        return None
    if username == settings.admin_username and not data.get("admin_id"):
        return {"u": username, "role": "owner", "bootstrap": True}
    admin_id = data.get("admin_id")
    if not isinstance(admin_id, int) or admin_id <= 0:
        return None
    with Session(engine) as db:
        user = db.get(AdminUser, admin_id)
        if not user or not user.is_active or user.username != username:
            return None
        if int(data.get("session_version", 0)) != int(user.session_version or 1):
            return None
        return {"u": user.username, "admin_id": user.id, "role": user.role, "bootstrap": False}


def logged(req: Request) -> bool:
    return session_claims(req) is not None


def admin(req: Request, permission: str = "read"):
    claims = session_claims(req)
    if not claims:
        raise HTTPException(status_code=401, detail="Admin login required")
    if permission not in ADMIN_ROLE_PERMISSIONS.get(claims["role"], set()):
        raise HTTPException(status_code=403, detail="Your admin role cannot perform this action.")
    return claims


def owner_admin(req: Request):
    claims = admin(req, "read")
    if claims["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only an owner can manage admin accounts.")
    return claims


def protect_browser(req: Request):
    origin = req.headers.get("origin")
    if origin:
        parsed = urlsplit(origin)
        request_host = req.headers.get("host", "").lower()
        if parsed.scheme not in ("http", "https") or parsed.netloc.lower() != request_host:
            raise HTTPException(status_code=403, detail="Cross-origin request blocked")
    if req.headers.get("sec-fetch-site", "").lower() == "cross-site":
        raise HTTPException(status_code=403, detail="Cross-site request blocked")


def login_limited(req: Request):
    now = time.monotonic()
    ip = req.client.host if req.client else "unknown"
    recent = [stamp for stamp in _login_attempts.get(ip, []) if now - stamp < LOGIN_WINDOW_SECONDS]
    if recent:
        _login_attempts[ip] = recent
    else:
        _login_attempts.pop(ip, None)

    # Bound the in-process fallback limiter so random source addresses cannot grow
    # this dictionary indefinitely. Multi-instance deployments should additionally
    # enforce edge/shared rate limiting at the reverse proxy or gateway.
    if len(_login_attempts) > 10000:
        for address, stamps in list(_login_attempts.items()):
            fresh = [stamp for stamp in stamps if now - stamp < LOGIN_WINDOW_SECONDS]
            if fresh:
                _login_attempts[address] = fresh
            else:
                _login_attempts.pop(address, None)
        overflow = len(_login_attempts) - 10000
        if overflow > 0:
            oldest = sorted(_login_attempts, key=lambda address: _login_attempts[address][-1])[:overflow]
            for address in oldest:
                _login_attempts.pop(address, None)
    return len(recent) >= LOGIN_MAX_ATTEMPTS


def record_login_failure(req: Request):
    ip = req.client.host if req.client else "unknown"
    _login_attempts.setdefault(ip, []).append(time.monotonic())


def setting(db: Session, key: str, default: str = "") -> str:
    item = db.get(Setting, key)
    return item.value if item else default


def save_setting(db: Session, key: str, value: str):
    item = db.get(Setting, key)
    if item:
        item.value = value
    else:
        db.add(Setting(key=key, value=value))
    db.commit()


def audit(db: Session, action: str, details: str = ""):
    db.add(AuditEvent(action=action[:100], details=details[:2000]))
    db.commit()


def thread_messages(db: Session, user_id: str, limit: int = 50, after_id: int = 0):
    statement = (
        select(Message)
        .where(Message.user_id == user_id, Message.id > after_id)
        .order_by(Message.id.asc())
        .limit(min(max(limit, 1), 100))
    )
    return list(db.scalars(statement).all())


def ai_history(items, memory_summary: str = ""):
    history = []
    if memory_summary.strip():
        history.append({"role": "assistant", "content": "[Persistent conversation memory supplied by the admin/user: " + memory_summary.strip()[:5000] + "]"})
    history.extend(
        {"role": "assistant" if item.direction == "out" else "user", "content": item.text}
        for item in items
    )
    return history


def find_faq(db: Session, text: str):
    normalized = text.casefold()
    entries = db.scalars(
        select(FAQEntry).where(FAQEntry.enabled.is_(True)).order_by(FAQEntry.id.asc())
    ).all()
    for item in entries:
        terms = [term.strip().casefold() for term in item.keywords.split(",") if term.strip()]
        if any(term in normalized for term in terms):
            return item.response
    return None


async def make_reply(db: Session, user_id: str, text: str):
    command = fun_reply(text)
    if command:
        return command
    faq = find_faq(db, text)
    if faq:
        return faq
    # The incoming message has already been persisted. Exclude it here because answer()
    # appends the current user message itself.
    history = thread_messages(db, user_id, limit=80)
    if history and history[-1].direction == "in" and history[-1].text == text:
        history = history[:-1]
    style = setting(db, "chat_style", "long_flirty")
    contact = db.get(Contact, user_id)
    if contact and contact.chat_style != "global":
        style = contact.chat_style
    memory_summary = contact.memory_summary if contact else ""
    return await answer(text, ai_history(history[-60:], memory_summary), style=style) or (
        "😎 Main yahan hoon! /help likho ya apna sawal poochho."
    )


def get_or_create_contact(db: Session, user_id: str):
    contact = db.get(Contact, user_id)
    if not contact:
        contact = Contact(user_id=user_id)
        db.add(contact)
        db.flush()
    return contact


def choose_message_reaction(text: str) -> str | None:
    """Choose reactions only for obvious, low-risk social cues."""
    value = (text or "").casefold().strip()
    if not value or len(value) > 500 or value.startswith(("/", "http://", "https://")):
        return None
    if "?" in value or any(term in value for term in ("help", "problem", "sorry", "sad", "miss you", "angry", "stop", "urgent", "emergency", "death", "passed away")):
        return None
    if any(term in value for term in ("😂", "🤣", "lmao", "lol", "haha", "hahaha", "rofl")):
        return "😂"
    if any(term in value for term in ("thank you", "thanks", "thx", "shukriya", "meherbani")):
        return "❤️"
    if any(term in value for term in ("love you", "i love", "ily", "you are cute", "beautiful", "handsome")):
        return "🥰"
    if any(term in value for term in ("congratulations", "congrats", "happy birthday", "we did it", "so proud")):
        return "🎉"
    if any(term in value for term in ("wow", "omg", "no way", "seriously")):
        return "😮"
    return None

def serialize_message(item: Message):
    return {
        "id": item.id,
        "user": item.user_id,
        "direction": item.direction,
        "text": item.text,
        "time": item.created_at.isoformat() if item.created_at else "",
        "handed_off": item.handed_off,
        "external_id": item.external_id or "",
        "reaction": item.reaction or "",
        "pinned": bool(item.pinned),
        "saved": bool(item.saved),
    }


@app.get("/")
def root():
    return RedirectResponse("/admin")


@app.get("/privacy", response_class=HTMLResponse)
def privacy_policy():
    operator = html_escape(settings.app_operator_name or settings.app_name)
    contact = html_escape(settings.privacy_contact_email)
    contact_html = (
        f'<a href="mailto:{contact}">{contact}</a>'
        if contact else '<strong>Privacy contact is not configured yet.</strong>'
    )
    missing_notice = (
        "" if contact and settings.app_operator_name else
        '<p class="warning">Operator: configure APP_OPERATOR_NAME and PRIVACY_CONTACT_EMAIL before submitting this URL to Meta App Review.</p>'
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Privacy Policy · {operator}</title>
    <style>body{{font:16px/1.65 system-ui,sans-serif;max-width:850px;margin:40px auto;padding:0 20px;color:#222}}h1,h2{{line-height:1.2}}.warning{{padding:12px;background:#fff3cd;border:1px solid #e3c46a;border-radius:8px}}a{{color:#1659a8}}</style></head><body>
    <h1>Privacy Policy</h1><p><strong>Operator:</strong> {operator}<br><strong>Last updated:</strong> {datetime.now(timezone.utc).date().isoformat()}</p>
    {missing_notice}
    <h2>Information processed</h2>
    <p>This service connects an Instagram Professional account to an administrator-operated inbox and creator tools. Depending on features enabled, it processes Instagram-scoped sender identifiers, message text, message timestamps and identifiers, attachment URLs and media analysis, contact display names, tags, priority, opt-out/block settings, follow-up reminders, private administrator notes, saved conversation-memory notes, publishing schedules, generated media records, and security/audit events.</p>
    <h2>How information is used</h2>
    <p>Information is used to receive and respond to Instagram messages, provide the configured automated assistant, manage conversations and reminders, generate or edit administrator-requested content, publish content when an administrator schedules it, maintain security, and troubleshoot the service. Automated responses can be paused and individual contacts can be opted out.</p>
    <h2>Meta and AI service providers</h2>
    <p>Instagram data is received from and sent to Meta through the permissions granted to the connected app and account. When AI features are enabled, message text, conversation context, or administrator-selected media may be sent to the AI provider configured by the operator for processing. Provider terms, retention and billing apply separately. Do not submit passwords, payment-card details, government identifiers, or other unnecessary sensitive information to the assistant.</p>
    <h2>Storage and retention</h2>
    <p>Conversation records, contact settings, reminders and audit history are stored in the operator's configured application database until an administrator deletes them or the database is otherwise removed. Voice uploads are subject to MEDIA_RETENTION_DAYS (default 30 days when automatic cleanup is enabled). Generated images remain in application storage until deleted by an administrator. Exported backups and copies held by the hosting provider may need separate deletion and are not automatically erased by deleting a conversation in the dashboard.</p>
    <h2>Access and security</h2>
    <p>Access to the administration dashboard is restricted by administrator authentication and role permissions. API keys and Meta tokens should be stored in the hosting provider's secret manager and are not displayed in the dashboard. No internet service can guarantee absolute security; the operator must configure HTTPS, restrict access, protect database/storage backups and rotate compromised credentials.</p>
    <h2>Your choices and requests</h2>
    <p>You may ask the operator to stop automated replies, correct relevant contact details, or delete the locally stored conversation data associated with your Instagram account. The operator may request information reasonably needed to verify the request. Deleting local records does not delete copies in Instagram/Meta, third-party AI systems, or backups already exported or retained separately.</p>
    <h2>Contact</h2><p>Privacy requests: {contact_html}</p>
    <p>Data deletion instructions: <a href="/data-deletion">/data-deletion</a></p>
    </body></html>"""


@app.get("/data-deletion", response_class=HTMLResponse)
def data_deletion_instructions():
    operator = html_escape(settings.app_operator_name or settings.app_name)
    contact = html_escape(settings.privacy_contact_email)
    contact_html = (
        f'<a href="mailto:{contact}?subject=Instagram%20data%20deletion%20request">{contact}</a>'
        if contact else '<strong>Data deletion contact is not configured yet.</strong>'
    )
    missing_notice = (
        "" if contact and settings.app_operator_name else
        '<p class="warning">The operator must configure APP_OPERATOR_NAME and PRIVACY_CONTACT_EMAIL before using this URL for App Review.</p>'
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Data Deletion · {operator}</title>
    <style>body{{font:16px/1.65 system-ui,sans-serif;max-width:850px;margin:40px auto;padding:0 20px;color:#222}}.warning{{padding:12px;background:#fff3cd;border:1px solid #e3c46a;border-radius:8px}}a{{color:#1659a8}}</style></head><body>
    <h1>Data Deletion Instructions</h1><p><strong>Operator:</strong> {operator}</p>{missing_notice}
    <p>To request deletion of data held by this service, contact {contact_html} with the subject “Instagram data deletion request”. Include your Instagram username, the account connected to the service, and the approximate date of your interaction. Do not include your password, access token, or other login credentials.</p>
    <p>The operator will verify the request and remove the associated conversation/contact record and linked media-analysis records from the active application database. Deletion from Instagram/Meta itself must be requested through Meta/Instagram. Exported backups and copies held separately must be identified and handled by the operator under the applicable retention process.</p>
    <p>For questions about processing or correction requests, use the same privacy contact.</p>
    </body></html>"""


def parse_meta_signed_request(value: str) -> dict:
    if not value or len(value) > 12000 or "." not in value:
        raise HTTPException(status_code=400, detail="Invalid Meta signed request.")
    if not settings.meta_app_secret:
        raise HTTPException(status_code=503, detail="META_APP_SECRET is not configured.")
    encoded_signature, encoded_payload = value.split(".", 1)
    try:
        def decode_urlsafe(part: str) -> bytes:
            padded = part + ("=" * (-len(part) % 4))
            return base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
        supplied_signature = decode_urlsafe(encoded_signature)
        payload_bytes = decode_urlsafe(encoded_payload)
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (ValueError, UnicodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Malformed Meta signed request.")
    expected_signature = hmac.new(
        settings.meta_app_secret.encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(supplied_signature, expected_signature):
        raise HTTPException(status_code=401, detail="Meta signed request signature is invalid.")
    if not isinstance(payload, dict) or str(payload.get("algorithm", "")).upper() != "HMAC-SHA256":
        raise HTTPException(status_code=400, detail="Unsupported Meta signed request algorithm.")
    user_id = str(payload.get("user_id") or "").strip()
    if not user_id or len(user_id) > 256:
        raise HTTPException(status_code=400, detail="Meta signed request does not contain a valid user ID.")
    try:
        expires = int(payload.get("expires") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Meta signed request expiry is invalid.")
    if expires and expires < int(time.time()):
        raise HTTPException(status_code=401, detail="Meta signed request has expired.")
    return {"user_id": user_id}


@app.post("/webhooks/meta/data-deletion")
async def meta_data_deletion_callback(req: Request, db: Session = Depends(get_db)):
    form = await req.form()
    signed_request = str(form.get("signed_request") or "")
    claims = parse_meta_signed_request(signed_request)

    base_url = settings.public_base_url.strip().rstrip("/") or str(req.base_url).rstrip("/")
    if not is_public_https_url(base_url):
        raise HTTPException(
            status_code=503,
            detail="Set PUBLIC_BASE_URL to the public HTTPS application origin before enabling Meta data deletion callbacks.",
        )

    app_user_hash = hashlib.sha256(claims["user_id"].encode("utf-8")).hexdigest()
    deletion = db.scalar(
        select(DataDeletionRequest)
        .where(DataDeletionRequest.app_user_id_hash == app_user_hash)
        .order_by(DataDeletionRequest.requested_at.desc())
        .limit(1)
    )
    if deletion is None:
        deletion = DataDeletionRequest(
            confirmation_code=secrets.token_hex(16),
            app_user_id_hash=app_user_hash,
            status="processing",
            details="The single-connected-Instagram-account data model requires a conservative purge of all local Meta-derived inbox and creator records.",
        )
        db.add(deletion)
        db.flush()
    else:
        deletion.status = "processing"
        deletion.requested_at = datetime.now(timezone.utc)

    # The app stores Instagram-scoped contact IDs but does not persist the Facebook
    # app-scoped ID that Meta sends here. This deployment supports one linked IG
    # account, so it purges the complete local Meta-derived dataset rather than
    # risk leaving any of that account's platform data behind.
    message_count = int(db.scalar(select(func.count(Message.id))) or 0)
    contact_count = int(db.scalar(select(func.count(Contact.user_id))) or 0)
    media_count = int(db.scalar(select(func.count(MediaAsset.id))) or 0)
    post_count = int(db.scalar(select(func.count(ScheduledPost.id))) or 0)
    db.execute(delete(Message))
    db.execute(delete(Contact))
    db.execute(delete(MediaAsset))
    db.execute(delete(ScheduledPost))
    db.execute(delete(ProcessedWebhookEvent))
    db.execute(delete(InstagramWebhookJob))
    db.execute(delete(AuditEvent))

    # Remove only files created by this app's random 128-bit media-token scheme.
    removed_files = 0
    allowed_extensions = {".aac", ".m4a", ".mp3", ".ogg", ".wav", ".webm", ".png", ".jpg", ".jpeg", ".webp"}
    for path in (VOICE_UPLOAD_DIR.iterdir() if VOICE_UPLOAD_DIR.exists() else []):
        if path.is_symlink() or not path.is_file():
            continue
        if re.fullmatch(r"[0-9a-f]{32}", path.stem) and path.suffix.lower() in allowed_extensions:
            try:
                path.unlink()
                removed_files += 1
            except OSError:
                logger.warning("Could not remove app media file during Meta data deletion")

    deletion.status = "completed"
    deletion.deleted_messages = message_count
    deletion.deleted_contacts = contact_count
    deletion.deleted_media_records = media_count
    deletion.deleted_scheduled_posts = post_count
    deletion.completed_at = datetime.now(timezone.utc)
    deletion.details = (
        "Completed: local messages, contacts, media records, scheduled posts, processed webhook events, "
        f"audit events and {removed_files} app-token media files were removed. Exported backups, Meta/Instagram "
        "copies, provider-side processing records and hosting snapshots are outside this active database purge."
    )
    db.commit()

    status_url = base_url + "/deletion-status?code=" + deletion.confirmation_code
    return {"url": status_url, "confirmation_code": deletion.confirmation_code}


@app.get("/deletion-status", response_class=HTMLResponse)
def meta_deletion_status(code: str, db: Session = Depends(get_db)):
    if not re.fullmatch(r"[0-9a-f]{32}", code or ""):
        raise HTTPException(status_code=404, detail="Deletion request not found.")
    deletion = db.get(DataDeletionRequest, code)
    if not deletion:
        raise HTTPException(status_code=404, detail="Deletion request not found.")
    details = html_escape(deletion.details or "")
    status = html_escape(deletion.status or "unknown")
    completed = html_escape(deletion.completed_at.isoformat() if deletion.completed_at else "Processing")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Data Deletion Status</title>
    <style>body{{font:16px/1.65 system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 20px;color:#222}}.status{{font-weight:700;text-transform:uppercase}}</style></head><body>
    <h1>Data Deletion Request</h1><p class="status">Status: {status}</p><p>Completed at: {completed}</p><p>{details}</p>
    <p>This status refers to records in the active application database only. Copies controlled by Meta/Instagram, third-party providers, exported backups or hosting snapshots require separate handling.</p>
    </body></html>"""


@app.get("/health")
def health():
    # Liveness endpoint deliberately does not expose configuration or secret status.
    return {"status": "ok"}


@app.get("/ready")
def ready():
    issues = config_issues()
    if issues:
        raise HTTPException(status_code=503, detail={"status": "needs_configuration", "issues": issues})
    try:
        with Session(engine) as db:
            db.execute(select(1))
    except Exception:
        logger.exception("Readiness database check failed")
        raise HTTPException(status_code=503, detail="Database unavailable")
    return {"status": "ready"}


@app.get("/login", response_class=HTMLResponse)
def login_page():
    return """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
    <link rel="stylesheet" href="/static/style.css"></head><body class="login">
    <form method="post" action="/login" class="login-card"><h1>JUST ENTERTAINMENT</h1>
    <p class="muted">Private admin access</p><input name="username" autocomplete="username" placeholder="Username" required>
    <input name="password" type="password" autocomplete="current-password" placeholder="Password" required>
    <button>Sign in</button></form></body></html>"""


@app.post("/login")
def login(req: Request, username: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    protect_browser(req)
    if login_limited(req):
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again in five minutes.")
    clean_username = username.strip()
    claims = None
    if clean_username == settings.admin_username and hmac.compare_digest(
        password.encode("utf-8"), settings.admin_password.encode("utf-8")
    ):
        claims = {"u": clean_username, "role": "owner", "bootstrap": True}
    else:
        user = db.scalar(select(AdminUser).where(func.lower(AdminUser.username) == clean_username.lower()))
        if user and user.is_active and verify_admin_password(password, user.password_hash):
            user.last_login_at = datetime.now(timezone.utc)
            db.commit()
            claims = {"u": user.username, "admin_id": user.id, "session_version": int(user.session_version or 1)}
        else:
            record_login_failure(req)
            raise HTTPException(status_code=401, detail="Invalid username or password")
    ip = req.client.host if req.client else "unknown"
    _login_attempts.pop(ip, None)
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie(
        "je_session", signer.dumps(claims), httponly=True,
        secure=settings.environment.lower() == "production",
        samesite="strict", max_age=43200, path="/",
    )
    return response


@app.post("/logout")
def logout(req: Request):
    protect_browser(req)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie("je_session", path="/")
    return response


@app.get("/admin", response_class=HTMLResponse)
def dashboard(req: Request):
    if not logged(req):
        return RedirectResponse("/login")
    return Path("app/static/dashboard.html").read_text(encoding="utf-8")



@app.get("/api/me")
def current_admin_profile(req: Request):
    claims = admin(req)
    return {"username": claims["u"], "role": claims["role"], "is_bootstrap_owner": bool(claims.get("bootstrap"))}


@app.post("/api/me/password")
def change_own_admin_password(
    payload: AdminPasswordChangePayload,
    req: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    claims = admin(req, "read")
    protect_browser(req)
    if claims.get("bootstrap"):
        raise HTTPException(
            status_code=409,
            detail="The environment owner password is managed with ADMIN_PASSWORD in your host secrets.",
        )
    user = db.get(AdminUser, claims["admin_id"])
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Admin account is no longer active.")
    if not verify_admin_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    if hmac.compare_digest(payload.current_password.encode("utf-8"), payload.new_password.encode("utf-8")):
        raise HTTPException(status_code=400, detail="Choose a password different from the current one.")
    user.password_hash = hash_admin_password(payload.new_password)
    user.session_version = int(user.session_version or 1) + 1
    db.commit()
    audit(db, "admin_password_changed", user.username)
    new_claims = {
        "u": user.username,
        "admin_id": user.id,
        "session_version": int(user.session_version or 1),
    }
    response.set_cookie(
        "je_session", signer.dumps(new_claims), httponly=True,
        secure=settings.environment.lower() == "production",
        samesite="strict", max_age=43200, path="/",
    )
    return {"ok": True, "message": "Password changed. Other sessions have been revoked."}


@app.get("/api/admin-users")
def list_admin_users(req: Request, db: Session = Depends(get_db)):
    owner_admin(req)
    rows = db.scalars(select(AdminUser).order_by(AdminUser.created_at.asc())).all()
    return [{
        "id": item.id, "username": item.username, "role": item.role,
        "is_active": item.is_active,
        "created_at": item.created_at.isoformat() if item.created_at else "",
        "last_login_at": item.last_login_at.isoformat() if item.last_login_at else None,
    } for item in rows]


@app.post("/api/admin-users", status_code=201)
def create_admin_user(payload: AdminUserCreatePayload, req: Request, db: Session = Depends(get_db)):
    owner_admin(req)
    username = payload.username.strip()
    if username.casefold() == settings.admin_username.casefold():
        raise HTTPException(status_code=409, detail="This username is reserved for the environment owner.")
    if db.scalar(select(AdminUser).where(func.lower(AdminUser.username) == username.lower())):
        raise HTTPException(status_code=409, detail="An admin with this username already exists.")
    item = AdminUser(username=username, password_hash=hash_admin_password(payload.password), role=payload.role, is_active=True)
    db.add(item)
    db.commit()
    db.refresh(item)
    audit(db, "admin_user_created", f"{username}:{payload.role}")
    return {"id": item.id, "username": item.username, "role": item.role, "is_active": item.is_active}


@app.put("/api/admin-users/{admin_id}")
def update_admin_user(admin_id: int, payload: AdminUserUpdatePayload, req: Request, db: Session = Depends(get_db)):
    actor = owner_admin(req)
    item = db.get(AdminUser, admin_id)
    if not item:
        raise HTTPException(status_code=404, detail="Admin account not found.")
    changes = payload.model_dump(exclude_unset=True)
    if actor.get("admin_id") == item.id and ("role" in changes or changes.get("is_active") is False):
        raise HTTPException(status_code=409, detail="You cannot change your own role or disable your current account.")
    if "role" in changes:
        item.role = changes["role"]
    if "is_active" in changes:
        item.is_active = changes["is_active"]
    if changes.get("password"):
        item.password_hash = hash_admin_password(changes["password"])
    item.session_version = int(item.session_version or 1) + 1
    db.commit()
    audit(db, "admin_user_updated", f"{item.username}:{json.dumps({k: v for k, v in changes.items() if k != 'password'})}")
    return {"ok": True, "id": item.id, "username": item.username, "role": item.role, "is_active": item.is_active}


@app.delete("/api/admin-users/{admin_id}")
def delete_admin_user(admin_id: int, req: Request, db: Session = Depends(get_db)):
    actor = owner_admin(req)
    item = db.get(AdminUser, admin_id)
    if not item:
        raise HTTPException(status_code=404, detail="Admin account not found.")
    if actor.get("admin_id") == item.id:
        raise HTTPException(status_code=409, detail="You cannot delete your current account.")
    username = item.username
    db.delete(item)
    db.commit()
    audit(db, "admin_user_deleted", username)
    return {"ok": True}


@app.get("/api/dashboard")
def dashboard_stats(req: Request, db: Session = Depends(get_db)):
    admin(req)
    return {
        "total": db.scalar(select(func.count(Message.id))) or 0,
        "incoming": db.scalar(select(func.count(Message.id)).where(Message.direction == "in")) or 0,
        "contacts": db.scalar(select(func.count(Contact.user_id))) or 0,
        "media": db.scalar(select(func.count(MediaAsset.id))) or 0,
        "quick_replies": db.scalar(select(func.count(QuickReply.id))) or 0,
        "faqs": db.scalar(select(func.count(FAQEntry.id))) or 0,
        "bot_enabled": setting(db, "bot_enabled", "true") == "true",
        "human_takeover": setting(db, "human_takeover", "false") == "true",
        "ai_configured": bool(settings.ai_api_key),
        "instagram_configured": bool(operational_meta_token() and settings.instagram_account_id),
        "production_warnings": config_issues(),
    }


@app.get("/api/setup/checklist")
def setup_checklist(req: Request):
    admin(req)
    public_origin = settings.public_base_url.strip().rstrip("/") or str(req.base_url).rstrip("/")
    return {
        "privacy_policy_url": public_origin + "/privacy",
        "data_deletion_instructions_url": public_origin + "/data-deletion",
        "meta_data_deletion_callback_url": public_origin + "/webhooks/meta/data-deletion",
        "deletion_status_url_template": public_origin + "/deletion-status?code={confirmation_code}",
        "items": [
            {"key": "meta_token", "label": "Instagram / Meta access token", "configured": bool(operational_meta_token())},
            {"key": "account_id", "label": "Instagram professional account ID", "configured": bool(settings.instagram_account_id)},
            {"key": "app_id", "label": "Meta App ID (token verification)", "configured": bool(settings.meta_app_id)},
            {"key": "app_secret", "label": "Meta app secret for webhook signatures and token verification", "configured": bool(settings.meta_app_secret)},
            {"key": "user_token", "label": "Meta user token for Page discovery (optional but recommended)", "configured": bool(settings.meta_user_access_token)},
            {"key": "page_id", "label": "Linked Facebook Page ID", "configured": bool(settings.meta_page_id)},
            {"key": "page_token", "label": "Instagram-linked Facebook Page access token", "configured": bool(settings.meta_page_access_token)},
            {"key": "operation_token", "label": "Operational Meta API token available", "configured": bool(operational_meta_token())},
            {"key": "verify_token", "label": "Private webhook verify token", "configured": bool(settings.meta_verify_token and settings.meta_verify_token != "change-this-token")},
            {"key": "privacy_operator", "label": "Privacy policy operator name", "configured": bool(settings.app_operator_name)},
            {"key": "privacy_email", "label": "Privacy and deletion contact email", "configured": bool(settings.privacy_contact_email)},
            {"key": "ai_key", "label": "AI provider API key", "configured": bool(settings.ai_api_key)},
            {"key": "ai_transcription_model", "label": "Configured AI transcription model", "configured": bool(settings.ai_transcription_model)},
            {"key": "api_host", "label": "Meta Graph API host (" + settings.meta_api_host + ")", "configured": settings.meta_api_host == "graph.facebook.com"},
            {"key": "admin_password", "label": "Non-default admin password", "configured": settings.admin_password != "change-this-password"},
            {"key": "safepay_secret", "label": "Safepay merchant secret", "configured": bool(settings.safepay_secret_key)},
            {"key": "safepay_webhook", "label": "Safepay webhook signing secret", "configured": bool(settings.safepay_webhook_secret)},
            {"key": "safepay_plan", "label": "Safepay recurring plan ID", "configured": bool(settings.safepay_plan_id)},
            {"key": "billing_public_url", "label": "Public HTTPS URL for billing callbacks", "configured": bool(settings.public_base_url and is_public_https_url(settings.public_base_url))},
        ],
        "webhook_url": str(req.base_url).rstrip("/") + "/webhooks/instagram",
        "safepay_webhook_url": (settings.public_base_url.strip().rstrip("/") or str(req.base_url).rstrip("/")) + "/webhooks/safepay",
        "graph_version": settings.meta_graph_version,
        "api_host": settings.meta_api_host,
        "permissions_note": "Facebook Login integration: instagram_basic, instagram_manage_messages, pages_manage_metadata, pages_read_engagement; add instagram_content_publish for publishing, instagram_manage_comments for comments and instagram_manage_insights for insights. Permissions and access level must be approved by Meta. This app cannot grant permissions itself.",
    }


@app.post("/api/diagnostics/meta/check")
async def check_meta_integration(req: Request):
    admin(req, "manage")
    protect_browser(req)
    return await diagnose_meta_configuration()


@app.post("/api/diagnostics/ai/check")
async def check_ai_provider(req: Request):
    admin(req, "manage")
    protect_browser(req)
    return await verify_ai_chat_access()


@app.post("/api/diagnostics/ai/image-check")
async def check_ai_image_provider(
    req: Request, payload: BillableDiagnosticPayload | None = None
):
    admin(req, "manage")
    protect_browser(req)
    if not payload or not payload.confirm_cost:
        raise HTTPException(status_code=400, detail="Explicit cost confirmation is required for image-generation diagnostics.")
    return await verify_ai_image_generation_access()


@app.post("/api/diagnostics/ai/media-check")
async def check_ai_media_provider(
    req: Request, payload: BillableDiagnosticPayload | None = None
):
    admin(req, "manage")
    protect_browser(req)
    if not payload or not payload.confirm_cost:
        raise HTTPException(status_code=400, detail="Explicit cost confirmation is required for vision and transcription diagnostics.")
    return await verify_ai_vision_and_transcription_access()


@app.post("/api/diagnostics/ai/image-edit-check")
async def check_ai_image_edit_provider(
    req: Request, payload: BillableDiagnosticPayload | None = None
):
    admin(req, "manage")
    protect_browser(req)
    if not payload or not payload.confirm_cost:
        raise HTTPException(status_code=400, detail="Explicit cost confirmation is required for image-edit diagnostics.")
    return await verify_ai_image_edit_access()


@app.post("/api/control")
def controls(payload: ControlPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    values = payload.model_dump(exclude_none=True)
    if not values:
        raise HTTPException(status_code=400, detail="No control supplied")
    for key, value in values.items():
        save_setting(db, key, "true" if value else "false")
    audit(db, "bot_controls_updated", json.dumps(values))
    return {"ok": True, **values}


@app.get("/api/chat-style")
def get_chat_style(req: Request, db: Session = Depends(get_db)):
    admin(req)
    return {"style": setting(db, "chat_style", "long_flirty")}


@app.post("/api/chat-style")
def set_chat_style(payload: ChatStylePayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    save_setting(db, "chat_style", payload.style)
    audit(db, "chat_personality_updated", payload.style)
    return {"ok": True, "style": payload.style}


@app.get("/api/search")
def search_archive(req: Request, q: str, db: Session = Depends(get_db), limit: int = 50):
    admin(req)
    query = q.strip()
    if len(query) < 2:
        raise HTTPException(status_code=422, detail="Search query must contain at least 2 characters.")
    if len(query) > 200:
        raise HTTPException(status_code=422, detail="Search query is too long.")
    limit = min(max(limit, 1), 100)
    pattern = "%" + query.replace("%", "\\%").replace("_", "\\_") + "%"
    rows = db.execute(
        select(Message, Contact)
        .outerjoin(Contact, Contact.user_id == Message.user_id)
        .where(or_(
            Message.text.ilike(pattern, escape="\\\\"),
            Message.user_id.ilike(pattern, escape="\\\\"),
            Contact.display_name.ilike(pattern, escape="\\\\"),
            Contact.tags.ilike(pattern, escape="\\\\"),
        ))
        .order_by(Message.id.desc())
        .limit(limit)
    ).all()
    return [{
        **serialize_message(message),
        "display_name": contact.display_name if contact else "",
    } for message, contact in rows]


@app.get("/api/export")
def export_archive(req: Request, db: Session = Depends(get_db)):
    admin(req)
    def stamp(value):
        return value.isoformat() if value else ""
    contacts = db.scalars(select(Contact).order_by(Contact.user_id)).all()
    messages = db.scalars(select(Message).order_by(Message.id)).all()
    media = db.scalars(select(MediaAsset).order_by(MediaAsset.id)).all()
    quick = db.scalars(select(QuickReply).order_by(QuickReply.id)).all()
    faqs = db.scalars(select(FAQEntry).order_by(FAQEntry.id)).all()
    scheduled = db.scalars(select(ScheduledPost).order_by(ScheduledPost.id)).all()
    audit_events = db.scalars(select(AuditEvent).order_by(AuditEvent.id)).all()
    payload = {
        "schema_version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "privacy_note": "Contains private conversations and contact notes. Store securely. Credentials and session secrets are intentionally excluded.",
        "contacts": [{
            "user_id": x.user_id, "display_name": x.display_name, "note": x.note,
            "tags": x.tags, "blocked": x.blocked, "opted_out": x.opted_out,
            "bot_enabled": x.bot_enabled, "auto_reactions_enabled": x.auto_reactions_enabled,
            "delay_enabled": x.delay_enabled, "delay_min_seconds": x.delay_min_seconds,
            "delay_max_seconds": x.delay_max_seconds, "memory_summary": x.memory_summary,
            "chat_style": x.chat_style, "last_read_message_id": x.last_read_message_id,
            "priority": x.priority, "snoozed_until": stamp(x.snoozed_until), "follow_up_at": stamp(x.follow_up_at),
            "updated_at": stamp(x.updated_at),
        } for x in contacts],
        "messages": [{
            "id": x.id, "user_id": x.user_id, "direction": x.direction, "text": x.text,
            "created_at": stamp(x.created_at), "handed_off": x.handed_off,
            "external_id": x.external_id, "reaction": x.reaction,
            "pinned": x.pinned, "saved": x.saved,
        } for x in messages],
        "media_assets": [{
            "id": x.id, "user_id": x.user_id, "media_type": x.media_type,
            "media_url": x.media_url, "mime_type": x.mime_type,
            "analysis": x.analysis, "created_at": stamp(x.created_at),
        } for x in media],
        "quick_replies": [{"id": x.id, "title": x.title, "body": x.body} for x in quick],
        "faqs": [{"id": x.id, "keywords": x.keywords, "response": x.response, "enabled": x.enabled} for x in faqs],
        "scheduled_posts": [{
            "id": x.id, "media_type": x.media_type, "media_url": x.media_url,
            "caption": x.caption, "scheduled_for": stamp(x.scheduled_for),
            "status": x.status, "published_media_id": x.published_media_id,
            "permalink": x.permalink, "error": x.error,
        } for x in scheduled],
        "audit_events": [{
            "id": x.id, "action": x.action, "details": x.details,
            "created_at": stamp(x.created_at),
        } for x in audit_events],
    }
    audit(db, "archive_exported", f"messages={len(messages)} contacts={len(contacts)}")
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return PlainTextResponse(
        body, media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="just-entertainment-backup.json"'},
    )


@app.post("/api/import")
async def import_archive(req: Request, db: Session = Depends(get_db)):
    """Merge a validated schema-v1 archive without triggering imported scheduled posts."""
    admin(req, "manage")
    protect_browser(req)
    raw = await req.body()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Backup file exceeds the 10 MB import limit.")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Backup must be valid JSON.")
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise HTTPException(status_code=422, detail="Unsupported backup schema version.")
    limits = {"contacts": 5000, "messages": 50000, "media_assets": 10000,
              "quick_replies": 500, "faqs": 500, "scheduled_posts": 1000}
    for key, maximum in limits.items():
        if not isinstance(payload.get(key, []), list) or len(payload.get(key, [])) > maximum:
            raise HTTPException(status_code=422, detail=f"Invalid or oversized {key} collection.")
    counts = {key: 0 for key in limits}
    try:
        for row in payload.get("contacts", []):
            if not isinstance(row, dict) or not isinstance(row.get("user_id"), str) or not row["user_id"].strip():
                raise ValueError("Every contact needs a user_id.")
            user_id = row["user_id"][:160]
            item = db.get(Contact, user_id) or Contact(user_id=user_id)
            for key, maximum in (("display_name", 160), ("note", 3000), ("tags", 500), ("memory_summary", 5000)):
                if key in row:
                    setattr(item, key, str(row[key] or "")[:maximum])
            for key in ("blocked", "opted_out", "bot_enabled", "auto_reactions_enabled", "delay_enabled"):
                if key in row and isinstance(row[key], bool):
                    setattr(item, key, row[key])
            for key in ("delay_min_seconds", "delay_max_seconds"):
                if key in row and isinstance(row[key], int) and 0 <= row[key] <= 120:
                    setattr(item, key, row[key])
            minimum_delay = item.delay_min_seconds if item.delay_min_seconds is not None else 3
            maximum_delay = item.delay_max_seconds if item.delay_max_seconds is not None else 12
            if maximum_delay < minimum_delay:
                minimum_delay, maximum_delay = 3, 12
            item.delay_min_seconds, item.delay_max_seconds = minimum_delay, maximum_delay
            if row.get("chat_style") in {"global", "long_flirty", "dark_flirty", "dark_rage", "mature_chat", "dark_mode", "villain_mode", "gojo_vibe", "sukuna_vibe", "denji_vibe", "sebastian_vibe", "dazai_vibe", "nanami_vibe", "kaneki_vibe", "roast", "sigma_aura", "mixed", "friendly"}:
                item.chat_style = row["chat_style"]
            if row.get("priority") in {"low", "normal", "high", "urgent"}:
                item.priority = row["priority"]
            if "snoozed_until" in row and row.get("snoozed_until") is None:
                item.snoozed_until = None
            elif isinstance(row.get("snoozed_until"), str):
                try:
                    item.snoozed_until = datetime.fromisoformat(row["snoozed_until"].replace("Z", "+00:00"))
                except ValueError:
                    pass
            if "follow_up_at" in row and row.get("follow_up_at") is None:
                item.follow_up_at = None
            elif isinstance(row.get("follow_up_at"), str):
                try:
                    item.follow_up_at = datetime.fromisoformat(row["follow_up_at"].replace("Z", "+00:00"))
                except ValueError:
                    pass
            db.add(item)
            counts["contacts"] += 1

        for row in payload.get("messages", []):
            if not isinstance(row, dict) or not isinstance(row.get("user_id"), str) or row.get("direction") not in ("in", "out"):
                raise ValueError("Invalid message record.")
            external_id = str(row.get("external_id") or "")[:255]
            if external_id and db.scalar(select(Message.id).where(Message.external_id == external_id)):
                continue
            created = datetime.fromisoformat(row["created_at"]) if row.get("created_at") else datetime.now(timezone.utc)
            db.add(Message(user_id=row["user_id"][:160], direction=row["direction"],
                text=str(row.get("text") or "")[:10000], external_id=external_id,
                created_at=created, handed_off=bool(row.get("handed_off", False)),
                reaction=str(row.get("reaction") or "")[:32], pinned=bool(row.get("pinned", False)),
                saved=bool(row.get("saved", False))))
            counts["messages"] += 1

        for row in payload.get("media_assets", []):
            if not isinstance(row, dict) or not isinstance(row.get("user_id"), str):
                raise ValueError("Invalid media record.")
            media_url = str(row.get("media_url") or "")[:4000]
            if not media_url:
                continue
            exists = db.scalar(select(MediaAsset.id).where(MediaAsset.user_id == row["user_id"][:160], MediaAsset.media_url == media_url))
            if exists:
                continue
            created = datetime.fromisoformat(row["created_at"]) if row.get("created_at") else datetime.now(timezone.utc)
            db.add(MediaAsset(user_id=row["user_id"][:160], media_type=str(row.get("media_type") or "unknown")[:20],
                media_url=media_url, mime_type=str(row.get("mime_type") or "application/octet-stream")[:120],
                analysis=str(row.get("analysis") or "")[:10000], created_at=created))
            counts["media_assets"] += 1

        for row in payload.get("quick_replies", []):
            if not isinstance(row, dict) or not row.get("title") or not row.get("body"):
                raise ValueError("Invalid quick reply record.")
            title, body = str(row["title"])[:100], str(row["body"])[:5000]
            if not db.scalar(select(QuickReply.id).where(QuickReply.title == title, QuickReply.body == body)):
                db.add(QuickReply(title=title, body=body))
                counts["quick_replies"] += 1

        for row in payload.get("faqs", []):
            if not isinstance(row, dict) or not row.get("keywords") or not row.get("response"):
                raise ValueError("Invalid FAQ record.")
            keywords, response = str(row["keywords"])[:500], str(row["response"])[:5000]
            if not db.scalar(select(FAQEntry.id).where(FAQEntry.keywords == keywords, FAQEntry.response == response)):
                db.add(FAQEntry(keywords=keywords, response=response, enabled=bool(row.get("enabled", True))))
                counts["faqs"] += 1

        for row in payload.get("scheduled_posts", []):
            if not isinstance(row, dict) or not row.get("media_type"):
                raise ValueError("Invalid scheduled post record.")
            scheduled_for = datetime.fromisoformat(row["scheduled_for"]) if row.get("scheduled_for") else datetime.now()
            db.add(ScheduledPost(media_type=str(row["media_type"])[:20],
                media_url=str(row.get("media_url") or "")[:4000], caption=str(row.get("caption") or "")[:2200],
                scheduled_for=scheduled_for, status="paused_import",
                error="Imported from backup; review and reschedule manually."))
            counts["scheduled_posts"] += 1
        db.commit()
    except (ValueError, TypeError, KeyError) as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=f"Backup validation failed: {str(exc)[:240]}")
    audit(db, "archive_imported", json.dumps(counts))
    return {"ok": True, "imported": counts, "scheduled_posts_paused": counts["scheduled_posts"]}


@app.get("/api/threads")
def threads(req: Request, db: Session = Depends(get_db), limit: int = 100):
    admin(req)
    limit = min(max(limit, 1), 200)
    last_ids = (
        select(Message.user_id, func.max(Message.id).label("last_id"))
        .where(Message.user_id != "admin-test")
        .group_by(Message.user_id)
        .subquery()
    )
    rows = db.execute(
        select(Message, Contact)
        .join(last_ids, Message.id == last_ids.c.last_id)
        .outerjoin(Contact, Contact.user_id == Message.user_id)
        .order_by(Message.id.desc())
        .limit(limit)
    ).all()
    return [
        {
            "user": message.user_id,
            "display_name": contact.display_name if contact else "",
            "last_message": message.text[:180],
            "time": message.created_at.isoformat() if message.created_at else "",
            "blocked": bool(contact.blocked) if contact else False,
            "opted_out": bool(contact.opted_out) if contact else False,
            "bot_enabled": bool(contact.bot_enabled) if contact else True,
            "tags": contact.tags if contact else "",
            "priority": contact.priority if contact else "normal",
            "snoozed_until": contact.snoozed_until.isoformat() if contact and contact.snoozed_until else None,
            "follow_up_at": contact.follow_up_at.isoformat() if contact and contact.follow_up_at else None,
            "follow_up_at": contact.follow_up_at.isoformat() if contact and contact.follow_up_at else None,
            "unread_count": int(db.scalar(select(func.count(Message.id)).where(Message.user_id == message.user_id, Message.direction == "in", Message.id > (contact.last_read_message_id if contact else 0))) or 0),
        }
        for message, contact in rows
    ]


@app.get("/api/conversations/{user_id}")
def conversation(
    user_id: str,
    req: Request,
    db: Session = Depends(get_db),
    after_id: int = 0,
    limit: int = 100,
):
    admin(req)
    return [serialize_message(item) for item in thread_messages(db, user_id, limit, after_id)]


@app.post("/api/conversations/{user_id}/reply")
async def manual_reply(user_id: str, payload: MessagePayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    text = payload.message.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message required")
    contact = db.get(Contact, user_id)
    if contact and (contact.blocked or contact.opted_out):
        raise HTTPException(status_code=409, detail="This contact is blocked or opted out.")
    if not operational_meta_token() or not settings.instagram_account_id:
        raise HTTPException(status_code=503, detail="Instagram credentials are not configured.")
    sent = await send_text(user_id, text)
    if not sent:
        raise HTTPException(
            status_code=502,
            detail="Meta did not accept the message. Check token, permissions and Instagram messaging window.",
        )
    db.add(Message(user_id=user_id, direction="out", text=text))
    db.commit()
    audit(db, "manual_reply_sent", user_id)
    return {"ok": True}


@app.put("/api/conversations/{user_id}/messages/{message_id}/flags")
def update_message_flags(user_id: str, message_id: int, payload: MessageFlagsPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    message = db.get(Message, message_id)
    if not message or message.user_id != user_id:
        raise HTTPException(status_code=404, detail="Message not found.")
    if payload.pinned is None and payload.saved is None:
        raise HTTPException(status_code=422, detail="Provide pinned or saved.")
    if payload.pinned is not None:
        message.pinned = payload.pinned
    if payload.saved is not None:
        message.saved = payload.saved
    db.commit()
    audit(db, "message_flags_updated", f"{user_id}:{message_id}:pinned={message.pinned}:saved={message.saved}")
    return {"ok": True, "pinned": bool(message.pinned), "saved": bool(message.saved)}


@app.post("/api/conversations/{user_id}/read")
def mark_conversation_read(user_id: str, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    contact = get_or_create_contact(db, user_id)
    latest_id = db.scalar(select(func.max(Message.id)).where(Message.user_id == user_id)) or 0
    contact.last_read_message_id = max(contact.last_read_message_id or 0, latest_id)
    db.commit()
    return {"ok": True, "last_read_message_id": contact.last_read_message_id}


@app.post("/api/conversations/{user_id}/messages/{message_id}/forward")
async def forward_conversation_message(user_id: str, message_id: int, payload: ForwardPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    source = db.get(Message, message_id)
    if not source or source.user_id != user_id:
        raise HTTPException(status_code=404, detail="Message not found.")
    recipient_id = payload.recipient_id.strip()
    if recipient_id == user_id or recipient_id == "admin-test":
        raise HTTPException(status_code=422, detail="Choose a different Instagram contact.")
    recipient = db.get(Contact, recipient_id)
    if recipient and (recipient.blocked or recipient.opted_out):
        raise HTTPException(status_code=409, detail="The destination contact is blocked or opted out.")
    if not operational_meta_token() or not settings.instagram_account_id:
        raise HTTPException(status_code=503, detail="Instagram credentials are not configured.")
    forwarded = "↪ Forwarded message:\n" + source.text
    if payload.note.strip():
        forwarded = payload.note.strip()[:500] + "\n\n" + forwarded
    if not await send_text(recipient_id, forwarded[:1500]):
        raise HTTPException(status_code=502, detail="Meta did not accept the forwarded text. Check permissions and messaging window.")
    db.add(Message(user_id=recipient_id, direction="out", text=forwarded[:1500]))
    db.commit()
    audit(db, "message_forwarded", f"{user_id}:{message_id}->{recipient_id}")
    return {"ok": True, "recipient_id": recipient_id}


@app.post("/api/conversations/{user_id}/typing")
async def conversation_typing(user_id: str, payload: TypingPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    contact = db.get(Contact, user_id)
    if contact and (contact.blocked or contact.opted_out):
        raise HTTPException(status_code=409, detail="This contact is blocked or opted out.")
    supported = await send_typing_action(user_id, payload.action)
    return {"ok": supported, "supported": supported}


@app.post("/api/conversations/{user_id}/messages/{message_id}/reaction")
async def react_to_message(user_id: str, message_id: int, payload: ReactionPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    message = db.get(Message, message_id)
    if not message or message.user_id != user_id or message.direction != "in" or not message.external_id:
        raise HTTPException(status_code=404, detail="This message cannot be reacted to.")
    contact = db.get(Contact, user_id)
    if contact and (contact.blocked or contact.opted_out):
        raise HTTPException(status_code=409, detail="This contact is blocked or opted out.")
    allowed = {
        "❤️", "🧡", "💛", "💚", "💙", "💜", "🖤", "🤍", "🤎", "💔", "❣️", "💕", "💞", "💓", "💗", "💖", "💘", "💝",
        "😀", "😃", "😄", "😁", "😆", "😅", "🤣", "😂", "🙂", "🙃", "😉", "😊", "😇", "🥰", "😍", "🤩", "😘", "😗", "☺️", "😚", "😙",
        "🥲", "😋", "😛", "😜", "🤪", "😝", "🤑", "🤗", "🤭", "🫢", "🫣", "🤫", "🤔", "🫡", "🤐", "🤨", "😐", "😑", "😶", "🫥",
        "😏", "😒", "🙄", "😬", "😮", "😯", "😲", "😳", "🥺", "🥹", "😦", "😧", "😨", "😰", "😥", "😢", "😭", "😱", "😖", "😣",
        "😞", "😓", "😩", "😫", "🥱", "😤", "😡", "😠", "🤬", "😈", "👿", "💀", "☠️", "🤡", "👻", "👽", "🤖", "💩",
        "👍", "👎", "👏", "🙌", "🫶", "🤝", "🙏", "💪", "🫰", "🤌", "✌️", "🤞", "🫵", "👀", "💅",
        "🔥", "💯", "✨", "⭐", "🌟", "💫", "⚡", "🌈", "☀️", "🌙", "🌹", "🌷", "🪷", "🍀", "🎀", "🎉", "🎊", "🥳", "🏆", "💐",
        "🍿", "☕", "🍓", "🍒", "🧸", "🦋", "🫧", "🪩", "🚀", "💸", "💍", "🫀", "🧿", "🕊️", "🪦", "🚩", "🥵", "💋", "💦", "🌶️", "❤️‍🔥", "🫦", "😮‍💨", "🥂", "🍷", "👄", "🍌", "⛓️", "🩸", "🥀", "🌑", "🦇", "🔪", "🌒", "🌙", "🕯️", "🍑", "👙", "🩲", "🧤", "💄", "🖤"
    }
    emoji = payload.emoji
    if emoji is not None and emoji not in allowed:
        raise HTTPException(status_code=422, detail="Choose a supported reaction.")
    if not await send_reaction(user_id, message.external_id, emoji):
        raise HTTPException(status_code=502, detail="Meta did not accept the reaction. Check messaging permissions.")
    message.reaction = emoji or ""
    db.commit()
    audit(db, "message_reaction_removed" if not emoji else "message_reaction_sent", user_id + ":" + str(message.id))
    return {"ok": True, "reaction": message.reaction}

@app.post("/api/media/cleanup")
async def run_media_cleanup(req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    result = await asyncio.to_thread(
        cleanup_voice_uploads, VOICE_UPLOAD_DIR, settings.media_retention_days
    )
    audit(db, "voice_media_retention_cleanup", str(result))
    return {"ok": True, "retention_days": settings.media_retention_days, **result}


@app.get("/media/{token}")
def public_uploaded_media(token: str):
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise HTTPException(status_code=404, detail="Media not found")
    matches = list(VOICE_UPLOAD_DIR.glob(token + ".*"))
    if not matches or not matches[0].is_file():
        raise HTTPException(status_code=404, detail="Media not found")
    path = matches[0]
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type, filename=path.name)


@app.post("/api/conversations/{user_id}/voice")
async def send_recorded_voice(
    user_id: str,
    req: Request,
    upload: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    admin(req, "operate")
    protect_browser(req)
    contact = db.get(Contact, user_id)
    if contact and (contact.blocked or contact.opted_out):
        raise HTTPException(status_code=409, detail="This contact is blocked or opted out.")
    if not operational_meta_token() or not settings.instagram_account_id:
        raise HTTPException(status_code=503, detail="Instagram credentials are not configured.")
    extension = voice_extension_for_mime(upload.content_type or "")
    if not extension:
        raise HTTPException(status_code=415, detail="Unsupported audio format. Record as MP4, WebM, OGG, MP3 or WAV.")
    chunks = []
    total = 0
    while True:
        chunk = await upload.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > VOICE_UPLOAD_MAX_BYTES:
            raise HTTPException(status_code=413, detail="Voice note exceeds the 20 MB limit.")
        chunks.append(chunk)
    if not total:
        raise HTTPException(status_code=400, detail="Voice note is empty.")
    try:
        audio_data, audio_mime, extension = normalize_voice_audio(b"".join(chunks), upload.content_type or "")
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc))
    token = uuid.uuid4().hex
    path = VOICE_UPLOAD_DIR / (token + extension)
    path.write_bytes(audio_data)
    public_origin = settings.public_base_url.strip().rstrip("/") or str(req.base_url).rstrip("/")
    media_url = public_origin + "/media/" + token
    if not is_public_https_url(media_url):
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=503, detail="Voice sending requires this app to have a public HTTPS URL.")
    sent = await send_attachment(user_id, "audio", media_url)
    if not sent:
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail="Meta did not accept this audio format or URL. Try a supported audio format and check messaging permissions.")
    db.add(Message(user_id=user_id, direction="out", text="[AUDIO attachment] " + media_url))
    db.commit()
    audit(db, "manual_voice_note_sent", user_id + ":" + extension + ":" + audio_mime)
    return {"ok": True, "media_url": media_url}


@app.post("/api/conversations/{user_id}/attachment")
async def send_conversation_attachment(
    user_id: str,
    payload: AttachmentPayload,
    req: Request,
    db: Session = Depends(get_db),
):
    admin(req, "operate")
    protect_browser(req)
    contact = db.get(Contact, user_id)
    if contact and (contact.blocked or contact.opted_out):
        raise HTTPException(status_code=409, detail="This contact is blocked or opted out.")
    if not operational_meta_token() or not settings.instagram_account_id:
        raise HTTPException(status_code=503, detail="Instagram credentials are not configured.")
    if not is_public_https_url(payload.media_url):
        raise HTTPException(status_code=422, detail="Attachment must use a public HTTPS URL.")
    sent = await send_attachment(user_id, payload.media_type, payload.media_url)
    if not sent:
        raise HTTPException(status_code=502, detail="Meta did not accept the attachment. Check media URL, permissions and messaging window.")
    label = "[" + payload.media_type.upper() + " attachment] " + payload.media_url
    db.add(Message(user_id=user_id, direction="out", text=label))
    db.commit()
    audit(db, "manual_attachment_sent", user_id + ":" + payload.media_type)
    return {"ok": True}


@app.get("/api/conversations/{user_id}/media")
def conversation_media(user_id: str, req: Request, db: Session = Depends(get_db)):
    admin(req)
    rows = db.scalars(
        select(MediaAsset)
        .where(MediaAsset.user_id == user_id)
        .order_by(MediaAsset.id.desc())
        .limit(50)
    ).all()
    return [
        {
            "id": item.id,
            "type": item.media_type,
            "url": item.media_url if safe_media_url(item.media_url) else "",
            "mime": item.mime_type,
            "analysis": item.analysis,
            "time": item.created_at.isoformat() if item.created_at else "",
        }
        for item in reversed(rows)
    ]


@app.get("/api/messages")
def recent_messages(req: Request, db: Session = Depends(get_db), limit: int = 100):
    admin(req)
    items = db.scalars(
        select(Message).order_by(Message.id.desc()).limit(min(max(limit, 1), 200))
    ).all()
    return [
        {
            "user": item.user_id,
            "direction": item.direction,
            "text": item.text[:400],
            "time": item.created_at.isoformat() if item.created_at else "",
        }
        for item in items
    ]


@app.post("/api/test-chat")
async def test_chat(payload: MessagePayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    text = payload.message.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message required")
    db.add(Message(user_id="admin-test", direction="in", text=text))
    db.commit()
    output = await make_reply(db, "admin-test", text)
    db.add(Message(user_id="admin-test", direction="out", text=output))
    db.commit()
    return {"reply": output}


@app.get("/api/contacts")
def contacts(req: Request, db: Session = Depends(get_db), limit: int = 200):
    admin(req)
    items = db.scalars(
        select(Contact).order_by(Contact.updated_at.desc()).limit(min(max(limit, 1), 300))
    ).all()
    return [
        {
            "user_id": item.user_id,
            "display_name": item.display_name,
            "note": item.note,
            "tags": item.tags,
            "blocked": item.blocked,
            "opted_out": item.opted_out,
            "bot_enabled": item.bot_enabled,
            "auto_reactions_enabled": item.auto_reactions_enabled,
            "delay_enabled": item.delay_enabled,
            "delay_min_seconds": item.delay_min_seconds,
            "delay_max_seconds": item.delay_max_seconds,
            "memory_summary": item.memory_summary,
            "follow_up_at": item.follow_up_at.isoformat() if item.follow_up_at else None,
            "chat_style": item.chat_style or "global",
            "updated_at": item.updated_at.isoformat() if item.updated_at else "",
        }
        for item in items
    ]


@app.post("/api/messages/bulk/flags")
def bulk_message_flags(payload: BulkMessageFlagsPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    if payload.pinned is None and payload.saved is None:
        raise HTTPException(status_code=422, detail="Provide pinned or saved.")
    ids = list(dict.fromkeys(payload.message_ids))
    if any(item <= 0 for item in ids):
        raise HTTPException(status_code=422, detail="Message IDs must be positive.")
    messages = db.scalars(select(Message).where(Message.id.in_(ids))).all()
    found = {item.id for item in messages}
    missing = sorted(set(ids) - found)
    if missing:
        raise HTTPException(status_code=404, detail={"message": "Some messages were not found.", "missing": missing[:20]})
    for item in messages:
        if payload.pinned is not None: item.pinned = payload.pinned
        if payload.saved is not None: item.saved = payload.saved
    db.commit()
    audit(db, "bulk_message_flags_updated", json.dumps({"count": len(messages), "message_ids": ids, "pinned": payload.pinned, "saved": payload.saved}))
    return {"ok": True, "updated": len(messages), "message_ids": ids}


@app.post("/api/contacts/bulk")
def bulk_contact_action(payload: BulkContactActionPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    user_ids = list(dict.fromkeys(item.strip() for item in payload.user_ids if item.strip()))
    if not user_ids or len(user_ids) > 100:
        raise HTTPException(status_code=422, detail="Provide between 1 and 100 unique contact IDs.")
    if payload.action in {"add_tag", "remove_tag"} and not payload.tag:
        raise HTTPException(status_code=422, detail="A tag is required for this action.")
    contacts = db.scalars(select(Contact).where(Contact.user_id.in_(user_ids))).all()
    found = {item.user_id for item in contacts}
    missing = sorted(set(user_ids) - found)
    if missing:
        raise HTTPException(status_code=404, detail={"message": "Some contacts were not found.", "missing": missing[:20]})
    for item in contacts:
        action = payload.action
        if action == "bot_on": item.bot_enabled = True
        elif action == "bot_off": item.bot_enabled = False
        elif action == "reactions_on": item.auto_reactions_enabled = True
        elif action == "reactions_off": item.auto_reactions_enabled = False
        elif action == "delay_on": item.delay_enabled = True
        elif action == "delay_off": item.delay_enabled = False
        elif action == "block": item.blocked = True
        elif action == "unblock": item.blocked = False
        elif action == "opt_out": item.opted_out = True
        elif action == "allow_messages": item.opted_out = False
        elif action == "add_tag":
            tags = [tag.strip() for tag in item.tags.split(",") if tag.strip()]
            if payload.tag not in tags and len(tags) < 20: tags.append(payload.tag)
            item.tags = ", ".join(tags)[:500]
        elif action == "remove_tag":
            item.tags = ", ".join(tag.strip() for tag in item.tags.split(",") if tag.strip() and tag.strip() != payload.tag)[:500]
        elif action.startswith("priority_"):
            item.priority = action.removeprefix("priority_")
        elif action == "snooze_24h":
            item.snoozed_until = datetime.now(timezone.utc).replace(microsecond=0) + __import__("datetime").timedelta(hours=24)
        elif action == "unsnooze":
            item.snoozed_until = None
        elif action == "mark_read":
            item.last_read_message_id = db.scalar(select(func.max(Message.id)).where(Message.user_id == item.user_id)) or 0
        elif action == "mark_unread":
            item.last_read_message_id = 0
    db.commit()
    audit(db, "bulk_contact_action", json.dumps({"action": payload.action, "tag": payload.tag, "count": len(contacts), "user_ids": user_ids[:100]}))
    return {"ok": True, "action": payload.action, "updated": len(contacts), "user_ids": user_ids}


@app.put("/api/contacts/{user_id}")
def update_contact(user_id: str, payload: ContactPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    contact = get_or_create_contact(db, user_id)
    changes = payload.model_dump(exclude_unset=True)
    if "delay_min_seconds" in changes or "delay_max_seconds" in changes:
        minimum = changes.get("delay_min_seconds", contact.delay_min_seconds)
        maximum = changes.get("delay_max_seconds", contact.delay_max_seconds)
        if maximum < minimum:
            raise HTTPException(status_code=422, detail="Maximum delay must be greater than or equal to minimum delay.")
    for key, value in changes.items():
        setattr(contact, key, value)
    db.commit()
    audit(db, "contact_updated", user_id + " " + json.dumps(changes, default=str))
    return {"ok": True, "user_id": user_id, **changes}



@app.delete("/api/privacy/contacts/{user_id}")
def delete_local_contact_data(user_id: str, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    if not user_id or len(user_id) > 160:
        raise HTTPException(status_code=422, detail="Invalid Instagram contact identifier.")
    contact = db.get(Contact, user_id)
    message_count = db.scalar(
        select(func.count(Message.id)).where(Message.user_id == user_id)
    ) or 0
    media_count = db.scalar(
        select(func.count(MediaAsset.id)).where(MediaAsset.user_id == user_id)
    ) or 0
    db.execute(delete(Message).where(Message.user_id == user_id))
    db.execute(delete(MediaAsset).where(MediaAsset.user_id == user_id))
    db.execute(delete(InstagramWebhookJob).where(InstagramWebhookJob.user_id == user_id))
    if contact:
        db.delete(contact)
    db.commit()
    audit(db, "contact_data_deleted", f"{user_id}: messages={message_count}, media_records={media_count}")
    return {
        "ok": True,
        "user_id": user_id,
        "messages_deleted": int(message_count),
        "media_records_deleted": int(media_count),
        "contact_deleted": bool(contact),
        "note": "Only active application database records were deleted; exported backups, Meta/Instagram data and third-party provider copies are separate.",
    }


@app.get("/api/follow-ups")
def follow_up_queue(
    req: Request,
    db: Session = Depends(get_db),
    scope: Literal["due", "overdue", "upcoming", "all"] = "due",
    limit: int = 50,
):
    """Return the admin's reminder queue without sending Instagram messages."""
    admin(req)
    limit = min(max(limit, 1), 100)
    now = datetime.now(timezone.utc)
    overdue_cutoff = now - timedelta(hours=24)

    def as_utc(value):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    contacts = db.scalars(
        select(Contact).where(Contact.follow_up_at.is_not(None))
    ).all()
    selected = []
    for contact in contacts:
        due_at = as_utc(contact.follow_up_at)
        is_overdue = due_at < overdue_cutoff
        if scope == "due" and not (overdue_cutoff <= due_at <= now):
            continue
        if scope == "overdue" and not is_overdue:
            continue
        if scope == "upcoming" and due_at <= now:
            continue
        selected.append((contact, due_at, is_overdue))

    selected.sort(key=lambda row: row[1])
    return [
        {
            "user_id": contact.user_id,
            "display_name": contact.display_name or "",
            "priority": contact.priority or "normal",
            "follow_up_at": due_at.isoformat(),
            "overdue": is_overdue,
            "unread_count": int(
                db.scalar(
                    select(func.count(Message.id)).where(
                        Message.user_id == contact.user_id,
                        Message.direction == "in",
                        Message.id > (contact.last_read_message_id or 0),
                    )
                ) or 0
            ),
        }
        for contact, due_at, is_overdue in selected[:limit]
    ]


@app.post("/api/contacts/{user_id}/follow-up/complete")
def complete_follow_up(user_id: str, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    contact = db.get(Contact, user_id)
    if not contact:
        raise HTTPException(status_code=404, detail="Contact not found.")
    had_reminder = contact.follow_up_at is not None
    contact.follow_up_at = None
    db.commit()
    audit(db, "follow_up_completed", user_id)
    return {"ok": True, "cleared": had_reminder}


@app.post("/api/contacts/{user_id}/follow-up/snooze")
def snooze_follow_up(user_id: str, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    contact = db.get(Contact, user_id)
    if not contact:
        raise HTTPException(status_code=404, detail="Contact not found.")
    if contact.follow_up_at is None:
        raise HTTPException(status_code=409, detail="This contact has no active follow-up reminder.")
    contact.follow_up_at = datetime.now(timezone.utc) + timedelta(hours=24)
    db.commit()
    audit(db, "follow_up_snoozed_24h", user_id)
    return {"ok": True, "follow_up_at": contact.follow_up_at.isoformat()}


@app.get("/api/quick-replies")
def quick_replies(req: Request, db: Session = Depends(get_db)):
    admin(req)
    rows = db.scalars(select(QuickReply).order_by(QuickReply.id.desc()).limit(100)).all()
    return [{"id": row.id, "title": row.title, "body": row.body} for row in rows]


@app.post("/api/quick-replies")
def create_quick_reply(payload: QuickReplyPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    item = QuickReply(title=payload.title.strip(), body=payload.body.strip())
    db.add(item)
    db.commit()
    db.refresh(item)
    audit(db, "quick_reply_created", item.title)
    return {"id": item.id, "title": item.title, "body": item.body}


@app.delete("/api/quick-replies/{reply_id}")
def delete_quick_reply(reply_id: int, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    item = db.get(QuickReply, reply_id)
    if not item:
        raise HTTPException(status_code=404, detail="Quick reply not found")
    db.delete(item)
    db.commit()
    audit(db, "quick_reply_deleted", str(reply_id))
    return {"ok": True}


@app.get("/api/faqs")
def faqs(req: Request, db: Session = Depends(get_db)):
    admin(req)
    rows = db.scalars(select(FAQEntry).order_by(FAQEntry.id.desc()).limit(100)).all()
    return [
        {"id": row.id, "keywords": row.keywords, "response": row.response, "enabled": row.enabled}
        for row in rows
    ]


@app.post("/api/faqs")
def create_faq(payload: FAQPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    item = FAQEntry(
        keywords=payload.keywords.strip(),
        response=payload.response.strip(),
        enabled=payload.enabled,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    audit(db, "faq_created", item.keywords)
    return {"id": item.id, "keywords": item.keywords, "response": item.response, "enabled": item.enabled}


@app.delete("/api/faqs/{faq_id}")
def delete_faq(faq_id: int, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    item = db.get(FAQEntry, faq_id)
    if not item:
        raise HTTPException(status_code=404, detail="FAQ not found")
    db.delete(item)
    db.commit()
    audit(db, "faq_deleted", str(faq_id))
    return {"ok": True}


@app.get("/api/activity")
def activity(req: Request, db: Session = Depends(get_db), limit: int = 100):
    admin(req)
    rows = db.scalars(
        select(AuditEvent).order_by(AuditEvent.id.desc()).limit(min(max(limit, 1), 200))
    ).all()
    return [
        {"id": row.id, "action": row.action, "details": row.details, "time": row.created_at.isoformat() if row.created_at else ""}
        for row in rows
    ]



def serialize_scheduled_post(item: ScheduledPost):
    return {
        "id": item.id,
        "media_type": item.media_type,
        "media_url": item.media_url,
        "caption": item.caption,
        "scheduled_for": item.scheduled_for.replace(tzinfo=timezone.utc).isoformat() if item.scheduled_for else "",
        "status": item.status,
        "attempts": int(item.attempts or 0),
        "next_attempt_at": item.next_attempt_at.isoformat() if item.next_attempt_at else None,
        "container_id": item.container_id,
        "published_media_id": item.published_media_id,
        "permalink": item.permalink,
        "error": item.error,
        "created_at": item.created_at.isoformat() if item.created_at else "",
    }



IMAGE_OUTPUT_TYPES = {
    "png": ("image/png", bytes.fromhex("89504e470d0a1a0a")),
    "jpeg": ("image/jpeg", bytes.fromhex("ffd8ff")),
    "webp": ("image/webp", b"RIFF"),
}


@app.get("/generated/{token}")
def generated_image_file(token: str):
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise HTTPException(status_code=404, detail="Generated image not found.")
    for extension, (mime, signature) in IMAGE_OUTPUT_TYPES.items():
        path = VOICE_UPLOAD_DIR / (token + "." + extension)
        if path.is_file() and not path.is_symlink():
            return FileResponse(path, media_type=mime, headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            })
    raise HTTPException(status_code=404, detail="Generated image not found.")


@app.get("/api/ai/images")
def list_generated_images(req: Request, db: Session = Depends(get_db), limit: int = 40):
    admin(req)
    origin = settings.public_base_url.strip().rstrip("/") or str(req.base_url).rstrip("/")
    items = db.scalars(select(MediaAsset).where(
        MediaAsset.user_id == "admin-generated", MediaAsset.media_type == "generated_image",
    ).order_by(MediaAsset.id.desc()).limit(min(max(limit, 1), 100))).all()
    return [{
        "id": item.id, "preview_url": item.media_url,
        "public_url": origin + item.media_url if is_public_https_url(origin + item.media_url) else "",
        "prompt": item.analysis,
        "created_at": item.created_at.isoformat() if item.created_at else "",
    } for item in items]


@app.post("/api/ai/images/generate")
async def generate_admin_images(payload: ImageGenerationPayload, req: Request, db: Session = Depends(get_db)):
    actor = admin(req, "operate")
    protect_browser(req)
    if not settings.ai_api_key:
        raise HTTPException(status_code=503, detail="Configure AI_API_KEY to generate images.")
    if not settings.ai_image_model.strip():
        raise HTTPException(status_code=503, detail="Configure AI_IMAGE_MODEL.")
    request_body = {
        "model": settings.ai_image_model, "prompt": payload.prompt.strip(),
        "n": payload.count, "size": payload.size, "quality": payload.quality,
        "output_format": payload.output_format,
        "safety_identifier": hashlib.sha256(actor["u"].encode("utf-8")).hexdigest(),
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(240, connect=15)) as client:
            response = await client.post(
                settings.ai_base_url.rstrip("/") + "/images/generations",
                headers={"Authorization": "Bearer " + settings.ai_api_key},
                json=request_body,
            )
        if not response.is_success:
            raise HTTPException(status_code=502, detail=f"Image provider rejected the request (HTTP {response.status_code}). Check AI_IMAGE_MODEL and image access.")
        result = response.json()
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.warning("Image generation provider request failed: %s", exc.__class__.__name__)
        raise HTTPException(status_code=502, detail="Image provider request failed. Check provider URL, key and model access.")
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, list) or not data or len(data) > payload.count:
        raise HTTPException(status_code=502, detail="Image provider returned an invalid number of images.")
    mime, signature = IMAGE_OUTPUT_TYPES[payload.output_format]
    extension = payload.output_format
    origin = settings.public_base_url.strip().rstrip("/") or str(req.base_url).rstrip("/")
    generated = []
    for item in data:
        encoded = item.get("b64_json") if isinstance(item, dict) else None
        if not isinstance(encoded, str) or not encoded:
            raise HTTPException(status_code=502, detail="Provider must return base64 image data for local storage.")
        if len(encoded) > 28 * 1024 * 1024:
            raise HTTPException(status_code=502, detail="Generated image exceeds the 20 MB storage limit.")
        try:
            image_bytes = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            raise HTTPException(status_code=502, detail="Provider returned invalid image data.")
        if not image_bytes.startswith(signature) or len(image_bytes) > 20 * 1024 * 1024:
            raise HTTPException(status_code=502, detail="Provider returned an unexpected image format or oversized image.")
        if payload.output_format == "webp" and image_bytes[8:12] != b"WEBP":
            raise HTTPException(status_code=502, detail="Provider returned invalid WebP data.")
        token = uuid.uuid4().hex
        (VOICE_UPLOAD_DIR / (token + "." + extension)).write_bytes(image_bytes)
        preview_url = "/generated/" + token
        public_url = origin + preview_url if is_public_https_url(origin + preview_url) else ""
        asset = MediaAsset(user_id="admin-generated", media_type="generated_image",
            media_url=preview_url, mime_type=mime, analysis=payload.prompt.strip())
        db.add(asset)
        db.flush()
        generated.append({"id": asset.id, "preview_url": preview_url, "public_url": public_url,
            "prompt": payload.prompt.strip(), "size": payload.size, "quality": payload.quality,
            "output_format": payload.output_format})
    db.commit()
    audit(db, "ai_images_generated", f"count={len(generated)} model={settings.ai_image_model}")
    return {"model": settings.ai_image_model, "images": generated,
        "public_urls_available": all(bool(item["public_url"]) for item in generated),
        "note": "Set PUBLIC_BASE_URL to your public HTTPS origin before using generated assets for Instagram publishing."}




EDIT_INPUT_TYPES = {
    "image/png": ("png", bytes.fromhex("89504e470d0a1a0a")),
    "image/jpeg": ("jpg", bytes.fromhex("ffd8ff")),
    "image/webp": ("webp", b"RIFF"),
}


@app.post("/api/ai/images/edit")
async def edit_admin_image(
    req: Request,
    prompt: str = Form(..., min_length=4, max_length=2000),
    upload: UploadFile = File(...),
    size: Literal["auto", "1024x1024", "1536x1024", "1024x1536"] = Form("1024x1024"),
    quality: Literal["auto", "low", "medium", "high", "xhigh", "max"] = Form("high"),
    output_format: Literal["png", "jpeg", "webp"] = Form("png"),
    db: Session = Depends(get_db),
):
    actor = admin(req, "operate")
    protect_browser(req)
    if not settings.ai_api_key:
        raise HTTPException(status_code=503, detail="Configure AI_API_KEY to edit images.")
    if not settings.ai_image_model.strip():
        raise HTTPException(status_code=503, detail="Configure AI_IMAGE_MODEL.")

    mime = (upload.content_type or "").split(";", 1)[0].strip().lower()
    file_info = EDIT_INPUT_TYPES.get(mime)
    if not file_info:
        raise HTTPException(status_code=415, detail="Use a PNG, JPEG or WebP reference image.")
    input_extension, input_signature = file_info
    filename = Path(upload.filename or ("reference." + input_extension)).name
    if not filename or filename in {".", ".."}:
        filename = "reference." + input_extension

    source_bytes = await upload.read(20 * 1024 * 1024 + 1)
    if not source_bytes:
        raise HTTPException(status_code=400, detail="Reference image is empty.")
    if len(source_bytes) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Reference image exceeds the 20 MB limit.")
    if not source_bytes.startswith(input_signature):
        raise HTTPException(status_code=415, detail="Reference image content does not match its declared image type.")
    if mime == "image/webp" and source_bytes[8:12] != b"WEBP":
        raise HTTPException(status_code=415, detail="Reference image is not a valid WebP file.")

    form_data = {
        "model": settings.ai_image_model,
        "prompt": prompt.strip(),
        "n": "1",
        "size": size,
        "quality": quality,
        "output_format": output_format,
        "safety_identifier": hashlib.sha256(actor["u"].encode("utf-8")).hexdigest(),
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(240, connect=15)) as client:
            response = await client.post(
                settings.ai_base_url.rstrip("/") + "/images/edits",
                headers={"Authorization": "Bearer " + settings.ai_api_key},
                data=form_data,
                files=[("image[]", (filename, source_bytes, mime))],
            )
        if not response.is_success:
            raise HTTPException(status_code=502, detail=f"Image provider rejected the edit (HTTP {response.status_code}). Check AI_IMAGE_MODEL and image-edit access.")
        result = response.json()
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.warning("Image edit provider request failed: %s", exc.__class__.__name__)
        raise HTTPException(status_code=502, detail="Image-edit provider request failed. Check provider URL, key and model access.")

    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, list) or len(data) != 1:
        raise HTTPException(status_code=502, detail="Image provider returned an invalid edit response.")
    encoded = data[0].get("b64_json") if isinstance(data[0], dict) else None
    if not isinstance(encoded, str) or not encoded or len(encoded) > 28 * 1024 * 1024:
        raise HTTPException(status_code=502, detail="Provider must return base64 image data within the storage limit.")
    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        raise HTTPException(status_code=502, detail="Provider returned invalid image data.")
    output_mime, signature = IMAGE_OUTPUT_TYPES[output_format]
    if not image_bytes.startswith(signature) or len(image_bytes) > 20 * 1024 * 1024:
        raise HTTPException(status_code=502, detail="Provider returned an unexpected image format or oversized image.")
    if output_format == "webp" and image_bytes[8:12] != b"WEBP":
        raise HTTPException(status_code=502, detail="Provider returned an invalid WebP image.")

    token = uuid.uuid4().hex
    (VOICE_UPLOAD_DIR / (token + "." + output_format)).write_bytes(image_bytes)
    preview_url = "/generated/" + token
    origin = settings.public_base_url.strip().rstrip("/") or str(req.base_url).rstrip("/")
    public_url = origin + preview_url if is_public_https_url(origin + preview_url) else ""
    item = MediaAsset(
        user_id="admin-generated",
        media_type="generated_image",
        media_url=preview_url,
        mime_type=output_mime,
        analysis="EDITED REFERENCE · " + prompt.strip(),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    audit(db, "ai_image_edited", f"asset={item.id} model={settings.ai_image_model}")
    return {
        "model": settings.ai_image_model,
        "image": {
            "id": item.id,
            "preview_url": preview_url,
            "public_url": public_url,
            "prompt": prompt.strip(),
            "output_format": output_format,
            "size": size,
            "quality": quality,
        },
        "public_url_available": bool(public_url),
        "note": "The edited image is saved in the gallery. Configure PUBLIC_BASE_URL to use it in Instagram publishing.",
    }


@app.delete("/api/ai/images/{asset_id}")
def delete_generated_image(asset_id: int, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    item = db.get(MediaAsset, asset_id)
    if not item or item.user_id != "admin-generated" or item.media_type != "generated_image":
        raise HTTPException(status_code=404, detail="Generated image not found.")
    match = re.fullmatch(r"/generated/([0-9a-f]{32})", item.media_url or "")
    if match:
        token = match.group(1)
        for extension in IMAGE_OUTPUT_TYPES:
            path = VOICE_UPLOAD_DIR / (token + "." + extension)
            if path.is_file() and not path.is_symlink():
                path.unlink(missing_ok=True)
    db.delete(item)
    db.commit()
    audit(db, "ai_image_deleted", str(asset_id))
    return {"ok": True}



_SAFEPAY_AUTH_TOKEN = ""
_SAFEPAY_AUTH_TOKEN_EXPIRES_AT = 0.0


def safepay_origin_is_valid(value: str) -> bool:
    try:
        parsed = urlsplit((value or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        return (
            parsed.scheme == "https"
            and (host == "getsafepay.com" or host.endswith(".getsafepay.com"))
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        )
    except ValueError:
        return False


def safepay_configuration():
    public_origin = settings.public_base_url.strip().rstrip("/")
    success_url = settings.safepay_success_url.strip() or (public_origin + "/admin?billing=return" if public_origin else "")
    cancel_url = settings.safepay_cancel_url.strip() or (public_origin + "/admin?billing=cancel" if public_origin else "")
    return {
        "secret_key": bool(settings.safepay_secret_key),
        "webhook_secret": bool(settings.safepay_webhook_secret),
        "plan_id": bool(settings.safepay_plan_id),
        "success_url": is_public_https_url(success_url),
        "cancel_url": is_public_https_url(cancel_url),
        "public_origin": is_public_https_url(public_origin),
        "host": bool(
            safepay_origin_is_valid(settings.safepay_host)
            and safepay_origin_is_valid(settings.safepay_checkout_host)
        ),
    }


def safepay_ready() -> bool:
    return all(safepay_configuration().values()) and settings.safepay_environment in {"sandbox", "production"}


async def safepay_auth_token() -> str:
    global _SAFEPAY_AUTH_TOKEN, _SAFEPAY_AUTH_TOKEN_EXPIRES_AT
    now = time.time()
    if _SAFEPAY_AUTH_TOKEN and now < _SAFEPAY_AUTH_TOKEN_EXPIRES_AT - 300:
        return _SAFEPAY_AUTH_TOKEN

    async with httpx.AsyncClient(timeout=httpx.Timeout(25, connect=8)) as client:
        response = await client.post(
            settings.safepay_host.rstrip("/") + "/client/passport/v1/token",
            json={},
            headers={"X-SFPY-MERCHANT-SECRET": settings.safepay_secret_key},
        )
        response.raise_for_status()
        token = response.json().get("data")
    if not isinstance(token, str) or not token.strip():
        raise ValueError("Safepay did not return an authentication token.")
    _SAFEPAY_AUTH_TOKEN = token.strip()
    _SAFEPAY_AUTH_TOKEN_EXPIRES_AT = now + 3600
    return _SAFEPAY_AUTH_TOKEN


SAFEPAY_WEBHOOK_MAX_ATTEMPTS = 8
SAFEPAY_WEBHOOK_BATCH_SIZE = 20
SAFEPAY_WEBHOOK_LEASE_SECONDS = 300
SAFEPAY_WEBHOOK_MAX_PENDING = 5000
SAFEPAY_WEBHOOK_PROCESSED_RETENTION_DAYS = 90
SAFEPAY_WEBHOOK_FAILED_RETENTION_DAYS = 180


def process_safepay_webhook_event(event_id: str):
    """Atomically claim and process one persisted, verified Safepay webhook event."""
    now = utc_naive_now()
    lease_until = now + timedelta(seconds=SAFEPAY_WEBHOOK_LEASE_SECONDS)
    eligible = or_(
        and_(
            SafepayWebhookEvent.status == "pending",
            or_(
                SafepayWebhookEvent.next_attempt_at.is_(None),
                SafepayWebhookEvent.next_attempt_at <= now,
            ),
        ),
        and_(
            SafepayWebhookEvent.status == "processing",
            SafepayWebhookEvent.locked_until.is_not(None),
            SafepayWebhookEvent.locked_until <= now,
        ),
    )
    with Session(engine) as db:
        stored = db.get(SafepayWebhookEvent, event_id)
        if not stored or stored.processed_at:
            return False
        attempts = int(stored.attempts or 0) + 1
        claim = db.execute(
            update(SafepayWebhookEvent)
            .where(
                SafepayWebhookEvent.event_id == event_id,
                SafepayWebhookEvent.processed_at.is_(None),
                eligible,
            )
            .values(
                status="processing",
                attempts=attempts,
                locked_until=lease_until,
                last_error="",
            )
        )
        if claim.rowcount != 1:
            db.rollback()
            return False
        raw_payload = stored.payload
        db.commit()

    try:
        payload = json.loads(raw_payload)
        if not isinstance(payload, dict):
            raise ValueError("Safepay webhook payload must be a JSON object")
        event_type = str(payload.get("type") or "")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        reference = str(data.get("reference") or "")
        with Session(engine) as db:
            stored = db.get(SafepayWebhookEvent, event_id)
            if (
                not stored or stored.processed_at
                or stored.status != "processing"
                or stored.locked_until != lease_until
            ):
                return False
            subscription = db.get(BillingSubscription, reference) if reference else None

            if subscription:
                provider_id = data.get("subscription_id") or data.get("sub_id") or data.get("id") or ""
                if provider_id:
                    subscription.safepay_subscription_id = str(provider_id)[:160]
                if data.get("plan_id"):
                    subscription.plan_id = str(data["plan_id"])[:160]
                if data.get("customer_email"):
                    subscription.email = str(data["customer_email"])[:254]
                if data.get("currency") in {"PKR", "USD"}:
                    subscription.currency = str(data["currency"])
                if isinstance(data.get("amount"), (int, float)):
                    subscription.amount = int(data["amount"])
                subscription.last_event_id = event_id[:160]

                if event_type == "subscription.created":
                    if subscription.status not in {"active", "cancelled", "ended"}:
                        subscription.status = "pending"
                elif event_type == "subscription.payment.succeeded":
                    subscription.status = "active"
                    subscription.last_transaction_id = str(data.get("transaction_id") or "")[:160]
                    subscription.activated_at = datetime.now(timezone.utc)
                elif event_type == "subscription.payment.failed":
                    subscription.status = "payment_failed"
                elif event_type in {"subscription.cancelled", "subscription.canceled"}:
                    subscription.status = "cancelled"
                    subscription.cancelled_at = datetime.now(timezone.utc)
                elif event_type == "subscription.paused":
                    subscription.status = "paused"
                elif event_type == "subscription.resumed":
                    subscription.status = "active"
                elif event_type == "subscription.ended":
                    subscription.status = "ended"
                subscription.updated_at = datetime.now(timezone.utc)
            elif event_type.startswith("subscription."):
                logger.warning("Safepay subscription event %s has no local reference match", event_id)

            # A standalone payment.succeeded event has no subscription correlation
            # and is deliberately not an activation signal for recurring billing.
            stored.status = "processed"
            stored.processed_at = datetime.now(timezone.utc)
            stored.payload = ""
            stored.next_attempt_at = None
            stored.locked_until = None
            stored.last_error = ""
            db.commit()
        return True
    except Exception as exc:
        final_failure = attempts >= SAFEPAY_WEBHOOK_MAX_ATTEMPTS
        retry_at = utc_naive_now() + timedelta(
            seconds=min(3600, 5 * (2 ** max(0, attempts - 1)))
        )
        with Session(engine) as db:
            stored = db.get(SafepayWebhookEvent, event_id)
            if (
                stored and not stored.processed_at
                and stored.status == "processing"
                and stored.locked_until == lease_until
            ):
                stored.status = "failed" if final_failure else "pending"
                stored.next_attempt_at = None if final_failure else retry_at
                stored.locked_until = None
                stored.last_error = (exc.__class__.__name__ + ": " + str(exc))[:1000]
                db.commit()
        logger.exception("Safepay webhook processing failed for event %s", event_id)
        return False


async def process_safepay_queue_once(limit: int = SAFEPAY_WEBHOOK_BATCH_SIZE) -> int:
    now = utc_naive_now()
    eligible = or_(
        and_(
            SafepayWebhookEvent.status == "pending",
            or_(
                SafepayWebhookEvent.next_attempt_at.is_(None),
                SafepayWebhookEvent.next_attempt_at <= now,
            ),
        ),
        and_(
            SafepayWebhookEvent.status == "processing",
            SafepayWebhookEvent.locked_until.is_not(None),
            SafepayWebhookEvent.locked_until <= now,
        ),
    )
    with Session(engine) as db:
        event_ids = db.scalars(
            select(SafepayWebhookEvent.event_id)
            .where(eligible, SafepayWebhookEvent.processed_at.is_(None))
            .order_by(SafepayWebhookEvent.received_at.asc())
            .limit(min(max(int(limit), 1), 50))
        ).all()
    for event_id in event_ids:
        await asyncio.to_thread(process_safepay_webhook_event, event_id)

    # Keep compact processed markers long enough for provider redeliveries, while
    # bounding storage for old completed and abandoned failure records.
    retention_now = utc_naive_now()
    with Session(engine) as db:
        db.execute(delete(SafepayWebhookEvent).where(
            or_(
                and_(
                    SafepayWebhookEvent.status == "processed",
                    SafepayWebhookEvent.processed_at
                    < retention_now - timedelta(days=SAFEPAY_WEBHOOK_PROCESSED_RETENTION_DAYS),
                ),
                and_(
                    SafepayWebhookEvent.status == "failed",
                    SafepayWebhookEvent.received_at
                    < retention_now - timedelta(days=SAFEPAY_WEBHOOK_FAILED_RETENTION_DAYS),
                ),
            )
        ))
        db.commit()
    return len(event_ids)


async def safepay_webhook_queue_loop():
    """Recover pending Safepay events after restarts and retry transient processing failures."""
    while True:
        try:
            processed = await process_safepay_queue_once()
            await asyncio.sleep(0.25 if processed else 2)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Safepay webhook queue worker tick failed")
            await asyncio.sleep(5)


def serialize_billing_subscription(item: BillingSubscription):
    return {
        "reference": item.reference,
        "plan_id": item.plan_id,
        "email": item.email,
        "status": item.status,
        "currency": item.currency,
        "amount": item.amount,
        "safepay_subscription_id": item.safepay_subscription_id,
        "last_transaction_id": item.last_transaction_id,
        "created_at": item.created_at.isoformat() if item.created_at else "",
        "updated_at": item.updated_at.isoformat() if item.updated_at else "",
        "activated_at": item.activated_at.isoformat() if item.activated_at else None,
        "cancelled_at": item.cancelled_at.isoformat() if item.cancelled_at else None,
    }


@app.get("/api/billing/status")
def billing_status(req: Request, db: Session = Depends(get_db)):
    owner_admin(req)
    latest = db.scalar(
        select(BillingSubscription).order_by(BillingSubscription.created_at.desc()).limit(1)
    )
    return {
        "provider": "Safepay",
        "environment": settings.safepay_environment,
        "configured": safepay_ready(),
        "configuration": safepay_configuration(),
        "plan_id": settings.safepay_plan_id,
        "webhook_url": (settings.public_base_url.strip().rstrip("/") or str(req.base_url).rstrip("/")) + "/webhooks/safepay",
        "latest_subscription": serialize_billing_subscription(latest) if latest else None,
        "webhook_events": int(db.scalar(select(func.count(SafepayWebhookEvent.event_id))) or 0),
        "failed_webhooks": int(db.scalar(
            select(func.count(SafepayWebhookEvent.event_id)).where(SafepayWebhookEvent.status == "failed")
        ) or 0),
        "pending_webhooks": int(db.scalar(
            select(func.count(SafepayWebhookEvent.event_id)).where(
                SafepayWebhookEvent.status.in_(("pending", "processing"))
            )
        ) or 0),
        "failed_webhook_items": [
            {
                "event_id": item.event_id,
                "event_type": item.event_type,
                "attempts": item.attempts,
                "last_error": item.last_error,
                "received_at": item.received_at.isoformat() if item.received_at else "",
            }
            for item in db.scalars(
                select(SafepayWebhookEvent)
                .where(SafepayWebhookEvent.status == "failed")
                .order_by(SafepayWebhookEvent.received_at.desc())
                .limit(20)
            ).all()
        ],
    }


@app.post("/api/billing/checkout")
async def create_billing_checkout(
    payload: SafepayCheckoutPayload,
    req: Request,
    db: Session = Depends(get_db),
):
    owner_admin(req)
    protect_browser(req)
    if settings.safepay_environment not in {"sandbox", "production"}:
        raise HTTPException(status_code=503, detail="SAFEPAY_ENV must be sandbox or production.")
    if not safepay_ready():
        raise HTTPException(
            status_code=503,
            detail="Safepay checkout is disabled until merchant/webhook secrets, recurring plan, allowed Safepay hosts and public HTTPS callback origin are configured.",
        )

    origin = settings.public_base_url.strip().rstrip("/") or str(req.base_url).rstrip("/")
    redirect_url = settings.safepay_success_url.strip() or (origin + "/admin?billing=return")
    cancel_url = settings.safepay_cancel_url.strip() or (origin + "/admin?billing=cancel")
    if not is_public_https_url(origin) or not is_public_https_url(redirect_url) or not is_public_https_url(cancel_url):
        raise HTTPException(status_code=503, detail="Billing checkout requires a public HTTPS origin and HTTPS success/cancel URLs.")

    reference = "sub_" + uuid.uuid4().hex
    item = BillingSubscription(
        reference=reference,
        plan_id=settings.safepay_plan_id,
        email=payload.email.strip().lower(),
        status="pending",
        currency="PKR",
    )
    db.add(item)
    db.commit()

    try:
        token = await safepay_auth_token()
        query = urlencode({
            "plan_id": settings.safepay_plan_id,
            "auth_token": token,
            "env": settings.safepay_environment,
            "redirect_url": redirect_url,
            "cancel_url": cancel_url,
            "reference": reference,
        })
        checkout_url = settings.safepay_checkout_host.rstrip("/") + "/checkout/auth/login?" + query
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        item.status = "checkout_error"
        item.updated_at = datetime.now(timezone.utc)
        db.commit()
        logger.warning("Safepay checkout setup failed: %s", exc.__class__.__name__)
        raise HTTPException(status_code=502, detail="Safepay could not create a checkout session. Check your merchant key and environment.")

    audit(db, "billing_checkout_created", reference)
    return {
        "reference": reference,
        "checkout_url": checkout_url,
        "status": item.status,
        "note": "A redirect is not payment confirmation. Subscription access is only activated after subscription.payment.succeeded is verified.",
    }


@app.post("/api/billing/webhooks/{event_id}/retry")
def retry_safepay_webhook(event_id: str, req: Request, db: Session = Depends(get_db)):
    owner_admin(req)
    protect_browser(req)
    stored = db.get(SafepayWebhookEvent, event_id)
    if not stored:
        raise HTTPException(status_code=404, detail="Webhook event not found.")
    if stored.processed_at:
        return {"ok": True, "status": "already_processed"}
    if stored.status == "processing" and stored.locked_until and stored.locked_until > utc_naive_now():
        return {"ok": True, "status": "processing"}
    stored.status = "pending"
    stored.attempts = 0
    stored.next_attempt_at = utc_naive_now()
    stored.locked_until = None
    stored.last_error = ""
    db.commit()
    return {"ok": True, "status": "retry_queued"}


@app.post("/webhooks/safepay")
async def safepay_webhook(req: Request, db: Session = Depends(get_db)):
    if not settings.safepay_webhook_secret:
        raise HTTPException(status_code=503, detail="SAFEPAY_WEBHOOK_SECRET is not configured.")
    raw_buffer = bytearray()
    async for chunk in req.stream():
        raw_buffer.extend(chunk)
        if len(raw_buffer) > 1024 * 1024:
            raise HTTPException(status_code=413, detail="Safepay webhook payload is too large.")
    raw = bytes(raw_buffer)
    supplied = req.headers.get("x-sfpy-signature", "").strip().lower()
    if supplied.startswith("sha256="):
        supplied = supplied[7:]
    if not re.fullmatch(r"[0-9a-f]{64}", supplied):
        raise HTTPException(status_code=401, detail="Invalid Safepay webhook signature.")
    expected = hmac.new(
        settings.safepay_webhook_secret.encode("utf-8"), raw, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, supplied):
        raise HTTPException(status_code=401, detail="Invalid Safepay webhook signature.")

    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid Safepay webhook JSON.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid Safepay webhook payload.")
    event_id = str(payload.get("id") or payload.get("token") or "")
    event_type = str(payload.get("type") or "")
    if not event_id or len(event_id) > 160 or not event_type or len(event_type) > 100:
        raise HTTPException(status_code=400, detail="Safepay webhook is missing its event id or type.")

    existing = db.get(SafepayWebhookEvent, event_id)
    if existing:
        if not existing.processed_at and existing.status == "failed":
            existing.status = "pending"
            existing.attempts = 0
            existing.next_attempt_at = utc_naive_now()
            existing.locked_until = None
            existing.last_error = ""
            db.commit()
        return {"status": "duplicate_acknowledged"}

    pending_count = int(db.scalar(
        select(func.count(SafepayWebhookEvent.event_id)).where(
            SafepayWebhookEvent.status.in_(("pending", "processing"))
        )
    ) or 0)
    if pending_count >= SAFEPAY_WEBHOOK_MAX_PENDING:
        raise HTTPException(
            status_code=503,
            detail="Safepay webhook queue is at capacity; provider should retry this event.",
            headers={"Retry-After": "30"},
        )

    db.add(SafepayWebhookEvent(
        event_id=event_id,
        event_type=event_type,
        payload=raw.decode("utf-8"),
        attempts=0,
        status="pending",
        next_attempt_at=utc_naive_now(),
    ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return {"status": "duplicate_acknowledged"}

    return {"status": "accepted"}


@app.post("/api/ai/creator-assistant")
async def ai_creator_assistant(payload: CreatorAssistantPayload, req: Request):
    admin(req, "operate")
    protect_browser(req)
    if not settings.ai_api_key:
        raise HTTPException(status_code=503, detail="Configure AI_API_KEY to use Creator Assistant.")
    task_instructions = {
        "caption": "Write three distinct Instagram captions, each with a clear hook and a natural call to action.",
        "hashtags": "Suggest 12 relevant, non-spammy hashtags. Group them into broad, niche and local tags. Do not promise reach.",
        "reel_script": "Create a 20-30 second Reel script with a first-second hook, scene-by-scene visual directions, on-screen text, voiceover and ending CTA.",
        "story_ideas": "Create five Instagram Story frame ideas, including sticker/poll/question suggestions and concise text.",
        "content_calendar": "Create a practical 7-day Instagram content calendar with format, topic, hook and suggested CTA for each day.",
    }
    prompt = (
        "Creator task: " + task_instructions[payload.task] + "\n"
        + "Brand brief / topic: " + payload.brief.strip() + "\n"
        + "Tone: " + payload.tone + ".\n"
        + "Write original platform-appropriate content. Do not claim guaranteed views, followers or sales. "
        + "Avoid misleading engagement bait. Match the brief's language; if the brief is Roman Urdu, respond in Roman Urdu."
    )
    result = await answer(prompt, [])
    if not result:
        raise HTTPException(status_code=502, detail="AI provider did not return creator content.")
    return {"task": payload.task, "content": result}


@app.get("/api/publishing/posts")
def publishing_posts(req: Request, db: Session = Depends(get_db)):
    admin(req)
    items = db.scalars(select(ScheduledPost).order_by(ScheduledPost.scheduled_for.desc()).limit(100)).all()
    return [serialize_scheduled_post(item) for item in items]


@app.post("/api/publishing/posts")
def create_scheduled_post(payload: ScheduledPostPayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    if payload.media_type == "CAROUSEL":
        if not 2 <= len(payload.media_items) <= 10:
            raise HTTPException(status_code=422, detail="Carousel needs between 2 and 10 image/video items.")
        if any(not is_public_https_url(item.media_url) for item in payload.media_items):
            raise HTTPException(status_code=422, detail="Every carousel item must use a public HTTPS URL.")
        stored_media_url = json.dumps([item.model_dump() for item in payload.media_items])
    else:
        if not is_public_https_url(payload.media_url):
            raise HTTPException(status_code=422, detail="Media URL must be a public HTTPS URL.")
        stored_media_url = payload.media_url
    if payload.scheduled_for.tzinfo is None:
        raise HTTPException(status_code=422, detail="Schedule time must include a timezone.")
    scheduled = payload.scheduled_for.astimezone(timezone.utc).replace(tzinfo=None)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if scheduled < now.replace(second=0, microsecond=0) or (scheduled - now).total_seconds() < 60:
        raise HTTPException(status_code=422, detail="Choose a time at least one minute in the future.")
    item = ScheduledPost(
        media_type=payload.media_type,
        media_url=stored_media_url,
        caption=payload.caption.strip(),
        scheduled_for=scheduled,
        status="scheduled",
        attempts=0,
        next_attempt_at=scheduled,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    audit(db, "post_scheduled", f"{item.id}:{item.media_type}:{item.scheduled_for.isoformat()}")
    return serialize_scheduled_post(item)


@app.post("/api/publishing/posts/{post_id}/publish-now")
def publish_post_now(post_id: int, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    item = db.get(ScheduledPost, post_id)
    if not item or item.status != "scheduled":
        raise HTTPException(status_code=404, detail="Scheduled post not found or no longer pending.")
    item.scheduled_for = datetime.now(timezone.utc).replace(tzinfo=None)
    item.next_attempt_at = item.scheduled_for
    item.locked_until = None
    db.commit()
    audit(db, "post_publish_now_requested", str(post_id))
    return {"ok": True, "status": "queued"}


@app.post("/api/publishing/posts/{post_id}/retry")
def retry_failed_scheduled_post(post_id: int, req: Request, db: Session = Depends(get_db)):
    owner_admin(req)
    protect_browser(req)
    item = db.get(ScheduledPost, post_id)
    if not item or item.status != "failed":
        raise HTTPException(status_code=404, detail="Failed scheduled post not found.")
    item.status = "scheduled"
    item.attempts = 0
    item.scheduled_for = datetime.now(timezone.utc).replace(tzinfo=None)
    item.next_attempt_at = item.scheduled_for
    item.locked_until = None
    item.error = ""
    db.commit()
    audit(db, "scheduled_post_retry_requested", str(post_id))
    return {
        "ok": True,
        "status": "scheduled",
        "warning": "Confirm in Instagram that the post was not published before retrying an expired or ambiguous job.",
    }


@app.delete("/api/publishing/posts/{post_id}")
def cancel_scheduled_post(post_id: int, req: Request, db: Session = Depends(get_db)):
    admin(req, "manage")
    protect_browser(req)
    item = db.get(ScheduledPost, post_id)
    if not item or item.status != "scheduled":
        raise HTTPException(status_code=409, detail="Only pending scheduled posts can be cancelled.")
    item.status = "cancelled"
    db.commit()
    audit(db, "post_cancelled", str(post_id))
    return {"ok": True}


@app.get("/api/instagram/insights")
async def instagram_insights(
    req: Request,
    metrics: str = "reach,follower_count,profile_views,accounts_engaged,total_interactions",
    period: str = "day",
):
    admin(req)
    if not settings.instagram_account_id:
        raise HTTPException(status_code=503, detail="INSTAGRAM_ACCOUNT_ID is not configured.")
    try:
        result = await get_account_insights([value.strip() for value in metrics.split(",")], period)
        return result
    except MetaAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/instagram/media")
async def instagram_media(req: Request, limit: int = 20):
    admin(req)
    if not settings.instagram_account_id:
        raise HTTPException(status_code=503, detail="INSTAGRAM_ACCOUNT_ID is not configured.")
    try:
        return await list_recent_media(limit)
    except MetaAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/instagram/stories")
async def instagram_stories(req: Request, limit: int = 20):
    admin(req)
    if not settings.instagram_account_id:
        raise HTTPException(status_code=503, detail="INSTAGRAM_ACCOUNT_ID is not configured.")
    try:
        return await list_recent_stories(limit)
    except MetaAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/instagram/publishing-quota")
async def instagram_publishing_quota(req: Request):
    admin(req)
    try:
        return await get_publishing_quota()
    except MetaAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/instagram/media/{media_id}/insights")
async def instagram_media_insights(
    media_id: str,
    req: Request,
    metrics: str = "reach,views,likes,comments,saved,shares,total_interactions",
):
    admin(req)
    try:
        return await get_media_insights(media_id, [value.strip() for value in metrics.split(",")])
    except MetaAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/instagram/media/{media_id}/comments")
async def instagram_media_comments(media_id: str, req: Request, limit: int = 50):
    admin(req)
    try:
        return await list_media_comments(media_id, limit)
    except MetaAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/instagram/comments/{comment_id}/reply")
async def instagram_comment_reply(comment_id: str, payload: MessagePayload, req: Request, db: Session = Depends(get_db)):
    admin(req, "operate")
    protect_browser(req)
    try:
        result = await reply_to_comment(comment_id, payload.message)
        audit(db, "instagram_comment_reply", comment_id)
        return {"ok": True, "result": result}
    except MetaAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/webhooks/instagram")
def verify_webhook(req: Request):
    query = req.query_params
    if (
        query.get("hub.mode") == "subscribe"
        and hmac.compare_digest(
            query.get("hub.verify_token", ""),
            settings.meta_verify_token,
        )
    ):
        return PlainTextResponse(query.get("hub.challenge", ""))
    raise HTTPException(status_code=403, detail="Webhook verification failed")


async def process_attachment(db: Session, user_id: str, attachment: dict):
    payload = attachment.get("payload") or {}
    url = payload.get("url") or payload.get("attachment_url")
    kind = str(attachment.get("type") or "file").lower()
    if not url or not safe_media_url(url):
        return f"{kind} attachment received; Meta did not provide a supported media URL."
    data, mime = await download_media(url)
    if kind in ("image", "story_mention"):
        analysis = await inspect_image(data, mime)
    elif kind in ("audio", "voice"):
        extension = voice_extension_for_mime(mime) or ".bin"
        analysis = await transcribe_audio(data, "instagram-voice" + extension, mime)
    elif kind in ("video", "reel"):
        analysis = await inspect_video(data)
    else:
        analysis = "Attachment received (" + mime + "). Automatic analysis is not enabled for this file type."
    db.add(
        MediaAsset(
            user_id=user_id,
            media_type=kind,
            media_url=url,
            mime_type=mime,
            analysis=analysis,
        )
    )
    db.commit()
    return kind.upper() + " analysis: " + analysis


WEBHOOK_QUEUE_MAX_ATTEMPTS = 8
WEBHOOK_QUEUE_BATCH_SIZE = 10
WEBHOOK_QUEUE_LEASE_SECONDS = 1800
WEBHOOK_QUEUE_MAX_PENDING = 5000
WEBHOOK_EVENT_MAX_BYTES = 128 * 1024
WEBHOOK_REQUEST_MAX_BYTES = 1024 * 1024


def instagram_webhook_event_id(event: dict) -> str:
    """Stable key for one Meta messaging event, including events without a message ID."""
    message_id = str((event.get("message") or {}).get("mid") or "").strip()
    if message_id:
        return message_id[:255]
    canonical = json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def utc_naive_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def process_instagram_event(event: dict):
    """Process a single, already-verified webhook event; raise errors for queue retries."""
    if not isinstance(event, dict):
        return
    with Session(engine) as db:
        sender = str((event.get("sender") or {}).get("id") or "").strip()
        message = event.get("message") or {}
        reaction_event = event.get("reaction") or {}
        if sender and reaction_event.get("mid"):
            mid = str(reaction_event["mid"])
            stored = db.scalar(select(Message).where(
                Message.external_id == mid, Message.user_id == sender
            ))
            if stored:
                stored.reaction = (
                    str(reaction_event.get("emoji") or "")
                    if reaction_event.get("action") == "react" else ""
                )
                db.commit()
            return
        if not sender or message.get("is_echo"):
            return

        event_id = instagram_webhook_event_id(event)
        already_ingested = db.get(ProcessedWebhookEvent, event_id)
        existing_inbound = None
        if already_ingested:
            existing_inbound = db.scalar(select(Message).where(
                Message.user_id == sender,
                Message.direction == "in",
                Message.external_id == event_id,
            ))
            # Older deployments may have recorded an empty body event without a
            # corresponding message. It has nothing left to process.
            if not existing_inbound:
                return
            incoming = existing_inbound.text
        else:
            text = str(message.get("text") or "").strip()
            descriptions = []
            attachments = list(message.get("attachments") or [])
            story_ref = (message.get("reply_to") or {}).get("story") or message.get("story") or {}
            if story_ref.get("url") and not attachments:
                attachments.append({"type": "story_mention", "payload": {"url": story_ref["url"]}})

            for attachment in attachments[:5]:
                try:
                    descriptions.append(await process_attachment(db, sender, attachment))
                except Exception as exc:
                    logger.warning("Attachment processing failed: %s", exc.__class__.__name__)
                    descriptions.append(
                        str(attachment.get("type", "file"))
                        + " received; automatic analysis was unavailable."
                    )

            if not text and not descriptions:
                db.add(ProcessedWebhookEvent(event_id=event_id))
                db.commit()
                return

            contact = get_or_create_contact(db, sender)
            normalized = text.casefold().strip()
            if normalized in ("stop", "unsubscribe", "cancel", "opt out", "opt-out"):
                contact.opted_out = True
            elif normalized in ("start", "unstop", "subscribe"):
                contact.opted_out = False

            incoming = text or "User sent media."
            if descriptions:
                incoming += "\\n" + "\\n".join(descriptions)
            db.add(Message(
                user_id=sender,
                direction="in",
                text=incoming,
                external_id=event_id,
            ))
            # This marker makes message ingestion idempotent. If later AI/send work
            # fails, a queue retry reuses the stored inbound message rather than
            # inserting another copy.
            db.add(ProcessedWebhookEvent(event_id=event_id))
            db.commit()

        contact = get_or_create_contact(db, sender)
        text = str(message.get("text") or "").strip()
        auto_reaction = choose_message_reaction(text)
        reaction_automation_enabled = (
            setting(db, "bot_enabled", "true") == "true"
            and setting(db, "human_takeover", "false") != "true"
            and not contact.blocked
            and not contact.opted_out
            and contact.bot_enabled
            and contact.auto_reactions_enabled
        )
        if reaction_automation_enabled and auto_reaction and message.get("mid"):
            try:
                if await send_reaction(sender, str(message["mid"]), auto_reaction):
                    saved_message = db.scalar(select(Message).where(
                        Message.external_id == event_id, Message.user_id == sender
                    ))
                    if saved_message:
                        saved_message.reaction = auto_reaction
                        db.commit()
            except Exception as exc:
                logger.info("Optional auto-reaction skipped: %s", exc.__class__.__name__)

        auto_enabled = (
            setting(db, "bot_enabled", "true") == "true"
            and setting(db, "human_takeover", "false") != "true"
            and not contact.blocked
            and not contact.opted_out
            and contact.bot_enabled
        )
        if not auto_enabled:
            return

        await send_typing_action(sender, "typing_on")
        try:
            output = await make_reply(db, sender, incoming)
            if contact.delay_enabled:
                low = max(0, min(120, int(contact.delay_min_seconds or 0)))
                high = max(low, min(120, int(contact.delay_max_seconds or low)))
                if high > 0:
                    await asyncio.sleep(random.uniform(low, high))
        finally:
            await send_typing_action(sender, "typing_off")
        delivered = await send_text(sender, output)
        db.add(Message(
            user_id=sender,
            direction="out",
            text=output,
            handed_off=not delivered,
        ))
        db.commit()


async def process_instagram_queue_once(limit: int = WEBHOOK_QUEUE_BATCH_SIZE) -> dict:
    """Claim and process durable webhook jobs; atomic leases prevent multi-instance double claims."""
    batch_size = min(max(int(limit), 1), 50)
    now = utc_naive_now()
    eligible = or_(
        and_(
            InstagramWebhookJob.status == "pending",
            InstagramWebhookJob.available_at <= now,
        ),
        and_(
            InstagramWebhookJob.status == "processing",
            InstagramWebhookJob.locked_until.is_not(None),
            InstagramWebhookJob.locked_until <= now,
        ),
    )
    with Session(engine) as db:
        candidates = db.scalars(
            select(InstagramWebhookJob.event_id)
            .where(eligible)
            .order_by(InstagramWebhookJob.received_at.asc())
            .limit(batch_size)
        ).all()
        event_ids = list(candidates)

    result = {"claimed": 0, "processed": 0, "retried": 0, "failed": 0}
    for event_id in event_ids:
        now = utc_naive_now()
        lease_until = now + timedelta(seconds=WEBHOOK_QUEUE_LEASE_SECONDS)
        with Session(engine) as db:
            job = db.get(InstagramWebhookJob, event_id)
            if not job:
                continue
            attempts = int(job.attempts or 0) + 1
            claim = db.execute(
                update(InstagramWebhookJob)
                .where(InstagramWebhookJob.event_id == event_id, eligible)
                .values(
                    status="processing",
                    attempts=attempts,
                    locked_until=lease_until,
                )
            )
            if claim.rowcount != 1:
                db.rollback()
                continue
            payload_text = job.payload
            db.commit()
        result["claimed"] += 1

        try:
            event = json.loads(payload_text)
            await process_instagram_event(event)
        except Exception as exc:
            retry_at = utc_naive_now() + timedelta(
                seconds=min(900, 5 * (2 ** max(0, attempts - 1)))
            )
            final_failure = attempts >= WEBHOOK_QUEUE_MAX_ATTEMPTS
            with Session(engine) as db:
                db.execute(
                    update(InstagramWebhookJob)
                    .where(
                        InstagramWebhookJob.event_id == event_id,
                        InstagramWebhookJob.status == "processing",
                        InstagramWebhookJob.locked_until == lease_until,
                    )
                    .values(
                        status="failed" if final_failure else "pending",
                        available_at=retry_at,
                        locked_until=None,
                        last_error=(exc.__class__.__name__ + ": " + str(exc))[:1000],
                    )
                )
                db.commit()
            logger.warning(
                "Instagram webhook job failed (attempt %s/%s): %s",
                attempts, WEBHOOK_QUEUE_MAX_ATTEMPTS, exc.__class__.__name__,
            )
            result["failed" if final_failure else "retried"] += 1
        else:
            with Session(engine) as db:
                db.execute(
                    update(InstagramWebhookJob)
                    .where(
                        InstagramWebhookJob.event_id == event_id,
                        InstagramWebhookJob.status == "processing",
                        InstagramWebhookJob.locked_until == lease_until,
                    )
                    .values(
                        status="processed",
                        payload="",
                        locked_until=None,
                        last_error="",
                        processed_at=utc_naive_now(),
                    )
                )
                db.commit()
            result["processed"] += 1

    # Processed jobs retain only their idempotency/status metadata. Keep failures
    # long enough for owner review and manual retry, then apply bounded retention.
    retention_now = utc_naive_now()
    with Session(engine) as db:
        db.execute(delete(InstagramWebhookJob).where(
            or_(
                and_(
                    InstagramWebhookJob.status == "processed",
                    InstagramWebhookJob.processed_at < retention_now - timedelta(days=90),
                ),
                and_(
                    InstagramWebhookJob.status == "failed",
                    InstagramWebhookJob.received_at < retention_now - timedelta(days=180),
                ),
            )
        ))
        db.commit()
    return result


async def instagram_webhook_queue_loop():
    """Poll the database-backed inbox; safe to run on more than one app instance."""
    while True:
        try:
            result = await process_instagram_queue_once()
            await asyncio.sleep(0.25 if result["claimed"] else 2)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Instagram webhook queue worker tick failed")
            await asyncio.sleep(5)


@app.get("/api/webhooks/instagram/queue")
def instagram_webhook_queue_status(req: Request, db: Session = Depends(get_db)):
    owner_admin(req)
    counts = {
        str(status): int(count)
        for status, count in db.execute(
            select(InstagramWebhookJob.status, func.count(InstagramWebhookJob.event_id))
            .group_by(InstagramWebhookJob.status)
        ).all()
    }
    failures = db.scalars(
        select(InstagramWebhookJob)
        .where(InstagramWebhookJob.status == "failed")
        .order_by(InstagramWebhookJob.received_at.desc())
        .limit(20)
    ).all()
    return {
        "counts": counts,
        "max_attempts": WEBHOOK_QUEUE_MAX_ATTEMPTS,
        "lease_seconds": WEBHOOK_QUEUE_LEASE_SECONDS,
        "failed": [
            {
                "event_id": item.event_id,
                "user_id": item.user_id,
                "attempts": item.attempts,
                "last_error": item.last_error,
                "received_at": item.received_at.isoformat(),
            }
            for item in failures
        ],
    }


@app.post("/api/webhooks/instagram/queue/{event_id}/retry")
def retry_instagram_webhook_job(
    event_id: str,
    req: Request,
    db: Session = Depends(get_db),
):
    owner_admin(req)
    protect_browser(req)
    item = db.get(InstagramWebhookJob, event_id)
    if not item:
        raise HTTPException(status_code=404, detail="Instagram webhook job not found.")
    if item.status != "failed" or not item.payload:
        raise HTTPException(status_code=409, detail="Only retained failed jobs can be retried.")
    item.status = "pending"
    item.attempts = 0
    item.available_at = utc_naive_now()
    item.locked_until = None
    item.last_error = ""
    db.commit()
    audit(db, "instagram_webhook_job_retried", event_id)
    return {"ok": True, "status": "pending"}


@app.post("/webhooks/instagram")
async def instagram_webhook(req: Request, db: Session = Depends(get_db)):
    raw_buffer = bytearray()
    async for chunk in req.stream():
        raw_buffer.extend(chunk)
        if len(raw_buffer) > WEBHOOK_REQUEST_MAX_BYTES:
            raise HTTPException(status_code=413, detail="Instagram webhook payload is too large.")
    raw = bytes(raw_buffer)
    if not settings.meta_app_secret:
        raise HTTPException(status_code=503, detail="META_APP_SECRET is not configured")
    expected = "sha256=" + hmac.new(
        settings.meta_app_secret.encode("utf-8"), raw, hashlib.sha256
    ).hexdigest()
    supplied = req.headers.get("x-hub-signature-256", "")
    if not hmac.compare_digest(expected, supplied):
        raise HTTPException(status_code=403, detail="Invalid webhook signature")
    try:
        body = json.loads(raw)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid webhook JSON")
    if not isinstance(body, dict) or not isinstance(body.get("entry", []), list):
        raise HTTPException(status_code=400, detail="Invalid Instagram webhook payload.")

    events = []
    for entry in body.get("entry", []):
        if not isinstance(entry, dict):
            raise HTTPException(status_code=400, detail="Invalid Instagram webhook entry.")
        messaging = entry.get("messaging", [])
        if not isinstance(messaging, list):
            raise HTTPException(status_code=400, detail="Invalid Instagram messaging event list.")
        for event in messaging:
            if not isinstance(event, dict):
                raise HTTPException(status_code=400, detail="Invalid Instagram messaging event.")
            sender = event.get("sender")
            if sender is None:
                continue
            if not isinstance(sender, dict):
                raise HTTPException(status_code=400, detail="Invalid Instagram event sender.")
            if not sender.get("id"):
                continue
            message = event.get("message") or {}
            reaction = event.get("reaction") or {}
            if not isinstance(message, dict) or not isinstance(reaction, dict):
                raise HTTPException(status_code=400, detail="Invalid Instagram event message/reaction.")
            encoded = json.dumps(event, separators=(",", ":"), ensure_ascii=False)
            if len(encoded.encode("utf-8")) > WEBHOOK_EVENT_MAX_BYTES:
                raise HTTPException(status_code=413, detail="A messaging event exceeds the event size limit.")
            events.append((event, encoded))
    if len(events) > 200:
        raise HTTPException(status_code=413, detail="Too many Instagram webhook events in one request.")

    pending_count = int(db.scalar(
        select(func.count(InstagramWebhookJob.event_id)).where(
            InstagramWebhookJob.status.in_(("pending", "processing"))
        )
    ) or 0)
    # Count only genuinely new/requeueable IDs against capacity. Provider
    # redeliveries that are already pending or processed must still be acked
    # while the queue is full, otherwise retry storms can never drain.
    capacity_ids = set()
    for event, _encoded in events:
        event_id = instagram_webhook_event_id(event)
        existing = db.get(InstagramWebhookJob, event_id)
        if existing:
            if existing.status == "failed" and existing.payload:
                capacity_ids.add(event_id)
        elif not db.get(ProcessedWebhookEvent, event_id):
            capacity_ids.add(event_id)
    if pending_count + len(capacity_ids) > WEBHOOK_QUEUE_MAX_PENDING:
        raise HTTPException(
            status_code=503,
            detail="Instagram webhook queue is at capacity; Meta should retry this delivery.",
            headers={"Retry-After": "30"},
        )

    now = utc_naive_now()
    queued = 0
    duplicates = 0
    for event, encoded in events:
        event_id = instagram_webhook_event_id(event)
        user_id = str((event.get("sender") or {}).get("id") or "").strip()[:160]
        existing = db.get(InstagramWebhookJob, event_id)
        if existing:
            if existing.status == "failed" and existing.payload:
                existing.status = "pending"
                existing.attempts = 0
                existing.available_at = now
                existing.locked_until = None
                existing.last_error = ""
                queued += 1
            else:
                duplicates += 1
            continue
        # Older processed events may outlive the compact queue metadata row. Do
        # not replay their auto-replies if Meta redelivers an old webhook later.
        if db.get(ProcessedWebhookEvent, event_id):
            duplicates += 1
            continue
        try:
            with db.begin_nested():
                db.add(InstagramWebhookJob(
                    event_id=event_id,
                    user_id=user_id,
                    payload=encoded,
                    status="pending",
                    attempts=0,
                    available_at=now,
                    received_at=now,
                ))
                db.flush()
            queued += 1
        except IntegrityError:
            duplicates += 1
    db.commit()
    return {
        "status": "accepted",
        "queued_events": queued,
        "duplicate_events": duplicates,
    }
