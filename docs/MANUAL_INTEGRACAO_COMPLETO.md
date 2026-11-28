# K.A.I.R.O.S. — Manual Técnico de Arquitetura, Estado Atual e Plano de Integração Total

> Documento de referência para continuidade em **qualquer máquina** (PC pessoal, PC corporativo, nuvem ou nova sessão de IA). **Nenhuma chave secreta está contida neste arquivo** — apenas nomes de variáveis, endpoints públicos, schemas e procedimentos.

---

## 1. Visão Geral da Arquitetura Construída

O ecossistema **K.A.I.R.O.S.** está dividido em **4 camadas independentes**, garantindo que o mesmo assistente e a mesma memória funcionem em casa, no trabalho e no celular:

```text
[PC Casa / PC Trabalho / Celular / Outras IAs]
        │
        ├──► K.A.I.R.O.S. (Python 3.11 + FastAPI + WebSocket HUD + Voz Neural)
        │        ├─ Cérebro Multi-Provedor: Gemini Flash Lite / Groq / Ollama / Demo
        │        ├─ Ferramentas Plugáveis (ToolRegistry): Memória, Assistente, Windows PC, [Futuro: SmartHome]
        │        ├─ Motor Autônomo (APScheduler): Lembretes + Rotinas Proativas
        │        └─ Camada de Segurança: Auth HMAC-SHA256 (nuvem) + Fila de Aprovação (PC local)
        │
        ├──► Cloudflare Worker: https://ai-memory-mcp.tiago-ai.workers.dev/mcp
        │        ├─ Protocolo: MCP JSON-RPC 2.0 (Authorization: Bearer <API_TOKEN>)
        │        ├─ Binding Workers AI (`AI`): Gera embeddings gratuitos de 1024 dimensões
        │        └─ Tools: search_memories, save_memory, get_memory, list_skills, delete_memory
        │
        └──► Supabase (PostgreSQL 17 + pgvector, região sa-east-1)
                 ├─ Projeto: `ai-memory` (ref: `skdfdpvaigfsjyfukopb`)
                 ├─ URL: `https://skdfdpvaigfsjyfukopb.supabase.co`
                 ├─ Tabela compartilhada: `public.memories` (vector(1024) + FTS português + HNSW)
                 └─ Tabelas do K.A.I.R.O.S.: `kairos_conversations`, `kairos_reminders`, `kairos_routines`, `kairos_activity_logs`
```

---

## 2. Tudo o que JÁ Foi Feito e Validado

### 2.1 Repositório e Ambiente Local (PC Pessoal)
- **Pasta local:** `C:\Users\Tiago\.gemini\antigravity\scratch\kairos`
- **Repositório GitHub Privado:** `https://github.com/tiagotmo92/kairos.git` (remote configurado com `https://tiagotmo92@github.com/tiagotmo92/kairos.git` para não conflitar com a conta `guildhouseburguer` no Windows).
- **Runtime:** Python 3.11.9 em `.venv` (sem dependência de Node.js ou Docker localmente).
- **Atalho de inicialização:** `iniciar_kairos.bat` (sobe `run.py` e abre `http://127.0.0.1:8765`).
- **Testes automatizados (`pytest`):** **9/9 testes passando** (`tests/test_kairos.py`), cobrindo saúde/tools, CRUD de memórias, lembretes/autonomia, rotinas, bloqueio de comandos destrutivos, modo demo, autenticação/login nuvem, remoção de emojis no TTS e parser MCP do Worker.

### 2.2 Banco de Dados Supabase (`ai-memory` — `skdfdpvaigfsjyfukopb`)
- **Tabela pré-existente preservada:** `public.memories` (`id`, `type` in `skill|lesson|note`, `slug`, `title`, `content`, `tags`, `source_ai`, `drive_file_id`, `embedding vector(1024)`, `created_at`, `updated_at`), com índice HNSW cosine, GIN em tags, FTS em português e função híbrida `public.search_memories`.
- **Migrations aplicadas:**
  1. `kairos_core_tables_and_security_fixes`:
     - Corrigiu os 2 avisos de segurança (`function_search_path_mutable`) em `public.set_updated_at()` e `public.search_memories(...)`.
     - Criou `public.kairos_conversations`, `public.kairos_reminders`, `public.kairos_routines` (já populada com `briefing-matinal` às 08:00 e `revisao-licoes-dia` às 18:30) e `public.kairos_activity_logs`, todas com **RLS ativado**.
  2. `kairos_grant_service_role_tables`:
     - Concedeu `SELECT, INSERT, UPDATE, DELETE` exclusivamente para `service_role` nas 4 tabelas `kairos_*` (mantendo `anon` e `authenticated` 100% bloqueados).
- **Compatibilidade de chaves:** `kairos/knowledge/store.py` suporta automaticamente tanto chaves novas **`sb_secret_...`** (via header `apikey`) quanto legadas JWT **`service_role`** (`eyJ...` via `Authorization: Bearer`).

