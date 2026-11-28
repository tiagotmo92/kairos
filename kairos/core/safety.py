"""Camada de segurança e aprovações para ações sensíveis do K.A.I.R.O.S."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Awaitable, Callable
from uuid import uuid4


class RiskLevel(str, Enum):
    SAFE = "safe"
    CONFIRM = "confirm"
    BLOCKED = "blocked"


@dataclass
class PendingAction:
    id: str
    tool_name: str
    summary: str
    args: dict[str, Any]
    callback: Callable[[], Awaitable[dict[str, Any]]]
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc) + timedelta(minutes=5)
    )
    status: str = "pending"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tool_name": self.tool_name,
            "summary": self.summary,
            "args": self.args,
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "expires_at": self.expires_at.isoformat(),
        }


class SafetyGuard:
    """Gerencia aprovações de ações de risco médio e bloqueia padrões perigosos."""

    BLOCKED_PATTERNS = (
        "format ",
        "del /f /s",
        "rm -rf",
        "shutdown",
        "restart-computer",
        "remove-item -recurse -force",
        "reg delete",
        "bcdedit",
        "diskpart",
    )

    def __init__(self) -> None:
        self._pending: dict[str, PendingAction] = {}

    def check_command_text(self, text: str) -> RiskLevel:
        lower = text.lower()
        for pattern in self.BLOCKED_PATTERNS:
            if pattern in lower:
                return RiskLevel.BLOCKED
        return RiskLevel.CONFIRM

    def queue_confirmation(
        self,
        tool_name: str,
        summary: str,
        args: dict[str, Any],
        callback: Callable[[], Awaitable[dict[str, Any]]],
    ) -> PendingAction:
        self._cleanup_expired()
        action = PendingAction(
            id=str(uuid4())[:8],
            tool_name=tool_name,
            summary=summary,
            args=args,
            callback=callback,
        )
        self._pending[action.id] = action
        return action

    def list_pending(self) -> list[dict[str, Any]]:
        self._cleanup_expired()
        return [
            a.to_public_dict()
            for a in self._pending.values()
            if a.status == "pending"
        ]

    async def approve(self, action_id: str) -> dict[str, Any]:
        self._cleanup_expired()
        action = self._pending.get(action_id)
        if not action or action.status != "pending":
            return {"ok": False, "error": "Ação não encontrada ou expirada."}
        action.status = "approved"
        result = await action.callback()
        return {"ok": True, "action": action.to_public_dict(), "result": result}

    def reject(self, action_id: str) -> dict[str, Any]:
        self._cleanup_expired()
        action = self._pending.get(action_id)
        if not action or action.status != "pending":
            return {"ok": False, "error": "Ação não encontrada ou expirada."}
        action.status = "rejected"
        return {"ok": True, "action": action.to_public_dict()}

    def _cleanup_expired(self) -> None:
        now = datetime.now(timezone.utc)
        for action in list(self._pending.values()):
            if action.status == "pending" and action.expires_at < now:
                action.status = "expired"
