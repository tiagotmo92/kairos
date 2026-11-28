"""Servidor FastAPI + WebSocket do K.A.I.R.O.S. (API + Dashboard HUD)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from kairos import __version__
from kairos.channels.tts import synthesize_speech
from kairos.config import AUDIO_DIR, Settings, load_settings
from kairos.core.auth import COOKIE_NAME, SESSION_TTL_SECONDS, AuthManager
from kairos.core.autonomy import AutonomyEngine
from kairos.core.brain import KairosBrain
from kairos.core.event_bus import EventBus
from kairos.core.safety import SafetyGuard
from kairos.knowledge.gdrive_sync import DriveLibraryBridge
from kairos.knowledge.store import MemoryStore
from kairos.tools.assistant_tools import register_assistant_tools
from kairos.tools.knowledge_tools import register_knowledge_tools
from kairos.tools.pc_tools import collect_pc_metrics, register_pc_tools
from kairos.tools.registry import ToolRegistry


WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    session_id: str = Field(default="default")
    speak: bool = Field(default=True)


class MemoryCreateRequest(BaseModel):
    title: str = Field(..., min_length=2)
    content: str = Field(..., min_length=2)
    type: str = Field(default="lesson")
    tags: list[str] = Field(default_factory=list)


class ReminderCreateRequest(BaseModel):
    title: str = Field(..., min_length=2)
    in_minutes: int | None = Field(default=None)
    due_at: str | None = Field(default=None)
    notes: str = Field(default="")
    recurrence: str = Field(default="once")


class ReminderPatchRequest(BaseModel):
    status: str = Field(..., pattern="^(pending|completed|cancelled)$")


class RoutinePatchRequest(BaseModel):
    enabled: bool


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1)


def create_app(custom_settings: Settings | None = None, start_scheduler: bool = True) -> FastAPI:
    settings = custom_settings or load_settings()
    event_bus = EventBus()
    safety = SafetyGuard()
    auth = AuthManager(settings)
    store = MemoryStore(settings)
    drive_bridge = DriveLibraryBridge(settings, store)
    registry = ToolRegistry()

    # Register modular tool groups (SmartHome module plugs in here in Final Phase!)
    register_knowledge_tools(registry, store)
    register_assistant_tools(registry, settings, store)
    register_pc_tools(registry, settings, safety, event_bus)

    brain = KairosBrain(settings=settings, store=store, registry=registry, event_bus=event_bus)
    autonomy = AutonomyEngine(store=store, brain=brain, event_bus=event_bus)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.has_supabase:
            await store.sync_from_supabase()
        if start_scheduler:
            autonomy.start()
            await event_bus.publish("system", "K.A.I.R.O.S. online e motor autônomo ativo.")
        try:
            yield
        finally:
            if start_scheduler:
                autonomy.stop()

    app = FastAPI(title="K.A.I.R.O.S. — Assistente Autônomo", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.store = store
    app.state.brain = brain
    app.state.autonomy = autonomy
    app.state.event_bus = event_bus
    app.state.safety = safety
    app.state.auth = auth
    app.state.registry = registry
    app.state.drive_bridge = drive_bridge

    # ------------------------------------------------------------------
    # Authentication Middleware (protects /api/* when password is set)
    # ------------------------------------------------------------------
    PUBLIC_API_PATHS = {"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout"}

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and path not in PUBLIC_API_PATHS:
            if not auth.is_request_authenticated(request):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Autenticação necessária para acessar o K.A.I.R.O.S."},
                )
        return await call_next(request)

    # ------------------------------------------------------------------
    # Auth Endpoints & Cloud Sync
    # ------------------------------------------------------------------
    @app.get("/api/auth/status")
    async def auth_status(request: Request) -> dict[str, Any]:
        return auth.status_for_request(request)

    @app.post("/api/auth/login")
    async def auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        if not auth.check_rate_limit(client_ip):
            raise HTTPException(status_code=429, detail="Muitas tentativas de login. Aguarde alguns minutos.")
        if not auth.verify_password(req.password):
            auth.record_failed_attempt(client_ip)
            raise HTTPException(status_code=401, detail="Senha incorreta.")
        auth.clear_attempts(client_ip)
        token = auth.create_session_token()
        is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(
            key=COOKIE_NAME,
            value=token,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=is_https,
        )
        return {"ok": True, "authenticated": True}

    @app.post("/api/auth/logout")
    async def auth_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(key=COOKIE_NAME)
        return {"ok": True, "authenticated": False}

    @app.post("/api/sync")
    async def sync_now() -> dict[str, Any]:
        res = await store.sync_from_supabase()
        if res.get("ok"):
            await event_bus.publish("sync", "Sincronização bidirecional com Supabase concluída.", res.get("counts"))
        return res

    # ------------------------------------------------------------------
    # Health & Diagnostics
    # ------------------------------------------------------------------
    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        if auth.enabled and not auth.is_request_authenticated(request):
            return {
                "status": "online",
                "name": "K.A.I.R.O.S.",
                "auth_required": True,
                "authenticated": False,
            }
        return {
            "status": "online",
            "name": "K.A.I.R.O.S.",
            "version": __version__,
            "user_name": settings.kairos_user_name,
            "auth_required": auth.enabled,
            "authenticated": True,
            "cloud_mode": settings.kairos_cloud_mode,
            "llm_mode": settings.active_llm_mode,
            "llm_model": (
                settings.gemini_model
                if settings.active_llm_mode == "gemini"
                else (
                    settings.groq_model
                    if settings.active_llm_mode == "groq"
                    else (settings.ollama_model if settings.active_llm_mode == "ollama" else "demo-local")
                )
            ),
            "tts_enabled": settings.tts_enabled,
            "tts_voice": settings.tts_voice,
            "memory": store.backend_status(),
            "gdrive": drive_bridge.status(),
            "tools_count": len(registry.list_tools()),
            "pending_confirmations": len(safety.list_pending()),
        }

    # ------------------------------------------------------------------
    # Chat & Conversations
    # ------------------------------------------------------------------
    @app.post("/api/chat")
    async def chat(req: ChatRequest) -> dict[str, Any]:
        result = await brain.process_message(
            user_text=req.message,
            session_id=req.session_id,
            channel="web",
        )
        audio_url = None
        if req.speak and settings.tts_enabled:
            filename = await synthesize_speech(result["reply"], settings)
            if filename:
                audio_url = f"/api/audio/{filename}"

        return {
            **result,
            "audio_url": audio_url,
            "pending_confirmations": safety.list_pending(),
        }

    @app.get("/api/conversations")
    async def get_conversations(session_id: str = "default", limit: int = 30) -> dict[str, Any]:
        return {"messages": store.get_recent_messages(session_id=session_id, limit=limit)}

    # ------------------------------------------------------------------
    # Memories & Lessons (ai-memory)
    # ------------------------------------------------------------------
    @app.get("/api/memories")
    async def get_memories(q: str = "", type: str | None = None, limit: int = 25) -> dict[str, Any]:
        items = await store.search_memories(query=q, mem_type=type, limit=limit)
        return {"memories": items, "backend": store.backend_status()}

    @app.post("/api/memories")
    async def create_memory(req: MemoryCreateRequest) -> dict[str, Any]:
        saved = await store.save_memory(
            title=req.title,
            content=req.content,
            mem_type=req.type,
            tags=req.tags,
            source_ai="kairos-hud",
        )
        await event_bus.publish("memory_saved", f"Nova memória salva: {saved['title']}", saved)
        await store.log_activity("memory_saved", f"Salvo ({saved['type']}): {saved['title']}", {"slug": saved["slug"]})
        return {"ok": True, "memory": saved}

    @app.delete("/api/memories/{mem_id}")
    async def delete_memory(mem_id: str) -> dict[str, Any]:
        deleted = store.delete_local_memory(mem_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Memória não encontrada no cache local.")
        return {"ok": True, "deleted_id": mem_id}

    # ------------------------------------------------------------------
    # Reminders
    # ------------------------------------------------------------------
    @app.get("/api/reminders")
    async def get_reminders(status: str | None = None) -> dict[str, Any]:
        return {"reminders": store.list_reminders(status=status)}

    @app.post("/api/reminders")
    async def add_reminder(req: ReminderCreateRequest) -> dict[str, Any]:
        res = await registry.execute(
            "create_reminder",
            {
                "title": req.title,
                "in_minutes": req.in_minutes,
                "due_at": req.due_at,
                "notes": req.notes,
                "recurrence": req.recurrence,
            },
        )
        await event_bus.publish("reminder_created", f"Lembrete criado: {req.title}", res)
        return res

    @app.patch("/api/reminders/{reminder_id}")
    async def patch_reminder(reminder_id: str, req: ReminderPatchRequest) -> dict[str, Any]:
        ok = await store.update_reminder_status_sync(reminder_id, req.status)
        if not ok:
            raise HTTPException(status_code=404, detail="Lembrete não encontrado.")
        return {"ok": True, "id": reminder_id, "status": req.status}

    # ------------------------------------------------------------------
    # Routines (Autonomy)
    # ------------------------------------------------------------------
    @app.get("/api/routines")
    async def get_routines() -> dict[str, Any]:
        return {"routines": store.list_routines()}

    @app.post("/api/routines/{slug}/run")
    async def trigger_routine(slug: str) -> dict[str, Any]:
        res = await autonomy.run_routine_now(slug)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error", "Erro ao executar rotina."))
        return res

    @app.patch("/api/routines/{slug}")
    async def toggle_routine(slug: str, req: RoutinePatchRequest) -> dict[str, Any]:
        updated = await store.toggle_routine_sync(slug, req.enabled)
        if not updated:
            raise HTTPException(status_code=404, detail="Rotina não encontrada.")
        return {"ok": True, "routine": updated}

    # ------------------------------------------------------------------
    # PC Telemetry, Safety Queue, Tools & Activity
    # ------------------------------------------------------------------
    @app.get("/api/pc/status")
    async def pc_status() -> dict[str, Any]:
        return collect_pc_metrics()

    @app.get("/api/tools")
    async def list_tools() -> dict[str, Any]:
        return {"tools": registry.list_tools()}

    @app.get("/api/activity")
    async def get_activity(limit: int = 30) -> dict[str, Any]:
        return {"logs": store.list_activity_logs(limit=limit), "live_events": event_bus.recent_events(limit=limit)}

    @app.get("/api/safety/pending")
    async def safety_pending() -> dict[str, Any]:
        return {"pending": safety.list_pending()}

    @app.post("/api/safety/{action_id}/approve")
    async def safety_approve(action_id: str) -> dict[str, Any]:
        res = await safety.approve(action_id)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error"))
        await event_bus.publish("safety_approved", f"Ação aprovada: {res['action']['summary']}", res)
        return res

    @app.post("/api/safety/{action_id}/reject")
    async def safety_reject(action_id: str) -> dict[str, Any]:
        res = safety.reject(action_id)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error"))
        await event_bus.publish("safety_rejected", f"Ação recusada: {res['action']['summary']}", res)
        return res

    # ------------------------------------------------------------------
    # Direct Audio Transcription Fallback (MediaRecorder -> Gemini / Groq)
    # ------------------------------------------------------------------
    @app.post("/api/voice/transcribe")
    async def transcribe_voice(request: Request) -> dict[str, Any]:
        audio_bytes = await request.body()
        if not audio_bytes:
            return {"ok": False, "error": "Áudio vazio recebido."}
        content_type = (request.headers.get("content-type") or "audio/webm").split(";")[0].strip()

        if settings.has_gemini:
            try:
                from google import genai
                from google.genai import types

                client = genai.Client(
                    api_key=settings.gemini_api_key,
                    http_options=types.HttpOptions(
                        timeout=15000,
                        retry_options=types.HttpRetryOptions(attempts=1),
                    ),
                )
                models_to_try = list(
                    dict.fromkeys(
                        [
                            settings.gemini_model,
                            "gemini-flash-lite-latest",
                            "gemini-3.5-flash-lite",
                            "gemini-3.1-flash-lite",
                            "gemini-3.8-flash",
                        ]
                    )
                )
                last_exc: Exception | None = None
                for model_name in models_to_try:
                    try:
                        resp = await client.aio.models.generate_content(
                            model=model_name,
                            contents=[
                                types.Part.from_bytes(data=audio_bytes, mime_type=content_type),
                                "Transcreva exatamente o que foi falado em português do Brasil. Retorne apenas a transcrição limpa, sem comentários.",
                            ],
                        )
                        text = (resp.text or "").strip()
                        if text:
                            return {"ok": True, "transcript": text, "engine": model_name}
                        return {"ok": False, "error": "Não consegui distinguir fala no áudio gravado."}
                    except Exception as exc:
                        last_exc = exc
                        if any(c in str(exc) for c in ("503", "429", "404", "UNAVAILABLE", "RESOURCE_EXHAUSTED")):
                            continue
                        raise
                raise last_exc or RuntimeError("Modelos Gemini temporariamente indisponíveis.")
            except Exception as exc:
                return {"ok": False, "error": f"Falha na transcrição via Gemini: {exc}"}

        if settings.has_groq:
            try:
                import httpx

                ext = "webm" if "webm" in content_type else ("ogg" if "ogg" in content_type else "wav")
                async with httpx.AsyncClient(timeout=20.0) as client:
                    resp = await client.post(
                        "https://api.groq.com/openai/v1/audio/transcriptions",
                        headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                        data={"model": "whisper-large-v3-turbo", "language": "pt"},
                        files={"file": (f"voice.{ext}", audio_bytes, content_type)},
                    )
                    resp.raise_for_status()
                    text = (resp.json().get("text") or "").strip()
                    if text:
                        return {"ok": True, "transcript": text, "engine": "groq-whisper"}
                    return {"ok": False, "error": "Não consegui distinguir fala no áudio gravado."}
            except Exception as exc:
                return {"ok": False, "error": f"Falha na transcrição via Groq Whisper: {exc}"}

        return {
            "ok": False,
            "error": (
                "Seu navegador bloqueou o reconhecimento nativo (Web Speech API). "
                "Para transcrever áudio gravado em qualquer navegador (Brave/Firefox/Edge), "
                "coloque uma chave gratuita GEMINI_API_KEY ou GROQ_API_KEY no .env — ou abra http://localhost:8765 no Google Chrome!"
            ),
        }

    # ------------------------------------------------------------------
    # TTS Audio Endpoint
    # ------------------------------------------------------------------
    @app.get("/api/audio/{filename}")
    async def serve_audio(filename: str) -> FileResponse:
        if "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".mp3"):
            raise HTTPException(status_code=400, detail="Nome de arquivo inválido.")
        path = AUDIO_DIR / filename
        if not path.exists():
            raise HTTPException(status_code=404, detail="Áudio não encontrado.")
        return FileResponse(path, media_type="audio/mpeg")

    # ------------------------------------------------------------------
    # Real-Time WebSocket HUD Stream
    # ------------------------------------------------------------------
    @app.websocket("/ws")
    async def websocket_stream(ws: WebSocket) -> None:
        if not auth.is_websocket_authenticated(ws):
            await ws.close(code=4401)
            return
        await ws.accept()
        queue = event_bus.subscribe()
        try:
            await ws.send_json({"type": "connected", "summary": "HUD sincronizado em tempo real."})
            while True:
                event = await queue.get()
                await ws.send_json(event)
        except WebSocketDisconnect:
            pass
        finally:
            event_bus.unsubscribe(queue)

    # ------------------------------------------------------------------
    # Static Frontend HUD
    # ------------------------------------------------------------------
    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

        @app.get("/")
        async def index() -> FileResponse:
            return FileResponse(WEB_DIR / "index.html")

    return app


app = create_app()
