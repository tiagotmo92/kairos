# Guia: Usar o K.A.I.R.O.S. no Trabalho, em Casa e no Celular

Com a **sincronização bidirecional no Supabase** e a **autenticação por senha**, o mesmo K.A.I.R.O.S. acompanha você em qualquer lugar — mantendo conversas, lições, lembretes e rotinas sincronizados.

---

## Passo 1 — Ativar Sincronização Completa com o Supabase

No arquivo `.env` local (e nas variáveis da nuvem):
1. Pegue a chave `service_role` / `sb_secret_...` do seu projeto `ai-memory` no painel do Supabase (**Project Settings → API Keys**).
2. Coloque em `SUPABASE_SERVICE_ROLE_KEY=...`.
3. O K.A.I.R.O.S. passa a puxar automaticamente suas memórias, conversas, lembretes e rotinas do Supabase ao iniciar (e sempre que você clicar em **🔄 Sync** no HUD).

---

## Passo 2 — Subir o Código para um Repositório Privado no GitHub

O `.gitignore` já protege `.env`, `.venv/` e `data/`. Na pasta do projeto:

```powershell
cd C:\Users\Tiago\.gemini\antigravity\scratch\kairos
git init
git add .
git commit -m "K.A.I.R.O.S. v0.2 - voz, sync Supabase, auth e deploy nuvem"
```

Crie um repositório **Privado** chamado `kairos` no seu GitHub e envie:

```powershell
git branch -M main
git remote add origin https://github.com/SEU_USUARIO/kairos.git
git push -u origin main
```

---

## Passo 3 — Hospedar na Nuvem 24/7 (Acessível no Trabalho e Celular em HTTPS)

Com o `Dockerfile` e `render.yaml` já prontos:

1. Acesse [render.com](https://render.com) (ou Koyeb / Railway / Fly.io) com seu GitHub.
2. Clique em **New → Blueprint** e escolha seu repositório privado `kairos`.
3. Preencha as variáveis secretas no painel:
   - `GEMINI_API_KEY` — sua chave gratuita do Google AI Studio
   - `SUPABASE_SERVICE_ROLE_KEY` — chave secreta do projeto `ai-memory`
   - `KAIROS_ACCESS_PASSWORD` — **defina uma senha forte** para proteger seu K.A.I.R.O.S.!
   - `AI_MEMORY_WORKER_TOKEN` — quando pegar o token do `ai-memory-mcp` no trabalho
4. Ao terminar o deploy, você recebe uma URL **HTTPS** (ex.: `https://kairos-ai.onrender.com`).
   - **No PC do trabalho:** abra direto no navegador (sem instalar nada na máquina da empresa!), digite sua senha e use normalmente com voz e biblioteca sincronizada!
   - **No celular:** abra no Chrome/Safari e use **Adicionar à tela inicial** para virar um app de tela cheia com microfone!
   - **Segurança:** em `KAIROS_CLOUD_MODE=true`, ferramentas de execução de comandos/apps locais ficam automaticamente bloqueadas, e todas as rotas `/api/*` e `/ws` exigem sessão autenticada (`HttpOnly` cookie + proteção anti brute-force).
