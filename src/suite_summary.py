"""Uniform per-case tables for one run and matched before/after runs."""
from html import escape
import io
import json
from pathlib import Path
import statistics
import sys
from contextlib import redirect_stdout
import unicodedata
from bench import CASES

ARTIFACTS = ("small", "fsync", "bulk", "long", "python", "python-io")
COMPILES = ("vim", "git", "cpython")
ALL = ARTIFACTS + COMPILES

CASE_LABEL = dict(idle="idle", file_write="write", file_read_warm="read (warm)",
                  file_stat="stat", file_remove="remove", spawn_serial="serial",
                  spawn_parallel="parallel")

def read(folder, name):
    return json.loads((folder / f"{name}.json").read_text())


def nested(row, phase, bucket, field):
    part = row.get(phase) or {}
    return (part.get(bucket) or {}).get(field) if bucket else part.get(field)


def collect(rows, lookup, op=statistics.mean):
    values = [lookup(r) for r in rows]
    return op(values) if values and all(v is not None for v in values) else None


def scale(value, divisor):
    return None if value is None else value / divisor


def values(rows, phase):
    active = phase == "immediate"
    peak = lambda key: collect(rows, lambda r: r.get(key), max)
    sample = lambda bucket, field: collect(rows, lambda r: nested(r, phase, bucket, field))
    return (
        collect(rows, lambda r: r["seconds"] if active else r["tail_seconds"]),
        sample(None, "host_cpu_seconds"),
        collect(rows, lambda r: r.get("workload_cpu_seconds")) if active else None,
        scale(sample("sentineld", "cpu_ns"), 10**9),
        sample("device", "mb"),
        sample("device", "transfers"),
        scale(sample("sentineld", "read_bytes"), 2**20),
        scale(sample("sentineld", "write_bytes"), 2**20),
        scale(peak("peak_tree_rss_kib"), 1024) if active else None,
        scale(peak("peak_sentineld_footprint_bytes"), 2**20) if active else None,
    )


HEAD = ("実経過 s", "Mac CPU s", "負荷 CPU s", "sentineld CPU s", "disk0 MB",
        "disk0 転送回数", "sentineld 読込 MiB", "sentineld 書込 MiB",
        "負荷 最大RSS MiB", "sentineld 最大footprint MiB")
AGENT = {3, 6, 7, 9}


def rendered(rows, phase, before):
    result = []
    for i, v in enumerate(values(rows, phase)):
        if phase == "tail" and i in (2, 8, 9):
            result.append("対象外")
        elif v is not None:
            result.append(f"{v:.2f}" if i == 5 else f"{v:.3f}")
        elif i in AGENT and before and all(
                (r.get(phase) or {}).get("agent_status") == "not running / no matching process"
                for r in rows):
            result.append("未導入")
        else:
            result.append("取得不可")
    return result


NARROW_HEAD = ("経過 s", "Mac CPU s", "負荷 CPU s", "S1 CPU s", "disk0 MB",
               "disk0 転送", "S1 読 MiB", "S1 書 MiB", "負荷 RSS MiB", "S1 footprint MiB")


def table(headers, data):
    if not data:
        return
    n = len(headers) - len(HEAD)
    for name, metrics in (("時間・CPU", (0, 1, 2, 3)), ("ディスク I/O", (4, 5, 6, 7)),
                          ("ピークメモリ", (8, 9))):
        if all(row[n+i] == "対象外" for row in data for i in metrics):
            continue
        print(f"\n#### {name}\n")
        indices = (*range(n), *(n+i for i in metrics))
        labels = (*headers[:n], *NARROW_HEAD)
        print("| " + " | ".join(labels[i] for i in indices) + " |")
        print("| " + " | ".join(["---"] * len(indices)) + " |")
        for row in data:
            print("| " + " | ".join(str(row[i]) for i in indices) + " |")


def publish(text, folder):
    """Print compact aligned terminal tables and write a self-contained HTML report."""
    html = []
    current = []
    width = lambda word: sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in word)

    def flush():
        if not current:
            return
        head, *rows = current
        widths = [max(map(width, col)) for col in zip(*current)]
        for n, row in enumerate(current):
            print("  ".join((v + " "*(w-width(v)) if j<2 else " "*(w-width(v)) + v)
                            for j, (v,w) in enumerate(zip(row,widths))).rstrip())
            if n == 0:
                print("  ".join("-"*w for w in widths))
        html.append('<div class="scroll" tabindex="0"><table><thead><tr>' +
                    "".join(f'<th scope="col">{escape(v)}</th>' for v in head) +
                    "</tr></thead><tbody>")
        for row in rows:
            html.append("<tr>" + "".join(
                f'<td class="missing">{escape(v)}</td>'
                if v in ("未導入", "取得不可", "対象外", "比較なし") else
                f'<td>{escape(v)}</td>' for v in row) + "</tr>")
        html.append("</tbody></table></div>")
        current.clear()

    for line in text.splitlines():
        if line.startswith("| "):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if not all(c == "---" for c in cells):
                current.append(cells)
            continue
        flush()
        print(line.lstrip("# ") if line.startswith("#") else line)
        if line.startswith("#"):
            title = line.lstrip("# ")
            level = min(4, len(line) - len(line.lstrip("#")))
            html.append(f"<h{level}>{escape(title)}</h{level}>")
        elif line:
            html.append(f"<p>{escape(line)}</p>")
    flush()
    page = """<!doctype html>
<html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>SentinelOne benchmark</title>
<style>
:root{color-scheme:light dark}body{font:15px/1.55 system-ui,sans-serif;max-width:1000px;
margin:2rem auto;padding:0 1rem}h2{margin-top:2rem}h3{margin-top:1.8rem}.scroll{overflow:auto}
table{border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums;margin:.35rem 0 1.25rem}
th,td{padding:.35rem .75rem;border:1px solid color-mix(in srgb,CanvasText 20%,Canvas)}
th{background:color-mix(in srgb,CanvasText 8%,Canvas);text-align:left}td:nth-child(n+3){text-align:right}
.missing{opacity:.65}tbody tr:nth-child(even) td{background:color-mix(in srgb,CanvasText 4%,Canvas)}
</style><main><h1>SentinelOne benchmark</h1>
"""
    (folder / "summary.html").write_text(page+"\n".join(html)+"</main>\n", encoding="utf-8")


