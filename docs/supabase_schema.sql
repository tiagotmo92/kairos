-- Schema aplicado no projeto Supabase `ai-memory` (skdfdpvaigfsjyfukopb)
-- Mantém a tabela existente `public.memories` intacta e adiciona tabelas auxiliares do K.A.I.R.O.S.

ALTER FUNCTION public.set_updated_at() SET search_path = '';
ALTER FUNCTION public.search_memories(text, vector, text, text, integer) SET search_path = public, pg_temp;

CREATE TABLE IF NOT EXISTS public.kairos_conversations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id text NOT NULL DEFAULT 'default',
    channel text NOT NULL DEFAULT 'web' CHECK (channel IN ('web', 'voice', 'telegram', 'cli', 'autonomy')),
    role text NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
    content text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_kairos_conversations_session_created
    ON public.kairos_conversations (session_id, created_at DESC);

ALTER TABLE public.kairos_conversations ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS public.kairos_reminders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title text NOT NULL,
    notes text NOT NULL DEFAULT '',
    due_at timestamptz NOT NULL,
    recurrence text NOT NULL DEFAULT 'once' CHECK (recurrence IN ('once', 'daily', 'weekly', 'weekdays')),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'triggered', 'completed', 'cancelled')),
    channel text NOT NULL DEFAULT 'web',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_kairos_reminders_pending_due
    ON public.kairos_reminders (due_at)
    WHERE status = 'pending';

CREATE OR REPLACE TRIGGER trg_kairos_reminders_updated_at
    BEFORE UPDATE ON public.kairos_reminders
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

ALTER TABLE public.kairos_reminders ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS public.kairos_routines (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    description text NOT NULL DEFAULT '',
    trigger_type text NOT NULL DEFAULT 'schedule' CHECK (trigger_type IN ('schedule', 'manual', 'event')),
    schedule_time text,
    prompt_or_action text NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    last_run_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE TRIGGER trg_kairos_routines_updated_at
    BEFORE UPDATE ON public.kairos_routines
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

ALTER TABLE public.kairos_routines ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS public.kairos_activity_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type text NOT NULL,
    summary text NOT NULL,
    details jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_kairos_activity_logs_created
    ON public.kairos_activity_logs (created_at DESC);

ALTER TABLE public.kairos_activity_logs ENABLE ROW LEVEL SECURITY;
