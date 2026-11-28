"""Ferramentas de memória e biblioteca de lições (ai-memory) para o K.A.I.R.O.S."""

from __future__ import annotations

from typing import Any

from kairos.knowledge.store import MemoryStore
from kairos.tools.registry import ToolRegistry


def register_knowledge_tools(registry: ToolRegistry, store: MemoryStore) -> None:
    async def save_memory(
        title: str,
        content: str,
        mem_type: str = "lesson",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        saved = await store.save_memory(
            title=title,
            content=content,
            mem_type=mem_type,
            tags=tags or [],
            source_ai="kairos",
        )
        return {"ok": True, **saved}

    async def search_memories(
        query: str = "",
        mem_type: str | None = None,
        tag: str | None = None,
        limit: int = 6,
    ) -> dict[str, Any]:
        items = await store.search_memories(
            query=query,
            mem_type=mem_type,
            tag=tag,
            limit=max(1, min(limit, 20)),
        )
        return {"ok": True, "count": len(items), "memories": items}

    registry.register(
        name="save_memory",
        description="Salva uma lição aprendida, skill reutilizável ou nota na biblioteca central ai-memory.",
        category="knowledge",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Título curto e claro da lição, skill ou nota."},
                "content": {"type": "string", "description": "Descrição completa do aprendizado, solução ou nota."},
                "mem_type": {
                    "type": "string",
                    "enum": ["lesson", "skill", "note"],
                    "description": "Tipo do registro: lesson (lição de projeto), skill (padrão/habilidade) ou note (nota geral).",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Lista curta de tags (ex: ['supabase', 'python', 'infra']).",
                },
            },
            "required": ["title", "content"],
        },
        handler=save_memory,
    )

    registry.register(
        name="search_memories",
        description="Pesquisa na biblioteca ai-memory por lições aprendidas, skills ou notas antigas de projetos.",
        category="knowledge",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Termo ou assunto a buscar."},
                "mem_type": {"type": "string", "enum": ["lesson", "skill", "note"]},
                "tag": {"type": "string", "description": "Tag opcional para filtrar."},
                "limit": {"type": "integer", "description": "Máximo de resultados (padrão 6)."},
            },
            "required": [],
        },
        handler=search_memories,
    )
