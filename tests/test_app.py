from fastapi.testclient import TestClient

from app.main import app, choose_message_reaction
from app.media import safe_media_url
from app.meta_api import MetaAPIError, graph_base, is_public_https_url, parse_carousel_items
from app.entertainment import reply

client = TestClient(app)


def test_schema_migrations_upgrade_legacy_tables_and_are_idempotent(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from app.migrations import MIGRATIONS, run_migrations

    database = tmp_path / "legacy-schema.db"
    bind = create_engine("sqlite:///" + str(database))
    with bind.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, user_id VARCHAR(160), "
            "direction VARCHAR(12), text TEXT, created_at DATETIME, handed_off BOOLEAN)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE contacts (user_id VARCHAR(160) PRIMARY KEY, "
            "display_name VARCHAR(160), note TEXT, tags VARCHAR(500), blocked BOOLEAN)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE scheduled_posts (id INTEGER PRIMARY KEY, media_type VARCHAR(20), "
            "media_url TEXT, caption TEXT, scheduled_for DATETIME, status VARCHAR(20), "
            "container_id VARCHAR(160), published_media_id VARCHAR(160), permalink TEXT, "
            "error TEXT, created_at DATETIME, updated_at DATETIME)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE safepay_webhook_events (event_id VARCHAR(160) PRIMARY KEY, "
            "event_type VARCHAR(100), payload TEXT, attempts INTEGER, last_error TEXT, "
            "received_at DATETIME, processed_at DATETIME)"
        )
        connection.exec_driver_sql(
            "INSERT INTO safepay_webhook_events "
            "(event_id,event_type,payload,attempts,last_error,received_at,processed_at) "
            "VALUES ('old-processed','subscription.created','{}',1,'','2026-01-01','2026-01-01')"
        )
        connection.exec_driver_sql(
            "INSERT INTO safepay_webhook_events "
            "(event_id,event_type,payload,attempts,last_error,received_at,processed_at) "
            "VALUES ('old-pending','subscription.created','{}',0,'','2026-01-01',NULL)"
        )

    first = run_migrations(bind)
    assert first == [version for version, _ in MIGRATIONS]
    message_columns = {item["name"] for item in inspect(bind).get_columns("messages")}
    contact_columns = {item["name"] for item in inspect(bind).get_columns("contacts")}
    scheduled_columns = {item["name"] for item in inspect(bind).get_columns("scheduled_posts")}
    assert {"external_id", "reaction", "pinned", "saved"} <= message_columns
    assert {"bot_enabled", "memory_summary", "chat_style", "follow_up_at"} <= contact_columns
    assert {"attempts", "next_attempt_at", "locked_until"} <= scheduled_columns
    assert inspect(bind).has_table("instagram_webhook_jobs")
    safepay_columns = {
        item["name"] for item in inspect(bind).get_columns("safepay_webhook_events")
    }
    assert {"status", "next_attempt_at", "locked_until"} <= safepay_columns
    with bind.connect() as connection:
        states = dict(connection.execute(
            text("SELECT event_id, status FROM safepay_webhook_events")
        ).all())
    assert states == {"old-processed": "processed", "old-pending": "pending"}

    second = run_migrations(bind)
    assert second == []
    with bind.connect() as connection:
        versions = connection.execute(text("SELECT version FROM schema_migrations ORDER BY version")).scalars().all()
    assert versions == [version for version, _ in MIGRATIONS]
    bind.dispose()


def test_health_is_public_and_minimal():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_security_headers_and_private_response_caching():
    response = client.get("/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    private = client.get("/api/dashboard")
    assert private.headers["cache-control"].startswith("no-store")


def test_production_security_config_rejects_example_credentials(monkeypatch):
    from app.config import settings
    from app.main import production_security_issues

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "secret_key", "change-me")
    monkeypatch.setattr(settings, "admin_password", "change-this-password")
    issues = production_security_issues()
    assert any("SECRET_KEY" in issue for issue in issues)
    assert any("ADMIN_PASSWORD" in issue for issue in issues)

    monkeypatch.setattr(settings, "secret_key", "s" * 48)
    monkeypatch.setattr(settings, "admin_password", "private-strong-password")
    assert production_security_issues() == []


def test_login_rejects_cross_origin_post():
    response = client.post(
        "/login",
        data={"username": "admin", "password": "irrelevant"},
        headers={"Origin": "https://attacker.example"},
        follow_redirects=False,
    )
    assert response.status_code == 403


def test_admin_api_requires_login():
    response = client.get("/api/dashboard")
    assert response.status_code == 401

def test_instagram_webhook_persists_signed_events_and_deduplicates(monkeypatch):
    import hashlib
    import hmac
    import json
    import uuid
    from app.config import settings
    from app.db import SessionLocal
    from app.models import InstagramWebhookJob, ProcessedWebhookEvent

    secret = "instagram-webhook-test-secret"
    message_id = "m-durable-" + uuid.uuid4().hex
    event = {"sender": {"id": "webhook-user"}, "message": {"mid": message_id, "text": "hello"}}
    raw = json.dumps({"object": "instagram", "entry": [{"messaging": [event]}]}, separators=(",", ":")).encode()
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    monkeypatch.setattr(settings, "meta_app_secret", secret)

    invalid = client.post("/webhooks/instagram", content=raw, headers={
        "X-Hub-Signature-256": "sha256=" + "0" * 64
    })
    assert invalid.status_code == 403

    headers = {"Content-Type": "application/json", "X-Hub-Signature-256": signature}
    accepted = client.post("/webhooks/instagram", content=raw, headers=headers)
    assert accepted.status_code == 200
    assert accepted.json() == {
        "status": "accepted", "queued_events": 1, "duplicate_events": 0
    }
    duplicate = client.post("/webhooks/instagram", content=raw, headers=headers)
    assert duplicate.status_code == 200
    assert duplicate.json() == {
        "status": "accepted", "queued_events": 0, "duplicate_events": 1
    }

    from app.main import instagram_webhook_event_id
    with SessionLocal() as db:
        job = db.get(InstagramWebhookJob, instagram_webhook_event_id(event))
        assert job is not None
        assert job.status == "pending"
        assert job.attempts == 0
        assert json.loads(job.payload) == event
        db.delete(job)
        db.add(ProcessedWebhookEvent(event_id=message_id))
        db.commit()

    redelivered_after_cleanup = client.post("/webhooks/instagram", content=raw, headers=headers)
    assert redelivered_after_cleanup.status_code == 200
    assert redelivered_after_cleanup.json() == {
        "status": "accepted", "queued_events": 0, "duplicate_events": 1
    }


def test_instagram_webhook_full_queue_still_acknowledges_duplicate_deliveries(monkeypatch):
    import hashlib
    import hmac
    import json
    import uuid
    import app.main as main_module
    from app.config import settings
    from app.db import SessionLocal
    from app.models import InstagramWebhookJob

    secret = "instagram-full-queue-test-secret"
    message_id = "m-existing-pending-" + uuid.uuid4().hex
    event = {"sender": {"id": "capacity-user"}, "message": {"mid": message_id, "text": "hello"}}
    raw = json.dumps({"object": "instagram", "entry": [{"messaging": [event]}]}, separators=(",", ":")).encode()
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    monkeypatch.setattr(settings, "meta_app_secret", secret)
    monkeypatch.setattr(main_module, "WEBHOOK_QUEUE_MAX_PENDING", 1)

    with SessionLocal() as db:
        db.add(InstagramWebhookJob(
            event_id=message_id,
            user_id="capacity-user",
            payload=json.dumps(event),
            status="pending",
            attempts=0,
            available_at=main_module.utc_naive_now(),
        ))
        db.commit()

    response = client.post("/webhooks/instagram", content=raw, headers={
        "Content-Type": "application/json",
        "X-Hub-Signature-256": signature,
    })
    assert response.status_code == 200
    assert response.json() == {
        "status": "accepted", "queued_events": 0, "duplicate_events": 1
    }

    new_event = {"sender": {"id": "capacity-user"}, "message": {"mid": "m-new-" + uuid.uuid4().hex, "text": "new"}}
    new_raw = json.dumps({"object": "instagram", "entry": [{"messaging": [new_event]}]}, separators=(",", ":")).encode()
    new_signature = "sha256=" + hmac.new(secret.encode(), new_raw, hashlib.sha256).hexdigest()
    rejected = client.post("/webhooks/instagram", content=new_raw, headers={
        "Content-Type": "application/json",
        "X-Hub-Signature-256": new_signature,
    })
    assert rejected.status_code == 503
    assert rejected.headers["retry-after"] == "30"
    with SessionLocal() as db:
        db.query(InstagramWebhookJob).filter_by(event_id=message_id).delete()
        db.commit()


def test_instagram_webhook_queue_retries_and_completes_jobs(monkeypatch):
    import asyncio
    import json
    import uuid
    import app.main as main_module
    from app.db import SessionLocal
    from app.models import InstagramWebhookJob

    event_id = "queue-test-" + uuid.uuid4().hex
    event = {"sender": {"id": "queue-user"}, "message": {"mid": event_id, "text": "hello"}}
    with SessionLocal() as db:
        db.add(InstagramWebhookJob(
            event_id=event_id,
            user_id="queue-user",
            payload=json.dumps(event),
            status="pending",
            attempts=0,
            available_at=main_module.utc_naive_now() - main_module.timedelta(seconds=1),
        ))
        db.commit()

    calls = []
    async def transient_then_success(value):
        calls.append(value)
        if len(calls) == 1:
            raise RuntimeError("temporary provider failure")

    monkeypatch.setattr(main_module, "process_instagram_event", transient_then_success)
    first = asyncio.run(main_module.process_instagram_queue_once(limit=1))
    assert first["retried"] == 1
    with SessionLocal() as db:
        job = db.get(InstagramWebhookJob, event_id)
        assert job.status == "pending"
        assert job.attempts == 1
        assert "temporary provider failure" in job.last_error
        job.available_at = main_module.utc_naive_now() - main_module.timedelta(seconds=1)
        db.commit()

    second = asyncio.run(main_module.process_instagram_queue_once(limit=1))
    assert second["processed"] == 1
    assert len(calls) == 2
    with SessionLocal() as db:
        job = db.get(InstagramWebhookJob, event_id)
        assert job.status == "processed"
        assert job.attempts == 2
        assert job.payload == ""
        db.delete(job)
        db.commit()


