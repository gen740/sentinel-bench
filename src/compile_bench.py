#!/usr/bin/env python3
"""Measure clean native compile runs inside a Nix development shell."""
import argparse
import json
import os
import re
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import threading
import time

from bench import MemorySampler, Sensors, deltas, timestamp


VIM_TESTS = ("test_writefile", "test_filecopy", "test_rename",
             "test_system", "test_job_fails", "test_terminal2")

def nix_tool(name):
    tool = shutil.which(name)
    if not tool or not str(Path(tool).resolve()).startswith("/nix/store/"):
        raise RuntimeError(f"{name} must come from Nix, no system developer tools")
    return tool


def fresh_source(source, tmp):
    if source.is_dir():
        root = tmp / "source"
        shutil.copytree(source, root, symlinks=True)
        for directory, dirs, files in os.walk(root):
            for path in (Path(directory), *(Path(directory) / name for name in files)):
                if not path.is_symlink():
                    path.chmod(path.stat().st_mode | 0o200)
        return root
    root = tmp / "source"
    root.mkdir()
    subprocess.run([shutil.which("tar") or "/usr/bin/tar", "-xf", str(source),
                    "--strip-components", "1", "-C", str(root)], check=True)
    return root


def stream(proc, log):
    for line in proc.stdout:
        print(line, end="", flush=True)
        log.write(line)


def configure_vim(root, cc, log, sensors=None):
    cmd = ["./configure", "--with-features=normal", "--disable-gui",
           "--without-x", "--disable-nls", "--enable-terminal", "--with-tlib=ncurses"]
    env = dict(os.environ, CC=cc)
    # The original suite keeps configure outside the timed make phase.
    if sensors is not None:
        return run_compile(cmd, root, sensors, log, 3, env=env)
    print("+ " + " ".join(cmd), flush=True)
    with subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace") as proc:
        stream(proc, log)
        if proc.wait():
            raise subprocess.CalledProcessError(proc.returncode, cmd)


def vim_build(root, cc, make, jobs):
    return [make, f"-j{jobs}", f"CC={cc}"], root / "src" / "vim"


def prepare(root, target, cc, make, jobs, log):
    if target == "vim":
        configure_vim(root, cc, log)
        return vim_build(root, cc, make, jobs)
    if target == "cpython":
        cmd = ["./configure", "--without-ensurepip"]
        print("+ " + " ".join(cmd), flush=True)
        env = {**os.environ, "CC": cc}
        with subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, errors="replace") as proc:
            stream(proc, log)
            if proc.wait():
                raise subprocess.CalledProcessError(proc.returncode, cmd)
        return ([make, f"-j{jobs}"], root / "python")
    release = subprocess.check_output(["/usr/bin/uname", "-r"], text=True).strip()
    opts = ["NO_GETTEXT=YesPlease", "NO_TCLTK=YesPlease", "NO_APPLE_COMMON_CRYPTO=YesPlease",
            "NO_PERL=YesPlease", "NO_PYTHON=YesPlease", "NO_RUST=YesPlease",
            "NO_CURL=YesPlease", "USE_HOMEBREW_LIBICONV=", f"uname_R={release}"]
    return ([make, f"-j{jobs}", f"CC={cc}", *opts, "git"], root / "git")


def run_compile(cmd, cwd, sensors, log, tail_seconds, env=None):
    print("+ " + " ".join(cmd), flush=True)
    before = sensors.snapshot()
    started_at = timestamp()
    tick = time.perf_counter()
    with subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace") as p:
        logger = threading.Thread(target=stream, args=(p, log))
        logger.start()
        try:
            with MemorySampler(sensors, p.pid, before) as sampler:
                _, status, usage = os.wait4(p.pid, 0)
                p.returncode = os.waitstatus_to_exitcode(status)
                seconds = time.perf_counter() - tick
                ended_at = timestamp()
        finally:
            if p.returncode is None:
                p.terminate()
            logger.join()
            p.stdout.close()
        if p.returncode:
            raise subprocess.CalledProcessError(p.returncode, cmd)
    after = sensors.snapshot(after=True)
    time.sleep(tail_seconds)
    tail = sensors.snapshot(after=True)
    immediate = deltas(before, after)
    return dict(started_at=started_at, ended_at=ended_at, seconds=seconds,
                workload_cpu_seconds=usage.ru_utime + usage.ru_stime,
                immediate=immediate, tail=deltas(after, tail),
                tail_seconds=tail_seconds, **sampler.fields(immediate, before))


