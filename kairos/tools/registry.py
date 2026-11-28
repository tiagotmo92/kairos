"""Registro plugável de ferramentas do K.A.I.R.O.S.

Projetado para facilitar adicionar novos módulos (como Automação Residencial na Fase Final)
sem alterar nada no núcleo do cérebro IA.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Awaitable[dict[str, Any]]]
    category: str = "general"


class ToolRegistry:
    """Mantém o catálogo de ferramentas disponíveis para o cérebro do K.A.I.R.O.S."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any],
        handler: Callable[..., Awaitable[dict[str, Any]]],
        category: str = "general",
    ) -> None:
        self._tools[name] = ToolSpec(
            name=name,
            description=description,
            parameters=parameters,
            handler=handler,
            category=category,
        )

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "category": t.category,
                "parameters": t.parameters,
            }
            for t in self._tools.values()
        ]

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in self._tools.values()
        ]

    def gemini_declarations(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            }
            for t in self._tools.values()
        ]

    async def execute(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        tool = self._tools.get(name)
        if not tool:
            return {"ok": False, "error": f"Ferramenta desconhecida: {name}"}
        try:
            return await tool.handler(**(arguments or {}))
        except TypeError as exc:
            return {"ok": False, "error": f"Parâmetros inválidos para {name}: {exc}"}
        except Exception as exc:
            return {"ok": False, "error": f"Erro ao executar {name}: {exc}"}