def test_instagram_webhook_queue_owner_can_inspect_and_retry_failed_jobs():
    import json
    import uuid
    from app.db import SessionLocal
    from app.models import InstagramWebhookJob

    event_id = "queue-admin-test-" + uuid.uuid4().hex
    with SessionLocal() as db:
        db.add(InstagramWebhookJob(
            event_id=event_id,
            user_id="queue-admin-user",
            payload=json.dumps({"sender": {"id": "queue-admin-user"}, "message": {"mid": event_id}}),
            status="failed",
            attempts=8,
            available_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).replace(tzinfo=None),
            last_error="temporary failure",
        ))
        db.commit()

    owner = _owner_client()
    summary = owner.get("/api/webhooks/instagram/queue")
    assert summary.status_code == 200
    assert any(item["event_id"] == event_id for item in summary.json()["failed"])
    retried = owner.post(f"/api/webhooks/instagram/queue/{event_id}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "pending"
    with SessionLocal() as db:
        job = db.get(InstagramWebhookJob, event_id)
        assert job.status == "pending"
        assert job.attempts == 0
        assert job.last_error == ""
        db.delete(job)
        db.commit()


def test_scheduled_post_retries_transient_failures_then_publishes(monkeypatch):
    import asyncio
    import uuid
    import app.scheduler as scheduler
    from datetime import datetime, timedelta, timezone
    from app.db import SessionLocal
    from app.models import ScheduledPost

    post_id = None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with SessionLocal() as db:
        post = ScheduledPost(
            media_type="IMAGE",
            media_url="https://example.com/retry-image.jpg",
            caption="retry scheduler test",
            scheduled_for=now - timedelta(minutes=5),
            next_attempt_at=now - timedelta(minutes=5),
            status="scheduled",
        )
        db.add(post)
        db.commit()
        post_id = post.id

    calls = []
    async def transient_then_success(*args):
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("temporary publish failure")
        return {
            "container_id": "container-success",
            "media_id": "media-success",
            "permalink": "https://instagram.com/p/success",
            "config_issue": "",
        }

    monkeypatch.setattr(scheduler, "publish_image_or_reel", transient_then_success)
    assert asyncio.run(scheduler.process_scheduled_post(post_id)) is True
    with SessionLocal() as db:
        post = db.get(ScheduledPost, post_id)
        assert post.status == "scheduled"
        assert post.attempts == 1
        assert post.next_attempt_at > scheduler.utc_naive()
        post.next_attempt_at = scheduler.utc_naive() - timedelta(seconds=1)
        db.commit()

    assert asyncio.run(scheduler.process_scheduled_post(post_id)) is True
    assert len(calls) == 2
    with SessionLocal() as db:
        post = db.get(ScheduledPost, post_id)
        assert post.status == "published"
        assert post.attempts == 2
        assert post.locked_until is None
        assert post.next_attempt_at is None
        assert post.published_media_id == "media-success"
        db.delete(post)
        db.commit()


def test_expired_scheduled_post_lease_is_failed_for_manual_review():
    import uuid
    from datetime import datetime, timedelta, timezone
    from app.db import SessionLocal
    from app.models import ScheduledPost
    from app.scheduler import recover_expired_processing_posts

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with SessionLocal() as db:
        post = ScheduledPost(
            media_type="IMAGE",
            media_url="https://example.com/possibly-published.jpg",
            caption="stale lease test",
            scheduled_for=now - timedelta(hours=2),
            status="processing",
            attempts=1,
            locked_until=now - timedelta(seconds=5),
            updated_at=now - timedelta(hours=1),
        )
        db.add(post)
        db.commit()
        post_id = post.id

    recovered = recover_expired_processing_posts(now)
    assert recovered >= 1
    with SessionLocal() as db:
        post = db.get(ScheduledPost, post_id)
        assert post.status == "failed"
        assert post.locked_until is None
        assert "Check the Instagram account" in post.error
        db.delete(post)
        db.commit()


def test_media_host_allowlist():
    assert safe_media_url("https://scontent.xx.fbcdn.net/media.jpg")
    assert safe_media_url("https://lookaside.fbsbx.com/media")
    assert safe_media_url("https://scontent.cdninstagram.com/media.jpg")
    assert safe_media_url("https://graph.facebook.com/v23.0/media")


def test_media_host_allowlist_rejects_spoofing_and_non_https():
    assert not safe_media_url("http://fbcdn.net/image.jpg")
    assert not safe_media_url("https://facebook.com.attacker.example/image.jpg")
    assert not safe_media_url("https://evilfacebook.com/image.jpg")
    assert not safe_media_url("https://user@facebook.com/image.jpg")
    assert not safe_media_url("javascript:alert(1)")


def test_parameterized_entertainment_commands():
    assert "Usage" not in reply("/choose tea | coffee")
    assert "compatibility" in reply("/ship Alex | Sam")
    assert "%" in reply("/rate my vibe")
    assert "/faq" in reply("/help") or "/joke" in reply("/help")



def test_public_media_url_validation():
    assert is_public_https_url("https://cdn.example.com/post.jpg")
    assert is_public_https_url("https://media.example.org/reel.mp4")
    assert not is_public_https_url("http://cdn.example.com/post.jpg")
    assert not is_public_https_url("https://localhost/post.jpg")
    assert not is_public_https_url("https://127.0.0.1/private.jpg")
    assert not is_public_https_url("https://user:pass@example.com/private.jpg")


def test_meta_graph_host_allowlist(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "meta_api_host", "graph.facebook.com")
    assert graph_base().endswith("/" + settings.meta_graph_version)
    monkeypatch.setattr(settings, "meta_api_host", "evil.example")
    try:
        graph_base()
        assert False, "invalid graph host must be rejected"
    except MetaAPIError:
        pass



def test_carousel_validation_supports_ten_items_and_rejects_eleven():
    import json

    ten = [
        {"media_type": "IMAGE", "media_url": f"https://cdn.example.com/{index}.jpg"}
        for index in range(10)
    ]
    assert len(parse_carousel_items(json.dumps(ten))) == 10

    eleven = ten + [{"media_type": "VIDEO", "media_url": "https://cdn.example.com/clip.mp4"}]
    try:
        parse_carousel_items(json.dumps(eleven))
        assert False, "eleven carousel items must be rejected"
    except MetaAPIError:
        pass


def test_carousel_rejects_unsupported_item_and_private_url():
    import json

    unsupported = [{"media_type": "REELS", "media_url": "https://cdn.example.com/clip.mp4"}] * 2
    private_url = [
        {"media_type": "IMAGE", "media_url": "https://cdn.example.com/a.jpg"},
        {"media_type": "VIDEO", "media_url": "https://127.0.0.1/private.mp4"},
    ]
    for items in (unsupported, private_url):
        try:
            parse_carousel_items(json.dumps(items))
            assert False, "invalid carousel item must be rejected"
        except MetaAPIError:
            pass



def test_creator_assistant_endpoint_requires_admin_login():
    response = client.post(
        "/api/ai/creator-assistant",
        json={"task": "caption", "brief": "Pakistani student memes", "tone": "funny"},
    )
    assert response.status_code == 401


def test_creator_assistant_payload_validation():
    from pydantic import ValidationError
    from app.main import CreatorAssistantPayload

    valid = CreatorAssistantPayload(
        task="reel_script",
        brief="A funny day at university",
        tone="funny",
    )
    assert valid.task == "reel_script"
    try:
        CreatorAssistantPayload(task="hack", brief="test", tone="friendly")
        assert False, "unknown creator task must be rejected"
    except ValidationError:
        pass



def test_contextual_reactions_are_selective():
    assert choose_message_reaction("hahaha that was hilarious 😂") == "😂"
    assert choose_message_reaction("Thank you so much") == "❤️"
    assert choose_message_reaction("Congratulations on your new job!") == "🎉"
    assert choose_message_reaction("Wow omg") == "😮"


def test_contextual_reactions_skip_questions_and_sensitive_messages():
    assert choose_message_reaction("Can you help me?") is None
    assert choose_message_reaction("I'm sad and I miss you") is None
    assert choose_message_reaction("Please stop") is None
    assert choose_message_reaction("Here is the link https://example.com") is None


def test_reaction_endpoint_requires_admin_login():
    response = client.post(
        "/api/conversations/123/messages/1/reaction",
        json={"emoji": "❤️"},
    )
    assert response.status_code == 401


def test_expanded_reaction_catalog_accepts_varied_emoji():
    from app.main import ReactionPayload
    assert ReactionPayload(emoji="🫶").emoji == "🫶"
    assert ReactionPayload(emoji="🪩").emoji == "🪩"
    assert ReactionPayload(emoji="💀").emoji == "💀"


def test_contact_delay_is_opt_in_and_validated():
    from app.main import ContactPayload
    from pydantic import ValidationError

    payload = ContactPayload(delay_enabled=True, delay_min_seconds=4, delay_max_seconds=15)
    assert payload.delay_enabled is True
    assert payload.delay_min_seconds == 4
    assert payload.delay_max_seconds == 15
    try:
        ContactPayload(delay_min_seconds=121)
        assert False, "delay must be capped at 120 seconds"
    except ValidationError:
        pass


def test_contact_memory_has_a_bounded_size():
    from app.main import ContactPayload
    from pydantic import ValidationError

    assert ContactPayload(memory_summary="likes Roman Urdu and short replies").memory_summary
    try:
        ContactPayload(memory_summary="x" * 5001)
        assert False, "memory summary must be bounded"
    except ValidationError:
        pass



def test_typing_payload_only_accepts_supported_actions():
    from app.main import TypingPayload
    from pydantic import ValidationError

    assert TypingPayload(action="typing_on").action == "typing_on"
    assert TypingPayload(action="typing_off").action == "typing_off"
    try:
        TypingPayload(action="typing")
        assert False, "unknown typing actions must be rejected"
    except ValidationError:
        pass


def test_message_flags_payload_accepts_independent_updates():
    from app.main import MessageFlagsPayload
    from pydantic import ValidationError

    assert MessageFlagsPayload(pinned=True).pinned is True
    assert MessageFlagsPayload(saved=False).saved is False
    assert MessageFlagsPayload(pinned=True, saved=False).saved is False
    try:
        MessageFlagsPayload(unknown=True)
        assert False, "unknown message flags must be rejected"
    except ValidationError:
        pass


def test_forward_payload_requires_destination_and_bounds_note():
    from app.main import ForwardPayload
    from pydantic import ValidationError

    assert ForwardPayload(recipient_id="123").recipient_id == "123"
    try:
        ForwardPayload(recipient_id="", note="x")
        assert False, "empty destination must be rejected"
    except ValidationError:
        pass
    try:
        ForwardPayload(recipient_id="123", note="x" * 501)
        assert False, "forward note must be bounded"
    except ValidationError:
        pass


def test_forward_and_read_endpoints_require_admin():
    assert client.post(
        "/api/conversations/source/messages/1/forward",
        json={"recipient_id": "destination"},
    ).status_code == 401
    assert client.post("/api/conversations/source/read").status_code == 401


def test_contact_can_override_or_inherit_global_chat_style():
    from app.main import ContactPayload
    from pydantic import ValidationError

    assert ContactPayload(chat_style="gojo_vibe").chat_style == "gojo_vibe"
    assert ContactPayload(chat_style="global").chat_style == "global"
    try:
        ContactPayload(chat_style="unknown_persona")
        assert False, "unsupported contact personality must be rejected"
    except ValidationError:
        pass


def test_per_contact_bot_toggle_defaults_on_and_is_boolean():
    from app.main import ContactPayload
    from pydantic import ValidationError

    assert ContactPayload(bot_enabled=True).bot_enabled is True
    assert ContactPayload(bot_enabled=False).bot_enabled is False
    try:
        ContactPayload(bot_enabled="sometimes")
        assert False, "per-contact bot toggle must be a boolean"
    except ValidationError:
        pass


def test_voice_upload_mime_allowlist():
    from app.media import voice_extension_for_mime

    assert voice_extension_for_mime("audio/webm;codecs=opus") == ".webm"
    assert voice_extension_for_mime("audio/mp4") == ".m4a"
    assert voice_extension_for_mime("audio/mpeg") == ".mp3"
    assert voice_extension_for_mime("application/octet-stream") is None
    assert voice_extension_for_mime("text/html") is None


def test_voice_upload_and_public_media_require_valid_access():
    response = client.post(
        "/api/conversations/123/voice",
        files={"upload": ("voice.webm", b"voice", "audio/webm")},
    )
    assert response.status_code == 401
    assert client.get("/media/not-a-valid-token").status_code == 404

def test_voice_audio_normalization_falls_back_without_ffmpeg(monkeypatch):
    from app.media import normalize_voice_audio

    def unavailable(*args, **kwargs):
        raise FileNotFoundError("ffmpeg not installed")

    monkeypatch.setattr("app.media.subprocess.run", unavailable)
    data, mime, extension = normalize_voice_audio(b"webm-audio", "audio/webm;codecs=opus")
    assert (data, mime, extension) == (b"webm-audio", "audio/webm", ".webm")


def test_voice_audio_normalization_uses_mp3_when_ffmpeg_succeeds(monkeypatch):
    from types import SimpleNamespace
    from app.media import normalize_voice_audio

    monkeypatch.setattr("app.media.subprocess.run", lambda *a, **k: SimpleNamespace(stdout=b"mp3-audio"))
    data, mime, extension = normalize_voice_audio(b"webm-audio", "audio/webm")
    assert (data, mime, extension) == (b"mp3-audio", "audio/mpeg", ".mp3")


def test_voice_audio_rejects_empty_and_unsupported_input():
    from app.media import normalize_voice_audio

    for data, mime in ((b"", "audio/webm"), (b"data", "application/octet-stream")):
        try:
            normalize_voice_audio(data, mime)
            assert False, "invalid voice input must be rejected"
        except ValueError:
            pass


def test_contact_auto_reactions_setting_defaults_on_and_can_be_disabled():
    from app.models import Contact
    from app.main import ContactPayload

    assert Contact.__table__.columns["auto_reactions_enabled"].default.arg is True
    assert ContactPayload(auto_reactions_enabled=False).auto_reactions_enabled is False



def test_voice_retention_cleanup_only_removes_expired_app_voice_files(tmp_path):
    import os
    from app.media import cleanup_voice_uploads

    old_token = "a" * 32
    recent_token = "b" * 32
    old_file = tmp_path / (old_token + ".mp3")
    recent_file = tmp_path / (recent_token + ".webm")
    unrelated = tmp_path / "important.mp3"
    old_file.write_bytes(b"old-audio")
    recent_file.write_bytes(b"new-audio")
    unrelated.write_bytes(b"keep")
    now = 2_000_000_000
    os.utime(old_file, (now - 40 * 86400, now - 40 * 86400))
    os.utime(recent_file, (now - 2 * 86400, now - 2 * 86400))
    result = cleanup_voice_uploads(tmp_path, 30, now=now)

    assert result == {"deleted_files": 1, "deleted_bytes": len(b"old-audio"), "disabled": False}
    assert not old_file.exists()
    assert recent_file.exists()
    assert unrelated.exists()


def test_voice_retention_zero_disables_cleanup(tmp_path):
    from app.media import cleanup_voice_uploads

    token_file = tmp_path / ("c" * 32 + ".mp3")
    token_file.write_bytes(b"keep")
    result = cleanup_voice_uploads(tmp_path, 0)

    assert result["disabled"] is True
    assert token_file.exists()


def test_transcription_uses_detected_audio_mime(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app.media import transcribe_audio

    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"text": "hello"}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, *args, **kwargs):
            captured.update(kwargs)
            return FakeResponse()

    monkeypatch.setattr("app.media.settings.ai_api_key", "test-key")
    monkeypatch.setattr("app.media.httpx.AsyncClient", FakeClient)
    result = asyncio.run(transcribe_audio(b"audio", "voice.mp4", "audio/mp4"))

    assert result == "hello"
    assert captured["files"]["file"] == ("voice.mp4", b"audio", "audio/mp4")



