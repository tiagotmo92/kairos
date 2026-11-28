"""Preparação do conector Google Drive -> ai-memory (Fase 2).

Quando a pasta da biblioteca no Google Drive estiver pronta, basta preencher
`GDRIVE_LIBRARY_FOLDER_ID` no `.env` e importar arquivos Markdown/TXT/Docs
mantendo deduplicação automática via `drive_file_id`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kairos.config import Settings
from kairos.knowledge.store import MemoryStore


class DriveLibraryBridge:
    """Ponte preparada para sincronizar lições locais ou exportadas do Google Drive."""

    def __init__(self, settings: Settings, store: MemoryStore) -> None:
        self.settings = settings
        self.store = store

    def status(self) -> dict[str, Any]:
        return {
            "configured": self.settings.has_gdrive,
            "folder_id": self.settings.gdrive_library_folder_id or None,
            "note": (
                "Pronto para sincronização com a pasta configurada."
                if self.settings.has_gdrive
                else "Aguardando criação da pasta da biblioteca no Google Drive (defina GDRIVE_LIBRARY_FOLDER_ID no .env)."
            ),
        }

    async def import_markdown_folder(self, folder_path: str | Path, default_type: str = "lesson") -> dict[str, Any]:
        """Importa arquivos .md e .txt de uma pasta local (ex: Google Drive Desktop) para o ai-memory."""
        root = Path(folder_path)
        if not root.exists() or not root.is_dir():
            return {"ok": False, "error": f"Pasta não encontrada: {root}"}

        imported: list[str] = []
        for file_path in root.rglob("*"):
            if file_path.suffix.lower() not in (".md", ".txt") or not file_path.is_file():
                continue
            content = file_path.read_text(encoding="utf-8", errors="ignore").strip()
            if not content:
                continue
            parent_tag = file_path.parent.name.lower()
            mem_type = default_type
            if "skill" in parent_tag:
                mem_type = "skill"
            elif "nota" in parent_tag or "note" in parent_tag:
                mem_type = "note"
            saved = await self.store.save_memory(
                title=file_path.stem.replace("-", " ").replace("_", " ").title(),
                content=content[:8000],
                mem_type=mem_type,
                tags=["drive-import", parent_tag],
                source_ai="kairos-drive-sync",
            )
            imported.append(saved["title"])

        return {"ok": True, "imported_count": len(imported), "titles": imported}
