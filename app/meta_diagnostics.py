"""Read-only integration diagnostics for Meta's Facebook Login / linked Page flow.

Tokens are used only in outbound requests and are never included in diagnostic results.
"""
from datetime import datetime, timezone

import httpx

from app.config import settings
from app.meta_api import operational_meta_token


PERMISSION_GROUPS = {
    "instagram_messaging": [
        "instagram_basic",
        "instagram_manage_messages",
        "pages_manage_metadata",
    ],
    "content_publishing": [
        "instagram_basic",
        "instagram_content_publish",
    ],
    "comment_management": [
        "instagram_basic",
        "instagram_manage_comments",
    ],
    "account_insights": [
        "instagram_basic",
        "instagram_manage_insights",
    ],
    "page_discovery_and_webhooks": [
        "pages_show_list",
        "pages_read_engagement",
        "pages_manage_metadata",
    ],
}


class MetaDiagnosticError(RuntimeError):
    pass


def _graph_url(path: str) -> str:
    host = (settings.meta_api_host or "").strip().lower()
    if host != "graph.facebook.com":
        raise MetaDiagnosticError(
            "This repository's diagnostics support Facebook Login on graph.facebook.com. "
            "Instagram Login on graph.instagram.com requires a different OAuth and permission implementation."
        )
    version = (settings.meta_graph_version or "").strip()
    if not version or not version.startswith("v") or not version[1:].replace(".", "").isdigit():
        raise MetaDiagnosticError("META_GRAPH_VERSION must be a version such as v27.0.")
    return f"https://{host}/{version}/{path.lstrip('/')}"


def _error_text(response: httpx.Response, payload: dict) -> str:
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return f"Meta returned HTTP {response.status_code}."
    message = str(error.get("message") or "Meta API request failed")[:300]
    code = error.get("code")
    subcode = error.get("error_subcode")
    suffix = ""
    if code is not None:
        suffix += f" (code {code}"
        if subcode is not None:
            suffix += f", subcode {subcode}"
        suffix += ")"
    return message + suffix


async def _get(path: str, token: str, params: dict | None = None) -> dict:
    if not token:
        raise MetaDiagnosticError("No token was supplied for this Meta check.")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(25, connect=8)) as client:
            response = await client.get(
                _graph_url(path),
                headers={"Authorization": f"Bearer {token}"},
                params=params or {},
            )
        try:
            payload = response.json()
        except ValueError:
            raise MetaDiagnosticError(f"Meta returned a non-JSON response (HTTP {response.status_code}).")
        if not isinstance(payload, dict):
            raise MetaDiagnosticError("Meta returned an unexpected response format.")
        if not response.is_success or payload.get("error"):
            raise MetaDiagnosticError(_error_text(response, payload))
        return payload
    except httpx.TimeoutException as exc:
        raise MetaDiagnosticError("Meta request timed out. Check the network and try again.") from exc
    except httpx.HTTPError as exc:
        raise MetaDiagnosticError(f"Meta network request failed ({exc.__class__.__name__}).") from exc


def _check(ok: bool | None, details: str) -> dict:
    return {"ok": ok, "details": details}


