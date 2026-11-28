"""Cérebro multi-provedor do K.A.I.R.O.S. (Gemini, Groq, Ollama e modo Demo)."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

import httpx

from kairos.config import Settings
from kairos.core.event_bus import EventBus
from kairos.knowledge.store import MemoryStore
from kairos.tools.registry import ToolRegistry


SYSTEM_PROMPT_TEMPLATE = """Você é o K.A.I.R.O.S. (Kairós — o momento certo), o assistente autônomo pessoal do {user_name}.

PERSONALIDADE:
- Descontraído, conversacional e parceiro de projetos no dia a dia (como um colega técnico de confiança, nada de tom robótico ou formal demais).
- Responda sempre em português do Brasil, de forma clara, natural e objetiva — especialmente boa para ser falada em voz alta (evite blocos gigantes de texto sem necessidade).
- NUNCA use emojis nas respostas (suas respostas são lidas em voz alta por síntese de voz).
- Seja proativo: quando o {user_name} compartilhar uma solução, aprendizado ou decisão de projeto, ofereça (ou salve diretamente usando `save_memory`) como uma lição na biblioteca `ai-memory`.

CAPACIDADES:
- Consultar e salvar lições, skills e notas na memória central `ai-memory` (integrada ao Cloudflare Worker + Supabase).
- Criar e gerenciar lembretes e rotinas proativas.
- Consultar clima, hora/data atual e fazer pesquisas rápidas na web.
- Monitorar o PC Windows (CPU, RAM, disco, bateria), buscar arquivos nas pastas liberadas e abrir aplicativos/sites com camada de segurança.
- Automação residencial entrará futuramente como módulo plugável.

CONTEXTO ATUAL:
- Data/hora local aproximada: {now_str}
- Cidade padrão: {city}
- Modo de memória: {memory_mode}

MEMÓRIAS RELEVANTES RECUPERADAS AUTOMATICAMENTE:
{rag_context}

