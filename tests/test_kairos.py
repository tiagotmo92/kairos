"""Testes automatizados da Fase 1 do K.A.I.R.O.S."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from kairos.channels.web_api import create_app
from kairos.config import Settings


def _make_test_client(tmp_path: Path) -> TestClient:
    settings = Settings(
        _env_file=None,
        sqlite_path=str(tmp_path / "test_kairos.db"),
        llm_provider="demo",
        gemini_api_key="",
        groq_api_key="",
        ai_memory_worker_url="",
        supabase_service_role_key="",
        tts_enabled=False,
        pc_search_roots=str(tmp_path),
    )
    app = create_app(custom_settings=settings, start_scheduler=False)
    return TestClient(app)


def test_health_and_tools_registered(tmp_path: Path) -> None:
    with _make_test_client(tmp_path) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "K.A.I.R.O.S."
        assert data["llm_mode"] == "demo"
        assert data["tools_count"] >= 10

        tools = client.get("/api/tools").json()["tools"]
        names = {t["name"] for t in tools}
        assert {"save_memory", "search_memories", "create_reminder", "get_pc_status", "run_safe_command"}.issubset(names)


def test_memory_crud_and_search(tmp_path: Path) -> None:
    with _make_test_client(tmp_path) as client:
        created = client.post(
            "/api/memories",
            json={
                "title": "Usar pgvector 1024d no ai-memory",
                "content": "Padronizar embeddings em 1024 dimensões via Cloudflare Workers AI.",
                "type": "lesson",
                "tags": ["supabase", "cloudflare"],
            },
        )
        assert created.status_code == 200
        mem = created.json()["memory"]
        assert mem["slug"] == "usar-pgvector-1024d-no-ai-memory"

        found = client.get("/api/memories?q=pgvector&type=lesson").json()["memories"]
        assert len(found) == 1
        assert found[0]["title"] == "Usar pgvector 1024d no ai-memory"

        deleted = client.delete(f"/api/memories/{mem['id']}")
        assert deleted.status_code == 200
        assert client.get("/api/memories?q=pgvector").json()["memories"] == []


def test_reminders_and_autonomy_trigger(tmp_path: Path) -> None:
    with _make_test_client(tmp_path) as client:
        past_due = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        resp = client.post(
            "/api/reminders",
            json={"title": "Revisar biblioteca de lições", "due_at": past_due, "recurrence": "once"},
        )
        assert resp.status_code == 200
        rem_id = resp.json()["reminder"]["id"]

        pending = client.get("/api/reminders?status=pending").json()["reminders"]
        assert any(r["id"] == rem_id for r in pending)

        # Trigger autonomous due check
        fired = asyncio.run(client.app.state.autonomy.check_due_reminders())
        assert len(fired) == 1
        assert fired[0]["id"] == rem_id

        # No longer pending
        assert client.get("/api/reminders?status=pending").json()["reminders"] == []


def test_routines_toggle_and_run(tmp_path: Path) -> None:
    with _make_test_client(tmp_path) as client:
        routines = client.get("/api/routines").json()["routines"]
        slugs = {r["slug"] for r in routines}
        assert {"briefing-matinal", "revisao-licoes-dia"}.issubset(slugs)

        patched = client.patch("/api/routines/briefing-matinal", json={"enabled": False})
        assert patched.status_code == 200
        assert patched.json()["routine"]["enabled"] is False

        run_resp = client.post("/api/routines/revisao-licoes-dia/run")
        assert run_resp.status_code == 200
        assert run_resp.json()["ok"] is True


def test_safety_blocks_destructive_and_queues_safe_command(tmp_path: Path) -> None:
    with _make_test_client(tmp_path) as client:
        registry = client.app.state.registry

        blocked = asyncio.run(registry.execute("run_safe_command", {"command": "rm -rf /"}))
        assert blocked["ok"] is False
        assert blocked["blocked"] is True

        queued = asyncio.run(registry.execute("run_safe_command", {"command": "Write-Output 'ok'"}))
        assert queued["ok"] is True
        assert queued["requires_confirmation"] is True
        action_id = queued["action"]["id"]

        pending = client.get("/api/safety/pending").json()["pending"]
        assert len(pending) == 1

        rejected = client.post(f"/api/safety/{action_id}/reject")
        assert rejected.status_code == 200
        assert client.get("/api/safety/pending").json()["pending"] == []


def test_chat_demo_mode_executes_real_tools_and_serves_hud(tmp_path: Path) -> None:
    sample_file = tmp_path / "projeto_kairos_notas.txt"
    sample_file.write_text("anotação teste", encoding="utf-8")

    with _make_test_client(tmp_path) as client:
        # HUD page loads
        hud = client.get("/")
        assert hud.status_code == 200
        assert "K.A.I.R.O.S." in hud.text

        # Chat triggers real PC telemetry tool
        pc_chat = client.post("/api/chat", json={"message": "Qual é o status do pc?", "speak": False})
        assert pc_chat.status_code == 200
        body = pc_chat.json()
        assert "CPU" in body["reply"]
        assert body["tools_used"][0]["name"] == "get_pc_status"

        # Chat triggers real memory saving
        save_chat = client.post(
            "/api/chat",
            json={"message": "Salva lição: sempre habilitar RLS nas tabelas do Supabase", "speak": False},
        )
        assert save_chat.status_code == 200
        assert save_chat.json()["tools_used"][0]["name"] == "save_memory"

        # Local file search works inside configured search roots
        files = asyncio.run(client.app.state.registry.execute("search_local_files", {"query": "kairos_notas"}))
        assert files["ok"] is True
        assert files["count"] == 1


def test_cloud_auth_protection_and_login_flow(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        sqlite_path=str(tmp_path / "auth_kairos.db"),
        llm_provider="demo",
        gemini_api_key="",
        groq_api_key="",
        ai_memory_worker_url="",
        supabase_service_role_key="",
        tts_enabled=False,
        kairos_cloud_mode=True,
        kairos_access_password="super-secret-password-2026",
    )
    app = create_app(custom_settings=settings, start_scheduler=False)

    with TestClient(app) as client:
        # Unauthenticated requests must be rejected
        assert client.get("/api/memories").status_code == 401
        assert client.post("/api/chat", json={"message": "oi", "speak": False}).status_code == 401

        # /api/health hides sensitive metadata before login
        health = client.get("/api/health").json()
        assert health["auth_required"] is True
        assert health["authenticated"] is False
        assert "tools_count" not in health

        # Wrong password rejected
        bad = client.post("/api/auth/login", json={"password": "wrong"})
        assert bad.status_code == 401

        # Right password sets HttpOnly session cookie & unlocks API
        ok = client.post("/api/auth/login", json={"password": "super-secret-password-2026"})
        assert ok.status_code == 200
        assert client.get("/api/memories").status_code == 200
        assert client.get("/api/health").json()["authenticated"] is True

        # Cloud mode disables dangerous local PC execution tools
        cmd = asyncio.run(app.state.registry.execute("run_safe_command", {"command": "Write-Output 'hi'"}))
        assert cmd["ok"] is False
        assert cmd["blocked"] is True

        # Logout revokes session
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/memories").status_code == 401

        # Bearer token works for mobile/API shortcuts
        bearer_ok = client.get(
            "/api/memories",
            headers={"Authorization": "Bearer super-secret-password-2026"},
        )
        assert bearer_ok.status_code == 200


def test_tts_cleaner_strips_all_emojis() -> None:
    from kairos.channels.tts import _clean_for_speech

    cleaned = _clean_for_speech("Boa tarde Tiago! 😄🚀 Tudo pronto ✅ para o **K.A.I.R.O.S.** 🎯")
    assert "😄" not in cleaned
    assert "🚀" not in cleaned
    assert "✅" not in cleaned
    assert "🎯" not in cleaned
    assert "Boa tarde Tiago" in cleaned
    assert "K.A.I.R.O.S." in cleaned


def test_parse_mcp_memories_markdown() -> None:
    from kairos.knowledge.store import MemoryStore

    sample = (
        "### [note] Servidor Central de Memória das IAs (`bem-vindo-ai-memory`)\n"
        "Tags: setup, cloudflare, supabase | Atualizado: 2026-11-27T21:22:24+00:00\n\n"
        "Memória central hospedada na Cloudflare Workers."
    )
    items = MemoryStore.parse_mcp_memories_markdown(sample)
    assert len(items) == 1
    assert items[0]["slug"] == "bem-vindo-ai-memory"
    assert items[0]["type"] == "note"
    assert items[0]["tags"] == ["setup", "cloudflare", "supabase"]
    assert items[0]["origin"] == "cloudflare_worker"