async def diagnose_meta_configuration() -> dict:
    """Check actual token validity, granted scopes, IG identity, Page linkage and webhook fields."""
    token = operational_meta_token()
    user_token = (settings.meta_user_access_token or "").strip()
    page_id = (settings.meta_page_id or "").strip()
    ig_id = (settings.instagram_account_id or "").strip()
    app_id = (settings.meta_app_id or "").strip()
    app_secret = (settings.meta_app_secret or "").strip()
    result = {
        "integration": "Facebook Login + linked Facebook Page",
        "graph_host": settings.meta_api_host,
        "graph_version": settings.meta_graph_version,
        "token_source": "META_PAGE_ACCESS_TOKEN" if settings.meta_page_access_token else (
            "META_ACCESS_TOKEN (legacy fallback)" if settings.meta_access_token else "not configured"
        ),
        "configuration": {
            "app_id": bool(app_id),
            "app_secret": bool(app_secret),
            "user_access_token": bool(user_token),
            "page_id": bool(page_id),
            "page_access_token": bool(settings.meta_page_access_token),
            "operational_access_token": bool(token),
            "instagram_account_id": bool(ig_id),
            "webhook_verify_token": bool(settings.meta_verify_token and settings.meta_verify_token != "change-this-token"),
        },
        "checks": {},
        "permissions": {},
        "permission_groups": {},
        "pages": [],
        "warnings": [],
        "manual_review": [
            "Confirm the Meta app is in Live mode for external users.",
            "Request and obtain Advanced Access for each permission used with people outside app roles.",
            "Complete Meta Business Verification if Meta requires it for the requested access.",
            "Complete App Review and data-handling questions; API checks cannot submit or approve a review.",
        ],
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }

    if settings.meta_api_host.strip().lower() != "graph.facebook.com":
        result["warnings"].append(
            "This codebase currently implements Facebook Login + Page access-token endpoints. "
            "Instagram Login uses graph.instagram.com and instagram_business_* permissions and is not wired as this integration."
        )

    if not token:
        result["checks"]["operational_token"] = _check(False, "Add META_PAGE_ACCESS_TOKEN (recommended) or META_ACCESS_TOKEN.")
        return result

    scopes: set[str] = set()
    token_type = "unknown"
    if app_id and app_secret:
        try:
            debug = await _get(
                "debug_token",
                f"{app_id}|{app_secret}",
                {"input_token": token},
            )
            data = debug.get("data") or {}
            is_valid = bool(data.get("is_valid"))
            token_type = str(data.get("type") or "unknown")
            scopes = {str(item) for item in (data.get("scopes") or [])}
            granular = data.get("granular_scopes") or []
            for item in granular:
                if isinstance(item, dict) and item.get("scope"):
                    scopes.add(str(item["scope"]))
            expires_at = int(data.get("expires_at") or 0)
            expires_text = (
                datetime.fromtimestamp(expires_at, timezone.utc).isoformat()
                if expires_at > 0 else "no expiry timestamp reported"
            )
            expected_app = str(data.get("app_id") or "")
            app_match = not expected_app or expected_app == app_id
            result["checks"]["token_validity"] = _check(
                is_valid and app_match,
                f"Token valid: {is_valid}; token type: {token_type}; app ID matches: {app_match}; expiry: {expires_text}.",
            )
            if not is_valid:
                result["warnings"].append("Meta reports the configured operational token is invalid or expired.")
            if not app_match:
                result["warnings"].append("The configured token belongs to a different Meta app ID.")
        except MetaDiagnosticError as exc:
            result["checks"]["token_validity"] = _check(False, str(exc))
            result["warnings"].append("Token debugging failed; inspect the Meta error and app ID/secret configuration.")
    else:
        result["checks"]["token_validity"] = _check(
            None,
            "Not checked: add META_APP_ID as well as META_APP_SECRET to enable Meta's debug_token validation.",
        )

    if scopes:
        for group, required in PERMISSION_GROUPS.items():
            missing = [permission for permission in required if permission not in scopes]
            result["permission_groups"][group] = {
                "ok": not missing,
                "granted": [permission for permission in required if permission in scopes],
                "missing": missing,
            }
        result["permissions"] = {name: name in scopes for name in sorted(
            {permission for required in PERMISSION_GROUPS.values() for permission in required}
        )}
    else:
        result["warnings"].append(
            "Granted scopes were not returned. Permission status cannot be verified until token debugging succeeds."
        )

    if ig_id:
        try:
            profile = await _get(
                ig_id,
                token,
                {"fields": "id,username"},
            )
            returned_id = str(profile.get("id") or "")
            result["checks"]["instagram_profile"] = _check(
                returned_id == ig_id,
                f"Instagram profile reachable: @{profile.get('username') or 'unknown'}; ID matches configured ID: {returned_id == ig_id}.",
            )
            result["instagram_profile"] = {
                "id": returned_id,
                "username": str(profile.get("username") or ""),
            }
        except MetaDiagnosticError as exc:
            result["checks"]["instagram_profile"] = _check(False, str(exc))
    else:
        result["checks"]["instagram_profile"] = _check(False, "Set INSTAGRAM_ACCOUNT_ID.")

    if user_token:
        try:
            pages_payload = await _get(
                "me/accounts",
                user_token,
                {"fields": "id,name,tasks,instagram_business_account{id,username}", "limit": 100},
            )
            for page in pages_payload.get("data") or []:
                if not isinstance(page, dict):
                    continue
                linked = page.get("instagram_business_account") or {}
                result["pages"].append({
                    "id": str(page.get("id") or ""),
                    "name": str(page.get("name") or ""),
                    "tasks": [str(task) for task in (page.get("tasks") or [])],
                    "instagram_account_id": str(linked.get("id") or ""),
                    "instagram_username": str(linked.get("username") or ""),
                })
            matching = next(
                (page for page in result["pages"]
                 if (not page_id or page["id"] == page_id)
                 and (not ig_id or page["instagram_account_id"] == ig_id)),
                None,
            )
            if not page_id and matching:
                result["suggested_page_id"] = matching["id"]
            result["checks"]["page_discovery"] = _check(
                bool(matching),
                "Found a Page linked to the configured Instagram professional account."
                if matching else "No Page matched META_PAGE_ID and INSTAGRAM_ACCOUNT_ID. Check the Page link and the user's Page access.",
            )
            if matching and "MESSAGING" not in matching["tasks"]:
                result["warnings"].append(
                    "The selected Page token owner does not report the MESSAGING Page task. Ask a Page admin to grant the required task."
                )
        except MetaDiagnosticError as exc:
            result["checks"]["page_discovery"] = _check(False, str(exc))
    else:
        result["checks"]["page_discovery"] = _check(
            None,
            "Optional but recommended: add META_USER_ACCESS_TOKEN to discover linked Pages and check Page tasks. This must be a user token, not a Page token.",
        )

    if page_id:
        try:
            page = await _get(
                page_id,
                token,
                {"fields": "id,name,instagram_business_account{id,username}"},
            )
            linked = page.get("instagram_business_account") or {}
            matches = bool(ig_id and str(linked.get("id") or "") == ig_id)
            result["page"] = {
                "id": str(page.get("id") or ""),
                "name": str(page.get("name") or ""),
                "instagram_account_id": str(linked.get("id") or ""),
                "instagram_username": str(linked.get("username") or ""),
            }
            result["checks"]["page_link"] = _check(
                matches,
                "Configured Page is linked to the configured Instagram account."
                if matches else "The Page was reached, but its linked Instagram account does not match INSTAGRAM_ACCOUNT_ID.",
            )
        except MetaDiagnosticError as exc:
            result["checks"]["page_link"] = _check(False, str(exc))
        try:
            subscriptions = await _get(
                f"{page_id}/subscribed_apps",
                token,
                {"fields": "id,name,subscribed_fields"},
            )
            apps = subscriptions.get("data") or []
            fields = []
            for item in apps:
                if isinstance(item, dict) and (not app_id or str(item.get("id") or "") == app_id):
                    fields.extend(str(field) for field in (item.get("subscribed_fields") or []))
            fields = sorted(set(fields))
            result["webhook_fields"] = fields
            has_messages = "messages" in fields
            result["checks"]["page_webhook_subscription"] = _check(
                has_messages,
                "This app is subscribed to the Page's messages field."
                if has_messages else "The Page subscription does not show the messages field for this app. Configure it in Meta Webhooks / Page subscriptions.",
            )
        except MetaDiagnosticError as exc:
            result["checks"]["page_webhook_subscription"] = _check(False, str(exc))
    else:
        result["checks"]["page_link"] = _check(None, "Set META_PAGE_ID to verify the linked Instagram account.")
        result["checks"]["page_webhook_subscription"] = _check(None, "Set META_PAGE_ID to verify Page webhook subscription fields.")

    if token_type and token_type.upper() not in {"PAGE", "UNKNOWN"}:
        result["warnings"].append(
            f"Operational token type is {token_type}; Instagram Messaging and Page endpoints generally require a Page access token for the linked Page."
        )
    result["summary"] = {
        "passed": sum(1 for item in result["checks"].values() if item.get("ok") is True),
        "failed": sum(1 for item in result["checks"].values() if item.get("ok") is False),
        "manual": sum(1 for item in result["checks"].values() if item.get("ok") is None),
    }
    return result
