# Offline V100 driver build, 2026-12-13

Pinned GitHub nvdriver/nvdriver revision c1121e078279c175d18726fef2dbaa60e727ce1a. Shallow fetch, detached checkout and git fsck --no-reflogs --no-progress --full passed. Kernel 6.8.0-155-generic, Rust 1.100.0, installed NVIDIA ABI 580.178.04. This directory is independent of the existing source checkout. No install, load or hardware tests were performed.

Reproduce from /home/ubuntu/nvdriver-lab-20261213 using the existing checkout and toolchain.

    bash run-build.sh
    bash run-checks.sh
    bash run-core.sh
    nice -n 17 ionice -c3 taskset -c 24-27 python3 verify.py

The build scripts use isolated HOME and TMPDIR, at most four CPUs, low CPU priority and idle disk scheduling. The offline module checks write generated reports in src/reports. Output files are under src/kernel-open/. Static CRC verification reads compact Linux __versions records, including trailing zero padding, directly against kernel and project Module.symvers. The local kmod dump command does not parse this compact layout. verify.py assumes that layout on this host.

- Six unsigned modules built. Matching kernel vermagic and 915 import CRC records with no mismatches. See build.log and static-crcs.json.
- Upstream module code-generation checks passed 19/19. Largest individual conservative stack frame 1016 bytes for a 1024-byte bound. This says nothing about the total call stack.
- Exact stock 580 UVM CRCs 76/76 and modeset CRCs 1/1. The additional strict-modeset.json also uses the installed NVIDIA DKMS Module.symvers.
- checks-final.log records 85 targeted CPU-only Rust tests, 14 module gate tests and 23 symbol-conformance tests, all passed. core.log covers the broader nv-rs-core suite, including those 85 tests, with 2607 passed, 158 ignored and 0 failed.
- No vmlinux BTF generation. Review warnings for ignored PCI return values, missing prototypes, rustc feature flags and jobserver, and the GCC name difference (same GCC version) in build.log. No conclusion about driver load, firmware initialization, runtime fault recovery, power, ECC, or inference performance follows from these tests.
