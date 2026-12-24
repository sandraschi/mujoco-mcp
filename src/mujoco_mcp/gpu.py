"""What is holding the GPU, and clearing it before a run that needs it.

Only RL training (torch) and rendering use the GPU here; MuJoCo's physics runs on the CPU.
Other programs on the same card - a loaded Ollama model above all - take memory a training
run then cannot have. This module lists them and frees what the user chooses.

Nothing is ended unless its pid is named, is holding GPU memory right now, and is not a
system process, Ollama (its models are unloaded instead) or one of this server's own.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time

import httpx

_WINDOWS = sys.platform == "win32"
_OLLAMA_URL = os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434")
# Holders below this are desktop noise (every window holds a few MiB).
_MIN_HOLDER_MIB = 100
_SETTLE_SECONDS = 1.5

_CARD_QUERY = "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu"

# One PowerShell call: nvidia-smi cannot report per-process memory under Windows' driver
# model, the performance counters can.
_WINDOWS_HOLDERS = r"""
$mem = @{}
$samples = (Get-Counter '\GPU Process Memory(*)\Dedicated Usage' -ErrorAction SilentlyContinue).CounterSamples
foreach ($s in $samples) {
  if ($s.InstanceName -match 'pid_(\d+)_') { $mem[[int]$Matches[1]] += $s.CookedValue }
}
$procs = @{}
Get-CimInstance Win32_Process | ForEach-Object { $procs[[int]$_.ProcessId] = $_ }
$out = foreach ($id in $mem.Keys) {
  if ($mem[$id] -ge 50MB) {
    $p = $procs[$id]
    [pscustomobject]@{ pid = $id; name = $p.Name; bytes = [long]$mem[$id]; command = $p.CommandLine }
  }
}
ConvertTo-Json -Compress -InputObject @($out)
"""

_SYSTEM_NAMES = {
    "dwm",
    "csrss",
    "explorer",
    "system",
    "winlogon",
    "shellhost",
    "searchhost",
    "startmenuexperiencehost",
    "shellexperiencehost",
    "textinputhost",
    "xorg",
    "xwayland",
    "gnome-shell",
}


def _run(cmd: list[str], timeout: float = 10.0) -> str:
    # The packaged backend has no console, so without the flag Windows opens a window per call.
    return subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout


def _number(text: str) -> int | None:
    match = re.search(r"-?\d+", text)
    return int(match.group()) if match else None


def parse_card(text: str) -> dict | None:
    """The first card of nvidia-smi's csv answer to ``_CARD_QUERY``."""
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 5 and _number(parts[3]):
            return {
                "name": parts[0],
                "utilization": _number(parts[1]),
                "memory_used_mib": _number(parts[2]),
                "memory_total_mib": _number(parts[3]),
                "temperature": _number(parts[4]),
            }
    return None


def _own_pids() -> set[int]:
    """This server and what it started (sim runners, training jobs)."""
    pids = {os.getpid(), os.getppid()}
    try:
        from mujoco_mcp import server

        pids |= {p.pid for p in server._jobs.values() if getattr(p, "pid", None)}
    except Exception:
        pass
    return pids


