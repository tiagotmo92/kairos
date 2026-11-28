"""Repositório unificado de memórias, lições, lembretes, rotinas e conversas.

Prioridade para `memories` (skill | lesson | note):
1. Cloudflare Worker (`AI_MEMORY_WORKER_URL`) — preserva embeddings 1024d entre todos os dispositivos.
2. Supabase PostgREST direto (`SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`).
3. SQLite local (`data/kairos.db`) — sempre ativo como cache rápido e fallback offline.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from kairos.config import Settings


def slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", normalized.lower()).strip("-")
    return cleaned[:64] or f"item-{str(uuid4())[:8]}"


class MemoryStore:
    """Gerencia SQLite local + sincronização com Cloudflare Worker e Supabase."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db_path = Path(settings.sqlite_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_sqlite()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_sqlite(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL CHECK (type IN ('skill', 'lesson', 'note')),
                    slug TEXT UNIQUE,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '[]',
                    source_ai TEXT NOT NULL DEFAULT 'kairos',
                    drive_file_id TEXT,
                    synced_remote INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL DEFAULT 'default',
                    channel TEXT NOT NULL DEFAULT 'web',
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reminders (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    due_at TEXT NOT NULL,
                    recurrence TEXT NOT NULL DEFAULT 'once',
                    status TEXT NOT NULL DEFAULT 'pending',
                    channel TEXT NOT NULL DEFAULT 'web',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS routines (
                    id TEXT PRIMARY KEY,
                    slug TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    trigger_type TEXT NOT NULL DEFAULT 'schedule',
                    schedule_time TEXT,
                    prompt_or_action TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_run_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS activity_logs (
                    id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                """
            )

            now = datetime.now(timezone.utc).isoformat()
            # Seed starter routines matching Supabase
            starter_routines = [
                (
                    str(uuid4()),
                    "briefing-matinal",
                    "Briefing Matinal",
                    "Resumo diário com clima, lembretes pendentes e últimas lições registradas.",
                    "schedule",
                    "08:00",
                    "Faça um briefing matinal descontraído e objetivo: confira o clima atual, liste meus lembretes pendentes e destaque as 2 últimas lições ou notas salvas na minha memória.",
                    1,
                    None,
                    now,
                    now,
                ),
                (
                    str(uuid4()),
                    "revisao-licoes-dia",
                    "Check-in de Lições do Dia",
                    "Lembra no fim do expediente de registrar algum aprendizado ou decisão importante na biblioteca.",
                    "schedule",
                    "18:30",
                    "Mande uma mensagem curta e amigável perguntando qual foi o principal aprendizado ou solução de projeto hoje para registrar na minha biblioteca ai-memory.",
                    1,
                    None,
                    now,
                    now,
                ),
            ]
            conn.executemany(
                """
                INSERT OR IGNORE INTO routines
                (id, slug, name, description, trigger_type, schedule_time, prompt_or_action, enabled, last_run_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                starter_routines,
            )

    # ------------------------------------------------------------------
    # HTTP Helpers (Cloudflare Worker & Supabase PostgREST)
    # ------------------------------------------------------------------
    def _worker_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.settings.ai_memory_worker_token:
            headers["Authorization"] = f"Bearer {self.settings.ai_memory_worker_token.strip()}"
        return headers

    async def _call_worker_mcp(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.settings.ai_memory_worker_url.rstrip('/')}{self.settings.ai_memory_mcp_path}"
        body = {
            "jsonrpc": "2.0",
            "id": str(uuid4())[:8],
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json=body, headers=self._worker_headers())
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                raise RuntimeError(str(data["error"]))
            return data.get("result") or {}

    @staticmethod
    def parse_mcp_memories_markdown(markdown_text: str) -> list[dict[str, Any]]:
        """Converte a resposta Markdown do ai-memory-mcp em objetos estruturados."""
        if not markdown_text or "nenhuma memória" in markdown_text.lower():
            return []
        pattern = re.compile(
            r"###\s+\[(skill|lesson|note)\]\s+(.+?)\s+\(`([^`]+)`\)\s*\n"
            r"(?:Tags:\s*(.*?)\s*\|\s*Atualizado:\s*([^\n]+)\n)?\s*"
            r"([\s\S]*?)(?=\n###\s+\[(?:skill|lesson|note)\]|$)",
            re.IGNORECASE,
        )
        items: list[dict[str, Any]] = []
        for match in pattern.finditer(markdown_text):
            m_type, title, slug, raw_tags, updated_at, content = match.groups()
            tags = [t.strip() for t in (raw_tags or "").split(",") if t.strip() and t.strip() != "-"]
            items.append(
                {
                    "id": slug,
                    "type": m_type.lower(),
                    "slug": slug.strip(),
                    "title": title.strip(),
                    "content": content.strip(),
                    "tags": tags,
                    "source_ai": "ai-memory-mcp",
                    "drive_file_id": None,
                    "synced_remote": True,
                    "origin": "cloudflare_worker",
                    "updated_at": (updated_at or "").strip() or None,
                }
            )
        return items

    def _supabase_headers(self) -> dict[str, str]:
        key = self.settings.supabase_service_role_key.strip()
        headers = {
            "apikey": key,
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        }
        # Chaves novas (sb_secret_...) autenticam via `apikey`; chaves legadas (JWT eyJ...) usam Bearer
        if not key.startswith("sb_secret_"):
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def backend_status(self) -> dict[str, Any]:
        return {
            "worker_connected": self.settings.has_worker,
            "worker_url": self.settings.ai_memory_worker_url or None,
            "supabase_connected": self.settings.has_supabase,
            "supabase_url": self.settings.supabase_url,
            "gdrive_configured": self.settings.has_gdrive,
            "local_cache": str(self.db_path),
            "memory_mode": (
                "cloudflare_worker"
                if self.settings.has_worker
                else ("supabase_direct" if self.settings.has_supabase else "sqlite_local")
            ),
        }

    # ------------------------------------------------------------------
    # Memories & Lessons (public.memories compatible)
    # ------------------------------------------------------------------
    async def save_memory(
        self,
        title: str,
        content: str,
        mem_type: str = "lesson",
        tags: list[str] | None = None,
        slug: str | None = None,
        drive_file_id: str | None = None,
        source_ai: str = "kairos",
    ) -> dict[str, Any]:
        mem_type = mem_type if mem_type in ("skill", "lesson", "note") else "lesson"
        clean_tags = sorted({t.strip().lower() for t in (tags or []) if t and t.strip()})
        final_slug = slug or slugify(title)
        now = datetime.now(timezone.utc).isoformat()
        mem_id = str(uuid4())
        synced_remote = 0
        sync_target = "local"
        remote_warning: str | None = None

        payload = {
            "type": mem_type,
            "slug": final_slug,
            "title": title.strip(),
            "content": content.strip(),
            "tags": clean_tags,
            "source_ai": source_ai,
            "drive_file_id": drive_file_id,
        }

        # 1) Try Cloudflare Worker ai-memory-mcp (generates real 1024d Workers AI embeddings!)
        if self.settings.has_worker:
            try:
                mcp_args = {
                    "type": mem_type,
                    "slug": final_slug,
                    "title": payload["title"],
                    "content": payload["content"],
                    "tags": clean_tags,
                    "source_ai": source_ai,
                }
                result = await self._call_worker_mcp("save_memory", mcp_args)
                if not result.get("isError"):
                    synced_remote = 1
                    sync_target = "cloudflare_worker"
                else:
                    remote_warning = f"Worker retornou erro: {result}"
            except Exception as exc:
                remote_warning = f"Worker indisponível ({exc})"

        # 2) Fallback to Supabase direct REST API
        elif self.settings.has_supabase:
            url = f"{self.settings.supabase_url.rstrip('/')}/rest/v1/memories"
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(
                        url,
                        json=payload,
                        headers={**self._supabase_headers(), "Prefer": "resolution=merge-duplicates,return=representation"},
                    )
                    if resp.is_success:
                        synced_remote = 1
                        sync_target = "supabase"
                        rows = resp.json()
                        if isinstance(rows, list) and rows and rows[0].get("id"):
                            mem_id = str(rows[0]["id"])
                    else:
                        remote_warning = f"Supabase respondeu HTTP {resp.status_code}"
            except Exception as exc:
                remote_warning = f"Supabase indisponível ({exc})"

        # Always store/update in local SQLite cache
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, created_at FROM memories WHERE slug = ?",
                (final_slug,),
            ).fetchone()
            if existing:
                mem_id = existing["id"]
                created_at = existing["created_at"]
                conn.execute(
                    """
                    UPDATE memories
                    SET type = ?, title = ?, content = ?, tags = ?, source_ai = ?,
                        drive_file_id = COALESCE(?, drive_file_id),
                        synced_remote = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        mem_type,
                        payload["title"],
                        payload["content"],
                        json.dumps(clean_tags, ensure_ascii=False),
                        source_ai,
                        drive_file_id,
                        synced_remote,
                        now,
                        mem_id,
                    ),
                )
            else:
                created_at = now
                conn.execute(
                    """
                    INSERT INTO memories
                    (id, type, slug, title, content, tags, source_ai, drive_file_id, synced_remote, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mem_id,
                        mem_type,
                        final_slug,
                        payload["title"],
                        payload["content"],
                        json.dumps(clean_tags, ensure_ascii=False),
                        source_ai,
                        drive_file_id,
                        synced_remote,
                        created_at,
                        now,
                    ),
                )

        return {
            "id": mem_id,
            "type": mem_type,
            "slug": final_slug,
            "title": payload["title"],
            "content": payload["content"],
            "tags": clean_tags,
            "source_ai": source_ai,
            "drive_file_id": drive_file_id,
            "synced_remote": bool(synced_remote),
            "sync_target": sync_target,
            "warning": remote_warning,
            "created_at": created_at,
            "updated_at": now,
        }

    async def search_memories(
        self,
        query: str = "",
        mem_type: str | None = None,
        tag: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []

        # 1) Cloudflare Worker ai-memory-mcp semantic 1024d + hybrid search
        if self.settings.has_worker:
            try:
                args: dict[str, Any] = {"query": query or "", "limit": limit}
                if mem_type:
                    args["type"] = mem_type
                if tag:
                    args["tag"] = tag
                result = await self._call_worker_mcp("search_memories", args)
                blocks = result.get("content") or []
                text_out = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                parsed = self.parse_mcp_memories_markdown(text_out)
                if parsed:
                    return parsed[:limit]
            except Exception:
                pass

        # 2) Direct Supabase RPC search_memories
        if self.settings.has_supabase:
            url = f"{self.settings.supabase_url.rstrip('/')}/rest/v1/rpc/search_memories"
            body = {
                "query_text": query or "",
                "query_embedding": None,
                "filter_type": mem_type,
                "filter_tag": tag,
                "match_count": limit,
            }
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(url, json=body, headers=self._supabase_headers())
                    if resp.is_success:
                        rows = resp.json()
                        if isinstance(rows, list) and rows:
                            return [self._normalize_memory(r, source="supabase") for r in rows[:limit]]
            except Exception:
                pass

        # 3) Local SQLite search
        return self._search_sqlite_memories(query=query, mem_type=mem_type, tag=tag, limit=limit)

    def _search_sqlite_memories(
        self,
        query: str = "",
        mem_type: str | None = None,
        tag: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if mem_type:
            clauses.append("type = ?")
            params.append(mem_type)
        if tag:
            clauses.append("LOWER(tags) LIKE ?")
            params.append(f'%"{tag.lower()}"%')
        if query.strip():
            tokens = [tok.strip().lower() for tok in query.split() if len(tok.strip()) >= 2]
            if tokens:
                token_clauses = []
                for tok in tokens[:6]:
                    token_clauses.append("(LOWER(title) LIKE ? OR LOWER(content) LIKE ? OR LOWER(tags) LIKE ?)")
                    like = f"%{tok}%"
                    params.extend([like, like, like])
                clauses.append("(" + " OR ".join(token_clauses) + ")")

        sql = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_memory(row) for row in rows]

    def list_local_memories(self, mem_type: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        return self._search_sqlite_memories(query="", mem_type=mem_type, limit=limit)

    def delete_local_memory(self, mem_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
            return cur.rowcount > 0

    def _row_to_memory(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "type": row["type"],
            "slug": row["slug"],
            "title": row["title"],
            "content": row["content"],
            "tags": json.loads(row["tags"] or "[]"),
            "source_ai": row["source_ai"],
            "drive_file_id": row["drive_file_id"],
            "synced_remote": bool(row["synced_remote"]),
            "origin": "local",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _normalize_memory(self, item: dict[str, Any], source: str) -> dict[str, Any]:
        tags = item.get("tags") or []
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except Exception:
                tags = [t.strip() for t in tags.split(",") if t.strip()]
        return {
            "id": str(item.get("id", "")),
            "type": item.get("type", "note"),
            "slug": item.get("slug"),
            "title": item.get("title", ""),
            "content": item.get("content", ""),
            "tags": tags,
            "source_ai": item.get("source_ai", "unknown"),
            "drive_file_id": item.get("drive_file_id"),
            "score": item.get("score"),
            "synced_remote": True,
            "origin": source,
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
        }

    # ------------------------------------------------------------------
    # Conversations
    # ------------------------------------------------------------------
    async def add_message(
        self,
        role: str,
        content: str,
        session_id: str = "default",
        channel: str = "web",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        msg_id = str(uuid4())
        now = datetime.now(timezone.utc).isoformat()
        meta = metadata or {}
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations (id, session_id, channel, role, content, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (msg_id, session_id, channel, role, content, json.dumps(meta, ensure_ascii=False), now),
            )
        if self.settings.has_supabase:
            await self._mirror_supabase(
                "kairos_conversations",
                {
                    "id": msg_id,
                    "session_id": session_id,
                    "channel": channel,
                    "role": role,
                    "content": content,
                    "metadata": meta,
                },
            )
        return {
            "id": msg_id,
            "session_id": session_id,
            "channel": channel,
            "role": role,
            "content": content,
            "metadata": meta,
            "created_at": now,
        }

    def get_recent_messages(self, session_id: str = "default", limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM conversations
                WHERE session_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        messages = [
            {
                "id": r["id"],
                "session_id": r["session_id"],
                "channel": r["channel"],
                "role": r["role"],
                "content": r["content"],
                "metadata": json.loads(r["metadata"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in reversed(rows)
        ]
        return messages

    # ------------------------------------------------------------------
    # Reminders
    # ------------------------------------------------------------------
    async def create_reminder(
        self,
        title: str,
        due_at: str,
        notes: str = "",
        recurrence: str = "once",
        channel: str = "web",
    ) -> dict[str, Any]:
        rem_id = str(uuid4())
        now = datetime.now(timezone.utc).isoformat()
        recurrence = recurrence if recurrence in ("once", "daily", "weekly", "weekdays") else "once"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO reminders (id, title, notes, due_at, recurrence, status, channel, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (rem_id, title.strip(), notes.strip(), due_at, recurrence, channel, now, now),
            )
        if self.settings.has_supabase:
            await self._mirror_supabase(
                "kairos_reminders",
                {
                    "id": rem_id,
                    "title": title.strip(),
                    "notes": notes.strip(),
                    "due_at": due_at,
                    "recurrence": recurrence,
                    "status": "pending",
                    "channel": channel,
                },
            )
        return {
            "id": rem_id,
            "title": title.strip(),
            "notes": notes.strip(),
            "due_at": due_at,
            "recurrence": recurrence,
            "status": "pending",
            "channel": channel,
            "created_at": now,
            "updated_at": now,
        }

    def list_reminders(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = ? ORDER BY due_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM reminders ORDER BY due_at ASC").fetchall()
        return [dict(r) for r in rows]

    def update_reminder_status(self, reminder_id: str, status: str) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE reminders SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, reminder_id),
            )
            return cur.rowcount > 0

    async def update_reminder_status_sync(self, reminder_id: str, status: str) -> bool:
        updated = self.update_reminder_status(reminder_id, status)
        if updated and self.settings.has_supabase:
            await self._patch_supabase("kairos_reminders", f"id=eq.{reminder_id}", {"status": status})
        return updated

    def get_due_reminders(self) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE status = 'pending' AND due_at <= ? ORDER BY due_at ASC",
                (now,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Routines
    # ------------------------------------------------------------------
    def list_routines(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM routines ORDER BY schedule_time ASC, name ASC").fetchall()
        return [
            {
                **dict(r),
                "enabled": bool(r["enabled"]),
            }
            for r in rows
        ]

    def get_routine(self, slug_or_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM routines WHERE slug = ? OR id = ?",
                (slug_or_id, slug_or_id),
            ).fetchone()
        if not row:
            return None
        return {**dict(row), "enabled": bool(row["enabled"])}

    def toggle_routine(self, slug_or_id: str, enabled: bool) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE routines SET enabled = ?, updated_at = ? WHERE slug = ? OR id = ?",
                (1 if enabled else 0, now, slug_or_id, slug_or_id),
            )
        return self.get_routine(slug_or_id)

    async def toggle_routine_sync(self, slug_or_id: str, enabled: bool) -> dict[str, Any] | None:
        routine = self.toggle_routine(slug_or_id, enabled)
        if routine and self.settings.has_supabase:
            await self._patch_supabase("kairos_routines", f"slug=eq.{routine['slug']}", {"enabled": enabled})
        return routine

    def mark_routine_ran(self, slug_or_id: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE routines SET last_run_at = ?, updated_at = ? WHERE slug = ? OR id = ?",
                (now, now, slug_or_id, slug_or_id),
            )

    async def mark_routine_ran_sync(self, slug_or_id: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.mark_routine_ran(slug_or_id)
        routine = self.get_routine(slug_or_id)
        if routine and self.settings.has_supabase:
            await self._patch_supabase("kairos_routines", f"slug=eq.{routine['slug']}", {"last_run_at": now})

    # ------------------------------------------------------------------
    # Activity Logs
    # ------------------------------------------------------------------
    async def log_activity(
        self,
        event_type: str,
        summary: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        log_id = str(uuid4())
        now = datetime.now(timezone.utc).isoformat()
        det = details or {}
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO activity_logs (id, event_type, summary, details, created_at) VALUES (?, ?, ?, ?, ?)",
                (log_id, event_type, summary, json.dumps(det, ensure_ascii=False), now),
            )
        if self.settings.has_supabase:
            await self._mirror_supabase(
                "kairos_activity_logs",
                {"id": log_id, "event_type": event_type, "summary": summary, "details": det},
            )
        return {"id": log_id, "event_type": event_type, "summary": summary, "details": det, "created_at": now}

    def list_activity_logs(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM activity_logs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "event_type": r["event_type"],
                "summary": r["summary"],
                "details": json.loads(r["details"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    async def _mirror_supabase(self, table: str, payload: dict[str, Any]) -> None:
        url = f"{self.settings.supabase_url.rstrip('/')}/rest/v1/{table}"
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                await client.post(
                    url,
                    json=payload,
                    headers={**self._supabase_headers(), "Prefer": "resolution=merge-duplicates,return=minimal"},
                )
        except Exception:
            pass

    async def _patch_supabase(self, table: str, filter_query: str, payload: dict[str, Any]) -> None:
        url = f"{self.settings.supabase_url.rstrip('/')}/rest/v1/{table}?{filter_query}"
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                await client.patch(url, json=payload, headers=self._supabase_headers())
        except Exception:
            pass

    async def sync_from_supabase(self) -> dict[str, Any]:
        """Sincronização bidirecional: puxa memórias, conversas, lembretes, rotinas e logs do Supabase."""
        if not self.settings.has_supabase:
            return {"ok": False, "synced": False, "reason": "SUPABASE_SERVICE_ROLE_KEY não configurada."}

        base = self.settings.supabase_url.rstrip("/")
        headers = self._supabase_headers()
        counts: dict[str, int] = {"memories": 0, "conversations": 0, "reminders": 0, "routines": 0, "logs": 0}

        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                # 1. Memories (public.memories — sem baixar o vetor 1024d pesado!)
                r_mem = await client.get(
                    f"{base}/rest/v1/memories",
                    params={
                        "select": "id,type,slug,title,content,tags,source_ai,drive_file_id,created_at,updated_at",
                        "order": "updated_at.desc",
                        "limit": "50",
                    },
                    headers=headers,
                )
                r_conv = await client.get(
                    f"{base}/rest/v1/kairos_conversations",
                    params={"select": "*", "order": "created_at.desc", "limit": "50"},
                    headers=headers,
                )
                r_rem = await client.get(
                    f"{base}/rest/v1/kairos_reminders",
                    params={"select": "*", "order": "due_at.asc", "limit": "100"},
                    headers=headers,
                )
                r_rout = await client.get(
                    f"{base}/rest/v1/kairos_routines",
                    params={"select": "*"},
                    headers=headers,
                )
                r_logs = await client.get(
                    f"{base}/rest/v1/kairos_activity_logs",
                    params={"select": "*", "order": "created_at.desc", "limit": "40"},
                    headers=headers,
                )

            if r_mem.status_code in (401, 403) or r_rout.status_code in (401, 403):
                return {
                    "ok": False,
                    "synced": False,
                    "error": "Chave Supabase sem permissão (HTTP 401/403). Use a Secret key (sb_secret_...) ou service_role no .env.",
                }

            with self._connect() as conn:
                if r_mem.is_success:
                    for item in r_mem.json():
                        tags = item.get("tags") or []
                        conn.execute(
                            """
                            INSERT INTO memories
                            (id, type, slug, title, content, tags, source_ai, drive_file_id, synced_remote, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                            ON CONFLICT(id) DO UPDATE SET
                                type=excluded.type, slug=excluded.slug, title=excluded.title,
                                content=excluded.content, tags=excluded.tags, source_ai=excluded.source_ai,
                                drive_file_id=excluded.drive_file_id, synced_remote=1, updated_at=excluded.updated_at
                            """,
                            (
                                str(item["id"]),
                                item.get("type", "note"),
                                item.get("slug"),
                                item.get("title", ""),
                                item.get("content", ""),
                                json.dumps(tags, ensure_ascii=False),
                                item.get("source_ai") or "unknown",
                                item.get("drive_file_id"),
                                item.get("created_at") or datetime.now(timezone.utc).isoformat(),
                                item.get("updated_at") or datetime.now(timezone.utc).isoformat(),
                            ),
                        )
                        counts["memories"] += 1

                if r_conv.is_success:
                    for item in r_conv.json():
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO conversations
                            (id, session_id, channel, role, content, metadata, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(item["id"]),
                                item.get("session_id", "default"),
                                item.get("channel", "web"),
                                item.get("role", "assistant"),
                                item.get("content", ""),
                                json.dumps(item.get("metadata") or {}, ensure_ascii=False),
                                item.get("created_at") or datetime.now(timezone.utc).isoformat(),
                            ),
                        )
                        counts["conversations"] += 1

                if r_rem.is_success:
                    for item in r_rem.json():
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO reminders
                            (id, title, notes, due_at, recurrence, status, channel, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(item["id"]),
                                item.get("title", ""),
                                item.get("notes", ""),
                                item.get("due_at"),
                                item.get("recurrence", "once"),
                                item.get("status", "pending"),
                                item.get("channel", "web"),
                                item.get("created_at") or datetime.now(timezone.utc).isoformat(),
                                item.get("updated_at") or datetime.now(timezone.utc).isoformat(),
                            ),
                        )
                        counts["reminders"] += 1

                if r_rout.is_success:
                    for item in r_rout.json():
                        conn.execute(
                            """
                            INSERT INTO routines
                            (id, slug, name, description, trigger_type, schedule_time, prompt_or_action, enabled, last_run_at, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(slug) DO UPDATE SET
                                name=excluded.name, description=excluded.description,
                                schedule_time=excluded.schedule_time, prompt_or_action=excluded.prompt_or_action,
                                enabled=excluded.enabled, last_run_at=excluded.last_run_at, updated_at=excluded.updated_at
                            """,
                            (
                                str(item["id"]),
                                item["slug"],
                                item.get("name", ""),
                                item.get("description", ""),
                                item.get("trigger_type", "schedule"),
                                item.get("schedule_time"),
                                item.get("prompt_or_action", ""),
                                1 if item.get("enabled", True) else 0,
                                item.get("last_run_at"),
                                item.get("created_at") or datetime.now(timezone.utc).isoformat(),
                                item.get("updated_at") or datetime.now(timezone.utc).isoformat(),
                            ),
                        )
                        counts["routines"] += 1

                if r_logs.is_success:
                    for item in r_logs.json():
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO activity_logs
                            (id, event_type, summary, details, created_at)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                str(item["id"]),
                                item.get("event_type", "system"),
                                item.get("summary", ""),
                                json.dumps(item.get("details") or {}, ensure_ascii=False),
                                item.get("created_at") or datetime.now(timezone.utc).isoformat(),
                            ),
                        )
                        counts["logs"] += 1

            return {"ok": True, "synced": True, "counts": counts}
        except Exception as exc:
            return {"ok": False, "synced": False, "error": str(exc)}
