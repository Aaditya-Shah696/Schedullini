"""Typed exceptions for the backend.

Views translate these into HTTP responses in one place (core.http.api_view).
"""

from __future__ import annotations


class SchedulliniError(Exception):
    """Base class; `status` is the HTTP status views should map it to."""

    status = 500
    code = "internal_error"

    def __init__(self, message: str = "", code: str | None = None, **details):
        super().__init__(message or self.__class__.__name__)
        self.message = message or self.__class__.__name__
        if code:
            self.code = code
        self.details = details

    def to_dict(self) -> dict:
        out = {"error": self.code, "message": self.message}
        if self.details:
            out["details"] = self.details
        return out


class MalformedInput(SchedulliniError):
    status = 400
    code = "malformed_input"


class NotAuthenticated(SchedulliniError):
    status = 401
    code = "not_authenticated"


class PermissionDenied(SchedulliniError):
    status = 403
    code = "permission_denied"


class NotFound(SchedulliniError):
    status = 404
    code = "not_found"


class VersionConflict(SchedulliniError):
    """Optimistic-concurrency failure: client's plan_version is stale."""

    status = 409
    code = "version_conflict"


class RunAlreadyActive(SchedulliniError):
    """A chat turn is already streaming on this thread."""

    status = 409
    code = "run_already_active"


class HardViolation(SchedulliniError):
    """A mutation batch contained at least one hard violation; nothing applied."""

    status = 422
    code = "hard_violation"

    def __init__(self, message: str, violations: list[dict]):
        super().__init__(message)
        self.violations = violations

    def to_dict(self) -> dict:
        return {"error": self.code, "message": self.message, "violations": self.violations}


class ConfirmationRequired(SchedulliniError):
    """High-impact mutation needs an explicit user confirmation token."""

    status = 428
    code = "confirmation_required"

    def __init__(self, message: str, token: str, impact_summary: str, staged_diff: dict):
        super().__init__(message)
        self.token = token
        self.impact_summary = impact_summary
        self.staged_diff = staged_diff

    def to_dict(self) -> dict:
        return {
            "error": self.code,
            "message": self.message,
            "requires_confirmation": True,
            "token": self.token,
            "impact_summary": self.impact_summary,
            "staged_diff": self.staged_diff,
        }

    def to_model_dict(self) -> dict:
        """The variant shown to the agent — deliberately token-free."""
        return {
            "error": self.code,
            "message": self.message,
            "requires_confirmation": True,
            "impact_summary": self.impact_summary,
            "staged_diff": self.staged_diff,
            "note": (
                "The user must Accept or Reject this in the UI. If they accept, their next "
                "message will carry the confirm_token — re-call this tool with the same ops "
                "and that token. Never invent or guess a token."
            ),
        }


class BudgetExceeded(SchedulliniError):
    status = 429
    code = "budget_exceeded"


class RateLimited(SchedulliniError):
    status = 429
    code = "rate_limited"


class UpstreamError(SchedulliniError):
    """A dependency (Course Explorer, Anthropic API, ...) failed."""

    status = 502
    code = "upstream_error"


class ProviderNotConfigured(SchedulliniError):
    """No ANTHROPIC_API_KEY. House rule: fail loudly, never mock."""

    status = 503
    code = "provider_not_configured"
