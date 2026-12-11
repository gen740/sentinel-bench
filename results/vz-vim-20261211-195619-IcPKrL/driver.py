import argparse, collections, datetime as dt, json, os, pathlib, statistics, subprocess as S, sys, time
p=argparse.ArgumentParser()
p.add_argument('dest')
p.add_argument('guest_home')
opts=p.parse_args()
D=pathlib.Path('/private/tmp/vz-bench.oWoMxI')
hostroot=D/'vim-mac-working'
control=D/'vim-control'
guestcontrol=opts.guest_home+'/vim-bench-control'
localroot=opts.guest_home+'/vim-local-builds'
guest=[str(D/'upstream-lima/bin/limactl'),'shell','--workdir','/','sentinel-vz','--','python3',guestcontrol+'/phase.py']
host=[sys.executable,'-B',str(control/'phase.py')]
dest=pathlib.Path(opts.dest)
rgcase = {'mac':(host,str(hostroot),str(control/'vim-9.2.1252-rw.tar')),
          'vm_local':(guest,localroot,guestcontrol+'/vim-9.2.1252-rw.tar'),
          'vm_shared':(guest,'/mnt/vim-build',guestcontrol+'/vim-9.2.1252-rw.tar')}
def disk():
    a=S.check_output(['/usr/sbin/iostat','-Id','disk0'],text=True).strip().splitlines()[-1].split()
    return float(a[2]),int(a[1])
def run(k,phase,n):
    base,root,arc=rgcase[k]
    cwd=root+'/build-trial'+str(n)
    cmd=base+[phase,cwd,arc]
    label=f'{k}-{n}-{phase}'
    print('===',label,'===',flush=True)
    if phase=='metadata' or phase=='verify':
        s=S.run(cmd,stdout=S.PIPE,stderr=S.STDOUT,text=True)
        (dest/(label+'.log')).write_text(s.stdout)
        if s.returncode:
            print(s.stdout[-4000:],flush=True);s.check_returncode()
        if phase=='metadata': print(s.stdout,flush=True)
        return
    state=None
    d0=disk()
    t=time.perf_counter()
    with (dest/(label+'.log')).open('w') as log, S.Popen(cmd,stdout=S.PIPE,stderr=S.STDOUT,text=True,errors='replace') as proc:
        lines=collections.deque(maxlen=20)
        for line in proc.stdout:
            log.write(line);lines.append(line)
            if line.startswith('BENCH_PHASE_JSON='):
                state=json.loads(line.partition('=')[2])
        rc=proc.wait()
    host_s=time.perf_counter()-t
    d1=disk()
    time.sleep(.5);d2=disk()
    if rc or state is None:
        print(''.join(lines),flush=True)
        raise RuntimeError(f'{label}: {rc}, phase timing exists={state is not None}')
    state.update(condition=k,phase=phase,trial=n,host_seconds=host_s,
       disk_mb=round(d1[0]-d0[0],2),disk_xfers=d1[1]-d0[1],tail_disk_mb=round(d2[0]-d1[0],2),tail_disk_xfers=d2[1]-d1[1])
    print(json.dumps(state),flush=True)
    return state
rows=[]
for k in rgcase: run(k,'metadata',0)
orders=[['vm_local','mac','vm_shared'],['vm_shared','vm_local','mac'],['mac','vm_shared','vm_local']]
for n,order in enumerate(orders,1):
    for k in order:
        for phase in ['extract','configure','make']:
            rows.append(run(k,phase,n))
            (dest/'runs.json').write_text(json.dumps(rows,indent=2)+'\n')
        run(k,'verify',n)
out={}
for k in rgcase:
    runs=[r for r in rows if r['condition']==k]
    z={}
    for phase in ('extract','configure','make'):
        v=[r for r in runs if r['phase']==phase]
        z[phase]={'seconds':statistics.median(r['seconds'] for r in v),
                  'minmax_seconds':[min(r['seconds'] for r in v),max(r['seconds'] for r in v)],
                  'disk_mb_plus_tail':statistics.median(r['disk_mb']+r['tail_disk_mb'] for r in v)}
    w=[[r for r in runs if r['trial']==i and r['phase'] in ['configure','make']] for i in (1,2,3)]
    z['configure_plus_make']={'seconds':statistics.median(sum(r['seconds'] for r in a) for a in w),
         'host_seconds':statistics.median(sum(r['host_seconds'] for r in a) for a in w),
         'disk_mb_plus_tail':statistics.median(sum(r['disk_mb']+r['tail_disk_mb'] for r in a) for a in w),
         'trials_seconds':[sum(r['seconds'] for r in a) for a in w]}
    out[k]=z
(dest/'summary.json').write_text(json.dumps(out,indent=2)+'\n')
print('SUMMARY',json.dumps(out),flush=True)