### 2.3 Integração Cloudflare Worker (`ai-memory-mcp`)
- **Conta Cloudflare:** `tiago.tmo92@gmail.com` (Account ID: `5b1c665e7ca2b468aaf0caa6b8e16ca3`).
- **Endpoint de saúde:** `GET https://ai-memory-mcp.tiago-ai.workers.dev/health` → `{"status":"ok","service":"ai-memory-mcp","embeddings":true,"google_drive_mirror":false}`.
- **Endpoint MCP:** `POST https://ai-memory-mcp.tiago-ai.workers.dev/mcp` (JSON-RPC 2.0 com `Authorization: Bearer <API_TOKEN>`).
- **Integração ativa no K.A.I.R.O.S.:** `store.py` usa `_call_worker_mcp("save_memory", ...)` e `_call_worker_mcp("search_memories", ...)` como **prioridade #1**, com fallback automático para Supabase direto e cache local SQLite (`data/kairos.db`).

### 2.4 Cérebro IA, Voz e HUD Web
- **LLM (`kairos/core/brain.py`):** configurado para **`gemini-flash-lite-latest`** (~0,6s/resposta) com fallback automático para `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite` e `gemini-3.8-flash`, `timeout=15000ms` e `attempts=1` (evita travamentos em picos `503`).
- **Personalidade:** descontraída, parceiro de projetos em pt-BR, com regra explícita para **nunca usar emojis**.
- **Voz Neural (`kairos/channels/tts.py`):** `edge-tts` (`pt-BR-AntonioNeural`) com sanitizador Unicode completo que remove qualquer emoji/markdown antes de falar.
- **Captura de Voz (`kairos/web/app.js`):**
  - Seletor de microfones + medidor visual de volume + botão **Testar**.
  - **Modo `🎧 Mic: Áudio IA`** (grava áudio do microfone escolhido, envia ao `/api/voice/transcribe` após 1,2s de pausa usando Gemini Flash Lite).
  - **Modo `🎙️ Modo "Kairós"` (estilo Alexa):** escuta contínua no Chrome/Edge com bipe sonoro, ativação direta (*"Kairós, qual é o clima?"*) ou em 2 tempos (*"Kairós"* → janela de 8s *"PODE FALAR"*), pausando o microfone enquanto ele responde para evitar eco.
  - **Diagnóstico resolvido no Dell Latitude 3540:** os drivers Intel Smart Sound (`10.29.0.12635`) e Realtek (`6.0.9954.2`) estão saudáveis; o microfone estava apenas mutado no sistema (`F4` / `Fn+F4`).

### 2.5 Segurança e Preparação para Nuvem
- **Autenticação (`kairos/core/auth.py`):** ativa automaticamente quando `KAIROS_ACCESS_PASSWORD` está preenchida — cookie assinado `HMAC-SHA256` (`HttpOnly`, `SameSite=Lax`, 7 dias), rate-limit anti força-bruta (8 tentativas/5 min), suporte a `Bearer token`, proteção de `/api/*` e `WS /ws`, e tela de bloqueio futurista no HUD.
- **Modo Nuvem (`KAIROS_CLOUD_MODE=true`):** bloqueia `open_url_or_app` e `run_safe_command` em `pc_tools.py`.
- **Arquivos prontos:** `Dockerfile`, `.dockerignore`, `render.yaml` e `docs/DEPLOY_NUVEM.md`.

---

## 3. Variáveis de Ambiente Necessárias (`.env` / Painel Nuvem)

