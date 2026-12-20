"""Can this machine run Puck? Its memory, its graphics card, its disk, and what that means.

    python -m puck_server.hardware           what it has, and the verdict
    python -m puck_server.hardware --bench   ...and how fast the model server answers (PUCK_MODEL_URL, PUCK_MODEL_API,
                                             PUCK_LOCAL_MODEL)

What Puck needs, measured on its own parts: a language model of the ~35-billion-parameter mixture-of-experts class
(Qwen3-30B-A3B, Qwen4-35B-A3B: about 3 billion parameters at work per word, so it is quick for its size) at 4-bit,
about 20 GB, plus 2 to 4 GB for the conversation it holds in mind; and for hearing and speaking, about 2 GB of
ordinary memory and a few processor cores. That fits:

- a graphics card with 24 GB or more (RTX 3090/4090/5090, a 7900 XTX), with 16 GB of ordinary memory;
- an Apple Silicon Mac with 32 GB or more (memory shared by both);
- 32 GB or more of ordinary memory and no graphics card: it works, a mixture of experts runs on processors, but the
  first word after a long question comes a few seconds later;
- a Tiiny AI Pocket Lab, which is what Puck was built on.
"""

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field

MODEL_GB = 20.0        # the brain at 4-bit
CONTEXT_GB = 3.0       # what it holds in mind
VOICE_GB = 2.0         # hearing (Parakeet), speaking (Kokoro), the server
DISK_GB = 30.0         # the model, the voice models, a year of recordings


@dataclass
class Machine:
    system: str
    cpu: str
    cores: int
    memory_gb: float
    available_gb: float
    gpus: list[tuple[str, float]] = field(default_factory=list)   # (name, GB)
    unified: bool = False      # Apple Silicon: one memory for both
    disk_free_gb: float = 0.0


def _run(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
        return out.stdout if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def look(path: str = ".") -> Machine:
    system = platform.system()
    cpu = platform.processor() or platform.machine()
    memory = available = 0.0
    if system == "Linux":
        info = {}
        try:
            for line in open("/proc/meminfo"):
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0]) / 1024 / 1024
        except (OSError, ValueError):
            pass
        memory, available = info.get("MemTotal", 0.0), info.get("MemAvailable", 0.0)
        model = re.search(r"model name\s*:\s*(.+)", _read("/proc/cpuinfo"))
        cpu = model[1].strip() if model else cpu
    elif system == "Darwin":
        memory = float(_run(["sysctl", "-n", "hw.memsize"]) or 0) / 1024 ** 3
        available = memory * 0.75
        cpu = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip() or cpu
    gpus = []
    for line in _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]).splitlines():
        name, _, mb = line.rpartition(",")
        try:
            gpus.append((name.strip(), float(mb) / 1024))
        except ValueError:
            continue
    if not gpus and shutil.which("rocm-smi"):
        out = _run(["rocm-smi", "--showmeminfo", "vram", "--json"])
        try:
            for card in json.loads(out or "{}").values():
                gpus.append(("AMD GPU", float(card.get("VRAM Total Memory (B)", 0)) / 1024 ** 3))
        except (ValueError, AttributeError, TypeError):
            pass
    unified = system == "Darwin" and platform.machine() == "arm64"
    return Machine(system, cpu, os.cpu_count() or 1, round(memory, 1), round(available, 1), gpus, unified,
                   round(shutil.disk_usage(path).free / 1024 ** 3, 1))


def _read(p: str) -> str:
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


@dataclass
class Verdict:
    ok: bool
    how: str          # where the model runs
    notes: list[str]


