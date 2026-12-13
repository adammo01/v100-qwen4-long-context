# OpenUncensored LoRA download and compatibility test — 2026-12-12

Source: https://huggingface.co/OpenUncensored/Qwen4-35B-A3B-Uncensored-LoRA
Pinned revision: 9ee1c4d4a1857b24a48693361224671d3b54e30c.

Local: D:/AI-Models/Qwen4-OpenUncensored-LoRA-9ee1c4d4
Server: /home/ubuntu/models/Qwen4-OpenUncensored-LoRA-9ee1c4d4
Adapter: 138,149,168 bytes; SHA256 06d3def6a8db4cb0024aa90af66f18c88dd719d203d9471ec7ea7a27cf035156.
All four source files verified against pinned Hub Git blob IDs or LFS SHA256, and SHA256 checked again on server. No production model files changed.

## Tests actually performed

- CPU safetensors scan on server: 156 FP32 factor tensors, all finite; rank 2 / alpha 2, 52 linear target modules and 26 fused expert target parameters.
- Installed 1Cat-vLLM LoRAModel.from_local_checkpoint CPU loader: successfully read all 78 modules. This is a file loader test, not a running-model test. Expected target leaf names supplied explicitly; it does not validate actual model attachment or execution.
- Installed SM70 NVFP4 backend inspection and CPU method probe: ModelOptNvFp4SM70MoEMethod inherits select_gemm_impl from FusedMoEMethodBase, which raises ValueError. The LoRA FusedMoE wrapper invokes this when supports_internal_mk is false. This backend has no moe_kernel assignments and deliberately bypasses generic modular preparation. The probe uses an uninitialized object with moe_kernel=None to isolate that interface; it is NOT a full GPU engine startup test.
- Therefore direct production use is blocked by a backend interface compatibility issue. Merely passing the file loader is insufficient. No engine restart, GPU adapter attachment, generation, refusal A/B, capability evaluation, or performance benchmark was performed.

## Next implementation gate

A separate adaptation is needed for NVFP4 SM70 expert LoRA execution, complete target attachment and numerical validation, including TP2, vision, high thinking, DFlash, long-context admission and throughput regressions. Alternatively merge the stock BF16 model and requantize through a verified NVFP4 pipeline, requiring substantially more temporary storage. Do not silently omit expert edits or merge this stock-derived delta onto Unbound and claim equivalence.

Authors only tested Transformers >=5.26 + PEFT >=0.22. They advise full weights for vLLM/SGLang. Reduced refusal does not establish better coding/tool use or universal absence of refusal.

Production remains unchanged; rollback consists of removing the independent downloaded directory if desired. Existing original model and staged Unbound remain untouched.

Evidence: verified-manifest.json, compatibility-result.json, nvfp4-runtime-probe.json. Reproduction: download.py (Windows), probe.py and probe_runtime.py (server environment). Download script requires requests; probes require the installed production venv and no CUDA allocation.
