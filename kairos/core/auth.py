"""Autenticação por sessão assinada (HMAC-SHA256) para acesso remoto seguro do K.A.I.R.O.S."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import Request, WebSocket

from kairos.config import Settings


COOKIE_NAME = "kairos_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 dias


class AuthManager:
    """Protege API REST e WebSocket quando `KAIROS_ACCESS_PASSWORD` está configurada."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        # Deriva segredo estável se configurado; senão gera segredo por instância
        raw_secret = settings.kairos_session_secret.strip()
        if not raw_secret:
            if settings.has_auth:
                raw_secret = hashlib.sha256(
                    f"kairos-session::{settings.kairos_access_password}::{settings.supabase_url}".encode("utf-8")
                ).hexdigest()
            else:
                raw_secret = secrets.token_hex(32)
        self._secret = raw_secret.encode("utf-8")
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    @property
    def enabled(self) -> bool:
        return self.settings.has_auth

    def verify_password(self, password: str) -> bool:
        if not self.enabled:
            return True
        return hmac.compare_digest(
            password.encode("utf-8"),
            self.settings.kairos_access_password.encode("utf-8"),
        )

    def check_rate_limit(self, client_ip: str, max_attempts: int = 8, window_seconds: int = 300) -> bool:
        now = time.time()
        bucket = self._attempts[client_ip]
        while bucket and now - bucket[0] > window_seconds:
            bucket.popleft()
        return len(bucket) < max_attempts

    def record_failed_attempt(self, client_ip: str) -> None:
        self._attempts[client_ip].append(time.time())

    def clear_attempts(self, client_ip: str) -> None:
        self._attempts.pop(client_ip, None)

    def create_session_token(self) -> str:
        exp = int(time.time()) + SESSION_TTL_SECONDS
        nonce = secrets.token_hex(8)
        payload = f"{exp}.{nonce}"
        sig = hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_session_token(self, token: str | None) -> bool:
        if not self.enabled:
            return True
        if not token:
            return False
        parts = token.split(".")
        if len(parts) != 3:
            return False
        exp_str, nonce, sig = parts
        try:
            exp = int(exp_str)
        except ValueError:
            return False
        if exp < int(time.time()):
            return False
        payload = f"{exp_str}.{nonce}"
        expected = hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)

    def is_request_authenticated(self, request: Request) -> bool:
        if not self.enabled:
            return True
        # 1) Signed session cookie
        cookie_token = request.cookies.get(COOKIE_NAME)
        if self.verify_session_token(cookie_token):
            return True
        # 2) Bearer token (útil para atalhos do celular / integrações externas)
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            bearer = auth_header[7:].strip()
            if self.verify_password(bearer):
                return True
        return False

    def is_websocket_authenticated(self, ws: WebSocket) -> bool:
        if not self.enabled:
            return True
        cookie_token = ws.cookies.get(COOKIE_NAME)
        if self.verify_session_token(cookie_token):
            return True
        token_param = ws.query_params.get("token", "")
        if token_param and self.verify_password(token_param):
            return True
        return False

    def status_for_request(self, request: Request) -> dict[str, Any]:
        return {
            "auth_required": self.enabled,
            "authenticated": self.is_request_authenticated(request),
            "cloud_mode": self.settings.kairos_cloud_mode,
        }
