import secrets

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from api.security import decode_access_token, generate_secure_token, is_secure_request

CSRF_COOKIE = "csrf_token"
SESSION_COOKIE = "access_token"
CSRF_HEADER = "X-CSRF-Token"
CSRF_MAX_AGE = 60 * 60 * 24
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

_CSRF_EXEMPT_PATHS = {
    ("POST", "/token"),
    ("POST", "/logout"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/forgot-password"),
    ("POST", "/api/auth/reset-password"),
}


def _has_valid_session(request: Request) -> bool:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return False
    return decode_access_token(token) is not None


def set_csrf_cookie(response: Response, request: Request) -> str:
    token = generate_secure_token()
    response.set_cookie(
        key=CSRF_COOKIE,
        value=token,
        httponly=False,
        secure=is_secure_request(request),
        samesite="lax",
        max_age=CSRF_MAX_AGE,
        path="/",
    )
    return token


def clear_csrf_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=CSRF_COOKIE,
        path="/",
        secure=is_secure_request(request),
        samesite="lax",
    )


async def enforce_csrf(request: Request, call_next) -> Response:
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
