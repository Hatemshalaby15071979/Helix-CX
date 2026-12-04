"""Best-effort CPU/RAM/GPU sampling for the provider-evaluation harness.

Read-only. Uses /proc for CPU/RAM and the vendor CLI (rocm-smi / nvidia-smi)
for GPU when present. Anything unavailable is reported as NOT MEASURED — the
harness must never claim a GPU path works without a measured number.

No third-party dependency (no psutil): keeps the evaluation kit runnable inside
the existing backend venv.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field


def _read_proc_status(pid: int | None) -> dict[str, str]:
    path = f"/proc/{pid}/status" if pid else "/proc/self/status"
    out: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                key, _, value = line.partition(":")
                out[key.strip()] = value.strip()
    except OSError:
        pass
    return out


def _proc_cpu_ticks(pid: int | None) -> int | None:
    path = f"/proc/{pid}/stat" if pid else "/proc/self/stat"
    try:
        with open(path, encoding="utf-8") as fh:
            parts = fh.read().split()
        # utime + stime are fields 14 and 15 (1-indexed) in /proc/<pid>/stat.
        return int(parts[13]) + int(parts[14])
    except (OSError, IndexError, ValueError):
        return None


def _clock_ticks_per_second() -> int:
    try:
        return os.sysconf("SC_CLK_TCK")
    except (ValueError, OSError):
        return 100


@dataclass
class Sample:
    ts: float
    cpu_percent: float | None
    rss_mib: float | None
    gpu_percent: float | None
    vram_mib: float | None


@dataclass
class ResourceSampler:
    pid: int | None = None
    interval: float = 0.5
    samples: list[Sample] = field(default_factory=list)

    def _gpu(self) -> tuple[float | None, float | None]:
        # AMD first (owner host is RX 6700 XT), then NVIDIA.
        if shutil.which("rocm-smi"):
            try:
                out = subprocess.run(
                    ["rocm-smi", "--showuse", "--showmemuse", "--csv"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                ).stdout
                gpu = vram = None
                for line in out.splitlines():
                    cells = [c.strip() for c in line.split(",")]
                    for cell in cells:
                        low = cell.lower()
                        if "gpu use" in low and gpu is None:
                            gpu = _first_float(cell)
                        if ("vram" in low or "memory" in low) and vram is None:
                            vram = _first_float(cell)
                return gpu, vram
            except (OSError, subprocess.SubprocessError):
                return None, None
        if shutil.which("nvidia-smi"):
            try:
                out = subprocess.run(
                    [
                        "nvidia-smi",
                        "--query-gpu=utilization.gpu,memory.used",
                        "--format=csv,noheader,nounits",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                ).stdout
                first = out.splitlines()[0].split(",")
                return float(first[0]), float(first[1])
            except (OSError, subprocess.SubprocessError, ValueError, IndexError):
                return None, None
        return None, None

    def sample_once(
        self, cpu_prev: int | None = None, t_prev: float | None = None
    ) -> Sample:
        status = _read_proc_status(self.pid)
        rss_kib = status.get("VmRSS", "").split()
        rss = float(rss_kib[0]) / 1024 if rss_kib else None

        cpu_pct = None
        ticks = _proc_cpu_ticks(self.pid)
        now = time.monotonic()
        if (
            ticks is not None
            and cpu_prev is not None
            and t_prev is not None
            and now > t_prev
        ):
            cpu_pct = (
                100.0
                * (ticks - cpu_prev)
                / (_clock_ticks_per_second() * (now - t_prev))
            )
        gpu, vram = self._gpu()
        s = Sample(
            ts=time.time(),
            cpu_percent=cpu_pct,
            rss_mib=rss,
            gpu_percent=gpu,
            vram_mib=vram,
        )
        self.samples.append(s)
        return s

    def run_for(self, seconds: float) -> dict[str, object]:
        """Sample for ``seconds``; return peak/mean summary or NOT MEASURED."""
        cpu_prev = _proc_cpu_ticks(self.pid)
        t_prev = time.monotonic()
        deadline = t_prev + seconds
        while time.monotonic() < deadline:
            time.sleep(self.interval)
            cpu_prev = _proc_cpu_ticks(self.pid) if cpu_prev is not None else None
            self.sample_once(cpu_prev=cpu_prev, t_prev=t_prev)
            t_prev = time.monotonic()

        def _vals(attr: str) -> list[float]:
            return [v for s in self.samples if (v := getattr(s, attr)) is not None]

        cpu = _vals("cpu_percent")
        rss = _vals("rss_mib")
        gpu = _vals("gpu_percent")
        vram = _vals("vram_mib")
        return {
            "cpu_percent_peak": max(cpu) if cpu else None,
            "cpu_percent_mean": round(sum(cpu) / len(cpu), 1) if cpu else None,
            "rss_mib_peak": max(rss) if rss else None,
            "gpu_percent_peak": max(gpu) if gpu else None,
            "vram_mib_peak": max(vram) if vram else None,
            "gpu": "measured"
            if gpu
            else "NOT MEASURED (no rocm-smi/nvidia-smi reading)",
            "samples": len(self.samples),
        }


def _first_float(text: str) -> float | None:
    for token in text.replace("%", " ").replace(",", " ").split():
        try:
            return float(token)
        except ValueError:
            continue
    return None