def test_archive_search_and_export_require_admin_login():
    assert client.get("/api/search?q=hello").status_code == 401
    assert client.get("/api/export").status_code == 401


def test_archive_search_rejects_too_short_query_after_login():
    from app.config import settings
    from app.main import signer

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.get("/api/search?q=x")
        assert response.status_code == 422



def test_archive_import_requires_admin_login():
    assert client.post("/api/import", content='{"schema_version":1}').status_code == 401


def test_archive_import_rejects_unknown_schema_after_login():
    from app.config import settings
    from app.main import signer

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/import", json={"schema_version": 999})
        assert response.status_code == 422


def test_archive_import_merges_contacts_and_pauses_scheduled_posts():
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact, ScheduledPost

    payload = {
        "schema_version": 1,
        "contacts": [{"user_id": "restore-contact", "display_name": "Restored", "memory_summary": "likes music", "priority": "urgent", "snoozed_until": "2030-01-01T12:00:00+00:00"}],
        "messages": [{"user_id": "restore-contact", "direction": "in", "text": "hello"}],
        "scheduled_posts": [{"media_type": "IMAGE", "media_url": "https://example.com/image.jpg",
                             "caption": "restore test", "scheduled_for": "2030-01-01T12:00:00"}],
    }
    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/import", json=payload)
        assert response.status_code == 200
        assert response.json()["imported"]["contacts"] == 1
        assert response.json()["scheduled_posts_paused"] == 1
    with SessionLocal() as db:
        contact = db.get(Contact, "restore-contact")
        assert contact.display_name == "Restored"
        assert contact.memory_summary == "likes music"
        assert contact.priority == "urgent"
        assert contact.snoozed_until is not None
        post = db.query(ScheduledPost).filter_by(caption="restore test").one()
        assert post.status == "paused_import"

def test_bulk_contact_actions_require_admin():
    response = client.post("/api/contacts/bulk", json={"user_ids": ["bulk-a"], "action": "bot_off"})
    assert response.status_code == 401


def test_bulk_contact_action_updates_multiple_contacts_and_audits():
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact, AuditEvent

    with SessionLocal() as db:
        db.add_all([Contact(user_id="bulk-a"), Contact(user_id="bulk-b")])
        db.commit()

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/contacts/bulk", json={
            "user_ids": ["bulk-a", "bulk-b", "bulk-a"], "action": "add_tag", "tag": "vip"
        })
        assert response.status_code == 200
        assert response.json()["updated"] == 2

        response = authenticated.post("/api/contacts/bulk", json={
            "user_ids": ["bulk-a", "bulk-b"], "action": "bot_off"
        })
        assert response.status_code == 200
        assert response.json()["updated"] == 2

    with SessionLocal() as db:
        for user_id in ("bulk-a", "bulk-b"):
            item = db.get(Contact, user_id)
            assert item.bot_enabled is False
            assert item.tags == "vip"
        assert db.query(AuditEvent).filter_by(action="bulk_contact_action").count() >= 2


def test_bulk_contact_action_rejects_missing_contacts_without_partial_update():
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact

    with SessionLocal() as db:
        db.add(Contact(user_id="bulk-existing"))
        db.commit()

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/contacts/bulk", json={
            "user_ids": ["bulk-existing", "bulk-missing"], "action": "block"
        })
        assert response.status_code == 404

    with SessionLocal() as db:
        assert db.get(Contact, "bulk-existing").blocked is False


def test_bulk_contact_action_validates_tag_and_batch_size():
    from app.config import settings
    from app.main import signer

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        missing_tag = authenticated.post("/api/contacts/bulk", json={
            "user_ids": ["someone"], "action": "add_tag"
        })
        too_many = authenticated.post("/api/contacts/bulk", json={
            "user_ids": [f"user-{i}" for i in range(101)], "action": "bot_off"
        })
        assert missing_tag.status_code == 422
        assert too_many.status_code == 422


