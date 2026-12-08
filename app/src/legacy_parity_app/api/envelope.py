"""One response shape for everything: {ok, data, warnings, allowed_actions, error, request_id}."""

from collections.abc import Iterable

from legacy_parity_app.safety.errors import Held, Problem

STATUS = {
    "NOT_FOUND": 404,
    "NOT_SUPPORTED": 501,
    "UNAUTHORIZED": 401,
    "FORBIDDEN": 403,
    "INVALID_REQUEST": 422,
    "INVALID_VENDOR_INVOICE": 422,
    "IDEMPOTENCY_KEY_REUSED": 422,
    "IDEMPOTENCY_KEY_REQUIRED": 400,
    "INTERNAL": 500,
}


def http_status(problem: Problem) -> int:
    """Held: 202. Codes with a status of their own: that. Any other refusal: 409."""
    return 202 if isinstance(problem, Held) else STATUS.get(problem.code, 409)


def envelope(
    request_id: str,
    *,
    data: dict | None = None,
    error: Problem | None = None,
    warnings: Iterable[str] = (),
    allowed: Iterable[str] = (),
) -> dict:
    return {
        "ok": error is None,
        "data": data,
        "warnings": list(warnings),
        "allowed_actions": list(allowed),
        "error": None
        if error is None
        else {
            "code": error.code,
            "message": error.message,
            "retryable": error.retryable,
            "details": error.details,
            "next_steps": error.next_steps,
        },
        "request_id": request_id,
    }
