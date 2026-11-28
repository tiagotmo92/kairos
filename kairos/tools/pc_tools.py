"""Ferramentas seguras de monitoramento e controle do Windows."""

from __future__ import annotations

import os
import platform
import subprocess
import time
import webbrowser
from pathlib import Path
from typing import Any

import psutil

from kairos.config import Settings
from kairos.core.event_bus import EventBus
from kairos.core.safety import RiskLevel, SafetyGuard
from kairos.tools.registry import ToolRegistry


SAFE_APPS = {
    "notepad": "notepad.exe",
    "bloco de notas": "notepad.exe",
    "calc": "calc.exe",
    "calculadora": "calc.exe",
    "explorer": "explorer.exe",
    "arquivos": "explorer.exe",
    "vscode": "code",
    "code": "code",
    "terminal": "wt.exe",
}


def collect_pc_metrics() -> dict[str, Any]:
    cpu_pct = psutil.cpu_percent(interval=0.15)
    vm = psutil.virtual_memory()
    disk_root = "C:\\" if os.name == "nt" else "/"
    disk = psutil.disk_usage(disk_root)
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    uptime_hours = round((time.time() - psutil.boot_time()) / 3600, 1)

    return {
        "ok": True,
        "hostname": platform.node(),
        "os": f"{platform.system()} {platform.release()}",
        "cpu_percent": round(cpu_pct, 1),
        "cpu_cores": psutil.cpu_count(logical=True),
        "memory_percent": round(vm.percent, 1),
        "memory_used_gb": round(vm.used / (1024**3), 2),
        "memory_total_gb": round(vm.total / (1024**3), 2),
        "disk_percent": round(disk.percent, 1),
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "battery_percent": round(battery.percent, 1) if battery else None,
        "battery_plugged": bool(battery.power_plugged) if battery else None,
        "uptime_hours": uptime_hours,
    }


def register_pc_tools(
    registry: ToolRegistry,
    settings: Settings,
    safety: SafetyGuard,
    event_bus: EventBus,
) -> None:
    async def get_pc_status() -> dict[str, Any]:
        return collect_pc_metrics()

    async def search_local_files(query: str, max_results: int = 15) -> dict[str, Any]:
        needle = query.strip().lower()
        if not needle:
            return {"ok": False, "error": "Informe parte do nome do arquivo para buscar."}

        matches: list[dict[str, Any]] = []
        limit = max(1, min(max_results, 30))
        scanned_dirs = []

        for root in settings.pc_search_roots_list:
            if not root.exists():
                continue
            scanned_dirs.append(str(root))
            for dirpath, dirnames, filenames in os.walk(root):
                # Skip noisy heavy directories
                dirnames[:] = [
                    d
                    for d in dirnames
                    if d.lower() not in (".git", ".venv", "venv", "node_modules", "__pycache__")
                ]
                for fname in filenames:
                    if needle in fname.lower():
                        full = Path(dirpath) / fname
                        try:
                            size_kb = round(full.stat().st_size / 1024, 1)
                        except OSError:
                            size_kb = 0
                        matches.append({"name": fname, "path": str(full), "size_kb": size_kb})
                        if len(matches) >= limit:
                            return {"ok": True, "scanned_roots": scanned_dirs, "count": len(matches), "files": matches}

        return {"ok": True, "scanned_roots": scanned_dirs, "count": len(matches), "files": matches}

    async def open_url_or_app(target: str) -> dict[str, Any]:
        if settings.kairos_cloud_mode:
            return {"ok": False, "error": "Modo nuvem ativo: abrir apps locais só funciona na instância local do PC."}
        clean = target.strip()
        lower = clean.lower()

        # URLs are safe to queue or open directly if https://
        if lower.startswith("https://") or lower.startswith("http://"):
            async def _open_url() -> dict[str, Any]:
                webbrowser.open(clean)
                return {"ok": True, "opened": clean}

            action = safety.queue_confirmation(
                tool_name="open_url_or_app",
                summary=f"Abrir URL no navegador: {clean}",
                args={"target": clean},
                callback=_open_url,
            )
            await event_bus.publish("confirmation_needed", action.summary, action.to_public_dict())
            return {"ok": True, "requires_confirmation": True, "action": action.to_public_dict()}

        mapped = SAFE_APPS.get(lower)
        if not mapped:
            return {
                "ok": False,
                "error": f"App '{clean}' não está na lista segura ({', '.join(sorted(SAFE_APPS.keys()))}).",
            }

        async def _launch() -> dict[str, Any]:
            subprocess.Popen([mapped], shell=False)
            return {"ok": True, "launched": mapped}

        action = safety.queue_confirmation(
            tool_name="open_url_or_app",
            summary=f"Abrir aplicativo no Windows: {mapped}",
            args={"target": clean, "executable": mapped},
            callback=_launch,
        )
        await event_bus.publish("confirmation_needed", action.summary, action.to_public_dict())
        return {"ok": True, "requires_confirmation": True, "action": action.to_public_dict()}

    async def run_safe_command(command: str) -> dict[str, Any]:
        if settings.kairos_cloud_mode:
            return {"ok": False, "blocked": True, "error": "Modo nuvem ativo: execução de comandos locais desativada por segurança."}
        risk = safety.check_command_text(command)
        if risk == RiskLevel.BLOCKED:
            await event_bus.publish("safety_blocked", f"Comando bloqueado por segurança: {command}")
            return {"ok": False, "blocked": True, "error": "Comando bloqueado pela política de segurança do K.A.I.R.O.S."}

        async def _execute() -> dict[str, Any]:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", command],
                capture_output=True,
                text=True,
                timeout=15,
            )
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": (proc.stdout or "")[:2000],
                "stderr": (proc.stderr or "")[:1000],
            }

        action = safety.queue_confirmation(
            tool_name="run_safe_command",
            summary=f"Executar comando PowerShell: {command[:80]}",
            args={"command": command},
            callback=_execute,
        )
        await event_bus.publish("confirmation_needed", action.summary, action.to_public_dict())
        return {"ok": True, "requires_confirmation": True, "action": action.to_public_dict()}

    registry.register(
        name="get_pc_status",
        description="Retorna métricas em tempo real do Windows: uso de CPU, memória RAM, disco, bateria e tempo ligado.",
        category="pc",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=get_pc_status,
    )

    registry.register(
        name="search_local_files",
        description="Procura arquivos pelo nome dentro das pastas autorizadas do PC (Desktop, Documentos, projetos).",
        category="pc",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Parte do nome do arquivo para procurar."},
                "max_results": {"type": "integer", "description": "Máximo de resultados (padrão 15)."},
            },
            "required": ["query"],
        },
        handler=search_local_files,
    )

    registry.register(
        name="open_url_or_app",
        description="Solicita confirmação segura para abrir uma URL (https://...) ou app conhecido no Windows (notepad, calc, explorer, vscode, terminal).",
        category="pc",
        parameters={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "URL https:// ou nome do app (ex: vscode, calc, notepad)."},
            },
            "required": ["target"],
        },
        handler=open_url_or_app,
    )

    registry.register(
        name="run_safe_command",
        description="Solicita aprovação explícita do usuário no painel antes de rodar um comando PowerShell não-destrutivo.",
        category="pc",
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Comando PowerShell a ser aprovado e executado."},
            },
            "required": ["command"],
        },
        handler=run_safe_command,
    )
