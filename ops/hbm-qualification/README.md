# V100-S23 HBM qualification

Explicit user authorization: 2026-12-03; user can physically power-cycle the host.
Keep NVIDIA 580.178.04, ECC, SM settings, model weights and production units unchanged.
No boot-time overclock. A failed experiment must end at stock clocks and healthy production.

Reviewed upstream: FBR-ROM/FBR-RAM-Downloader commit
`3cf45c25de06b7cce7c26722f906d30d786ad2ae`. Build only the agent from this snapshot.
Do not run its installer, install sudoers rules, or use a moving upstream branch.

Remote work and private configuration backup:
`/home/ubuntu/hbm-qualification-20261203/`.
The initial backup includes model configuration files that may contain API keys;
keep its archive private and out of Git. Hardware errors and InfoROM page retirement
cannot be undone with Git or a clock restore.

## Commands

The coordinator requires root. Use the existing host `sudo_do.py` helper;
it supplies credentials without putting them into command arguments or logs.

```sh
python3 ~/bin/sudo_do.py 'python3 /home/ubuntu/hbm-qualification-20261203/control.py snapshot'
# Build tools and take baseline measurements before stopping production.
python3 ~/bin/sudo_do.py 'python3 /home/ubuntu/hbm-qualification-20261203/control.py stop'
python3 ~/bin/sudo_do.py 'python3 /home/ubuntu/hbm-qualification-20261203/control.py arm'
# The arm action schedules host-side recovery after 15 minutes.
# Apply is restricted to known cards, ECC on, services stopped and GPU idle.
python3 ~/bin/sudo_do.py 'python3 /home/ubuntu/hbm-qualification-20261203/control.py apply 0000:02:00.0 67'
# Repeat only after checking full-allocation memory patterns, ECC/page counters
# and Xid deltas. PLL lock and measured clock alone are not qualification.
python3 ~/bin/sudo_do.py 'python3 /home/ubuntu/hbm-qualification-20261203/control.py recover'
```

`recover` stops test/inference work, restores and verifies stock clocks, then starts
only services which were initially active. If clock restore fails it does not load
the model. The systemd timer cannot recover a dead kernel or GPU register bus;
use physical power-off/on in that case. Never repeat MMIO writes into a hung bus.

During a trial use `start_backend`, keeping the normal client ingress stopped.
`stress.py` monitors ECC/page counters and new kernel Xid events while testing.
`guarded_bench.py PHASE` applies the same monitoring to inference; append `mixed`
for the identical-input ~34K cold-context coding workload. A benchmark failure
creates `ABORTED`, attempts stock recovery and blocks subsequent clock increases.
`verify_config` checks archived files without overwriting any concurrent edits.

Qualification: original clocks -> small increment -> original clocks, using serial
direct-backend requests, fresh prefixes, engine counters and deterministic checks.
The CUDA test checks address-dependent patterns across 90% of currently free memory;
its STREAM triad uses 1.5 GiB and separately times only the kernels. Neither test is
an exhaustive proof of long-term stability. Stop on any new ECC/retired page/Xid,
CUDA failure, mismatched memory or incorrect inference answer. Keep stock unless
real serving improvement is repeatable and at least approximately 5%.
