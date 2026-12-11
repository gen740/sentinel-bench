import datetime as dt, itertools, json, os, pathlib, statistics, subprocess as S, sys, time
d=pathlib.Path.cwd()
lima='/private/tmp/vz-bench.oWoMxI/upstream-lima/bin/limactl'
rg='/nix/store/gaq30i78mjd4ib5cm7y423h101p500v1-ripgrep-15.2.0/bin/rg'
root=os.environ['GUEST_BENCH_ROOT']
guest=[lima,'shell','--workdir','/','sentinel-vz','--','python3',root+'/measure_search.py']
args={
    'mac': [sys.executable, 'measure_search.py', str(d/'fixture/git-2.49.0'), rg],
    'guest_local': guest+[root+'/git-2.49.0',root+'/rg'],
    'guest_shared': guest+['/mnt/bench-fixture/git-2.49.0',root+'/rg'],
}
def disk():
    out=S.check_output(['/usr/sbin/iostat','-Id','disk0'],text=True)
    _,xfers,mb=out.strip().splitlines()[-1].split()
    return float(mb),int(xfers)
def utc():
    return dt.datetime.now(dt.UTC).isoformat()
def run(k,loops,verify=False):
    return json.loads(S.check_output(args[k]+[str(loops)]+(['--verify'] if verify else []),text=True))
checks={k:run(k,1,True) for k in args}
print('Verification',json.dumps(checks),flush=True)
if len({(x['files'],x['matches'],x['input_bytes'],x['hash'],x['rg'].split()[1]) for x in checks.values()})!=1:
    raise RuntimeError('Cross-platform contents/output/version mismatch')
for k in args: run(k,3)
N=20
rows=[]
outpath=d/'comparison.json'
def save():
    outpath.write_text(json.dumps({'verification':checks,'samples':rows},indent=2)+'\n')
for trial,order in enumerate(itertools.permutations(args),1):
    for k in order:
        start_at=utc()
        d0=disk()
        t=time.perf_counter()
        v=run(k,N)
        host=time.perf_counter()-t
        d1=disk()
        time.sleep(.5)
        d2=disk()
        row={'trial':trial,'condition':k,'start_utc':start_at,**v,'host_seconds':host,
             'disk_mb':round(d1[0]-d0[0],2),'disk_transfers':d1[1]-d0[1],
             'tail_disk_mb':round(d2[0]-d1[0],2),'tail_disk_transfers':d2[1]-d1[1]}
        rows.append(row);save()
        print(json.dumps(row),flush=True)
        time.sleep(.5)
base=statistics.median(r['host_seconds'] for r in rows if r['condition']=='mac')
time.sleep(.5)
for j in range(3):
    d0=disk();time.sleep(base);d1=disk();time.sleep(.5);d2=disk()
    row={'trial':j+1,'condition':'idle','idle_seconds':base,'disk_mb':round(d1[0]-d0[0],2),
         'disk_transfers':d1[1]-d0[1],'tail_disk_mb':round(d2[0]-d1[0],2),
         'tail_disk_transfers':d2[1]-d1[1]}
    rows.append(row);save()
    print(json.dumps(row),flush=True)
for k in args:
    subset=[r for r in rows if r['condition']==k]
    data={p:statistics.median(r[p] for r in subset) for p in ('seconds','host_seconds','disk_mb','disk_transfers','tail_disk_mb')}
    data['disk_with_tail_mb']=statistics.median(r['disk_mb']+r['tail_disk_mb'] for r in subset)
    data['search_minmax_s']=[min(r['seconds'] for r in subset),max(r['seconds'] for r in subset)]
    print('SUMMARY',k,json.dumps(data),flush=True)
