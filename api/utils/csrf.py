"""Double-submit CSRF protection (audit M30).

Auth is cookie-based (`access_token`), so any cross-site POST to the API would
ride the user's session. SameSite=Lax already blocks most of that; this module
adds defense-in-depth: a random `csrf_token` cookie is set at login and every
state-changing request that carries the session cookie must echo it back in the
`X-CSRF-Token` header (JS reads the cookie and sends it via fetchJSON).
"""

import secrets

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from jose import jwt

from api.config import settings

CSRF_COOKIE = "csrf_token"
SESSION_COOKIE = "access_token"
CSRF_HEADER = "X-CSRF-Token"
CSRF_MAX_AGE = 60 * 60 * 24
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# Routes that (re)establish or tear down the session cookie are never CSRF
# blocked. Without this, a stale `access_token` cookie left behind by logout
# (logout clears csrf_token but historically kept access_token) would make the
# middleware see "a session", find no csrf token, and lock the user out of
# logging back in. Login must always be possible.
_CSRF_EXEMPT_PATHS = {
    ("POST", "/token"),
    ("POST", "/logout"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/forgot-password"),
    ("POST", "/api/auth/reset-password"),
}


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def _cookie_secure(request: Request) -> bool:
    # Secure only over HTTPS so local HTTP development keeps working.
    return request.url.scheme == "https"


def _has_valid_session(request: Request) -> bool:
    """True only when a real, unexpired session cookie is present.

    An expired (or otherwise invalid) access_token must not trigger CSRF
    enforcement — otherwise a stale cookie would block login and every other
    state-changing call until the user manually cleared cookies.
    """
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return False
    try:
        jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return True
    except Exception:
        return False


def set_csrf_cookie(response: Response, request: Request) -> str:
    token = generate_csrf_token()
    response.set_cookie(
        key=CSRF_COOKIE,
        value=token,
        httponly=False,  # the JS must read it back and send it as a header
        secure=_cookie_secure(request),
        samesite="lax",
        max_age=CSRF_MAX_AGE,
        path="/",
    )
    return token


def clear_csrf_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=CSRF_COOKIE,
        path="/",
        secure=_cookie_secure(request),
        samesite="lax",
    )


async def enforce_csrf(request: Request, call_next) -> Response:
    """Middleware dispatch: reject state-changing cookie-authenticated requests
    whose X-CSRF-Token header does not match the csrf_token cookie."""
    method = request.method.upper()
    if method in _SAFE_METHODS:
        return await call_next(request)

    if (method, request.url.path) in _CSRF_EXEMPT_PATHS:
        return await call_next(request)

    if not _has_valid_session(request):
        return await call_next(request)

    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    supplied = request.headers.get(CSRF_HEADER)
    if not csrf_cookie or not supplied or not secrets.compare_digest(supplied, csrf_cookie):
        return JSONResponse(
            status_code=403,
            content={
                "detail": "Your session token is out of date. Please refresh the page and try again.",
            },
        )

    return await call_next(request)
