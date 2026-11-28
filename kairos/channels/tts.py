"""Síntese de voz neural gratuita em português via Edge-TTS."""

from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

from kairos.config import AUDIO_DIR, Settings


EMOJI_PATTERN = re.compile(
    "["
    "\U0001F1E0-\U0001F1FF"  # flags
    "\U0001F300-\U0001F5FF"  # symbols & pictographs
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F680-\U0001F6FF"  # transport & map
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"  # supplemental symbols
    "\U0001FA00-\U0001FAFF"  # extended-A
    "\U00002600-\U000027BF"  # misc symbols & dingbats
    "\U0000FE00-\U0000FE0F"  # variation selectors
    "\U0000200D"             # zero-width joiner
    "]+",
    flags=re.UNICODE,
)


def _clean_for_speech(text: str) -> str:
    # Remove markdown formatting, URLs and all emojis so spoken output sounds natural
    cleaned = re.sub(r"```[\s\S]*?```", " código exibido na tela. ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = EMOJI_PATTERN.sub(" ", cleaned)
    cleaned = re.sub(r"[*_#>~\-]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:900]


async def synthesize_speech(text: str, settings: Settings) -> str | None:
    """Gera arquivo MP3 com voz neural pt-BR e retorna o nome do arquivo, ou None se falhar."""
    if not settings.tts_enabled:
        return None
    spoken = _clean_for_speech(text)
    if not spoken:
        return None

    try:
        import edge_tts

        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        # Keep audio cache tidy (last 25 clips)
        existing = sorted(AUDIO_DIR.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        for old in existing[:-25]:
            try:
                old.unlink()
            except OSError:
                pass

        filename = f"kairos_{uuid4().hex[:10]}.mp3"
        out_path: Path = AUDIO_DIR / filename
        communicate = edge_tts.Communicate(
            spoken,
            voice=settings.tts_voice,
            rate=settings.tts_rate,
        )
        await communicate.save(str(out_path))
        return filename
    except Exception:
        return None
