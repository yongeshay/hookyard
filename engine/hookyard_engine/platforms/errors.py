"""Refusals and platform errors, mapped to actionable states the dashboard can show.

Post states for a platform problem: needs_audit, rate_limited, auth_expired, rejected.
Transient errors (5xx, timeouts) are retried with backoff and never become a state on their own.
"""
from __future__ import annotations

NEEDS_AUDIT, RATE_LIMITED, AUTH_EXPIRED, REJECTED = "needs_audit", "rate_limited", "auth_expired", "rejected"
ACTION_STATES = (NEEDS_AUDIT, RATE_LIMITED, AUTH_EXPIRED, REJECTED)


class Refusal(Exception):
    """The engine refused to act (a precondition failed). Nothing was sent anywhere."""


class ApprovalRequired(Refusal):
    """Posting and ad-budget changes need an approved row in `approvals`. Hard precondition in the adapter layer."""


class DisclosureRequired(Refusal):
    """AI-presenter video without the platform's AI-generated disclosure."""


class SpecTestRefused(Refusal):
    """The profile is a spec test (a private test with a real third-party brand the owner is not affiliated with):
    nothing of it is ever scheduled, published or put into an ad test, in any mode, whatever the approvals say."""


class DuplicatePost(Refusal):
    """The post row was already published (or is being published). A post can never go out twice."""


class OrganicRuleViolation(Refusal):
    """Two variants of one base video on one account, or the per-account daily cap."""


class NotConnected(Refusal):
    """No credentials for this provider/profile/account."""


class RateLimited(Refusal):
    def __init__(self, message: str, retry_at=None):
        super().__init__(message)
        self.retry_at = retry_at


