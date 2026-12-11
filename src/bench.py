#!/usr/bin/env python3
"""Local, synthetic workload and process I/O counters; never changes EDR policy."""
import argparse
import ctypes as C
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import platform
import resource
import statistics
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from workload_files import file_cases
from workload_processes import PYTHON_IO_KIB, PYTHON_MEMORY_MIB, spawn

VERSION = 1
NAMES = ("sentineld", "sentinelagent", "sentinelhelper",
         "sentinelnetwork", "sentinelshell", "com.sentinelone")
CASES = ("idle", "file_write", "file_read_warm", "file_stat", "file_remove",
         "spawn_serial", "spawn_parallel")


class RusageV2(C.Structure):
    # XNU bsd/sys/resource.h: struct rusage_info_v2, RUSAGE_INFO_V2 = 2.
    _fields_ = [("uuid", C.c_uint8 * 16)] + [(key, C.c_uint64) for key in (
        "user_ns", "system_ns", "pkg_wakeups", "interrupt_wakeups", "pageins",
        "wired_bytes", "resident_bytes", "footprint_bytes", "start", "exit",
        "child_user_ns", "child_system_ns", "child_pkg_wakeups",
        "child_interrupt_wakeups", "child_pageins", "child_elapsed",
        "read_bytes", "write_bytes",
    )]


class Sensors:
    def __init__(self, disk):
        self.disk = disk
        self.get_usage = None
        self.error = None
        self.host_fn = None
        self.child_fn = None
        if sys.platform != "darwin":
            self.error = "macOS process counters not available on this OS"
            return
        try:
            lib = C.CDLL("/usr/lib/libproc.dylib", use_errno=True)
            fn = lib.proc_pid_rusage
            fn.argtypes = [C.c_int, C.c_int, C.c_void_p]
            fn.restype = C.c_int
            self.get_usage = fn
            self.child_fn = lib.proc_listchildpids
            self.child_fn.argtypes = [C.c_int, C.c_void_p, C.c_int]
            self.child_fn.restype = C.c_int
        except (OSError, AttributeError) as exc:
            self.error = f"libproc unavailable: {exc}"

        try:
            lib = C.CDLL("/usr/lib/libSystem.B.dylib")
            lib.mach_host_self.restype = C.c_uint32
            self.host_port = lib.mach_host_self()
            fn = lib.host_processor_info
            word = C.POINTER(C.c_uint32)
            fn.argtypes = [C.c_uint32, C.c_int, word, C.POINTER(word), word]
            self.task_port = C.c_uint32.in_dll(lib, "mach_task_self_").value
            self.dealloc = lib.mach_vm_deallocate
            self.dealloc.argtypes = [C.c_uint32, C.c_uint64, C.c_uint64]
            self.dealloc.restype = C.c_int
            fn.restype = C.c_int
            self.host_fn = fn
            self.clock_ticks = 100  # XNU clock_timebase_init: 10 ms per host tick.
        except (OSError, AttributeError, ValueError):
            self.host_fn = None

    def cpu_ticks(self):
        if self.host_fn is None:
            return None
        values = C.POINTER(C.c_uint32)()
        cpus, count = C.c_uint32(), C.c_uint32()
        status = self.host_fn(self.host_port, 2, C.byref(cpus), C.byref(values), C.byref(count))
        if status or not values:
            return None
        try:
            if not cpus.value or count.value != 4 * cpus.value:
                return None
            return tuple(sum(values[i] for i in range(k, count.value, 4)) % (1 << 32)
                         for k in range(4))
        finally:
            self.dealloc(self.task_port, C.cast(values, C.c_void_p).value, count.value * 4)

    def usage(self, pid):
        if self.get_usage:
            data = RusageV2()
            if self.get_usage(pid, 2, C.byref(data)) == 0:
                return data
        return None

    def children(self, pid):
        if self.child_fn is None:
            return ()
        for capacity in (32, 128, 512, 2048):
            children = (C.c_int * capacity)()
            count = self.child_fn(pid, children, C.sizeof(children))
            if count < capacity:
                return tuple(c for c in children[:max(0, count)] if c > 0)
        return ()

    def agents(self):
        if not self.get_usage:
            return {}, self.error
        try:
            out = subprocess.check_output(
                ["/bin/ps", "-ax", "-o", "pid=", "-o", "comm="],
                text=True, stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.SubprocessError) as exc:
            return {}, f"process enumeration failed: {exc}"
        result = {}
        for line in out.splitlines():
            parts = line.strip().split(maxsplit=1)
            if len(parts) != 2 or not parts[0].isdigit():
                continue
            pid, name = int(parts[0]), Path(parts[1]).name
            norm = name.lower().replace(" ", "").replace("-", "")
            if not norm.startswith(NAMES):
                continue
            data = RusageV2()
            C.set_errno(0)
            if self.get_usage(pid, 2, C.byref(data)) != 0:
                result[pid] = dict(name=name, error=os.strerror(C.get_errno() or errno.EIO))
            else:
                result[pid] = dict(name=name, start=data.start,
                    read_bytes=data.read_bytes, write_bytes=data.write_bytes,
                    cpu_ns=data.user_ns + data.system_ns,
                    footprint_bytes=data.footprint_bytes)
        return result, None

    def device(self):
        if not self.disk:
            return None, None
        if sys.platform != "darwin":
            return None, "macOS iostat unavailable on this OS"
        try:
            out = subprocess.check_output(
                ["/usr/sbin/iostat", "-I", "-d", self.disk], text=True,
                stderr=subprocess.STDOUT, timeout=5, env={**os.environ, "LC_ALL": "C"})
            lines = [x.split() for x in out.splitlines() if x.strip()]
            # A single device with -d: device name, KB/t xfrs MB, cumulative values.
            if not (len(lines) == 3 and lines[0] == [self.disk]
                    and lines[1] == ["KB/t", "xfrs", "MB"] and len(lines[2]) == 3):
                return None, "unexpected iostat output or disk not found"
            _, transfers, mb = lines[2]
            return {"transfers": int(transfers), "mb": float(mb)}, None
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return None, f"iostat unavailable: {exc}"

    def snapshot(self, *, after=False):
        start = time.perf_counter()
        ticks = self.cpu_ticks() if after else None
        d, de = self.device()
        after_device = time.perf_counter()
        p, pe = self.agents()
        after_agents = time.perf_counter()
        if not after:
            ticks = self.cpu_ticks()
        return {"agents": p, "agents_error": pe, "device": d, "device_error": de,
                "host_ticks": ticks, "clock_ticks": self.clock_ticks if self.host_fn else None,
                "observer_seconds": {"host_disk_start_to_end": after_device - start,
                                     "agent_endpoints": after_agents - after_device,
                                     "total": time.perf_counter() - start}}


