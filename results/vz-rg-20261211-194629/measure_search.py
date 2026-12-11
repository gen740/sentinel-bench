import argparse, hashlib, json, os, subprocess, time
p = argparse.ArgumentParser()
p.add_argument("root")
p.add_argument("rg")
p.add_argument("loops", type=int)
p.add_argument("--verify", action="store_true")
a = p.parse_args()
os.chdir(a.root)
cmd = [a.rg, "--no-config", "--no-ignore", "--hidden", "-j", "4", "--color", "never",
       "--with-filename", "--line-number", "--no-heading", "-F", "-e", "die(", "-e", "BUG(", "."]
if a.verify:
    paths = subprocess.check_output([a.rg, "--no-config", "--no-ignore", "--hidden", "--files"])
    matches = subprocess.check_output(cmd)
    print(json.dumps({"files": len(paths.splitlines()), "matches": len(matches.splitlines()),
          "input_bytes": sum(os.stat(os.fsdecode(path)).st_size for path in paths.splitlines()),
          "hash": hashlib.sha256(b"\n".join(sorted(matches.splitlines()))).hexdigest(),
          "rg": subprocess.check_output([a.rg, "--version"], text=True).splitlines()[0]}))
else:
    start = time.perf_counter()
    for _ in range(a.loops):
        subprocess.run(cmd, stdout=subprocess.DEVNULL, check=True)
    print(json.dumps({"seconds":time.perf_counter()-start, "loops":a.loops}))