class PlatformError(Exception):
    """An error answered by a platform. `state` is one of ACTION_STATES, or None for a transient error."""

    def __init__(self, state: str | None, code: str, message: str = "", retry_after_s: float | None = None,
                 http_status: int | None = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.state, self.code, self.message = state, code, message
        self.retry_after_s, self.http_status = retry_after_s, http_status

    @property
    def transient(self) -> bool:
        return self.state is None


def _err(state, code, msg="", status=None, retry_after=None):
    return PlatformError(state, code, msg, retry_after, status)


# --- TikTok ---------------------------------------------------------------------------------------------------
# Codes from the Content Posting API reference (direct post). Verified from the current doc page unless noted.
TIKTOK_CODES = {
    "unaudited_client_can_only_post_to_private_accounts": NEEDS_AUDIT,
    "spam_risk_too_many_posts": RATE_LIMITED,
    "reached_active_user_cap": RATE_LIMITED,
    "rate_limit_exceeded": RATE_LIMITED,
    "access_token_invalid": AUTH_EXPIRED,
    "scope_not_authorized": AUTH_EXPIRED,
    "scope_permission_missed": AUTH_EXPIRED,           # from memory, verify
    "spam_risk_user_banned_from_posting": REJECTED,
    "url_ownership_unverified": REJECTED,
    "privacy_level_option_mismatch": REJECTED,
    "invalid_param": REJECTED,
    "file_format_check_failed": REJECTED,              # from memory, verify (publish status fail reasons)
    "duration_check_failed": REJECTED,
    "frame_rate_check_failed": REJECTED,
    "picture_size_check_failed": REJECTED,
    "video_pull_failed": REJECTED,
}


def map_tiktok_error(http_status: int, body: dict | None, headers: dict | None = None) -> PlatformError:
    err = (body or {}).get("error") or {}
    code = str(err.get("code") or "")
    msg = str(err.get("message") or "")
    if code in TIKTOK_CODES:
        return _err(TIKTOK_CODES[code], code, msg, http_status, _retry_after(headers))
    if http_status == 429:
        return _err(RATE_LIMITED, code or "rate_limit_exceeded", msg, http_status, _retry_after(headers))
    if http_status in (401,):
        return _err(AUTH_EXPIRED, code or "http_401", msg, http_status)
    if http_status >= 500 or code in ("internal_error", "internal"):
        return _err(None, code or f"http_{http_status}", msg, http_status, _retry_after(headers))
    return _err(REJECTED, code or f"http_{http_status}", msg, http_status)


# --- Meta (Instagram Graph API and Marketing API) ---------------------------------------------------------------
# Error envelope: {"error": {"message", "type", "code", "error_subcode", ...}}. Codes from memory, verify.
META_RATE_CODES = {4, 17, 32, 341, 613, 80000, 80001, 80002, 80003, 80004, 80005, 80006, 80008, 80014}
META_AUTH_CODES = {102, 190, 200, 10, 299}                      # 190: invalid/expired token; 10, 200-299: permission
META_TRANSIENT_CODES = {1, 2}                              # 1 unknown, 2 temporary service issue
META_TRANSIENT_SUBCODES = {2207001, 2207032, 2207003, 2207020}  # media upload/server issues, timeouts (retry)
META_IG_LIMIT_SUBCODES = {2207042}                              # daily publishing limit reached
META_IG_REJECT_SUBCODES = {2207026, 2207023, 2207010, 2207009, 2207004, 2207005, 2207006, 2207011, 2207028}


def map_meta_error(http_status: int, body: dict | None, headers: dict | None = None) -> PlatformError:
    err = (body or {}).get("error") or {}
    code, sub = err.get("code"), err.get("error_subcode")
    msg = str(err.get("message") or "")
    label = f"{code}/{sub}" if sub else str(code or f"http_{http_status}")
    if sub in META_IG_LIMIT_SUBCODES or code in META_RATE_CODES:
        return _err(RATE_LIMITED, label, msg, http_status, _retry_after(headers))
    if code in META_AUTH_CODES or (isinstance(code, int) and 200 <= code <= 299) or http_status == 401:
        return _err(AUTH_EXPIRED, label, msg, http_status)
    if sub in META_TRANSIENT_SUBCODES or code in META_TRANSIENT_CODES or http_status >= 500:
        return _err(None, label, msg, http_status, _retry_after(headers))
    if sub in META_IG_REJECT_SUBCODES or code in (100, 2207) or http_status == 400:
        return _err(REJECTED, label, msg, http_status)
    return _err(REJECTED, label, msg, http_status)


# --- YouTube Data API -------------------------------------------------------------------------------------------
# Error envelope: {"error": {"code", "message", "errors": [{"reason", "domain"}]}}. Reasons from memory, verify.
YT_RATE_REASONS = {"quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded", "rateLimitExceeded",
                   "userRateLimitExceeded"}
YT_AUTH_REASONS = {"authError", "insufficientPermissions", "forbidden", "youtubeSignupRequired", "accessNotConfigured",
                   "unauthorized", "invalidCredentials"}
YT_REJECT_REASONS = {"invalidVideoMetadata", "invalidTitle", "invalidDescription", "invalidTags", "mediaBodyRequired",
                     "invalidCategoryId", "badRequest", "invalidMediaType", "uploadFormatNotSupported"}


def map_youtube_error(http_status: int, body: dict | None, headers: dict | None = None) -> PlatformError:
    err = (body or {}).get("error") or {}
    reasons = [e.get("reason") for e in (err.get("errors") or []) if isinstance(e, dict)]
    reason = next((r for r in reasons if r), "") or str(err.get("status") or "")
    msg = str(err.get("message") or "")
    code = reason or f"http_{http_status}"
    if reason in YT_RATE_REASONS or http_status == 429:
        return _err(RATE_LIMITED, code, msg, http_status, _retry_after(headers))
    if http_status == 401 or reason in YT_AUTH_REASONS:
        return _err(AUTH_EXPIRED, code, msg, http_status)
    if http_status >= 500 or reason in ("backendError", "internalError", "serviceUnavailable"):
        return _err(None, code, msg, http_status, _retry_after(headers))
    if reason in YT_REJECT_REASONS or http_status in (400, 404, 409):
        return _err(REJECTED, code, msg, http_status)
    return _err(REJECTED, code, msg, http_status)


def _retry_after(headers: dict | None) -> float | None:
    for k, v in (headers or {}).items():
        if k.lower() == "retry-after":
            try:
                return max(0.0, float(v))
            except (TypeError, ValueError):
                return None
    return None


MAPPERS = {"tiktok": map_tiktok_error, "instagram": map_meta_error, "youtube": map_youtube_error,
           "meta": map_meta_error}
