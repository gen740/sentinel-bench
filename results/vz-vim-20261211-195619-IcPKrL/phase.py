import datetime, json, os, pathlib, platform, resource, shutil, subprocess, sys, time
phase, working, archive = sys.argv[1:]
root=pathlib.Path(working)
environment=os.environ.copy()
env=os.environ.copy()
cc=shutil.which('clang')
make=shutil.which('make')
if not cc or not make: raise RuntimeError('clang/make unavailable')
if platform.system()=='Darwin' and not all(p.startswith('/nix/') for p in (cc,make)):
    raise RuntimeError('Refusing host compiler/make outside Nix')
env.update(CC=cc, CFLAGS='-O2', LC_ALL='C')
if phase=='metadata':
    for cmd in (['uname','-smr'],[cc,'--version'],[make,'--version']):
        subprocess.run(cmd, check=True, env=env)
    print('SDKROOT='+env.get('SDKROOT',''))
    sys.exit(0)
if phase=='verify':
    out=subprocess.check_output([root/'src/vim','--version'],text=True)
    print(out)
    assert '9.2' in out and '+terminal' in out and '1-1252' in out
    sys.exit(0)
if phase=='extract':
    root.mkdir(parents=True)
    cmd=['tar','-xf',archive,'-C',str(root)]
elif phase=='configure':
    cmd=['./configure','--with-features=normal','--disable-gui','--without-x','--disable-nls','--enable-terminal','--with-tlib=ncurses']
elif phase=='make':
    cmd=[make,'-j4',f'CC={cc}']
else: raise ValueError(phase)
start_at=datetime.datetime.now(datetime.timezone.utc).isoformat()
t=time.perf_counter()
p=subprocess.run(cmd,cwd=root,env=env)
secs=time.perf_counter()-t
r=resource.getrusage(resource.RUSAGE_CHILDREN)
print('BENCH_PHASE_JSON='+json.dumps({'condition_started_at_utc':start_at,'seconds':secs,'child_cpu_seconds':r.ru_utime+r.ru_stime,'exit_code':p.returncode}),flush=True)
sys.exit(p.returncode)