def deltas(before, after):
    pa, pb = before["agents"], after["agents"]
    per = []
    for pid in sorted(pa.keys() | pb.keys()):
        x, y = pa.get(pid, {}), pb.get(pid, {})
        row = {"pid": pid, "name": y.get("name", x.get("name"))}
        if not x or not y:
            row["error"] = "process appeared or exited within interval"
        elif "error" in x or "error" in y:
            row["error"] = x.get("error") or y["error"]
        elif x["start"] != y["start"]:
            row["error"] = "PID was reused"
        else:
            for k in ("read_bytes", "write_bytes", "cpu_ns"):
                row[k] = y[k] - x[k]
            if min(row[k] for k in ("read_bytes", "write_bytes", "cpu_ns")) < 0:
                row["error"] = "counter decreased"
            row["footprint_bytes"] = y["footprint_bytes"]
        per.append(row)
    status = (before["agents_error"] or after["agents_error"] or
              ("not running / no matching process" if not per else
               "partial / counters unavailable" if any("error" in p for p in per) else "ok"))
    def total(rows):
        return {k: sum(row[k] for row in rows) for k in
                ("read_bytes", "write_bytes", "cpu_ns", "footprint_bytes")}
    roots = [p for p in per if p["name"].lower() == "sentineld"]
    da, db = before["device"], after["device"]
    device = None
    if da and db and all(db[k] >= da[k] for k in da):
        device = {k: db[k] - da[k] for k in da}
    ha, hb = before.get("host_ticks"), after.get("host_ticks")
    hz = before.get("clock_ticks")
    host_cpu = None
    if ha is not None and hb is not None and hz and hz == after.get("clock_ticks"):
        # XNU states: USER, SYSTEM, IDLE, NICE. The counters are unsigned.
        host_cpu = sum((hb[i] - ha[i]) % (1 << 32) for i in (0, 1, 3)) / hz
    return {
        "host_cpu_seconds": host_cpu,
        "observer_seconds": {"start": before.get("observer_seconds"), "end": after.get("observer_seconds")},
        "agent_status": status, "agent_processes": per,
        "agent_total": total(per) if status == "ok" else None,
        "sentineld": total(roots) if roots and not (before["agents_error"] or after["agents_error"] or any("error" in p for p in roots)) else None,
        "device": device, "device_error": before["device_error"] or after["device_error"],
    }


