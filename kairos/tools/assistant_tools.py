"""Ferramentas de assistente pessoal: data/hora, clima (Open-Meteo), lembretes e busca rápida."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from kairos.config import Settings
from kairos.knowledge.store import MemoryStore
from kairos.tools.registry import ToolRegistry


WEEKDAYS_PT = [
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
]

WMO_CODES_PT = {
    0: "céu limpo",
    1: "predominantemente limpo",
    2: "parcialmente nublado",
    3: "nublado",
    45: "neblina",
    48: "neblina com geada",
    51: "garoa leve",
    53: "garoa moderada",
    55: "garoa intensa",
    61: "chuva fraca",
    63: "chuva moderada",
    65: "chuva forte",
    80: "pancadas leves de chuva",
    81: "pancadas moderadas de chuva",
    82: "pancadas fortes de chuva",
    95: "trovoadas",
}


def register_assistant_tools(registry: ToolRegistry, settings: Settings, store: MemoryStore) -> None:
    async def get_current_datetime() -> dict[str, Any]:
        now = datetime.now()
        return {
            "ok": True,
            "date": now.strftime("%d/%m/%Y"),
            "time": now.strftime("%H:%M"),
            "weekday": WEEKDAYS_PT[now.weekday()],
            "iso": now.isoformat(),
        }

    async def get_weather(city: str | None = None) -> dict[str, Any]:
        target_city = (city or settings.kairos_city).strip()
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                geo = await client.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": target_city, "count": 1, "language": "pt", "format": "json"},
                )
                geo.raise_for_status()
                results = geo.json().get("results") or []
                if not results:
                    return {"ok": False, "error": f"Cidade não encontrada: {target_city}"}
                loc = results[0]
                lat, lon = loc["latitude"], loc["longitude"]
                weather = await client.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": lat,
                        "longitude": lon,
                        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                        "timezone": "auto",
                    },
                )
                weather.raise_for_status()
                cur = weather.json().get("current", {})
                code = int(cur.get("weather_code", 0))
                return {
                    "ok": True,
                    "city": f"{loc.get('name', target_city)} ({loc.get('country_code', '')})",
                    "temperature_c": cur.get("temperature_2m"),
                    "feels_like_c": cur.get("apparent_temperature"),
                    "humidity_percent": cur.get("relative_humidity_2m"),
                    "wind_kmh": cur.get("wind_speed_10m"),
                    "condition": WMO_CODES_PT.get(code, f"código {code}"),
                }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def create_reminder(
        title: str,
        in_minutes: int | None = None,
        due_at: str | None = None,
        notes: str = "",
        recurrence: str = "once",
    ) -> dict[str, Any]:
        if due_at:
            target_iso = due_at
        else:
            mins = max(1, int(in_minutes or 15))
            target_iso = (datetime.now(timezone.utc) + timedelta(minutes=mins)).isoformat()
        reminder = await store.create_reminder(
            title=title,
            due_at=target_iso,
            notes=notes,
            recurrence=recurrence,
        )
        return {"ok": True, "reminder": reminder}

    async def list_reminders(status: str = "pending") -> dict[str, Any]:
        filter_status = None if status == "all" else status
        items = store.list_reminders(status=filter_status)
        return {"ok": True, "count": len(items), "reminders": items}

    async def complete_reminder(reminder_id: str) -> dict[str, Any]:
        updated = await store.update_reminder_status_sync(reminder_id, "completed")
        return {"ok": updated, "reminder_id": reminder_id}

    async def web_quick_search(query: str) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(
                    "https://api.duckduckgo.com/",
                    params={"q": query, "format": "json", "no_html": 1, "skip_disambig": 1},
                )
                resp.raise_for_status()
                data = resp.json()
                abstract = data.get("AbstractText") or ""
                related = [
                    r.get("Text")
                    for r in (data.get("RelatedTopics") or [])[:4]
                    if isinstance(r, dict) and r.get("Text")
                ]
                return {
                    "ok": True,
                    "query": query,
                    "heading": data.get("Heading") or "",
                    "summary": abstract,
                    "related": related,
                    "source_url": data.get("AbstractURL") or "",
                }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    registry.register(
        name="get_current_datetime",
        description="Retorna a data, hora e dia da semana atuais.",
        category="assistant",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=get_current_datetime,
    )

    registry.register(
        name="get_weather",
        description="Consulta o clima atual em tempo real para uma cidade (usa Open-Meteo gratuitamente).",
        category="assistant",
        parameters={
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "Nome da cidade (opcional; usa a cidade padrão se omitido)."}
            },
            "required": [],
        },
        handler=get_weather,
    )

    registry.register(
        name="create_reminder",
        description="Cria um lembrete proativo que vai disparar no K.A.I.R.O.S. na hora certa.",
        category="assistant",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Texto do lembrete."},
                "in_minutes": {"type": "integer", "description": "Daqui a quantos minutos avisar (ex: 15, 60)."},
                "due_at": {"type": "string", "description": "Data/hora ISO opcional caso seja um horário exato."},
                "notes": {"type": "string", "description": "Detalhes opcionais."},
                "recurrence": {"type": "string", "enum": ["once", "daily", "weekly", "weekdays"]},
            },
            "required": ["title"],
        },
        handler=create_reminder,
    )

    registry.register(
        name="list_reminders",
        description="Lista os lembretes cadastrados (pendentes ou todos).",
        category="assistant",
        parameters={
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["pending", "triggered", "completed", "all"]},
            },
            "required": [],
        },
        handler=list_reminders,
    )

    registry.register(
        name="complete_reminder",
        description="Marca um lembrete específico como concluído pelo ID.",
        category="assistant",
        parameters={
            "type": "object",
            "properties": {"reminder_id": {"type": "string"}},
            "required": ["reminder_id"],
        },
        handler=complete_reminder,
    )

    registry.register(
        name="web_quick_search",
        description="Faz uma consulta rápida na web sobre conceitos, termos técnicos ou fatos públicos.",
        category="assistant",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Termo de pesquisa."}},
            "required": ["query"],
        },
        handler=web_quick_search,
    )
