"""Build a microbenchmark-only, shape-specialized variant from a pinned 1Cat source."""

from pathlib import Path
import hashlib
import re
import subprocess
import sys

source = Path(sys.argv[1]).read_bytes()
if (
    hashlib.sha256(source).hexdigest()
    != "4a877f43396a7521667f0d485d978a2f88a3bc3f02608282b5e1055aacf71139"
):
    raise ValueError("Expected pristine v1.6.1 gdn_verify_sm70.cu")
raw = source.decode()
code = (
    raw[: raw.index("#include")]
    + """
#include <cuda_runtime.h>
#include <cuda_fp16.h>
#include <cstdint>
#include <cmath>
"""
    + raw[
        raw.index("namespace {") : raw.index(
            "template <bool FusedNorm, bool FusedConv = false>"
        )
    ]
)
for variant in ["generic", "heads", "packed"]:
    s = code
    fixes = {}
    if variant != "generic":
        fixes.update(H=8, HV=16, hv_shift=4, gqa_shift=1)
    if variant == "packed":
        fixes.update(
            qkv_stride=6176,
            z_row_stride=6176,
            lda=6176,
            ldb=6176,
            conv_state_len=10,
            conv_w_rs=4,
            conv_w_cs=1,
            conv_st_tok_s=1,
            conv_st_dim_s=10,
            conv_st_seq_s=40960,
            s_idx=1,
            s_state=262144,
            norm_w_f32=0,
        )
    for key, val in fixes.items():
        s = re.sub(r"\bp\." + key + r"\b", "(" + str(val) + ")", s)
    path = Path(variant + ".cu")
    path.write_text(s + Path("harness.cuh").read_text())
    subprocess.run(
        [
            "/usr/local/cuda/bin/nvcc",
            "-std=c++17",
            "-O3",
            "-arch=sm_70",
            "-Xcompiler",
            "-fPIC",
            "--shared",
            "-Xptxas=-v",
            str(path),
            "-o",
            variant + ".so",
        ],
        check=True,
    )