def timestamp():
    t = datetime.now(timezone.utc)
    return {"utc": t.isoformat(timespec="milliseconds"),
            "local": t.astimezone().isoformat(timespec="milliseconds")}


class MemorySampler:
    """Sample RSS and agent footprint without starting observer subprocesses."""
    def __init__(self, sensors, pid, before):
        self.sensors, self.pid = sensors, pid
        self.daemons = {pid: row["start"] for pid, row in before["agents"].items()
                        if row["name"].lower() == "sentineld" and "start" in row}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.poll)
        self.ready = threading.Event()
        self.peak_rss = self.peak_agent = 0
        self.rss_samples = 0
        self.sample_cpu_seconds = 0.0

    def poll(self):
        start = time.thread_time()
        while not self.stop.is_set():
            pending, seen, rss = [self.pid], set(), 0
            while pending:
                pid = pending.pop()
                if pid in seen:
                    continue
                seen.add(pid)
                sample = self.sensors.usage(pid)
                if sample is not None:
                    rss += sample.resident_bytes
                    pending.extend(self.sensors.children(pid))
            if rss:
                self.peak_rss = max(self.peak_rss, rss)
                self.rss_samples += 1
            observations = [self.sensors.usage(pid) for pid in self.daemons]
            if observations and all(x is not None and x.start == start
                                    for x, start in zip(observations, self.daemons.values())):
                self.peak_agent = max(self.peak_agent, sum(x.footprint_bytes for x in observations))
            self.ready.set()
            self.stop.wait(0.25)
        self.sample_cpu_seconds = time.thread_time() - start

    def __enter__(self):
        self.thread.start()
        self.ready.wait(timeout=1)
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()

    def fields(self, immediate, before):
        agent = immediate.get("sentineld")
        initial = sum(x["footprint_bytes"] for x in before["agents"].values()
                      if x["name"].lower() == "sentineld" and "footprint_bytes" in x)
        return dict(peak_tree_rss_kib=self.peak_rss / 1024 if self.rss_samples else None,
                    rss_samples=self.rss_samples, memory_sampler_cpu_seconds=self.sample_cpu_seconds,
                    peak_sentineld_footprint_bytes=(
                        max(self.peak_agent, initial, agent["footprint_bytes"]) if agent else None))