def _command_of(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().replace(b"\0", b" ").decode(errors="replace").strip()
    except OSError:
        return ""


def _raw_holders() -> list[dict]:
    """pid, name, MiB and command line of each process holding GPU memory."""
    if _WINDOWS:
        shell = "pwsh" if os.environ.get("MUJOCO_MCP_PWSH") else "powershell"
        rows = json.loads(
            _run([shell, "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_HOLDERS], 20.0)
            or "[]"
        )
        return [
            {
                "pid": int(r["pid"]),
                "name": r.get("name") or "",
                "memory_mib": int(r.get("bytes") or 0) // 2**20,
                "command": r.get("command") or "",
            }
            for r in rows
        ]
    rows = []
    text = _run(
        ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader"]
    )
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3 or _number(parts[0]) is None:
            continue
        pid = _number(parts[0]) or 0
        rows.append(
            {
                "pid": pid,
                "name": os.path.basename(parts[1]),
                "memory_mib": _number(parts[2]) or 0,
                "command": _command_of(pid),
            }
        )
    return rows


def _describe(raw: dict, own: set[int]) -> dict:
    stem = re.sub(r"\.exe$", "", raw["name"], flags=re.IGNORECASE)
    low = stem.lower()
    command = raw["command"]
    label = stem
    if low.startswith("python"):
        repo = re.search(r"[\\/]repos[\\/]([^\\/]+)[\\/]", command)
        if repo:
            label = f"{repo.group(1)} (python)"
    if raw["pid"] in own:
        kind, why = "mujoco", "part of this MuJoCo server"
    elif low in ("llama-server", "ollama", "ollama_llama_server") or "ollama" in low:
        kind, why = "ollama", "unload its models instead"
    elif low in _SYSTEM_NAMES or re.match(r'^"?[a-z]:\\windows\\', command, re.IGNORECASE):
        kind, why = "system", "a system process"
    else:
        kind, why = "app", ""
    return {
        "pid": raw["pid"],
        "name": raw["name"],
        "label": label,
        "memory_mib": raw["memory_mib"],
        "kind": kind,
        "can_end": kind == "app",
        "why_not": why,
        "command": command[:300],
    }


def _ollama_loaded() -> list[dict]:
    try:
        answer = httpx.get(f"{_OLLAMA_URL}/api/ps", timeout=2.0)
        return list(answer.json().get("models") or [])
    except Exception:
        return []


def _ollama_unload(name: str) -> bool:
    """Ollama drops a model at once when asked to keep it for 0 seconds."""
    try:
        answer = httpx.post(
            f"{_OLLAMA_URL}/api/generate", json={"model": name, "keep_alive": 0}, timeout=15.0
        )
        return answer.status_code == 200
    except Exception:
        return False


def status() -> dict:
    """The card, what holds its memory (largest first) and the loaded Ollama models."""
    try:
        card = parse_card(_run(["nvidia-smi", _CARD_QUERY, "--format=csv,noheader,nounits"]))
    except (OSError, subprocess.SubprocessError):
        card = None
    if card is None:
        return {
            "available": False,
            "note": "No NVIDIA GPU found (nvidia-smi did not answer).",
            "holders": [],
            "ollama_models": [],
        }
    note = ""
    try:
        raw = _raw_holders()
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        raw, note = [], f"The processes on the GPU could not be listed: {e}"
    own = _own_pids()
    holders = sorted(
        (_describe(r, own) for r in raw if r["memory_mib"] >= _MIN_HOLDER_MIB),
        key=lambda h: -h["memory_mib"],
    )
    models = [
        {"name": m.get("name", ""), "vram_mib": int(m.get("size_vram") or 0) // 2**20}
        for m in _ollama_loaded()
    ]
    return {
        "available": True,
        **card,
        "memory_free_mib": card["memory_total_mib"] - card["memory_used_mib"],
        "holders": holders,
        "ollama_models": models,
        "note": note,
    }


def _end(pid: int) -> None:
    if _WINDOWS:
        _run(["taskkill", "/PID", str(pid), "/T", "/F"])
    else:
        os.kill(pid, signal.SIGTERM)


def free(unload_ollama: bool = True, end_pids: list[int] | None = None) -> dict:
    """Unload Ollama's models and end the named processes; report memory before and after."""
    before = status()
    if not before["available"]:
        return {"success": False, "error": before["note"], "before": before, "after": before}
    unloaded, failed, ended, refused = [], [], [], []
    if unload_ollama:
        for model in before["ollama_models"]:
            (unloaded if _ollama_unload(model["name"]) else failed).append(model["name"])
    holders = {h["pid"]: h for h in before["holders"]}
    for pid in end_pids or []:
        holder = holders.get(int(pid))
        if holder is None:
            refused.append({"pid": pid, "reason": "not holding GPU memory right now"})
        elif not holder["can_end"]:
            refused.append({"pid": pid, "reason": holder["why_not"]})
        else:
            try:
                _end(int(pid))
                ended.append(int(pid))
            except (OSError, subprocess.SubprocessError) as e:
                refused.append({"pid": pid, "reason": f"could not be ended: {e}"})
    if unloaded or ended:
        time.sleep(_SETTLE_SECONDS)
    after = status()
    return {
        "success": not failed and not refused,
        "unloaded": unloaded,
        "unload_failed": failed,
        "ended": ended,
        "refused": refused,
        "freed_mib": (before["memory_used_mib"] - after["memory_used_mib"])
        if after["available"]
        else 0,
        "before": before,
        "after": after,
    }