def test_bulk_message_flags_pin_and_save_multiple_messages():
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Message

    with SessionLocal() as db:
        first = Message(user_id="bulk-msg-a", direction="in", text="one")
        second = Message(user_id="bulk-msg-b", direction="out", text="two")
        db.add_all([first, second])
        db.commit()
        ids = [first.id, second.id]

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/messages/bulk/flags", json={
            "message_ids": ids + [ids[0]], "pinned": True, "saved": True
        })
        assert response.status_code == 200
        assert response.json()["updated"] == 2

    with SessionLocal() as db:
        for message_id in ids:
            item = db.get(Message, message_id)
            assert item.pinned is True and item.saved is True


def test_bulk_message_flags_reject_missing_ids_without_partial_update():
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Message

    with SessionLocal() as db:
        item = Message(user_id="bulk-msg-safe", direction="in", text="keep")
        db.add(item)
        db.commit()
        message_id = item.id

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/messages/bulk/flags", json={
            "message_ids": [message_id, 99999999], "pinned": True
        })
        assert response.status_code == 404

    with SessionLocal() as db:
        assert db.get(Message, message_id).pinned is False



def test_threads_expose_bulk_filter_contact_state():
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact, Message

    with SessionLocal() as db:
        db.add(Contact(user_id="bulk-ui-contact", bot_enabled=False, tags="vip, creator", blocked=True))
        db.add(Message(user_id="bulk-ui-contact", direction="in", text="hello"))
        db.commit()

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.get("/api/threads")
        assert response.status_code == 200
        item = next(row for row in response.json() if row["user"] == "bulk-ui-contact")
        assert item["blocked"] is True
        assert item["bot_enabled"] is False
        assert item["tags"] == "vip, creator"


def test_contact_priority_and_snooze_are_persisted_and_exposed_in_threads():
    from datetime import datetime, timedelta, timezone
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact, Message

    until = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
    with SessionLocal() as db:
        db.add(Contact(user_id="priority-contact"))
        db.add(Message(user_id="priority-contact", direction="in", text="urgent request"))
        db.commit()
    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.put("/api/contacts/priority-contact", json={"priority": "urgent", "snoozed_until": until})
        assert response.status_code == 200
        threads = authenticated.get("/api/threads")
        item = next(row for row in threads.json() if row["user"] == "priority-contact")
        assert item["priority"] == "urgent"
        assert item["snoozed_until"] is not None
        response = authenticated.put("/api/contacts/priority-contact", json={"snoozed_until": None})
        assert response.status_code == 200
    with SessionLocal() as db:
        contact = db.get(Contact, "priority-contact")
        assert contact.priority == "urgent"
        assert contact.snoozed_until is None


def test_contact_priority_rejects_unknown_values():
    from app.config import settings
    from app.main import signer
    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.put("/api/contacts/priority-contact", json={"priority": "critical"})
        assert response.status_code == 422


def test_bulk_contact_priority_and_snooze_actions():
    from datetime import datetime, timezone
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact

    with SessionLocal() as db:
        db.add_all([Contact(user_id="batch-priority-a"), Contact(user_id="batch-priority-b")])
        db.commit()

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/contacts/bulk", json={
            "user_ids": ["batch-priority-a", "batch-priority-b"], "action": "priority_urgent"
        })
        assert response.status_code == 200 and response.json()["updated"] == 2
        response = authenticated.post("/api/contacts/bulk", json={
            "user_ids": ["batch-priority-a", "batch-priority-b"], "action": "snooze_24h"
        })
        assert response.status_code == 200

    with SessionLocal() as db:
        for user_id in ("batch-priority-a", "batch-priority-b"):
            item = db.get(Contact, user_id)
            assert item.priority == "urgent"
            assert item.snoozed_until is not None
            assert item.snoozed_until.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/contacts/bulk", json={
            "user_ids": ["batch-priority-a", "batch-priority-b"], "action": "unsnooze"
        })
        assert response.status_code == 200
    with SessionLocal() as db:
        assert db.get(Contact, "batch-priority-a").snoozed_until is None


def test_bulk_contact_read_and_unread_actions():
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact, Message

    with SessionLocal() as db:
        db.add(Contact(user_id="batch-read-contact", last_read_message_id=0))
        db.add(Message(user_id="batch-read-contact", direction="in", text="new message"))
        db.commit()

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        read = authenticated.post("/api/contacts/bulk", json={"user_ids": ["batch-read-contact"], "action": "mark_read"})
        assert read.status_code == 200
        threads = authenticated.get("/api/threads").json()
        item = next(row for row in threads if row["user"] == "batch-read-contact")
        assert item["unread_count"] == 0
        unread = authenticated.post("/api/contacts/bulk", json={"user_ids": ["batch-read-contact"], "action": "mark_unread"})
        assert unread.status_code == 200
        threads = authenticated.get("/api/threads").json()
        item = next(row for row in threads if row["user"] == "batch-read-contact")
        assert item["unread_count"] == 1


def test_contact_follow_up_reminder_persists_and_is_exposed():
    from datetime import datetime, timedelta, timezone
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact, Message

    due = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    with SessionLocal() as db:
        db.add(Contact(user_id="follow-up-contact"))
        db.add(Message(user_id="follow-up-contact", direction="in", text="Please call me"))
        db.commit()
    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.put("/api/contacts/follow-up-contact", json={"follow_up_at": due})
        assert response.status_code == 200
        threads = authenticated.get("/api/threads").json()
        item = next(row for row in threads if row["user"] == "follow-up-contact")
        assert item["follow_up_at"] is not None
    with SessionLocal() as db:
        assert db.get(Contact, "follow-up-contact").follow_up_at is not None
    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.put("/api/contacts/follow-up-contact", json={"follow_up_at": None})
        assert response.status_code == 200
    with SessionLocal() as db:
        assert db.get(Contact, "follow-up-contact").follow_up_at is None


def test_follow_up_queue_requires_admin_login():
    assert client.get("/api/follow-ups").status_code == 401
    assert client.post("/api/contacts/no-one/follow-up/complete").status_code == 401
    assert client.post("/api/contacts/no-one/follow-up/snooze").status_code == 401


def test_follow_up_queue_complete_and_snooze_workflows():
    from datetime import datetime, timedelta, timezone
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact

    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add_all([
            Contact(user_id="reminder-due", display_name="Due Contact",
                    follow_up_at=now - timedelta(hours=2)),
            Contact(user_id="reminder-overdue", display_name="Overdue Contact",
                    follow_up_at=now - timedelta(days=2)),
            Contact(user_id="reminder-upcoming", display_name="Upcoming Contact",
                    follow_up_at=now + timedelta(hours=4)),
        ])
        db.commit()

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))

        due = authenticated.get("/api/follow-ups?scope=due").json()
        overdue = authenticated.get("/api/follow-ups?scope=overdue").json()
        upcoming = authenticated.get("/api/follow-ups?scope=upcoming").json()
        assert {item["user_id"] for item in due} == {"reminder-due"}
        assert {item["user_id"] for item in overdue} == {"reminder-overdue"}
        assert {item["user_id"] for item in upcoming} == {"reminder-upcoming"}

        completed = authenticated.post("/api/contacts/reminder-due/follow-up/complete")
        assert completed.status_code == 200
        assert completed.json()["cleared"] is True
        assert authenticated.get("/api/follow-ups?scope=due").json() == []

        snoozed = authenticated.post("/api/contacts/reminder-overdue/follow-up/snooze")
        assert snoozed.status_code == 200
        reminder_at = datetime.fromisoformat(snoozed.json()["follow_up_at"])
        if reminder_at.tzinfo is None:
            reminder_at = reminder_at.replace(tzinfo=timezone.utc)
        assert reminder_at >= datetime.now(timezone.utc) + timedelta(hours=23, minutes=59)

    with SessionLocal() as db:
        assert db.get(Contact, "reminder-due").follow_up_at is None
        assert db.get(Contact, "reminder-overdue").follow_up_at is not None


def test_follow_up_snooze_rejects_contact_without_active_reminder():
    from app.config import settings
    from app.main import signer
    from app.db import SessionLocal
    from app.models import Contact

    with SessionLocal() as db:
        db.add(Contact(user_id="no-active-reminder"))
        db.commit()

    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/contacts/no-active-reminder/follow-up/snooze")
        assert response.status_code == 409



def _owner_client():
    from app.config import settings
    from app.main import signer
    authenticated = TestClient(app)
    authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
    return authenticated


def test_multi_admin_create_login_roles_and_session_revocation():
    from app.db import SessionLocal
    from app.models import AdminUser

    owner = _owner_client()
    created = owner.post("/api/admin-users", json={
        "username": "inbox_operator",
        "password": "a-strong-temporary-password",
        "role": "operator",
    })
    assert created.status_code == 201
    admin_id = created.json()["id"]

    login = TestClient(app)
    response = login.post("/login", data={
        "username": "inbox_operator",
        "password": "a-strong-temporary-password",
    }, follow_redirects=False)
    assert response.status_code == 303
    assert login.get("/api/me").json()["role"] == "operator"
    assert login.get("/api/messages").status_code == 200
    assert login.post("/api/control", json={"bot_enabled": False}).status_code == 403
    assert login.post("/api/conversations/no-contact/reply", json={"message": "hello"}).status_code == 503

    updated = owner.put(f"/api/admin-users/{admin_id}", json={"is_active": False})
    assert updated.status_code == 200
    assert login.get("/api/me").status_code == 401
    with SessionLocal() as db:
        user = db.get(AdminUser, admin_id)
        assert user is not None and user.is_active is False


def test_viewer_role_is_read_only_and_cannot_manage_accounts():
    from app.db import SessionLocal
    from app.main import hash_admin_password
    from app.models import AdminUser

    with SessionLocal() as db:
        user = AdminUser(username="read_only_admin",
            password_hash=hash_admin_password("another-strong-password"),
            role="viewer", is_active=True)
        db.add(user)
        db.commit()
        user_id = user.id

    viewer = TestClient(app)
    response = viewer.post("/login", data={
        "username": "read_only_admin",
        "password": "another-strong-password",
    }, follow_redirects=False)
    assert response.status_code == 303
    assert viewer.get("/api/me").json()["role"] == "viewer"
    assert viewer.get("/api/messages").status_code == 200
    assert viewer.post("/api/control", json={"bot_enabled": False}).status_code == 403
    assert viewer.get("/api/admin-users").status_code == 403
    assert _owner_client().delete(f"/api/admin-users/{user_id}").status_code == 200


