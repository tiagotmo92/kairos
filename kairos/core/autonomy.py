"""Motor autônomo e proativo do K.A.I.R.O.S. (lembretes e rotinas agendadas)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from kairos.core.brain import KairosBrain
from kairos.core.event_bus import EventBus
from kairos.knowledge.store import MemoryStore


class AutonomyEngine:
    """Executa verificações periódicas de lembretes vencidos e rotinas agendadas."""

    def __init__(
        self,
        store: MemoryStore,
        brain: KairosBrain,
        event_bus: EventBus,
    ) -> None:
        self.store = store
        self.brain = brain
        self.event_bus = event_bus
        self.scheduler = AsyncIOScheduler()
        self._ran_routine_keys: set[str] = set()
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        self.scheduler.add_job(self.check_due_reminders, "interval", seconds=15, id="kairos_reminders")
        self.scheduler.add_job(self.check_scheduled_routines, "interval", seconds=30, id="kairos_routines")
        self.scheduler.start()
        self._started = True

    def stop(self) -> None:
        if self._started:
            self.scheduler.shutdown(wait=False)
            self._started = False

    async def check_due_reminders(self) -> list[dict[str, Any]]:
        due = self.store.get_due_reminders()
        fired: list[dict[str, Any]] = []
        for rem in due:
            await self.store.update_reminder_status_sync(rem["id"], "triggered")
            # Re-schedule recurring reminders automatically
            next_due = self._compute_next_recurrence(rem["due_at"], rem.get("recurrence", "once"))
            if next_due:
                await self.store.create_reminder(
                    title=rem["title"],
                    due_at=next_due,
                    notes=rem.get("notes", ""),
                    recurrence=rem.get("recurrence", "once"),
                    channel=rem.get("channel", "web"),
                )

            message = f"Lembrete na hora certa: {rem['title']}"
            if rem.get("notes"):
                message += f" ({rem['notes']})"

            await self.store.log_activity("reminder_fired", message, {"reminder_id": rem["id"]})
            await self.event_bus.publish(
                "proactive_alert",
                message,
                {"kind": "reminder", "reminder": rem, "speak": True},
            )
            fired.append(rem)
        return fired

    async def check_scheduled_routines(self) -> None:
        now_local = datetime.now()
        current_hm = now_local.strftime("%H:%M")
        today_key = now_local.strftime("%Y-%m-%d")

        for routine in self.store.list_routines():
            if not routine.get("enabled"):
                continue
            if routine.get("trigger_type") != "schedule":
                continue
            if (routine.get("schedule_time") or "").strip() != current_hm:
                continue

            dedupe_key = f"{routine['slug']}:{today_key}:{current_hm}"
            if dedupe_key in self._ran_routine_keys:
                continue
            self._ran_routine_keys.add(dedupe_key)
            await self.run_routine_now(routine["slug"])

    async def run_routine_now(self, slug_or_id: str) -> dict[str, Any]:
        routine = self.store.get_routine(slug_or_id)
        if not routine:
            return {"ok": False, "error": f"Rotina não encontrada: {slug_or_id}"}

        result = await self.brain.process_message(
            user_text=routine["prompt_or_action"],
            session_id="default",
            channel="autonomy",
            persist_user=False,
        )
        await self.store.mark_routine_ran_sync(routine["slug"])
        await self.store.log_activity(
            "routine_run",
            f"Rotina executada: {routine['name']}",
            {"slug": routine["slug"], "provider": result.get("provider")},
        )
        await self.event_bus.publish(
            "routine_result",
            f"Rotina '{routine['name']}' concluída",
            {
                "routine": routine["name"],
                "slug": routine["slug"],
                "reply": result.get("reply", ""),
                "speak": True,
            },
        )
        return {"ok": True, "routine": routine, "result": result}

    def _compute_next_recurrence(self, due_at_iso: str, recurrence: str) -> str | None:
        if recurrence == "once":
            return None
        try:
            dt = datetime.fromisoformat(due_at_iso.replace("Z", "+00:00"))
        except ValueError:
            dt = datetime.now(timezone.utc)
        if recurrence == "daily":
            return (dt + timedelta(days=1)).isoformat()
        if recurrence == "weekly":
            return (dt + timedelta(days=7)).isoformat()
        if recurrence == "weekdays":
            nxt = dt + timedelta(days=1)
            while nxt.weekday() >= 5:
                nxt += timedelta(days=1)
            return nxt.isoformat()
        return None
