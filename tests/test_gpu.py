"""What holds the GPU, and clearing it before a training run."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import mujoco_mcp.gpu as gpu  # noqa: E402
import mujoco_mcp.server as srv  # noqa: E402

CARD = "NVIDIA GeForce RTX 4090, 6, 14619, 24564, 49\n"

WINDOWS_HOLDERS = json.dumps(
    [
        {
            "pid": 113624,
            "name": "llama-server.exe",
            "bytes": 10897 * 2**20,
            "command": r"C:\Users\joe\AppData\Local\Programs\Ollama\lib\ollama\llama-server.exe --model x",
        },
        {"pid": 22140, "name": "dwm.exe", "bytes": 1388 * 2**20, "command": None},
        {
            "pid": 16232,
            "name": "python.exe",
            "bytes": 206 * 2**20,
            "command": r"D:\Dev\repos\kyutai-mcp\.venv\Scripts\python.exe -m moshi.server --device cuda",
        },
        {
            "pid": 14204,
            "name": "firefox.exe",
            "bytes": 432 * 2**20,
            "command": r'"C:\Program Files\Mozilla Firefox\firefox.exe"',
        },
        {"pid": 999, "name": "tiny.exe", "bytes": 20 * 2**20, "command": "tiny.exe"},
    ]
)


@pytest.fixture
def machine(monkeypatch):
    """A Windows machine with one card, an Ollama model loaded and a few other holders."""
    state = {
        "ended": [],
        "unloaded": [],
        "ollama": [{"name": "gemma4:12b", "size_vram": 10_000_000_000}],
    }

    def run(cmd, timeout=10.0):
        if cmd[0] == "nvidia-smi":
            return CARD
        if cmd[0] in ("powershell", "pwsh"):
            return WINDOWS_HOLDERS
        if cmd[0] == "taskkill":
            state["ended"].append(int(cmd[cmd.index("/PID") + 1]))
            return ""
        raise AssertionError(f"unexpected command {cmd}")

    monkeypatch.setattr(gpu, "_run", run)
    monkeypatch.setattr(gpu, "_WINDOWS", True)
    monkeypatch.setattr(gpu, "_own_pids", lambda: {4242})
    monkeypatch.setattr(gpu, "_ollama_loaded", lambda: list(state["ollama"]))
    monkeypatch.setattr(gpu, "_ollama_unload", lambda name: state["unloaded"].append(name) or True)
    monkeypatch.setattr(gpu, "_SETTLE_SECONDS", 0)
    return state


def test_the_card_line_is_read_into_numbers():
    card = gpu.parse_card(CARD)

    assert card == {
        "name": "NVIDIA GeForce RTX 4090",
        "utilization": 6,
        "memory_used_mib": 14619,
        "memory_total_mib": 24564,
        "temperature": 49,
    }


def test_a_machine_without_nvidia_smi_has_no_gpu(monkeypatch):
    def missing(cmd, timeout=10.0):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(gpu, "_run", missing)

    status = gpu.status()

    assert status["available"] is False
    assert status["holders"] == []


def test_holders_are_listed_largest_first_without_the_small_ones(machine):
    status = gpu.status()

    assert status["available"] is True
    assert status["memory_free_mib"] == 24564 - 14619
    assert [h["pid"] for h in status["holders"]] == [113624, 22140, 14204, 16232]
    assert status["holders"][0]["memory_mib"] == 10897


def test_each_holder_says_what_it_is_and_whether_it_may_be_ended(machine):
    holders = {h["pid"]: h for h in gpu.status()["holders"]}

    assert holders[113624]["kind"] == "ollama" and holders[113624]["can_end"] is False
    assert holders[22140]["kind"] == "system" and holders[22140]["can_end"] is False
    assert holders[14204]["kind"] == "app" and holders[14204]["can_end"] is True
    assert holders[16232]["kind"] == "app" and holders[16232]["can_end"] is True


def test_a_python_from_a_repo_is_labelled_with_the_repo(machine):
    holders = {h["pid"]: h for h in gpu.status()["holders"]}

    assert holders[16232]["label"] == "kyutai-mcp (python)"
    assert holders[14204]["label"] == "firefox"


def test_our_own_processes_are_never_offered_for_ending(machine, monkeypatch):
    monkeypatch.setattr(gpu, "_own_pids", lambda: {16232})

    holder = {h["pid"]: h for h in gpu.status()["holders"]}[16232]

    assert holder["kind"] == "mujoco" and holder["can_end"] is False


def test_loaded_ollama_models_are_listed(machine):
    assert gpu.status()["ollama_models"] == [{"name": "gemma4:12b", "vram_mib": 9536}]


def test_freeing_unloads_the_ollama_models(machine):
    result = gpu.free(unload_ollama=True, end_pids=[])

    assert result["success"] is True
    assert machine["unloaded"] == ["gemma4:12b"]
    assert result["unloaded"] == ["gemma4:12b"]
    assert machine["ended"] == []


def test_freeing_ends_only_the_processes_named(machine):
    result = gpu.free(unload_ollama=False, end_pids=[16232])

    assert machine["ended"] == [16232]
    assert machine["unloaded"] == []
    assert result["ended"] == [16232]
    assert result["refused"] == []


def test_a_system_process_or_one_that_holds_no_gpu_memory_is_not_ended(machine):
    result = gpu.free(unload_ollama=False, end_pids=[22140, 113624, 77777])

    assert machine["ended"] == []
    assert result["success"] is False
    assert {r["pid"] for r in result["refused"]} == {22140, 113624, 77777}
    assert (
        "not holding GPU memory"
        in next(r for r in result["refused"] if r["pid"] == 77777)["reason"]
    )


def test_freeing_reports_the_memory_before_and_after(machine):
    result = gpu.free(unload_ollama=True, end_pids=[])

    assert result["before"]["memory_used_mib"] == 14619
    assert "memory_used_mib" in result["after"]
    assert result["freed_mib"] == 0


def test_linux_holders_come_from_nvidia_smi(monkeypatch):
    def run(cmd, timeout=10.0):
        if "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu" in cmd:
            return CARD
        return "4242, /usr/bin/python3, 900\n77, /usr/lib/xorg/Xorg, [N/A]\n"

    monkeypatch.setattr(gpu, "_run", run)
    monkeypatch.setattr(gpu, "_WINDOWS", False)
    monkeypatch.setattr(gpu, "_own_pids", lambda: set())
    monkeypatch.setattr(gpu, "_command_of", lambda pid: "")
    monkeypatch.setattr(gpu, "_ollama_loaded", lambda: [])

    holders = gpu.status()["holders"]

    assert [(h["pid"], h["memory_mib"]) for h in holders] == [(4242, 900)]


def test_the_tools_pass_through(machine):
    assert srv.gpu_status()["success"] is True
    assert srv.gpu_status()["name"] == "NVIDIA GeForce RTX 4090"

    freed = srv.free_gpu(unload_ollama=True)

    assert freed["unloaded"] == ["gemma4:12b"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console windows")
def test_asking_the_system_opens_no_console_window(tmp_path):
    """The desktop app's backend has no console, so each call put a PowerShell window on screen.

    pythonw has none either, so it stands in for the packaged backend.
    """
    ask = "import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())"
    answer = tmp_path / "answer.txt"
    script = tmp_path / "backend.py"
    script.write_text(
        f"import sys; sys.path.insert(0, {str(Path(gpu.__file__).parents[1])!r})\n"
        "from mujoco_mcp import gpu\n"
        f"window = gpu._run([{sys.executable!r}, '-c', {ask!r}])\n"
        f"open({str(answer)!r}, 'w').write(window.strip())\n"
    )
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    subprocess.run([str(pythonw), str(script)], timeout=60, check=True)
    assert answer.read_text() == "0"
