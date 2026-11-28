"""Ponto de entrada único para iniciar o K.A.I.R.O.S. (local ou nuvem)."""

from __future__ import annotations

import os
import uvicorn

from kairos.config import load_settings


def main() -> None:
    settings = load_settings()
    port = int(os.environ.get("PORT", settings.kairos_port))
    host = "0.0.0.0" if (settings.kairos_cloud_mode or "PORT" in os.environ) else settings.kairos_host

    print("=" * 64)
    print("  K.A.I.R.O.S. — Assistente Autonomo Pessoal")
    print("=" * 64)
    print(f"  Dashboard HUD : http://{host}:{port}")
    print(f"  Modo          : {'Nuvem (Cloud)' if settings.kairos_cloud_mode else 'Local (PC)'}")
    print(f"  Autenticacao  : {'Ativa (Senha)' if settings.has_auth else 'Desativada (Local)'}")
    print(f"  Modo IA       : {settings.active_llm_mode} ({settings.gemini_model if settings.active_llm_mode == 'gemini' else settings.active_llm_mode})")
    print(f"  Memoria       : {'Cloudflare Worker' if settings.has_worker else ('Supabase' if settings.has_supabase else 'SQLite Local')}")
    print(f"  Voz Neural    : {'Ativa (' + settings.tts_voice + ')' if settings.tts_enabled else 'Desativada'}")
    print("=" * 64)

    uvicorn.run(
        "kairos.channels.web_api:app",
        host=host,
        port=port,
        reload=False,
    )


if __name__ == "__main__":
    main()
