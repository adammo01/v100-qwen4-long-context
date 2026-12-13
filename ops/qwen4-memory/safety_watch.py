import json,os,signal,subprocess,time
from pathlib import Path
root=Path(__file__).resolve().parent
while not (root/'experiment.done').exists():
    output=subprocess.check_output(['nvidia-smi','--query-gpu=memory.used,ecc.errors.uncorrected.volatile.total','--format=csv,noheader,nounits'],text=True)
    rows=[[int(v.strip()) for v in l.split(',')] for l in output.splitlines()]
    if any(r[0]>=31500 or r[1]>0 for r in rows):
        killed=[]
        for p in Path('/proc').glob('[0-9]*/cmdline'):
            try:
                a=p.read_bytes().decode(errors='replace').split('\0')
                if any(x.endswith(('/qualify.py','/long_vision.py','/bench_decode.py')) for x in a) and any(str(root)+'/' in x for x in a):
                    os.kill(int(p.parent.name),signal.SIGTERM);killed.append(int(p.parent.name))
            except OSError:pass
        if killed:
            (root/'safety-stop.json').write_text(json.dumps({'gpu_rows':rows,'benchmark_pids':killed,'reason':'GPU used memory reached 31500 MiB or ECC changed; stop isolated test and retain headroom.'}))
            break
    time.sleep(1)
