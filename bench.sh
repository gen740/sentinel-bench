#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
root="$PWD"
pin=e21fec321d73511849707a7585e4ea155ee4bf40
nixpkgs="github:nixos/nixpkgs/$pin"
nix=/nix/var/nix/profiles/default/bin/nix
if [[ ! -x "$nix" ]]; then nix="$(command -v nix)"; fi
nix=( "$nix" --extra-experimental-features 'nix-command flakes' )
export PYTHONDONTWRITEBYTECODE=1
mode="${1:-run}"
if [[ $# -gt 1 || ( "$mode" != run && "$mode" != --check && "$mode" != --quick && "$mode" != --vim ) ]]; then
    echo "Usage: ./bench.sh [--check | --quick | --vim]" >&2; exit 2
fi
echo "=== Nix inputs (not included in timing) ==="
py_root="$("${nix[@]}" build --no-link --print-out-paths "$nixpkgs#python3")"
py="$py_root/bin/python3"
vim_src="$("${nix[@]}" build --no-link --print-out-paths "$nixpkgs#vim.src")"
if [[ "$mode" != --vim ]]; then
    git_src="$("${nix[@]}" build --no-link --print-out-paths "$nixpkgs#git.src")"
    python_src="$("${nix[@]}" build --no-link --print-out-paths "$nixpkgs#python3.src")"
fi
compile_case() {
    local pkg="$1" src="$2"
    shift 2
    local dev_pkg="$pkg"
    if [[ "$pkg" == cpython ]]; then dev_pkg=python3; fi
    "${nix[@]}" develop --no-write-lock-file "$nixpkgs#$dev_pkg" --command \
      "$py" -u "$root/src/compile_bench.py" "$pkg" --source "$src" "$@"
}
if [[ "$mode" == --check ]]; then
    "$py" -m unittest discover -s src -q
    "$py" src/bench.py check --disk disk0
    compile_case vim "$vim_src" --check
    compile_case git "$git_src" --check
    compile_case cpython "$python_src" --check
    echo "Ready. For the full benchmark, close Codex and run ./bench.sh."
    exit 0
fi
health="$("$py" src/bench.py check --disk disk0)"
profile="$(printf '%s\n' "$health" | "$py" -c 'import json,sys; d=json.load(sys.stdin); print("after" if d["agent_processes"] else "before" if d["agent_status"]=="not running / no matching process" else "unknown")')"
if [[ "$profile" == unknown ]]; then
    echo "Could not determine SentinelOne state. Check access and try again." >&2
    printf '%s\n' "$health" >&2
    exit 1
fi
if ! printf '%s\n' "$health" | "$py" -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d["device"] else 1)'; then
    echo "disk0 counter not readable; refusing to label an incomplete run as official." >&2
    exit 1
fi
prefix="$profile"
case "$mode" in
    --quick) prefix="quick-$profile" ;;
    --vim) prefix="vim-$profile" ;;
esac
mkdir -p results
run_dir="$(mktemp -d "$root/results/${prefix}-$(date +%Y%m%d-%H%M%S)-XXXXXX")"
exec > >(tee "$run_dir/run.log") 2>&1
trap 'code=$?; if [ "$code" -ne 0 ]; then echo "Stopped (exit $code); partial logs: $run_dir"; fi' EXIT
printf '%s\n' "$health" > "$run_dir/preflight.json"
echo "Mode: $profile  |  Results: $run_dir"
"$py" --version
if [[ "$mode" == --vim ]]; then
    compile_case vim "$vim_src" --vim-only --out "$run_dir/vim.json" --runs 3 --jobs 4
    "$py" src/suite_summary.py "$run_dir" | tee "$run_dir/summary.txt"
    touch "$run_dir/summary.complete"
    printf '\n集計: %s\nHTML: %s\n' "$run_dir/summary.txt" "$run_dir/summary.html"
    exit 0
fi
step=0
stage() {
    local name="$1" i bar=""
    if [[ "$step" -gt 0 ]]; then
        for i in 3 2 1; do printf '%s\n' "$i"; sleep 1; done
    fi
    step=$((step + 1))
    for ((i=1; i<=9; i++)); do
        if ((i<=step)); then bar="$bar#"; else bar="$bar."; fi
    done
    printf '\n[%s] %d/9  %s\n' "$bar" "$step" "$name"
}
run() {
    local name="$1"
    shift
    stage "$name"
    if [[ "$mode" == --quick ]]; then set -- "$@" --runs 1; fi
    "$py" -u src/bench.py run --label "$profile-$name" --out "$run_dir/$name.json" --disk disk0 "$@"
}
run small --write-batches 5 --read-batches 18 --stat-batches 130
run fsync --runs 3 --files 1024 --file-kib 4 --fsync --spawns 900 --idle-seconds 10 --write-batches 20 --read-batches 65 --stat-batches 500
run bulk --runs 3 --files 16 --file-kib 1024 --spawns 900 --write-batches 768 --read-batches 850 --stat-batches 40000
run long --runs 2 --idle-seconds 30 --settle 3 --files 16384 --file-kib 32 --fsync --spawns 16000 --jobs 8 --read-batches 4 --stat-batches 40
run python --only processes --spawn-kind python --spawns 1200 --jobs 8 --runs 2 --idle-seconds 5 --settle 3
run python-io --only processes --spawn-kind python-io --spawns 1200 --jobs 8 --runs 2 --idle-seconds 5 --settle 3
compile_runs=3
if [[ "$mode" == --quick ]]; then compile_runs=1; fi
stage "Vim: clean build × $compile_runs"
compile_case vim "$vim_src" --out "$run_dir/vim.json" --runs "$compile_runs"
stage "Git: clean build × $compile_runs"
compile_case git "$git_src" --out "$run_dir/git.json" --runs "$compile_runs"
stage "CPython: clean build × $compile_runs"
compile_case cpython "$python_src" --out "$run_dir/cpython.json" --runs "$compile_runs"
"$py" src/suite_summary.py "$run_dir" | tee "$run_dir/summary.txt"
touch "$run_dir/summary.complete"
printf '\n[#########] 完了\n集計: %s\nHTML: %s\n' "$run_dir/summary.txt" "$run_dir/summary.html"