def iter_cases(docs):
    for suite in ALL:
        rows = docs[suite]["rows"]
        if suite in COMPILES:
            yield (suite, "compile"), rows
            tests = docs[suite].get("test_rows")
            if tests:
                yield (suite, "test"), tests
        else:
            for case in CASES:
                subset = [r for r in rows if r["case"] == case]
                if subset:
                    yield (suite, CASE_LABEL[case]), subset


def show_run(docs, before):
    for phase, title in (("immediate", "処理中（idleは待機区間）"),
                         ("tail", "処理後の待機区間")):
        print(f"\n### {title}\n")
        data = [[suite, case, len(rows), *rendered(rows, phase, before)]
                for (suite, case), rows in iter_cases(docs)
                if phase == "immediate" or all(r.get("tail_seconds") for r in rows)]
        table(("設定", "ケース", "反復", *HEAD), data)


def differences(a, b):
    return [f"{y-x:+.3f}" if x is not None and y is not None else "比較なし"
            for x, y in zip(a, b)]


def compare_runs(a, b):
    mismatch = set()
    for suite in ALL:
        keys = ("source", "cc", "sdk", "jobs", "runs", "measurement_version")
        if suite in COMPILES:
            same = all(a[suite].get(k) == b[suite].get(k) for k in keys)
        else:
            keys = ("system", "release", "machine", "python", "logical_cpu_count", "work_dir", "measurement_version")
            same = (a[suite]["config"] == b[suite]["config"] and
                    all(a[suite]["metadata"].get(k) == b[suite]["metadata"].get(k) for k in keys))
        if not same:
            mismatch.add(suite)
    if mismatch:
        print("\n条件が一致せず比較対象外: " + ", ".join(sorted(mismatch)))
    ma, mb = dict(iter_cases(a)), dict(iter_cases(b))
    for phase, title in (("immediate", "処理中"), ("tail", "処理後")):
        print(f"\n### {title}の差（導入後 − 導入前）\n")
        data = []
        for (suite, case), rows in mb.items():
            old = ma.get((suite, case))
            if suite in mismatch or not old or (phase == "tail" and not all(
                    r.get("tail_seconds") for r in old + rows)):
                continue
            if case == "test" and (
                    a[suite].get("test_config") != b[suite].get("test_config") or
                    [(r.get("executed"), r.get("skipped")) for r in old] !=
                    [(r.get("executed"), r.get("skipped")) for r in rows]):
                print(f"{suite}/test: 実行されたテスト条件が一致せず比較対象外")
                continue
            data.append([suite, case, *differences(values(old, phase), values(rows, phase))])
        table(("設定", "ケース", *HEAD), data)


def report_vim(here, doc):
    print(f"## Vimクリーンビルド: {here.name}")
    print(f"\nmake -j{doc['jobs']}、各試行で新品ソース。ソース展開・待機・Vimテストは計時外。")
    before = here.name.startswith("vim-before-")
    cases = (("configure", doc["configure_rows"]), ("make", doc["rows"]))
    for phase, title in (("immediate", "処理中"), ("tail", "処理後の待機区間")):
        print(f"\n### {title}（反復平均、メモリはサンプル最大）")
        data = [["vim", name, len(rows), *rendered(rows, phase, before)]
                for name, rows in cases]
        table(("設定", "ケース", "反復", *HEAD), data)
    totals = doc["configure_plus_make_seconds"]
    print(f"\nconfigure + make: 平均 {statistics.mean(totals):.3f}s、"
          f"中央値 {statistics.median(totals):.3f}s（待機を含まない試行ごとの和）")


def report(here):
    vim = read(here, "vim")
    if vim.get("mode") == "vim-only":
        report_vim(here, vim)
        return
    now = {name: read(here, name) for name in ALL}
    print("## 集計: " + here.name)
    print("\n時間・CPU・I/Oは反復平均、メモリは全反復のサンプル最大。"
          "Mac CPUは全コア合計の稼働秒（idle除く）。負荷CPUは子プロセス込み。")
    print("disk0はMac全体。S1はsentineldにmacOSが計上した量。"
          "未導入と取得不可は0にせず、差も計算しません。")
    show_run(now, before=here.name.startswith(("before-", "quick-before-")))
    short = [(suite, case) for (suite, case), rows in iter_cases(now)
             if any(r.get("under_target") for r in rows)]
    if short:
        print("\n0.5秒未満の試行あり（参考値）: " +
              ", ".join(f"{suite}/{case}" for suite, case in short))
    if not here.name.startswith("after-"):
        return
    baselines = [p for p in sorted(here.parent.glob("before-*"))
                 if (p / "summary.complete").is_file() and
                 all((p / f"{name}.json").is_file() for name in ALL)]
    if not baselines:
        print("\n比較対象の正式な導入前ランはありません。")
        return
    before = baselines[-1]
    old = {name: read(before, name) for name in ALL}
    print("\n## 導入前の値: " + before.name)
    show_run(old, before=True)
    compare_runs(old, now)


if __name__ == "__main__":
    here = Path(sys.argv[1]).resolve()
    output = io.StringIO()
    with redirect_stdout(output):
        report(here)
    publish(output.getvalue(), here)
