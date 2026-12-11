#!/bin/sh
set -eu
cd /private/tmp/vz-bench.oWoMxI
L=/private/tmp/vz-bench.oWoMxI/upstream-lima/bin/limactl
P=/nix/store/3j0hvszcqcb2vwm5dz0xxfb06cx49k86-python3-3.14.10/bin/python3
export LIMA_HOME="$PWD/lima" XDG_CACHE_HOME="$PWD/cache"
g() { "$L" shell --workdir / sentinel-vz -- "$@"; }
guesthome=$(g printenv HOME)
case "$guesthome" in /home/*) ;; *) printf 'Unexpected guest HOME: %s\n' "$guesthome"; exit 2;; esac
root="$guesthome/vz-search-fixture"
g mkdir -p "$root"
g sh -c 'tar -xzf - -C "$1"' sh "$root" < git-v2.49.0.tar.gz
g sh -c 'cat > "$1/rg"; chmod u+x "$1/rg"' sh "$root" < guesttools/ripgrep-15.2.0-aarch64-unknown-linux-gnu/rg
g sh -c 'cat > "$1/measure_search.py"' sh "$root" < measure_search.py
"$L" list --json
g uname -smr
g findmnt -n -T "$root/git-2.49.0" -o TARGET,SOURCE,FSTYPE
g findmnt -n -T /mnt/bench-fixture/git-2.49.0 -o TARGET,SOURCE,FSTYPE
echo 'SentinelOne process before:'
/usr/bin/pgrep -x sentineld
export GUEST_BENCH_ROOT="$root"
"$P" -B drive.py
echo 'SentinelOne process after:'
/usr/bin/pgrep -x sentineld
