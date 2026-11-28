"""Configurações centrais do K.A.I.R.O.S. carregadas via .env."""

from __future__ import annotations

from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
AUDIO_DIR = DATA_DIR / "audio"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Identidade e servidor
    kairos_host: str = Field(default="127.0.0.1")
    kairos_port: int = Field(default=8765)
    kairos_user_name: str = Field(default="Tiago")
    kairos_city: str = Field(default="Sao Paulo")
    kairos_timezone: str = Field(default="America/Sao_Paulo")
    kairos_cloud_mode: bool = Field(default=False)

    # Autenticação para acesso remoto / nuvem (deixe vazio localmente em 127.0.0.1)
    kairos_access_password: str = Field(default="")
    kairos_session_secret: str = Field(default="")

    # Provedor LLM (multi-provedor)
    llm_provider: str = Field(default="gemini")
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-flash-lite-latest")
    groq_api_key: str = Field(default="")
    groq_model: str = Field(default="llama-3.3-70b-versatile")
    ollama_base_url: str = Field(default="http://127.0.0.1:11434")
    ollama_model: str = Field(default="qwen2.5:7b")

    # Memória central — Cloudflare Worker (ai-memory com embeddings 1024d)
    ai_memory_worker_url: str = Field(default="")
    ai_memory_worker_token: str = Field(default="")
    ai_memory_search_path: str = Field(default="/search")
    ai_memory_save_path: str = Field(default="/memories")
    ai_memory_list_path: str = Field(default="/memories")

    # Supabase direto (projeto ai-memory)
    supabase_url: str = Field(default="https://skdfdpvaigfsjyfukopb.supabase.co")
    supabase_service_role_key: str = Field(default="")

    # Google Drive (Fase 2)
    gdrive_library_folder_id: str = Field(default="")

    # Voz Neural (Edge-TTS)
    tts_enabled: bool = Field(default=True)
    tts_voice: str = Field(default="pt-BR-AntonioNeural")
    tts_rate: str = Field(default="+5%")

    # Telegram (Fase 3)
    telegram_bot_token: str = Field(default="")
    telegram_allowed_user_id: str = Field(default="")

    # Segurança do PC
    pc_search_roots: str = Field(
        default=r"C:\Users\Tiago\Desktop;C:\Users\Tiago\Documents;C:\Users\Tiago\.gemini\antigravity\scratch"
    )

    # Banco local SQLite (cache / fallback automático)
    sqlite_path: str = Field(default=str(DATA_DIR / "kairos.db"))

    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_api_key.strip())

    @property
    def has_groq(self) -> bool:
        return bool(self.groq_api_key.strip())

    @property
    def has_worker(self) -> bool:
        return bool(self.ai_memory_worker_url.strip() and self.ai_memory_worker_token.strip())

    @property
    def has_supabase(self) -> bool:
        return bool(self.supabase_url.strip() and self.supabase_service_role_key.strip())

    @property
    def has_gdrive(self) -> bool:
        return bool(self.gdrive_library_folder_id.strip())

    @property
    def has_auth(self) -> bool:
        return bool(self.kairos_access_password.strip())

    @property
    def active_llm_mode(self) -> str:
        provider = self.llm_provider.strip().lower()
        if provider == "gemini" and self.has_gemini:
            return "gemini"
        if provider == "groq" and self.has_groq:
            return "groq"
        if provider == "ollama":
            return "ollama"
        if self.has_gemini:
            return "gemini"
        if self.has_groq:
            return "groq"
        return "demo"

    @property
    def pc_search_roots_list(self) -> list[Path]:
        roots: list[Path] = []
        for part in self.pc_search_roots.split(";"):
            cleaned = part.strip()
            if cleaned:
                roots.append(Path(cleaned))
        return roots

    def ensure_dirs(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        Path(self.sqlite_path).parent.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