def workload_cpu():
    usages = [resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    return sum(x.ru_utime + x.ru_stime for x in usages)


def measure(name, iteration, action, units, unit, sensors, settle):
    before = sensors.snapshot()
    started_at = timestamp()
    with MemorySampler(sensors, os.getpid(), before) as sampler:
        cpu_start = workload_cpu()
        start = time.perf_counter()
        action()
        elapsed = time.perf_counter() - start
        ended_at = timestamp()
        cpu_used = workload_cpu() - cpu_start
    after = sensors.snapshot(after=True)
    tail = None
    if settle:
        time.sleep(settle)
        tail = deltas(after, sensors.snapshot(after=True))
    immediate = deltas(before, after)
    row = dict(case=name, iteration=iteration, seconds=elapsed, units=units, unit=unit,
               under_target=name != "idle" and elapsed < 0.5,
               started_at=started_at, ended_at=ended_at,
               immediate=immediate, tail_seconds=settle, tail=tail,
               workload_cpu_seconds=cpu_used, **sampler.fields(immediate, before))
    d = row["immediate"]["sentineld"]
    io = (f"sentineld R/W={d['read_bytes']}/{d['write_bytes']} B" if d else
          row["immediate"]["agent_status"])
    host = immediate["host_cpu_seconds"]
    disk = immediate["device"]
    host_display = "n/a" if host is None else f"{host:.2f}s"
    disk_display = "n/a" if disk is None else f"{disk['mb']:.2f} MB/{disk['transfers']} xfers"
    elapsed_display = f"{elapsed:.3f} s" if elapsed >= 1 else (
        f"{elapsed*1000:.2f} ms" if elapsed >= .001 else f"{elapsed*1e6:.1f} us")
    short = " [<0.5s]" if row["under_target"] else ""
    print(f"  [trial {iteration}] {name:17s} {elapsed_display:>10s}{short}  "
          f"host CPU {host_display}  workload CPU {cpu_used:.2f}s  disk {disk_display}  {io}",
          file=sys.stderr, flush=True)
    return row


def run(args):
    started_at = timestamp()
    sensors = Sensors(args.disk)
    rows = []
    for it in range(1, args.runs + 1):
        # Alternate case order but keep write/read/stat/delete dependencies.
        groups = (("file", "spawn") if it % 2 else ("spawn", "file"))
        if args.only != "all":
            groups = {"files": ("file",), "processes": ("spawn",)}[args.only]
        rows.append(measure("idle", it, lambda: time.sleep(args.idle_seconds),
                            None, None, sensors, 0))
        with tempfile.TemporaryDirectory(prefix="sentinel-bench-", dir=args.work_dir) as tmp:
            for group in groups:
                if group == "file":
                    for name, op, n, unit in file_cases(
                            Path(tmp), args.files, args.file_kib, args.fsync,
                            args.write_batches, args.read_batches, args.stat_batches):
                        rows.append(measure(name, it, op, n, unit, sensors, args.settle))
                else:
                    for name, jobs in (("spawn_serial", 1), ("spawn_parallel", args.jobs)):
                        rows.append(measure(name, it, lambda: spawn(args.spawns, jobs, args.spawn_kind, tmp),
                                            args.spawns, "children", sensors, args.settle))
    config = {k: getattr(args, k) for k in
              ("files", "file_kib", "fsync", "spawns", "jobs", "spawn_kind", "only", "runs",
               "settle", "idle_seconds", "disk", "write_batches", "read_batches", "stat_batches")}
    if args.spawn_kind == "python-io" and args.only != "files":
        config["python_child"] = {"memory_mib": PYTHON_MEMORY_MIB,
                                  "read_kib": PYTHON_IO_KIB, "write_kib": PYTHON_IO_KIB,
                                  "sync_each_write": True}
    ended_at = timestamp()
    meta = {"label": args.label, "utc": ended_at["utc"], "system": platform.system(),
            "started_at": started_at, "ended_at": ended_at,
            "release": platform.release(), "machine": platform.machine(),
            "macos": platform.mac_ver()[0], "python": platform.python_version(),
            "measurement_version": 3, "logical_cpu_count": os.cpu_count(), "work_dir": str(args.work_dir.resolve())}
    return {"schema": VERSION, "metadata": meta, "config": config, "rows": rows}


def median_for(doc, case, lookup):
    vals = [lookup(row) for row in doc["rows"] if row["case"] == case]
    # A broken or inaccessible sample cannot silently turn into zero or be dropped.
    return statistics.median(vals) if vals and all(v is not None for v in vals) else None


def metric(row, bucket, field):
    if not row["immediate"].get(bucket):
        return None
    v = row["immediate"][bucket][field]
    if row["tail_seconds"]:
        if not (row["tail"] or {}).get(bucket):
            return None
        v += row["tail"][bucket][field]
    return v


def compare(a, b):
    def workload(doc):
        return {"spawn_kind": "true", "only": "all", **{k: v for k, v in doc["config"].items() if k != "runs"}}
    if workload(a) != workload(b):
        raise ValueError("workload configuration differs; rerun with the same parameters")
    keys = ("system", "release", "machine", "python", "logical_cpu_count", "work_dir")
    diff = [k for k in keys if a["metadata"][k] != b["metadata"][k]]
    if diff:
        print("WARNING: environments differ: " + ", ".join(diff), file=sys.stderr)
    print(f"{a['metadata']['label']} -> {b['metadata']['label']} (medians)")
    print(f"{'case':17s} {'before s':>10s} {'after s':>10s} {'delta s':>10s} {'change':>10s} "
          f"{'sentineld after R MiB':>23s} {'after W MiB':>15s} {'disk delta MB':>15s}")
    for name in CASES:
        x = median_for(a, name, lambda r: r["seconds"])
        y = median_for(b, name, lambda r: r["seconds"])
        read = median_for(b, name, lambda r: metric(r, "sentineld", "read_bytes"))
        write = median_for(b, name, lambda r: metric(r, "sentineld", "write_bytes"))
        disk_a = median_for(a, name, lambda r: metric(r, "device", "mb"))
        disk_b = median_for(b, name, lambda r: metric(r, "device", "mb"))
        def shown(v, div=1, signed=False):
            return "n/a" if v is None else (f"{v / div:+.3f}" if signed else f"{v / div:.3f}")
        pct = f"{(y / x - 1) * 100:+.1f}%" if x and y is not None and name != "idle" else "n/a"
        delta = y - x if x is not None and y is not None else None
        disk_delta = disk_b - disk_a if disk_a is not None and disk_b is not None else None
        print(f"{name:17s} {shown(x):>10s} {shown(y):>10s} {shown(delta, signed=True):>10s} "
              f"{pct:>10s} {shown(read, 1048576):>23s} {shown(write, 1048576):>15s} "
              f"{shown(disk_delta, signed=True):>15s}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    q = sub.add_parser("run", help="run benchmark; JSON output never overwrites files")
    q.add_argument("--label", required=True)
    q.add_argument("--out", type=Path, required=True)
    q.add_argument("--work-dir", type=Path, default=Path("."))
    q.add_argument("--runs", type=int, default=5)
    q.add_argument("--files", type=int, default=4096)
    q.add_argument("--file-kib", type=int, default=4)
    q.add_argument("--write-batches", type=int, default=1, help="distinct write/delete batches")
    q.add_argument("--read-batches", type=int, default=1, help="repeat reads on the original working set")
    q.add_argument("--stat-batches", type=int, default=1, help="repeat stat on the original working set")
    q.add_argument("--spawns", type=int, default=2000)
    q.add_argument("--jobs", type=int, default=8)
    q.add_argument("--spawn-kind", choices=("true", "python", "python-io"), default="true",
                   help="minimal process, Python imports, or Python imports plus memory and disk I/O")
    q.add_argument("--only", choices=("all", "files", "processes"), default="all",
                   help="select the workload group; idle control always runs")
    q.add_argument("--idle-seconds", type=float, default=2)
    q.add_argument("--settle", type=float, default=1,
                   help="measure delayed agent I/O separately for this many seconds")
    q.add_argument("--fsync", action="store_true")
    q.add_argument("--disk", help="optional macOS physical disk, e.g. disk0; uses iostat")
    c = sub.add_parser("check", help="check whether counters are readable without running any workload")
    c.add_argument("--disk", help="optional macOS physical disk, e.g. disk0")
    v = sub.add_parser("compare", help="compare two run JSON files")
    v.add_argument("before", type=Path)
    v.add_argument("after", type=Path)
    args = p.parse_args()
    if args.command in ("run", "check") and args.disk and not (
            args.disk.startswith("disk") and args.disk[4:].isdigit()):
        p.error("--disk must be a whole disk identifier such as disk0")
    if args.command == "check":
        snap = Sensors(args.disk).snapshot()
        print(json.dumps(deltas(snap, snap), indent=2))
    elif args.command == "run":
        if not (1 <= args.runs <= 30 and 1 <= args.files <= 100_000 and
                1 <= args.file_kib <= 1024 and args.files * args.file_kib <= 1024**2 and
                1 <= args.spawns <= 100_000 and 1 <= args.jobs <= min(32, args.spawns) and
                0 <= args.settle <= 60 and 0.01 <= args.idle_seconds <= 60):
            p.error("invalid workload size (limits: up to 1 GiB files and 32 concurrent children)")
        if args.spawn_kind == "python-io" and args.spawns > 10000:
            p.error("python-io is limited to 10,000 children per phase")
        if not args.work_dir.is_dir():
            p.error("--work-dir must be an existing directory")
        if not (1 <= args.write_batches <= 1024 and 1 <= args.read_batches <= 16384
                and 1 <= args.stat_batches <= 65536):
            p.error("batch counts out of range")
        if args.only != "processes":
            write_bytes = args.files * args.file_kib * 1024 * args.write_batches
            if write_bytes > 12 * 2**30 or args.files * args.write_batches > 200_000:
                p.error("file workload exceeds 12 GiB or 200,000 files")
            if shutil.disk_usage(args.work_dir).free < write_bytes + 2 * 2**30:
                p.error("not enough free space for this file workload and 2 GiB margin")
        if args.out.exists():
            p.error("--out already exists; choose a new filename")
        doc = run(args)
        with args.out.open("x") as file:
            json.dump(doc, file, indent=2, allow_nan=False)
            file.write("\n")
        print(args.out)
    else:
        try:
            a, b = [json.loads(f.read_text()) for f in (args.before, args.after)]
            if a.get("schema") != VERSION or b.get("schema") != VERSION:
                raise ValueError("unsupported result schema")
            compare(a, b)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            p.error(str(exc))


if __name__ == "__main__":
    main()