def vim_tests(root, make, sensors, log):
    testdir = root / "src" / "testdir"
    targets = [name + ".res" for name in VIM_TESTS]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("TEST_") and k not in ("MAKEFLAGS", "MFLAGS")}
    env.update(LC_ALL="C", TERM="xterm")
    command = [make, "-j1", "REDIR_TEST_TO_NULL=", *targets]
    row = run_compile(command, testdir, sensors, log, 3, env=env)
    messages = (testdir / "messages").read_text(errors="replace")
    counts = [int(n) for n in re.findall(r"Executed (\d+) tests?", messages)]
    skipped = [line for line in messages.splitlines() if line.startswith("SKIPPED ")]
    missing = [name for name in targets if not (testdir / name).is_file()]
    print(messages, end="", flush=True)
    log.write(messages)
    if missing or len(counts) != len(targets) or not all(counts):
        raise RuntimeError(f"Vim tests not all executed successfully: missing markers {missing}, counts {counts}")
    return dict(row, executed=counts, skipped=skipped)


def summarize(rows):
    elapsed = [r["seconds"] for r in rows]
    peak = [r["peak_tree_rss_kib"] for r in rows if r["peak_tree_rss_kib"] is not None]
    def mean_io(fn):
        vals = [fn(r) for r in rows]
        return statistics.mean(vals) if vals and all(v is not None for v in vals) else None
    def total(r, group, key):
        x, y = r["immediate"].get(group), r["tail"].get(group)
        return x[key] + y[key] if x is not None and y is not None else None
    return dict(mean_seconds=statistics.mean(elapsed), median_seconds=statistics.median(elapsed),
                max_sampled_tree_rss_mib=max(peak)/1024 if peak else None,
                mean_device_mb=mean_io(lambda r: total(r,"device","mb")),
                mean_device_transfers=mean_io(lambda r: total(r,"device","transfers")),
                mean_sentineld_read_bytes=mean_io(lambda r: total(r,"sentineld","read_bytes")),
                mean_sentineld_write_bytes=mean_io(lambda r: total(r,"sentineld","write_bytes")))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("target", choices=("vim", "git", "cpython"))
    p.add_argument("--out", type=Path)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--jobs", type=int, default=8)
    p.add_argument("--disk", default="disk0")
    p.add_argument("--check", action="store_true", help="only compile a tiny fixture, no benchmark")
    p.add_argument("--vim-only", action="store_true",
                   help="measure Vim configure separately and skip the test suite")
    a = p.parse_args()
    if a.vim_only and (a.target != "vim" or a.check):
        p.error("--vim-only requires a Vim benchmark, not --check")
    os.environ["PATH"] = ":".join(entry for entry in os.environ["PATH"].split(":")
                                  if entry.startswith("/nix/store/"))
    cc, make = nix_tool("clang"), nix_tool("make")
    sdk = os.environ.get("SDKROOT", "")
    if not sdk.startswith("/nix/store/") or not Path(sdk).is_dir():
        p.error("SDKROOT must point at the Nix macOS SDK")
    source = a.source
    if not str(source).startswith("/nix/store/") or not source.exists():
        p.error("Nix source is unavailable")
    if a.check:
        with tempfile.TemporaryDirectory(prefix="nix-cc-check-") as td:
            result = Path(td)/"main"
            subprocess.run([cc, "-x", "c", "-", "-o", str(result)], input="int main(void){return 0;}\n",
                           text=True, check=True)
            subprocess.run([str(result)], check=True)
        with tempfile.TemporaryDirectory(prefix="nix-object-check-") as td:
            root = fresh_source(source, Path(td))
            with (Path(td) / "check.log").open("w") as log:
                cmd, _ = prepare(root, a.target, cc, make, 1, log)
                if a.target == "vim":
                    (root / "src" / "objects").mkdir(exist_ok=True)
                    check = [make, "-C", "src", "-j1", f"CC={cc}", "objects/main.o"]
                elif a.target == "git":
                    check = cmd[:-1] + ["git.o"]
                else:
                    check = [make, "-j1", "Programs/python.o"]
                print("+ " + " ".join(check), flush=True)
                with subprocess.Popen(check, cwd=root, stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True, errors="replace") as child:
                    stream(child, log)
                    if child.wait():
                        raise subprocess.CalledProcessError(child.returncode, check)
        print(f"{a.target}: Nix compiler, SDK and first build object OK: {source}")
        return
    if not a.out or a.out.exists() or not (1 <= a.runs <= 10 and 1 <= a.jobs <= 32):
        p.error("need a new --out path; runs=1..10, jobs=1..32")
    out = a.out.resolve()
    logdir = out.with_suffix(".logs")
    logdir.mkdir()
    sensors = Sensors(a.disk)
    rows, test_rows, configure_rows = [], [], []
    started_at = timestamp()
    for n in range(1, a.runs + 1):
        print(f"\n=== {a.target}: clean build {n}/{a.runs} (-j{a.jobs}) ===", flush=True)
        with tempfile.TemporaryDirectory(prefix=".compile-", dir=out.parent) as d:
            root = fresh_source(source, Path(d))
            with (logdir / f"{n}.log").open("x") as log:
                if a.vim_only:
                    with (logdir / f"{n}.configure.log").open("x") as config_log:
                        config_row = configure_vim(root, cc, config_log, sensors)
                    config_row["trial"] = n
                    configure_rows.append(config_row)
                    print(f"*** vim configure trial {n}: {config_row['seconds']:.3f}s", flush=True)
                    cmd, binary = vim_build(root, cc, make, a.jobs)
                else:
                    cmd, binary = prepare(root, a.target, cc, make, a.jobs, log)
                row = run_compile(cmd, root, sensors, log, 3)
                row["trial"] = n
                if a.target == "cpython" and not binary.is_file():
                    binary = binary.with_suffix(".exe")  # case-insensitive APFS
                vers = subprocess.run([str(binary), "--version"], cwd=root, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, check=True)
                row["built_version"] = vers.stdout.splitlines()[0]
                rows.append(row)
                print(f"*** {a.target} trial {n}: {row['seconds']:.3f}s; "
                      f"sampled peak RSS {row['peak_tree_rss_kib']} KiB", flush=True)
            if a.target == "vim" and not a.vim_only:
                print(f"\n=== vim: selected tests {n}/{a.runs} ===", flush=True)
                with (logdir / f"{n}.test.log").open("x") as log:
                    test_row = vim_tests(root, make, sensors, log)
                test_row["trial"] = n
                test_rows.append(test_row)
                print(f"*** vim test trial {n}: {test_row['seconds']:.3f}s; "
                      f"{sum(test_row['executed']) - len(test_row['skipped'])} passed, "
                      f"{len(test_row['skipped'])} skipped", flush=True)
    doc = dict(measurement_version=4 if a.target == "vim" else 2, target=a.target, source=str(source), jobs=a.jobs, runs=a.runs,
               cc=cc, sdk=sdk, started_at=started_at, ended_at=timestamp(), rows=rows,
               summary=summarize(rows))
    if a.vim_only:
        doc["mode"] = "vim-only"
        doc["measurement_version"] = 5
        doc["configure_rows"] = configure_rows
        doc["configure_summary"] = summarize(configure_rows)
        totals = [config["seconds"] + build["seconds"]
                  for config, build in zip(configure_rows, rows, strict=True)]
        doc["configure_plus_make_seconds"] = totals
    if test_rows:
        doc["test_config"] = dict(files=list(VIM_TESTS), selection="all functions in each upstream test file", jobs=1)
        doc["test_rows"] = test_rows
    with out.open("x") as f:
        json.dump(doc, f, indent=2, allow_nan=False)
        f.write("\n")
    print(f"{a.target} summary: {json.dumps(doc['summary'])}", flush=True)


if __name__ == "__main__":
    main()