def test_admin_password_hash_is_salted_and_verifiable():
    from app.main import hash_admin_password, verify_admin_password
    first = hash_admin_password("testing-a-strong-password")
    second = hash_admin_password("testing-a-strong-password")
    assert first != second
    assert verify_admin_password("testing-a-strong-password", first)
    assert not verify_admin_password("wrong-password", first)
    assert not verify_admin_password("testing-a-strong-password", "plain-text")


def test_image_generation_requires_admin():
    assert client.post("/api/ai/images/generate", json={"prompt": "A cinematic flower garden"}).status_code == 401


def test_image_generation_saves_image_and_returns_preview(monkeypatch, tmp_path):
    import base64
    from app.config import settings
    import app.main as main_module

    png_data = bytes.fromhex("89504e470d0a1a0a") + b"test-image-bytes"
    encoded = base64.b64encode(png_data).decode("ascii")
    captured = {}

    class FakeResponse:
        status_code = 200
        is_success = True
        def json(self):
            return {"data": [{"b64_json": encoded}]}

    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["json"] = kwargs["json"]
            return FakeResponse()

    monkeypatch.setattr(settings, "ai_api_key", "test-image-key")
    monkeypatch.setattr(settings, "ai_image_model", "test-image-model")
    monkeypatch.setattr(main_module.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(main_module, "VOICE_UPLOAD_DIR", tmp_path)
    with TestClient(app) as authenticated:
        from app.main import signer
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post("/api/ai/images/generate", json={
            "prompt": "A cinematic flower garden at sunset",
            "size": "1024x1024", "quality": "high",
            "output_format": "png", "count": 1,
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert len(result["images"]) == 1
        assert captured["url"].endswith("/images/generations")
        assert captured["json"]["model"] == "test-image-model"
        preview = authenticated.get(result["images"][0]["preview_url"])
        assert preview.status_code == 200
        assert preview.content == png_data
        gallery = authenticated.get("/api/ai/images")
        assert gallery.status_code == 200
        assert gallery.json()[0]["preview_url"] == result["images"][0]["preview_url"]



def test_safepay_billing_endpoints_require_owner():
    assert client.get("/api/billing/status").status_code == 401
    assert client.post("/api/billing/checkout", json={"email": "customer@example.com"}).status_code == 401
    assert client.post("/api/billing/webhooks/event-1/retry").status_code == 401


def test_safepay_checkout_creates_pending_reference_and_checkout_url(monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from app.config import settings
    import app.main as main_module
    from app.db import SessionLocal
    from app.models import BillingSubscription

    captured = {}
    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {"data": "sandbox-auth-token"}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["headers"] = kwargs.get("headers", {})
            return FakeResponse()

    monkeypatch.setattr(settings, "safepay_secret_key", "sandbox-secret")
    monkeypatch.setattr(settings, "safepay_webhook_secret", "sandbox-webhook-secret")
    monkeypatch.setattr(settings, "safepay_plan_id", "plan_sandbox_test")
    monkeypatch.setattr(settings, "safepay_environment", "sandbox")
    monkeypatch.setattr(settings, "safepay_host", "https://sandbox.api.getsafepay.com")
    monkeypatch.setattr(settings, "safepay_checkout_host", "https://sandbox.api.getsafepay.com")
    monkeypatch.setattr(settings, "safepay_success_url", "")
    monkeypatch.setattr(settings, "safepay_cancel_url", "")
    monkeypatch.setattr(settings, "public_base_url", "https://app.example.com")
    monkeypatch.setattr(main_module, "_SAFEPAY_AUTH_TOKEN", "")
    monkeypatch.setattr(main_module, "_SAFEPAY_AUTH_TOKEN_EXPIRES_AT", 0.0)
    monkeypatch.setattr(main_module.httpx, "AsyncClient", FakeClient)

    response = _owner_client().post("/api/billing/checkout", json={"email": "Buyer@Example.com"})
    assert response.status_code == 200, response.text
    result = response.json()
    parsed = urlparse(result["checkout_url"])
    query = parse_qs(parsed.query)
    assert parsed.path == "/checkout/auth/login"
    assert query["plan_id"] == ["plan_sandbox_test"]
    assert query["auth_token"] == ["sandbox-auth-token"]
    assert query["env"] == ["sandbox"]
    assert query["reference"] == [result["reference"]]
    assert captured["url"].endswith("/client/passport/v1/token")
    assert captured["headers"]["X-SFPY-MERCHANT-SECRET"] == "sandbox-secret"

    with SessionLocal() as db:
        item = db.get(BillingSubscription, result["reference"])
        assert item is not None
        assert item.status == "pending"
        assert item.email == "buyer@example.com"
        assert item.plan_id == "plan_sandbox_test"


def test_safepay_checkout_fails_closed_without_merchant_configuration(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "safepay_secret_key", "")
    monkeypatch.setattr(settings, "safepay_plan_id", "")
    response = _owner_client().post("/api/billing/checkout", json={"email": "customer@example.com"})
    assert response.status_code == 503


def test_safepay_webhook_hmac_deduplication_and_subscription_activation(monkeypatch):
    import hashlib
    import hmac
    import json
    from app.config import settings
    from app.db import SessionLocal
    from app.models import BillingSubscription, SafepayWebhookEvent
    from app.main import process_safepay_webhook_event

    secret = "test-safepay-webhook-secret"
    reference = "sub_local_webhook_test"
    monkeypatch.setattr(settings, "safepay_webhook_secret", secret)
    with SessionLocal() as db:
        db.add(BillingSubscription(
            reference=reference,
            plan_id="plan_test",
            email="customer@example.com",
            status="pending",
        ))
        db.commit()

    def send(event):
        raw = json.dumps(event, separators=(",", ":")).encode("utf-8")
        signature = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        return client.post("/webhooks/safepay", content=raw, headers={
            "Content-Type": "application/json",
            "X-SFPY-SIGNATURE": signature,
        })

    created = {
        "token": "evt_safepay_created_001",
        "version": "2.0.0",
        "type": "subscription.created",
        "data": {
            "reference": reference,
            "id": "sub_provider_001",
            "plan_id": "plan_test",
            "customer_email": "customer@example.com",
            "amount": 2500,
            "currency": "PKR",
        },
    }
    response = send(created)
    assert response.status_code == 200
    with SessionLocal() as db:
        queued = db.get(SafepayWebhookEvent, "evt_safepay_created_001")
        assert queued.status == "pending"
        assert queued.processed_at is None
    process_safepay_webhook_event("evt_safepay_created_001")
    with SessionLocal() as db:
        item = db.get(BillingSubscription, reference)
        assert item.status == "pending"
        assert item.safepay_subscription_id == "sub_provider_001"

    succeeded = {
        "token": "evt_safepay_paid_001",
        "version": "2.0.0",
        "type": "subscription.payment.succeeded",
        "data": {
            "reference": reference,
            "subscription_id": "sub_provider_001",
            "transaction_id": "txn_safepay_001",
            "currency": "PKR",
            "amount": 2500,
        },
    }
    response = send(succeeded)
    assert response.status_code == 200
    process_safepay_webhook_event("evt_safepay_paid_001")
    duplicate = send(succeeded)
    assert duplicate.status_code == 200
    with SessionLocal() as db:
        item = db.get(BillingSubscription, reference)
        assert item.status == "active"
        assert item.last_transaction_id == "txn_safepay_001"
        assert item.activated_at is not None
        events = db.query(SafepayWebhookEvent).filter(
            SafepayWebhookEvent.event_id.in_(["evt_safepay_created_001", "evt_safepay_paid_001"])
        ).all()
        assert len(events) == 2
        assert all(event.processed_at is not None for event in events)


def test_safepay_webhook_rejects_invalid_signatures_and_ignores_one_time_payment(monkeypatch):
    import hashlib
    import hmac
    import json
    from app.config import settings
    from app.db import SessionLocal
    from app.models import BillingSubscription

    secret = "test-webhook-secret"
    reference = "sub_payment_only_test"
    monkeypatch.setattr(settings, "safepay_webhook_secret", secret)
    with SessionLocal() as db:
        db.add(BillingSubscription(reference=reference, plan_id="plan_test", status="pending"))
        db.commit()

    event = {
        "token": "evt_standalone_payment",
        "type": "payment.succeeded",
        "data": {"reference": reference, "transaction_id": "txn_not_subscription"},
    }
    raw = json.dumps(event, separators=(",", ":")).encode()
    bad = client.post("/webhooks/safepay", content=raw, headers={"X-SFPY-SIGNATURE": "0" * 64})
    assert bad.status_code == 401

    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    good = client.post("/webhooks/safepay", content=raw, headers={"X-SFPY-SIGNATURE": signature})
    assert good.status_code == 200
    from app.main import process_safepay_webhook_event
    process_safepay_webhook_event("evt_standalone_payment")
    with SessionLocal() as db:
        item = db.get(BillingSubscription, reference)
        assert item.status == "pending"


def test_safepay_webhook_rejects_new_events_when_durable_queue_is_full(monkeypatch):
    import hashlib
    import hmac
    import json
    import uuid
    import app.main as main_module
    from app.config import settings

    monkeypatch.setattr(settings, "safepay_webhook_secret", "queue-capacity-secret")
    monkeypatch.setattr(main_module, "SAFEPAY_WEBHOOK_MAX_PENDING", 0)
    event = {
        "token": "evt_queue_full_" + uuid.uuid4().hex,
        "type": "subscription.created",
        "data": {"reference": "sub_queue_full"},
    }
    raw = json.dumps(event, separators=(",", ":")).encode()
    signature = hmac.new(b"queue-capacity-secret", raw, hashlib.sha256).hexdigest()
    response = client.post("/webhooks/safepay", content=raw, headers={"X-SFPY-SIGNATURE": signature})
    assert response.status_code == 503
    assert response.headers["retry-after"] == "30"


def test_safepay_webhook_queue_retries_after_transient_processing_failure():
    import json
    from datetime import timedelta
    from app.db import SessionLocal
    from app.main import process_safepay_webhook_event, utc_naive_now
    from app.models import BillingSubscription, SafepayWebhookEvent

    event_id = "evt_safepay_retry_test"
    reference = "sub_safepay_retry_test"
    payload = {
        "token": event_id,
        "type": "subscription.payment.succeeded",
        "data": {"reference": reference, "transaction_id": "txn_retry_success"},
    }
    with SessionLocal() as db:
        db.add(BillingSubscription(reference=reference, plan_id="plan_test", status="pending"))
        db.add(SafepayWebhookEvent(
            event_id=event_id,
            event_type=payload["type"],
            payload="{invalid json",
            status="pending",
            next_attempt_at=utc_naive_now() - timedelta(seconds=1),
        ))
        db.commit()

    assert process_safepay_webhook_event(event_id) is False
    with SessionLocal() as db:
        job = db.get(SafepayWebhookEvent, event_id)
        assert job.status == "pending"
        assert job.attempts == 1
        assert "JSONDecodeError" in job.last_error
        job.payload = json.dumps(payload)
        job.next_attempt_at = utc_naive_now() - timedelta(seconds=1)
        db.commit()

    assert process_safepay_webhook_event(event_id) is True
    with SessionLocal() as db:
        job = db.get(SafepayWebhookEvent, event_id)
        subscription = db.get(BillingSubscription, reference)
        assert job.status == "processed"
        assert job.payload == ""
        assert job.processed_at is not None
        assert subscription.status == "active"
        assert subscription.last_transaction_id == "txn_retry_success"
        db.delete(job)
        db.delete(subscription)
        db.commit()


def test_owner_can_inspect_and_retry_failed_safepay_webhook():
    import json
    import uuid
    from datetime import datetime, timezone
    from app.db import SessionLocal
    from app.models import SafepayWebhookEvent

    event_id = "evt_safepay_owner_retry_" + uuid.uuid4().hex
    with SessionLocal() as db:
        db.add(SafepayWebhookEvent(
            event_id=event_id,
            event_type="subscription.payment.failed",
            payload=json.dumps({"id": event_id, "type": "subscription.payment.failed"}),
            attempts=8,
            status="failed",
            last_error="temporary processing failure",
            next_attempt_at=None,
            received_at=datetime.now(timezone.utc),
        ))
        db.commit()

    owner = _owner_client()
    status = owner.get("/api/billing/status")
    assert status.status_code == 200
    assert any(item["event_id"] == event_id for item in status.json()["failed_webhook_items"])
    retry = owner.post(f"/api/billing/webhooks/{event_id}/retry")
    assert retry.status_code == 200
    assert retry.json()["status"] == "retry_queued"
    with SessionLocal() as db:
        event = db.get(SafepayWebhookEvent, event_id)
        assert event.status == "pending"
        assert event.attempts == 0
        assert event.last_error == ""
        db.delete(event)
        db.commit()


def test_safepay_checkout_requires_webhook_secret_even_with_plan_and_merchant_key(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "safepay_secret_key", "configured-secret")
    monkeypatch.setattr(settings, "safepay_webhook_secret", "")
    monkeypatch.setattr(settings, "safepay_plan_id", "plan_sandbox_test")
    monkeypatch.setattr(settings, "safepay_environment", "sandbox")
    monkeypatch.setattr(settings, "safepay_host", "https://sandbox.api.getsafepay.com")
    monkeypatch.setattr(settings, "safepay_checkout_host", "https://sandbox.api.getsafepay.com")
    monkeypatch.setattr(settings, "public_base_url", "https://app.example.com")
    response = _owner_client().post("/api/billing/checkout", json={"email": "customer@example.com"})
    assert response.status_code == 503



def test_image_edit_requires_admin_login():
    response = client.post(
        "/api/ai/images/edit",
        data={"prompt": "Make the background a warm sunset"},
        files={"upload": ("ref.png", b"not-an-image", "image/png")},
    )
    assert response.status_code == 401


def test_image_edit_validates_reference_mime_and_signature(monkeypatch):
    from app.config import settings
    from app.main import signer
    monkeypatch.setattr(settings, "ai_api_key", "test-image-key")
    monkeypatch.setattr(settings, "ai_image_model", "test-image-model")
    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        unsupported = authenticated.post(
            "/api/ai/images/edit",
            data={"prompt": "Make the background a warm sunset"},
            files={"upload": ("ref.gif", b"GIF89a", "image/gif")},
        )
        invalid_signature = authenticated.post(
            "/api/ai/images/edit",
            data={"prompt": "Make the background a warm sunset"},
            files={"upload": ("ref.png", b"not-a-png", "image/png")},
        )
    assert unsupported.status_code == 415
    assert invalid_signature.status_code == 415


def test_image_edit_calls_provider_and_saves_edited_image(monkeypatch, tmp_path):
    import base64
    from app.config import settings
    import app.main as main_module

    png_data = bytes.fromhex("89504e470d0a1a0a") + b"edited-image-bytes"
    encoded = base64.b64encode(png_data).decode("ascii")
    captured = {}

    class FakeResponse:
        status_code = 200
        is_success = True
        def json(self):
            return {"data": [{"b64_json": encoded}]}

    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["data"] = kwargs["data"]
            captured["files"] = kwargs["files"]
            return FakeResponse()

    monkeypatch.setattr(settings, "ai_api_key", "test-image-key")
    monkeypatch.setattr(settings, "ai_image_model", "test-image-model")
    monkeypatch.setattr(settings, "public_base_url", "https://app.example.com")
    monkeypatch.setattr(main_module.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(main_module, "VOICE_UPLOAD_DIR", tmp_path)

    with TestClient(app) as authenticated:
        from app.main import signer
        authenticated.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = authenticated.post(
            "/api/ai/images/edit",
            data={"prompt": "Replace the background with a pastel pink studio", "size": "1024x1024",
                  "quality": "high", "output_format": "png"},
            files={"upload": ("reference.png", bytes.fromhex("89504e470d0a1a0a") + b"original-image", "image/png")},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert captured["url"].endswith("/images/edits")
        assert captured["data"]["model"] == "test-image-model"
        assert captured["files"][0][0] == "image[]"
        assert result["image"]["public_url"] == "https://app.example.com" + result["image"]["preview_url"]
        preview = authenticated.get(result["image"]["preview_url"])
        assert preview.status_code == 200
        assert preview.content == png_data
        gallery = authenticated.get("/api/ai/images")
        assert any(item["id"] == result["image"]["id"] for item in gallery.json())


def test_admin_can_change_own_password_and_other_sessions_are_revoked():
    import uuid
    from app.db import SessionLocal
    from app.main import hash_admin_password, signer
    from app.models import AdminUser

    username = "pw_" + uuid.uuid4().hex[:12]
    old_password = "Current-Strong-Pass-2026!"
    new_password = "New-Strong-Password-2026!"
    with SessionLocal() as db:
        user = AdminUser(
            username=username,
            password_hash=hash_admin_password(old_password),
            role="operator",
            is_active=True,
            session_version=1,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.id

    old_cookie = signer.dumps({
        "u": username, "admin_id": user_id, "session_version": 1,
    })
    with TestClient(app) as authenticated:
        authenticated.cookies.set("je_session", old_cookie)
        wrong = authenticated.post("/api/me/password", json={
            "current_password": "incorrect-password",
            "new_password": new_password,
        })
        assert wrong.status_code == 400
        changed = authenticated.post("/api/me/password", json={
            "current_password": old_password,
            "new_password": new_password,
        })
        assert changed.status_code == 200, changed.text
        assert authenticated.get("/api/me").status_code == 200

    with TestClient(app) as stale_session:
        stale_session.cookies.set("je_session", old_cookie)
        assert stale_session.get("/api/me").status_code == 401

    with SessionLocal() as db:
        user = db.get(AdminUser, user_id)
        assert user is not None
        assert user.session_version == 2
        assert user.password_hash != old_password


def test_bootstrap_owner_cannot_change_password_from_dashboard():
    from app.config import settings
    from app.main import signer

    with TestClient(app) as owner:
        owner.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = owner.post("/api/me/password", json={
            "current_password": settings.admin_password,
            "new_password": "Another-Strong-Password-2026!",
        })
        assert response.status_code == 409
        assert "ADMIN_PASSWORD" in response.json()["detail"]

def test_billable_ai_diagnostics_require_server_side_cost_confirmation(monkeypatch):
    import app.main as main_module

    called = {"count": 0}

    async def fake_image_check():
        called["count"] += 1
        return {"ok": True, "stage": "complete"}

    monkeypatch.setattr(main_module, "verify_ai_image_generation_access", fake_image_check)
    owner = _owner_client()

    missing = owner.post("/api/diagnostics/ai/image-check", json={})
    assert missing.status_code == 400
    assert "confirmation" in missing.json()["detail"].lower()
    assert called["count"] == 0

    confirmed = owner.post(
        "/api/diagnostics/ai/image-check",
        json={"confirm_cost": True},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["ok"] is True
    assert called["count"] == 1


def test_integration_diagnostics_require_manage_permission():
    assert client.post("/api/diagnostics/meta/check", json={}).status_code == 401
    assert client.post("/api/diagnostics/ai/check", json={}).status_code == 401
    assert client.post("/api/diagnostics/ai/image-check", json={}).status_code == 401
    assert client.post("/api/diagnostics/ai/media-check", json={}).status_code == 401
    assert client.post("/api/diagnostics/ai/image-edit-check", json={}).status_code == 401


def test_operational_meta_token_prefers_explicit_page_token(monkeypatch):
    from app.config import settings
    from app.meta_api import operational_meta_token

    monkeypatch.setattr(settings, "meta_page_access_token", "page-token")
    monkeypatch.setattr(settings, "meta_access_token", "legacy-token")
    assert operational_meta_token() == "page-token"
    monkeypatch.setattr(settings, "meta_page_access_token", "")
    assert operational_meta_token() == "legacy-token"


def test_meta_diagnostics_reports_missing_token_without_exposing_credentials(monkeypatch):
    import asyncio
    from app.config import settings
    from app.meta_diagnostics import diagnose_meta_configuration

    monkeypatch.setattr(settings, "meta_page_access_token", "")
    monkeypatch.setattr(settings, "meta_access_token", "")
    result = asyncio.run(diagnose_meta_configuration())
    assert result["checks"]["operational_token"]["ok"] is False
    assert "page-token" not in str(result)
    assert "never-add-this-app-secret-value" not in str(result)


def test_meta_diagnostics_live_checks_token_profile_page_and_webhooks(monkeypatch):
    import asyncio
    import json
    import app.meta_diagnostics as diagnostics
    from app.config import settings

    permissions = [
        "instagram_basic", "instagram_manage_messages", "pages_manage_metadata",
        "instagram_content_publish", "instagram_manage_comments",
        "instagram_manage_insights", "pages_show_list", "pages_read_engagement",
    ]
    class FakeResponse:
        status_code = 200
        is_success = True
        headers = {"x-request-id": "meta-diagnostic-test"}
        def __init__(self, payload): self.payload = payload
        def json(self): return self.payload

    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, url, **kwargs):
            if url.endswith("/debug_token"):
                return FakeResponse({"data": {"is_valid": True, "type": "PAGE", "app_id": "app-1", "expires_at": 0, "scopes": permissions}})
            if url.endswith("/me/accounts"):
                return FakeResponse({"data": [{
                    "id": "page-1", "name": "Test Page", "tasks": ["MESSAGING"],
                    "instagram_business_account": {"id": "ig-1", "username": "test_ig"},
                    "access_token": "never-return-this-token",
                }]})
            if url.endswith("/ig-1"):
                return FakeResponse({"id": "ig-1", "username": "test_ig"})
            if url.endswith("/page-1/subscribed_apps"):
                return FakeResponse({"data": [{"id": "app-1", "subscribed_fields": ["messages", "messaging_postbacks"]}]})
            if url.endswith("/page-1"):
                return FakeResponse({"id": "page-1", "name": "Test Page", "instagram_business_account": {"id": "ig-1", "username": "test_ig"}})
            raise AssertionError("Unexpected Meta diagnostic URL: " + url)

    monkeypatch.setattr(settings, "meta_page_access_token", "page-secret-value")
    monkeypatch.setattr(settings, "meta_access_token", "old-secret-value")
    monkeypatch.setattr(settings, "meta_user_access_token", "user-secret-value")
    monkeypatch.setattr(settings, "meta_app_id", "app-1")
    monkeypatch.setattr(settings, "meta_app_secret", "app-secret-value")
    monkeypatch.setattr(settings, "meta_page_id", "page-1")
    monkeypatch.setattr(settings, "instagram_account_id", "ig-1")
    monkeypatch.setattr(settings, "meta_api_host", "graph.facebook.com")
    monkeypatch.setattr(settings, "meta_graph_version", "v27.0")
    monkeypatch.setattr(diagnostics.httpx, "AsyncClient", FakeClient)

    result = asyncio.run(diagnostics.diagnose_meta_configuration())
    assert result["checks"]["token_validity"]["ok"] is True
    assert result["checks"]["instagram_profile"]["ok"] is True
    assert result["checks"]["page_link"]["ok"] is True
    assert result["checks"]["page_discovery"]["ok"] is True
    assert result["checks"]["page_webhook_subscription"]["ok"] is True
    assert result["permission_groups"]["instagram_messaging"]["ok"] is True
    serialized = json.dumps(result)
    for secret in ("page-secret-value", "old-secret-value", "user-secret-value", "app-secret-value", "never-return-this-token"):
        assert secret not in serialized


def test_ai_chat_diagnostic_makes_live_compatible_requests(monkeypatch):
    import asyncio
    import app.ai_diagnostics as diagnostics
    from app.config import settings

    calls = []
    class FakeResponse:
        status_code = 200
        is_success = True
        headers = {"x-request-id": "ai-diagnostic-test"}
        def __init__(self, payload): self.payload = payload
        def json(self): return self.payload

    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, url, **kwargs):
            calls.append(("GET", url))
            return FakeResponse({"data": [
                {"id": "gpt-6.3-astra"}, {"id": "gpt-6-luna"}, {"id": "gpt-4o-mini"}
            ]})
        async def post(self, url, **kwargs):
            calls.append(("POST", url, kwargs["json"]))
            return FakeResponse({"choices": [{"message": {"content": "READY"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 1}})

    monkeypatch.setattr(settings, "ai_api_key", "private-ai-key")
    monkeypatch.setattr(settings, "ai_base_url", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "ai_model", "auto")
    monkeypatch.setattr(diagnostics.httpx, "AsyncClient", FakeClient)
    result = asyncio.run(diagnostics.verify_ai_chat_access())
    assert result["ok"] is True
    assert result["model"] == "gpt-6-luna"
    assert result["request_id"] == "ai-diagnostic-test"
    chat_call = next(call for call in calls if call[0] == "POST" and call[1].endswith("/chat/completions"))
    assert chat_call[2]["reasoning_effort"] == "none"
    assert chat_call[2]["max_completion_tokens"] == 12
    assert "temperature" not in chat_call[2]
    assert "max_tokens" not in chat_call[2]
    assert "private-ai-key" not in str(result)


def test_ai_image_diagnostic_verifies_real_image_response(monkeypatch):
    import asyncio
    import base64
    import app.ai_diagnostics as diagnostics
    from app.config import settings

    image_bytes = bytes.fromhex("89504e470d0a1a0a") + b"fake-image"
    encoded = base64.b64encode(image_bytes).decode("ascii")
    captured = {}
    class FakeResponse:
        status_code = 200
        is_success = True
        headers = {"x-request-id": "ai-image-test"}
        def json(self): return {"data": [{"b64_json": encoded}]}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["json"] = kwargs["json"]
            return FakeResponse()

    monkeypatch.setattr(settings, "ai_api_key", "private-ai-key")
    monkeypatch.setattr(settings, "ai_base_url", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "ai_image_model", "gpt-image-2.6-flare")
    monkeypatch.setattr(diagnostics.httpx, "AsyncClient", FakeClient)
    result = asyncio.run(diagnostics.verify_ai_image_generation_access())
    assert result["ok"] is True
    assert result["output_bytes"] == len(image_bytes)
    assert captured["url"].endswith("/images/generations")
    assert captured["json"]["quality"] == "low"
    assert "private-ai-key" not in str(result)

def test_public_privacy_and_data_deletion_pages_are_available():
    privacy = client.get("/privacy")
    deletion = client.get("/data-deletion")
    assert privacy.status_code == 200
    assert "Privacy Policy" in privacy.text
    assert "AI provider" in privacy.text
    assert deletion.status_code == 200
    assert "Data Deletion Instructions" in deletion.text
    assert "Instagram" in deletion.text


def test_admin_can_delete_a_contact_and_its_local_conversation_data():
    import uuid
    from app.db import SessionLocal
    from app.main import signer
    from app.models import Contact, Message, MediaAsset
    from app.config import settings

    user_id = "privacy_" + uuid.uuid4().hex[:18]
    with SessionLocal() as db:
        db.add(Contact(user_id=user_id, display_name="Deletion test"))
        db.add(Message(user_id=user_id, direction="in", text="please delete my data"))
        db.add(MediaAsset(
            user_id=user_id, media_type="image", media_url="https://cdn.example.com/test.jpg",
            mime_type="image/jpeg", analysis="test image details",
        ))
        db.commit()

    with TestClient(app) as owner:
        owner.cookies.set("je_session", signer.dumps({"u": settings.admin_username}))
        response = owner.delete("/api/privacy/contacts/" + user_id)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["messages_deleted"] == 1
        assert data["media_records_deleted"] == 1
        assert data["contact_deleted"] is True

    with SessionLocal() as db:
        assert db.get(Contact, user_id) is None
        assert db.query(Message).filter(Message.user_id == user_id).count() == 0
        assert db.query(MediaAsset).filter(MediaAsset.user_id == user_id).count() == 0


def test_contact_data_deletion_requires_admin_login():
    assert client.delete("/api/privacy/contacts/nonexistent-contact").status_code == 401

def _meta_signed_request(app_secret, user_id):
    import base64
    import hashlib
    import hmac
    import json
    import time

    payload = {
        "algorithm": "HMAC-SHA256",
        "user_id": user_id,
        "expires": int(time.time()) + 600,
    }
    encoded_payload = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    signature = hmac.new(
        app_secret.encode("utf-8"), encoded_payload.encode("ascii"), hashlib.sha256
    ).digest()
    encoded_signature = base64.urlsafe_b64encode(signature).decode("ascii").rstrip("=")
    return encoded_signature + "." + encoded_payload


def test_meta_data_deletion_callback_verifies_signature_and_purges_local_data(monkeypatch, tmp_path):
    import uuid
    from datetime import datetime, timezone
    from app.config import settings
    import app.main as main_module
    from app.db import SessionLocal
    from app.models import (
        AuditEvent, Contact, DataDeletionRequest, MediaAsset, Message,
        ProcessedWebhookEvent, ScheduledPost,
    )

    app_secret = "test-meta-app-secret-for-deletion"
    user_id = "meta-app-scoped-user-" + uuid.uuid4().hex
    contact_id = "deletion_contact_" + uuid.uuid4().hex[:16]
    voice_file = tmp_path / (uuid.uuid4().hex + ".mp3")
    voice_file.write_bytes(b"test audio bytes")

    monkeypatch.setattr(settings, "meta_app_secret", app_secret)
    monkeypatch.setattr(settings, "public_base_url", "https://app.example.com")
    monkeypatch.setattr(main_module, "VOICE_UPLOAD_DIR", tmp_path)
    with SessionLocal() as db:
        db.add(Contact(user_id=contact_id, display_name="Delete callback test"))
        db.add(Message(user_id=contact_id, direction="in", text="private conversation"))
        db.add(MediaAsset(
            user_id=contact_id, media_type="audio",
            media_url="https://cdn.example.com/audio.mp3",
            mime_type="audio/mpeg", analysis="private transcript",
        ))
        db.add(ScheduledPost(
            media_type="IMAGE", media_url="https://cdn.example.com/post.jpg",
            caption="private scheduled draft", scheduled_for=datetime.now(timezone.utc).replace(tzinfo=None),
            status="scheduled",
        ))
        db.add(ProcessedWebhookEvent(event_id="meta-deletion-test-event"))
        db.add(AuditEvent(action="test_private_event", details="private audit data"))
        db.commit()

    signed = _meta_signed_request(app_secret, user_id)
    with TestClient(app) as meta_client:
        response = meta_client.post(
            "/webhooks/meta/data-deletion",
            data={"signed_request": signed},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        code = result["confirmation_code"]
        assert len(code) == 32
        assert result["url"] == "https://app.example.com/deletion-status?code=" + code
        status = meta_client.get("/deletion-status", params={"code": code})
        assert status.status_code == 200
        assert "completed" in status.text.casefold()
        assert "private conversation" not in status.text

    assert not voice_file.exists()
    with SessionLocal() as db:
        deletion = db.get(DataDeletionRequest, code)
        assert deletion is not None
        assert deletion.status == "completed"
        assert deletion.deleted_messages >= 1
        assert deletion.deleted_contacts >= 1
        assert deletion.deleted_media_records >= 1
        assert deletion.deleted_scheduled_posts >= 1
        assert db.get(Contact, contact_id) is None
        assert db.query(Message).filter(Message.user_id == contact_id).count() == 0
        assert db.query(MediaAsset).filter(MediaAsset.user_id == contact_id).count() == 0
        assert db.query(ScheduledPost).count() == 0
        assert db.get(ProcessedWebhookEvent, "meta-deletion-test-event") is None


def test_meta_data_deletion_callback_rejects_invalid_signature_without_deleting(monkeypatch):
    import uuid
    from app.config import settings
    from app.db import SessionLocal
    from app.main import signer
    from app.models import Contact

    contact_id = "keep_" + uuid.uuid4().hex[:18]
    monkeypatch.setattr(settings, "meta_app_secret", "valid-meta-app-secret")
    with SessionLocal() as db:
        db.add(Contact(user_id=contact_id, display_name="Keep on invalid signature"))
        db.commit()

    valid = _meta_signed_request("valid-meta-app-secret", "some-app-user")
    encoded_payload = valid.split(".", 1)[1]
    bad_signature = "A" * 43 + "." + encoded_payload
    with TestClient(app) as meta_client:
        response = meta_client.post(
            "/webhooks/meta/data-deletion",
            data={"signed_request": bad_signature},
        )
        assert response.status_code == 401

    with SessionLocal() as db:
        assert db.get(Contact, contact_id) is not None
        db.delete(db.get(Contact, contact_id))
        db.commit()


def test_meta_data_deletion_callback_requires_app_secret_and_public_https(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "meta_app_secret", "")
    with TestClient(app) as meta_client:
        missing_secret = meta_client.post(
            "/webhooks/meta/data-deletion",
            data={"signed_request": "anything.anything"},
        )
        assert missing_secret.status_code == 503

def test_ai_answer_uses_current_gpt6_chat_completion_parameters(monkeypatch):
    import asyncio
    import app.ai as ai_module
    from app.config import settings

    captured = {}
    class FakeResponse:
        def __init__(self, payload): self.payload = payload
        def raise_for_status(self): pass
        def json(self): return self.payload
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, url, **kwargs):
            return FakeResponse({"data": [{"id": "gpt-6.3-astra"}, {"id": "gpt-6-luna"}]})
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["json"] = kwargs["json"]
            return FakeResponse({"choices": [{"message": {"content": "Hello, good to see you!"}}]})

    monkeypatch.setattr(settings, "ai_api_key", "fake-gpt6-key")
    monkeypatch.setattr(settings, "ai_model", "auto")
    monkeypatch.setattr(settings, "ai_fallback_model", "gpt-6-luna")
    monkeypatch.setattr(ai_module.httpx, "AsyncClient", FakeClient)

    result = asyncio.run(ai_module.answer("Hey", history=[]))
    assert result == "Hello, good to see you!"
    assert captured["url"].endswith("/chat/completions")
    assert captured["json"]["model"] == "gpt-6-luna"
    assert captured["json"]["reasoning_effort"] == "none"
    assert captured["json"]["max_completion_tokens"] == 180
    assert "temperature" not in captured["json"]
    assert "max_tokens" not in captured["json"]
    assert "fake-gpt6-key" not in str(result)

def test_ai_multimodal_diagnostic_checks_vision_and_current_transcription(monkeypatch):
    import asyncio
    import app.ai_diagnostics as diagnostics
    from app.config import settings

    calls = []
    class FakeResponse:
        status_code = 200
        is_success = True
        headers = {"x-request-id": "ai-media-test"}
        def __init__(self, payload): self.payload = payload
        def raise_for_status(self): pass
        def json(self): return self.payload
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, url, **kwargs):
            return FakeResponse({"data": [{"id": "gpt-6-luna"}]})
        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            if url.endswith("/chat/completions"):
                return FakeResponse({"choices": [{"message": {"content": "The test image is blue and green."}}]})
            return FakeResponse({"text": ""})

    monkeypatch.setattr(settings, "ai_api_key", "private-multimodal-key")
    monkeypatch.setattr(settings, "ai_base_url", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "ai_model", "auto")
    monkeypatch.setattr(settings, "ai_fallback_model", "gpt-6-luna")
    monkeypatch.setattr(settings, "ai_transcription_model", "gpt-transcribe")
    monkeypatch.setattr(diagnostics.httpx, "AsyncClient", FakeClient)

    result = asyncio.run(diagnostics.verify_ai_vision_and_transcription_access())
    assert result["ok"] is True
    assert result["steps"]["vision"]["ok"] is True
    assert result["steps"]["transcription"]["ok"] is True
    assert result["steps"]["vision"]["model"] == "gpt-6-luna"
    assert result["steps"]["transcription"]["model"] == "gpt-transcribe"
    assert calls[0][0].endswith("/chat/completions")
    assert calls[0][1]["json"]["reasoning_effort"] == "none"
    assert calls[0][1]["json"]["max_completion_tokens"] == 80
    assert calls[1][0].endswith("/audio/transcriptions")
    assert calls[1][1]["data"]["model"] == "gpt-transcribe"
    assert calls[1][1]["files"]["file"][0] == "diagnostic-silence.wav"
    assert "private-multimodal-key" not in str(result)

def test_ai_image_edit_diagnostic_validates_reference_and_output(monkeypatch):
    import asyncio
    import base64
    import app.ai_diagnostics as diagnostics
    from app.config import settings

    output = bytes.fromhex("89504e470d0a1a0a") + b"edited-png-test-data"
    captured = {}
    class FakeResponse:
        status_code = 200
        is_success = True
        headers = {"x-request-id": "ai-edit-test"}
        def json(self): return {"data": [{"b64_json": base64.b64encode(output).decode("ascii")}]}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["data"] = kwargs["data"]
            captured["files"] = kwargs["files"]
            return FakeResponse()

    monkeypatch.setattr(settings, "ai_api_key", "private-image-edit-key")
    monkeypatch.setattr(settings, "ai_base_url", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "ai_image_model", "gpt-image-2.6-flare")
    monkeypatch.setattr(diagnostics.httpx, "AsyncClient", FakeClient)

    result = asyncio.run(diagnostics.verify_ai_image_edit_access())
    assert result["ok"] is True
    assert result["output_bytes"] == len(output)
    assert captured["url"].endswith("/images/edits")
    assert captured["data"]["model"] == "gpt-image-2.6-flare"
    assert captured["files"][0][0] == "image[]"
    assert captured["files"][0][1][2] == "image/png"
    assert "private-image-edit-key" not in str(result)

def test_inbound_image_analysis_resolves_auto_model_and_uses_reasoning_payload(monkeypatch):
    import asyncio
    import app.media as media_module
    from app.config import settings

    captured = {}
    class FakeResponse:
        def __init__(self, payload): self.payload = payload
        def raise_for_status(self): pass
        def json(self): return self.payload
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, url, **kwargs):
            return FakeResponse({"data": [{"id": "gpt-6-luna"}]})
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["json"] = kwargs["json"]
            return FakeResponse({"choices": [{"message": {"content": "A colourful geometric pattern."}}]})

    monkeypatch.setattr(settings, "ai_api_key", "private-vision-key")
    monkeypatch.setattr(settings, "ai_model", "auto")
    monkeypatch.setattr(settings, "ai_fallback_model", "gpt-6-luna")
    monkeypatch.setattr(media_module.httpx, "AsyncClient", FakeClient)
    result = asyncio.run(media_module.inspect_image(
        bytes.fromhex("89504e470d0a1a0a") + b"valid-test-image",
        "image/png",
    ))
    assert result == "A colourful geometric pattern."
    assert captured["json"]["model"] == "gpt-6-luna"
    assert captured["json"]["reasoning_effort"] == "none"
    assert captured["json"]["max_completion_tokens"] == 280
    assert "temperature" not in captured["json"]
    assert "max_tokens" not in captured["json"]


def test_inbound_audio_transcription_uses_configured_current_model(monkeypatch):
    import asyncio
    import app.media as media_module
    from app.config import settings

    captured = {}
    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {"text": "test transcript"}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["data"] = kwargs["data"]
            captured["files"] = kwargs["files"]
            return FakeResponse()

    monkeypatch.setattr(settings, "ai_api_key", "private-transcribe-key")
    monkeypatch.setattr(settings, "ai_transcription_model", "gpt-transcribe")
    monkeypatch.setattr(media_module.httpx, "AsyncClient", FakeClient)
    result = asyncio.run(media_module.transcribe_audio(b"fake-audio", "clip.wav", "audio/wav"))
    assert result == "test transcript"
    assert captured["url"].endswith("/audio/transcriptions")
    assert captured["data"]["model"] == "gpt-transcribe"
    assert captured["files"]["file"][0] == "clip.wav"
