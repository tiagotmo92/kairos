# K.A.I.R.O.S. — Assistente Autônomo Pessoal

**K.A.I.R.O.S.** (*o momento certo*) é seu assistente autônomo modular em **Python 3.11**, projetado com personalidade descontraída de colega de projetos, memória central integrada ao seu **Cloudflare Worker + Supabase (`ai-memory`)**, controle seguro do **Windows**, rotinas proativas e um **Dashboard Web HUD com voz**.

## O que já está pronto na Fase 1

- **Cérebro Multi-Provedor**: funciona com **Gemini API Free Tier** (`gemini-2.5-flash`), **Groq**, **Ollama local** ou **Modo Demo** (já executando ferramentas reais mesmo antes de configurar uma chave).
- **Memória Central (`ai-memory`)**: integração em 3 camadas:
  1. **Cloudflare Worker** (`AI_MEMORY_WORKER_URL`) — preserva seus embeddings 1024d entre PC do trabalho, PC pessoal e celular.
  2. **Supabase** (`skdfdpvaigfsjyfukopb` — `sa-east-1`) — espelha conversas, lembretes, rotinas e logs nas tabelas `kairos_*` mantendo `public.memories` intacta.
  3. **SQLite Local** (`data/kairos.db`) — cache instantâneo e fallback offline.
- **Dashboard Web HUD + Voz (`http://127.0.0.1:8765`)**:
  - Orbe interativo com microfone e **Modo "Kairós"** (escuta contínua no navegador Chrome/Edge).
  - Resposta falada natural em português (`edge-tts` — voz neural `pt-BR-AntonioNeural`).
  - Gestão da Biblioteca de Lições/Skills/Notas, Rotinas Proativas (`Briefing Matinal` e `Check-in de Lições`), Lembretes e Telemetria do PC em tempo real.
- **Camada de Segurança**: bloqueia comandos destrutivos e exige aprovação explícita no painel antes de abrir apps/URLs ou rodar comandos PowerShell.
- **Pronto para expandir**:
  - **Google Drive Sync** (`kairos/knowledge/gdrive_sync.py`) — pronto para receber o `GDRIVE_LIBRARY_FOLDER_ID` quando sua pasta estiver criada.
  - **Automação Residencial (Fase Final)** — basta registrar `tools/home_tools.py` no `ToolRegistry` sem alterar o núcleo.

---

## Como rodar localmente

```powershell
cd C:\Users\Tiago\.gemini\antigravity\scratch\kairos
copy .env.example .env
.\.venv\Scripts\python.exe run.py
```

Depois abra no navegador (Chrome ou Edge recomendados para voz):
**http://127.0.0.1:8765**

### Configurando suas chaves no `.env`

1. **IA gratuita (Gemini API Free Tier)**: crie sua chave em `https://aistudio.google.com/apikey` e coloque em `GEMINI_API_KEY=...`
2. **Memória Central (Cloudflare Worker)**: preencha `AI_MEMORY_WORKER_URL` e `AI_MEMORY_WORKER_TOKEN` com a URL/token do seu Worker do `ai-memory`.
3. **Supabase direto (opcional para sincronizar conversas/lembretes/rotinas na nuvem)**: preencha `SUPABASE_SERVICE_ROLE_KEY`.

---

## Rodando os testes automatizados

```powershell
.\.venv\Scripts\pytest -v
```