| Variável | Obrigatória? | Onde obter / Observação |
| :--- | :---: | :--- |
| `GEMINI_API_KEY` | Sim (IA) | [Google AI Studio](https://aistudio.google.com/apikey) (Free Tier gratuito) |
| `GEMINI_MODEL` | Sim | `gemini-flash-lite-latest` |
| `AI_MEMORY_WORKER_URL` | Recomendado | `https://ai-memory-mcp.tiago-ai.workers.dev` |
| `AI_MEMORY_WORKER_TOKEN` | Recomendado | Secret `API_TOKEN` do Worker na Cloudflare |
| `SUPABASE_URL` | Sim (sync) | `https://skdfdpvaigfsjyfukopb.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | Sim (sync) | Chave **`sb_secret_...`** (Secret keys) no Supabase `ai-memory` |
| `KAIROS_CLOUD_MODE` | Só na nuvem | `false` no PC local; `true` no Render/Docker |
| `KAIROS_ACCESS_PASSWORD` | Só na nuvem | Senha forte para a tela de login do HUD remoto |
| `KAIROS_SESSION_SECRET` | Só na nuvem | Gerada automaticamente pelo `render.yaml` |
| `GDRIVE_LIBRARY_FOLDER_ID` | Fase Google Drive | ID da pasta da biblioteca no Drive (após `/folders/`) |
| `TELEGRAM_BOT_TOKEN` | Fase Telegram | Criado via `@BotFather` no Telegram |
| `TELEGRAM_ALLOWED_USER_ID` | Fase Telegram | Seu Telegram User ID numérico (via `@userinfobot`) |

---

## 4. Checklist Preciso do que Falta Fazer para Integrar Tudo

### Passo A — Sincronizar os últimos commits no GitHub (Hoje, 1 minuto)
```powershell
cd C:\Users\Tiago\.gemini\antigravity\scratch\kairos
git push
```

### Passo B — Unificar o PC do Trabalho (Segunda-feira)
1. **Atualizar o `API_TOKEN` nas IAs do trabalho:** como você redefiniu o secret `API_TOKEN` no Worker `ai-memory-mcp` na Cloudflare, atualize esse mesmo token na configuração MCP do Antigravity / ferramentas do trabalho.
2. **Conectar o `ai-memory-mcp` no Antigravity de casa e do trabalho:** apontar o servidor MCP remoto para `https://ai-memory-mcp.tiago-ai.workers.dev/mcp` com header `Authorization: Bearer <API_TOKEN>`. Assim, **K.A.I.R.O.S. + Antigravity Casa + Antigravity Trabalho** compartilham a mesma memória 1024d.
3. **Se quiser desenvolver o K.A.I.R.O.S. no PC do trabalho:**
   ```powershell
   git clone https://github.com/tiagotmo92/kairos.git
   cd kairos
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   copy .env.example .env   # preencher chaves
   ```

### Passo C — Colocar o K.A.I.R.O.S. 24/7 na Nuvem (Acesso no Trabalho + Celular sem instalar nada)
1. Acesse [render.com](https://render.com) (ou Koyeb / Railway / Fly.io) conectado ao seu GitHub `tiagotmo92`.
2. Crie um **Blueprint** apontando para o repositório privado `tiagotmo92/kairos` (ele lerá `render.yaml` + `Dockerfile` automaticamente).
3. Preencha as 4 variáveis secretas: `GEMINI_API_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `AI_MEMORY_WORKER_TOKEN` e `KAIROS_ACCESS_PASSWORD`.
4. Abra a URL HTTPS gerada no navegador do trabalho ou no celular (use **Adicionar à tela inicial** no Chrome/Safari para virar app de tela cheia).

### Passo D — Ativar a Biblioteca no Google Drive (`google_drive_mirror`)
1. Crie no Google Drive (conta escolhida) a pasta raiz `KAIROS-Biblioteca` com subpastas `skills/`, `licoes/`, `notas/`, `projetos/`.
2. Copie o **Folder ID** da URL (`https://drive.google.com/drive/folders/<FOLDER_ID>`).
3. Configure o espelho no Worker `ai-memory-mcp` na Cloudflare (Secrets da conta de serviço/OAuth do Drive + Folder ID) para mudar `google_drive_mirror` de `false` para `true`.
4. Preencha `GDRIVE_LIBRARY_FOLDER_ID` no `.env` do K.A.I.R.O.S. e implemente a rota de importação automática no `kairos/knowledge/gdrive_sync.py`.

### Passo E — Bot do Telegram + Daemon de Voz Nativo no Windows
1. **Bot Telegram (`kairos/channels/telegram_bot.py`):**
   - Criar bot no `@BotFather`, obter token + seu `TELEGRAM_ALLOWED_USER_ID` (whitelist obrigatória para ninguém além de você comandar o K.A.I.R.O.S.).
   - Receber mensagens de texto e áudios (`.ogg` transcritos via Gemini Flash Lite), chamar `KairosBrain.process_message(..., channel="telegram")` e enviar alertas proativos de lembretes/rotinas direto no celular.
2. **Daemon de Voz Windows (`kairos/channels/voice_daemon.py`):**
   - Rodar em segundo plano no Windows com `openwakeword` + microfone local para ativar *"Kairós"* mesmo com o navegador fechado.

### Passo F (Final) — Automação Residencial Plugável
Quando adquirir dispositivos inteligentes ou subir um **Home Assistant / MQTT / ESP32**:
1. Criar `kairos/smarthome/` (`base.py`, `home_assistant.py`, `mqtt.py`) e `kairos/tools/home_tools.py`.
2. Registrar `register_home_tools(registry, home_provider, safety, event_bus)` dentro de `create_app()` em `kairos/channels/web_api.py` (nenhuma alteração necessária no cérebro `brain.py`).
3. Para controlar dispositivos da sua rede doméstica a partir do K.A.I.R.O.S. na nuvem: usar um **Cloudflare Tunnel (`cloudflared`)** seguro apontando para o Home Assistant local (ou um pequeno agente local conectado via WebSocket autenticado).