def judge(m: Machine) -> Verdict:
    brain = MODEL_GB + CONTEXT_GB
    notes = []
    if m.disk_free_gb < DISK_GB:
        notes.append(f"only {m.disk_free_gb:.0f} GB of disk free: Puck wants about {DISK_GB:.0f} GB")
    # Several graphics cards add up: Ollama and llama.cpp put some of the model's layers on each.
    vram = sum(gb for _, gb in m.gpus)
    cards = (f"the graphics cards ({len(m.gpus)} of them, {vram:.0f} GB together)" if len(m.gpus) > 1 else
             f"the graphics card ({vram:.0f} GB)")
    if vram >= brain:
        ok = m.memory_gb >= VOICE_GB + 8
        if not ok:
            notes.append(f"{m.memory_gb:.0f} GB of ordinary memory is little beside the graphics card; 16 GB is comfortable")
        if len(m.gpus) > 1:
            notes.append("the model is split across the cards, which works, a little more slowly than on one")
        return Verdict(ok, f"the model on {cards}, hearing and speaking on the processor", notes)
    if m.unified:
        ok = m.memory_gb >= brain + VOICE_GB + 4
        if not ok:
            notes.append(f"{m.memory_gb:.0f} GB is shared by everything here; 32 GB or more runs Puck")
        return Verdict(ok, "everything in the Mac's shared memory", notes)
    if vram and vram + m.memory_gb >= brain + VOICE_GB + 4:
        notes.append(f"the model is split between {cards} and memory: it works, more slowly")
        return Verdict(True, f"the model partly on {cards}, partly in memory", notes)
    if m.memory_gb >= brain + VOICE_GB + 4:
        notes.append("no graphics card big enough: the model runs on the processor; answers come, the first word "
                     "after a long question a few seconds later")
        return Verdict(True, f"everything on the processor ({m.cores} cores)", notes)
    notes.append(f"{m.memory_gb:.0f} GB of memory and {vram:.0f} GB on graphics cards: a ~35B model needs about "
                 f"{brain:.0f} GB for itself. A smaller model (PUCK_LOCAL_MODEL) works, and refuses and errs more.")
    return Verdict(False, "not enough room for the model", notes)


def bench(url: str, api_kind: str, model: str) -> dict:
    """How long the model server takes to read a question as long as Puck's, and to write."""
    import urllib.request
    from . import modelapi
    api = modelapi.API.of(api_kind, url, model)
    filler = " ".join(["The scientist is at the bench with the gel box running."] * 120)   # ~1,500 tokens
    body = api.body([{"role": "system", "content": filler}, {"role": "user", "content": "Count from one to twenty."}],
                    stream=True, most=60)
    req = urllib.request.Request(api.chat_url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    t0, first, words = time.monotonic(), None, 0
    api.start_stream()
    with urllib.request.urlopen(req, timeout=300) as resp:
        for line in resp:
            for p in api.read_line(line):
                if p.kind == "text":
                    first = first or time.monotonic()
                    words += len(p.text.split())
    end = time.monotonic()
    return {"first_word_s": round((first or end) - t0, 2), "words_per_s": round(words / max(end - (first or end), 1e-3), 1)}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m puck_server.hardware", description="Can this machine run Puck?")
    p.add_argument("--bench", action="store_true", help="also time the model server")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    m = look()
    v = judge(m)
    out = {"machine": m.__dict__, "verdict": v.__dict__}
    if args.bench:
        url = os.environ.get("PUCK_MODEL_URL") or os.environ.get("PUCK_TIINY_URL") or "http://127.0.0.1:11434"
        try:
            out["bench"] = bench(url, os.environ.get("PUCK_MODEL_API", "ollama"),
                                 os.environ.get("PUCK_LOCAL_MODEL") or os.environ.get("PUCK_TIINY_MODEL") or "qwen3:30b-a3b")
        except Exception as e:  # noqa: BLE001
            out["bench"] = {"error": f"{type(e).__name__}: {e}"}
    if args.json:
        print(json.dumps(out, indent=1))
    else:
        gpus = ", ".join(f"{n} ({gb:.0f} GB)" for n, gb in m.gpus) or "none found"
        print(f"{m.system}, {m.cpu}, {m.cores} cores, {m.memory_gb:.0f} GB memory ({m.available_gb:.0f} GB free), "
              f"graphics: {gpus}{', shared memory' if m.unified else ''}, {m.disk_free_gb:.0f} GB disk free")
        print(("Yes: " if v.ok else "Not as it is: ") + v.how + ".")
        for n in v.notes:
            print(f"  - {n}")
        if "bench" in out:
            b = out["bench"]
            print(f"  model server: {b}" if "error" in b else
                  f"  model server: first word {b['first_word_s']} s after a 1,500-token question, {b['words_per_s']} words/s")
    return 0 if v.ok else 1


if __name__ == "__main__":
    sys.exit(main())