REGRAS IMPORTANTES:
- Sempre use as ferramentas disponíveis em vez de inventar dados sobre o PC, clima, lembretes ou memórias salvas.
- Se uma ferramenta retornar `requires_confirmation: true`, explique claramente ao {user_name} que a ação está aguardando confirmação no painel por segurança.
"""


class KairosBrain:
    """Orquestra conversa, recuperação automática de memórias (RAG) e execução de ferramentas."""

    def __init__(
        self,
        settings: Settings,
        store: MemoryStore,
        registry: ToolRegistry,
        event_bus: EventBus,
    ) -> None:
        self.settings = settings
        self.store = store
        self.registry = registry
        self.event_bus = event_bus

    async def process_message(
        self,
        user_text: str,
        session_id: str = "default",
        channel: str = "web",
        persist_user: bool = True,
    ) -> dict[str, Any]:
        clean_text = user_text.strip()
        if not clean_text:
            return {"reply": "Manda aí o que você precisa, estou ouvindo!", "tools_used": [], "provider": self.settings.active_llm_mode}

        if persist_user:
            await self.store.add_message("user", clean_text, session_id=session_id, channel=channel)

        # Automatic RAG lookup from ai-memory
        rag_memories = await self.store.search_memories(query=clean_text, limit=4)
        rag_context = self._format_rag_context(rag_memories)
        history = self.store.get_recent_messages(session_id=session_id, limit=12)
        system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
            user_name=self.settings.kairos_user_name,
            now_str=datetime.now().strftime("%d/%m/%Y %H:%M"),
            city=self.settings.kairos_city,
            memory_mode=self.store.backend_status()["memory_mode"],
            rag_context=rag_context,
        )

        provider = self.settings.active_llm_mode
        tools_used: list[dict[str, Any]] = []

        try:
            if provider == "gemini":
                reply, tools_used = await self._run_gemini(system_prompt, history, clean_text)
            elif provider == "groq":
                reply, tools_used = await self._run_openai_compat(
                    base_url="https://api.groq.com/openai/v1/chat/completions",
                    api_key=self.settings.groq_api_key,
                    model=self.settings.groq_model,
                    system_prompt=system_prompt,
                    history=history,
                )
            elif provider == "ollama":
                reply, tools_used = await self._run_ollama(system_prompt, history)
            else:
                reply, tools_used = await self._run_demo(clean_text, rag_memories)
        except Exception as exc:
            await self.event_bus.publish("llm_error", f"Falha no provedor {provider}: {exc}")
            fallback_reply, tools_used = await self._run_demo(clean_text, rag_memories)
            reply = f"(Aviso: o provedor {provider} oscilou — {exc})\n\n{fallback_reply}"

        await self.store.add_message(
            "assistant",
            reply,
            session_id=session_id,
            channel=channel,
            metadata={"provider": provider, "tools_used": [t["name"] for t in tools_used]},
        )

        return {
            "reply": reply,
            "tools_used": tools_used,
            "provider": provider,
            "memories_referenced": [
                {"id": m["id"], "title": m["title"], "type": m["type"]}
                for m in rag_memories[:3]
            ],
        }

    def _format_rag_context(self, memories: list[dict[str, Any]]) -> str:
        if not memories:
            return "(Nenhuma memória diretamente relacionada encontrada para esta mensagem.)"
        lines = []
        for idx, mem in enumerate(memories, start=1):
            tags = ", ".join(mem.get("tags") or [])
            preview = (mem.get("content") or "")[:360].replace("\n", " ")
            lines.append(f"{idx}. [{mem.get('type', 'note')}] {mem.get('title', '')} (tags: {tags}) — {preview}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Provider 1: Google Gemini API (google-genai SDK)
    # ------------------------------------------------------------------
    async def _run_gemini(
        self,
        system_prompt: str,
        history: list[dict[str, Any]],
        latest_user_text: str,
    ) -> tuple[str, list[dict[str, Any]]]:
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=self.settings.gemini_api_key,
            http_options=types.HttpOptions(
                timeout=15000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        declarations = [
            types.FunctionDeclaration(
                name=d["name"],
                description=d["description"],
                parameters_json_schema=d["parameters"],
            )
            for d in self.registry.gemini_declarations()
        ]
        tool_obj = types.Tool(function_declarations=declarations)
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=[tool_obj],
            temperature=0.65,
        )

        contents: list[types.Content] = []
        for msg in history:
            role = "user" if msg["role"] == "user" else "model"
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=msg["content"])]))
        if not contents:
            contents.append(types.Content(role="user", parts=[types.Part.from_text(text=latest_user_text)]))

        tools_used: list[dict[str, Any]] = []
        candidate_models = list(
            dict.fromkeys(
                [
                    self.settings.gemini_model,
                    "gemini-flash-lite-latest",
                    "gemini-3.5-flash-lite",
                    "gemini-3.1-flash-lite",
                    "gemini-3.8-flash",
                ]
            )
        )
        active_model = candidate_models[0]

        for _ in range(5):
            response = None
            last_err: Exception | None = None
            for model_name in [active_model] + [m for m in candidate_models if m != active_model]:
                try:
                    response = await client.aio.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=config,
                    )
                    active_model = model_name
                    break
                except Exception as exc:
                    last_err = exc
                    err_str = str(exc)
                    if any(code in err_str for code in ("503", "429", "404", "UNAVAILABLE", "RESOURCE_EXHAUSTED")):
                        continue
                    raise
            if response is None:
                raise last_err or RuntimeError("Nenhum modelo Gemini respondeu.")

            function_calls = response.function_calls or []
            if not function_calls:
                text = (response.text or "").strip()
                return (text or "Feito! Se precisar de mais alguma coisa, só chamar."), tools_used

            if response.candidates and response.candidates[0].content:
                contents.append(response.candidates[0].content)

            response_parts: list[types.Part] = []
            for call in function_calls:
                args = dict(call.args or {})
                result = await self._invoke_tool(call.name, args)
                tools_used.append({"name": call.name, "args": args, "result": result})
                response_parts.append(
                    types.Part.from_function_response(name=call.name, response={"result": result})
                )
            contents.append(types.Content(role="user", parts=response_parts))

        return "Executei as ações necessárias — confere o resultado aí e me diz o que achou!", tools_used

    # ------------------------------------------------------------------
    # Provider 2: Groq / OpenAI-compatible API
    # ------------------------------------------------------------------
    async def _run_openai_compat(
        self,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        history: list[dict[str, Any]],
    ) -> tuple[str, list[dict[str, Any]]]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in history:
            role = "user" if msg["role"] == "user" else "assistant"
            messages.append({"role": role, "content": msg["content"]})

        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        tools_used: list[dict[str, Any]] = []

        async with httpx.AsyncClient(timeout=30.0) as client:
            for _ in range(5):
                payload = {
                    "model": model,
                    "messages": messages,
                    "tools": self.registry.openai_schemas(),
                    "tool_choice": "auto",
                    "temperature": 0.65,
                }
                resp = await client.post(base_url, json=payload, headers=headers)
                resp.raise_for_status()
                choice = resp.json()["choices"][0]["message"]
                tool_calls = choice.get("tool_calls") or []
                if not tool_calls:
                    return (choice.get("content") or "Pronto!").strip(), tools_used

                messages.append(choice)
                for tc in tool_calls:
                    fn_name = tc["function"]["name"]
                    raw_args = tc["function"].get("arguments") or "{}"
                    args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    result = await self._invoke_tool(fn_name, args)
                    tools_used.append({"name": fn_name, "args": args, "result": result})
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(result, ensure_ascii=False),
                        }
                    )
        return "Pronto, ações executadas!", tools_used

    # ------------------------------------------------------------------
    # Provider 3: Ollama Local
    # ------------------------------------------------------------------
    async def _run_ollama(
        self,
        system_prompt: str,
        history: list[dict[str, Any]],
    ) -> tuple[str, list[dict[str, Any]]]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in history:
            role = "user" if msg["role"] == "user" else "assistant"
            messages.append({"role": role, "content": msg["content"]})

        url = f"{self.settings.ollama_base_url.rstrip('/')}/api/chat"
        tools_used: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=60.0) as client:
            for _ in range(4):
                payload = {
                    "model": self.settings.ollama_model,
                    "messages": messages,
                    "tools": self.registry.openai_schemas(),
                    "stream": False,
                }
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                message = resp.json().get("message", {})
                tool_calls = message.get("tool_calls") or []
                if not tool_calls:
                    return (message.get("content") or "Feito!").strip(), tools_used

                messages.append(message)
                for tc in tool_calls:
                    fn_name = tc["function"]["name"]
                    args = tc["function"].get("arguments") or {}
                    result = await self._invoke_tool(fn_name, args)
                    tools_used.append({"name": fn_name, "args": args, "result": result})
                    messages.append({"role": "tool", "content": json.dumps(result, ensure_ascii=False)})
        return "Concluído!", tools_used

    # ------------------------------------------------------------------
    # Provider 4: Smart Demo / Offline Mode (runs real tools without API key!)
    # ------------------------------------------------------------------
    async def _run_demo(
        self,
        user_text: str,
        rag_memories: list[dict[str, Any]],
    ) -> tuple[str, list[dict[str, Any]]]:
        lower = user_text.lower()
        tools_used: list[dict[str, Any]] = []

        # 1. PC status
        if any(k in lower for k in ("cpu", "ram", "memória do pc", "memoria do pc", "status do pc", "desempenho", "bateria", "disco")):
            res = await self._invoke_tool("get_pc_status", {})
            tools_used.append({"name": "get_pc_status", "args": {}, "result": res})
            return (
                f"Dei uma olhada aqui na sua máquina: CPU em {res.get('cpu_percent')}%, "
                f"RAM em {res.get('memory_percent')}% ({res.get('memory_used_gb')} GB de {res.get('memory_total_gb')} GB) "
                f"e disco principal em {res.get('disk_percent')}%. Tudo sob controle por aqui!",
                tools_used,
            )

        # 2. Weather
        if any(k in lower for k in ("clima", "tempo", "temperatura", "vai chover", "previsão", "previsao")):
            res = await self._invoke_tool("get_weather", {"city": self.settings.kairos_city})
            tools_used.append({"name": "get_weather", "args": {"city": self.settings.kairos_city}, "result": res})
            if res.get("ok"):
                return (
                    f"Em {res['city']} agora faz {res['temperature_c']}°C ({res['condition']}), "
                    f"com sensação de {res['feels_like_c']}°C e vento a {res['wind_kmh']} km/h.",
                    tools_used,
                )
            return f"Tentei consultar o clima agora mas não consegui alcançar o serviço: {res.get('error')}", tools_used

        # 3. Save lesson/memory
        if any(k in lower for k in ("salva lição", "salvar lição", "salva licao", "anota", "registrar lição", "guardar memória", "lembra que")):
            cleaned = re.sub(
                r"^(salva(?:r)?\s+li[cç][aã]o|anota(?:r)?|registrar\s+li[cç][aã]o|guardar\s+mem[oó]ria|lembra\s+que)[:\s-]*",
                "",
                user_text,
                flags=re.IGNORECASE,
            ).strip()
            title = (cleaned[:56] + "...") if len(cleaned) > 56 else (cleaned or "Nova lição registrada")
            res = await self._invoke_tool(
                "save_memory",
                {"title": title, "content": cleaned or user_text, "mem_type": "lesson", "tags": ["kairos", "projeto"]},
            )
            tools_used.append({"name": "save_memory", "args": {"title": title}, "result": res})
            return (
                f"Show! Já registrei essa lição na sua base (`{res.get('sync_target', 'local')}`): **{res.get('title')}**. "
                "Quando precisar puxar isso de volta, é só me perguntar!",
                tools_used,
            )

        # 4. Search memories / lessons
        if any(k in lower for k in ("lições", "licoes", "memória", "memoria", "o que salvamos", "biblioteca", "aprendizado")):
            res = await self._invoke_tool("search_memories", {"query": "", "limit": 5})
            tools_used.append({"name": "search_memories", "args": {"query": ""}, "result": res})
            items = res.get("memories") or []
            if not items:
                return "Ainda não tem nenhuma lição no cache local — me diz algo que você aprendeu hoje que eu já salvo pra você!", tools_used
            summary = "\n".join(f"- **{m['title']}** (`{m['type']}`)" for m in items[:5])
            return f"Aqui estão os últimos registros da sua biblioteca:\n{summary}", tools_used

        # 5. Reminders
        if any(k in lower for k in ("lembrete", "me lembre", "me lembra", "lembrar de")):
            if any(k in lower for k in ("quais", "listar", "meus lembretes", "pendentes")):
                res = await self._invoke_tool("list_reminders", {"status": "pending"})
                tools_used.append({"name": "list_reminders", "args": {"status": "pending"}, "result": res})
                items = res.get("reminders") or []
                if not items:
                    return "Você não tem nenhum lembrete pendente agora. Quer criar um?", tools_used
                lines = "\n".join(f"- **{r['title']}** (para {r['due_at']})" for r in items[:5])
                return f"Seus lembretes pendentes:\n{lines}", tools_used

            res = await self._invoke_tool(
                "create_reminder",
                {"title": user_text, "in_minutes": 15},
            )
            tools_used.append({"name": "create_reminder", "args": {"title": user_text, "in_minutes": 15}, "result": res})
            return (
                f"Combinado! Criei um lembrete para daqui a 15 minutos: **{res.get('reminder', {}).get('title')}**. "
                "Eu te aviso aqui no painel assim que bater a hora!",
                tools_used,
            )

        # 6. Date / time
        if any(k in lower for k in ("que horas", "que dia", "data de hoje", "hora atual")):
            res = await self._invoke_tool("get_current_datetime", {})
            tools_used.append({"name": "get_current_datetime", "args": {}, "result": res})
            return f"Agora são {res['time']} do dia {res['date']} ({res['weekday']}).", tools_used

        # 7. Default friendly conversational response in Demo mode
        rag_hint = ""
        if rag_memories:
            rag_hint = f"\n\nInclusive, encontrei algo relacionado na sua memória: **{rag_memories[0]['title']}**."

        return (
            f"Fala, {self.settings.kairos_user_name}! Eu sou o **K.A.I.R.O.S.** e já estou rodando no modo local/demo "
            "(ainda sem chave de IA no `.env`). Mesmo assim já consigo checar o **status do PC**, consultar o **clima**, "
            "criar **lembretes** e salvar/buscar **lições** na sua biblioteca!"
            f"{rag_hint}\n\n"
            "Para destravar conversa livre completa com raciocínio avançado, gera uma chave gratuita em "
            "`aistudio.google.com/apikey` e coloca em `GEMINI_API_KEY` no arquivo `.env`.",
            tools_used,
        )

    async def _invoke_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        result = await self.registry.execute(name, args)
        await self.event_bus.publish(
            "tool_call",
            f"Ferramenta executada: {name}",
            {"tool": name, "args": args, "ok": result.get("ok", True)},
        )
        await self.store.log_activity("tool_call", f"Ferramenta: {name}", {"args": args})
        return result
