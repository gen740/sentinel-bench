"""Repeated short process workloads. Metrics and timing live in bench.py."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys

PYTHON_MEMORY_MIB = 32
PYTHON_IO_KIB = 512
WORKER = Path(__file__).resolve().with_name("python_worker.py")


def spawn(n, jobs, kind, directory):
    if kind == "true":
        command = ("/usr/bin/true",)
    elif kind == "python":
        command = (sys.executable, "-I", "-B", "-c",
                   "import json, pathlib; json.loads('{}')")
    elif kind == "python-io":
        command = (sys.executable, "-I", "-B", str(WORKER), directory,
                   str(PYTHON_MEMORY_MIB), str(PYTHON_IO_KIB))
    else:
        raise ValueError(f"unknown subprocess case: {kind}")

    def run_batch(count):
        for _ in range(count):
            subprocess.run(command, check=True, stdout=subprocess.DEVNULL)

    counts = [n // jobs + (i < n % jobs) for i in range(jobs)]
    if jobs == 1:
        run_batch(n)
    else:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            list(pool.map(run_batch, counts))
