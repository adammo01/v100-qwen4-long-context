# Hybrid KV monitoring correction — 2026-12-13

Deployed agent.py to /home/ubuntu/v100-monitor/agent.py and the tracked dashboard index.html. Only monitor service restarted; inference PID and settings unchanged.

Root cause: monitor multiplied cache_config_info global num_gpu_blocks=397 by block_size=1024, reporting 406528 tokens. Engine's mixed cache layout has seven groups with different block sizes and sliding window requirements; its own startup capacity calculation reports 768052, not this naive product.

Historical evidence: ops/qwen4-long-context/NATIVE-VISION.md recorded 844796; ops/upgrade-1cat-161/README.md recorded MTP4 862602 versus DFlash 768052. The old dashboard screenshot showed 874.5K using its historical calculation. None is a fixed 847K runtime allocation. Admission budget remains 589824; single-request context remains 524288.

New capacity source: active vLLM API process stdout regular-file path via /proc, read bounded startup prefix (2MiB), tied to current API PID marker and file inode. Parsed value cached for process lifetime, missing report retried after 60 seconds. Unknown source remains null; no naive capacity fallback. This deployment's source is /home/ubuntu/upgrade-1cat-20261210/candidate-engine.log, active API PID131550. Journal-only, rotated-away, or startup beyond the bounded prefix can yield unknown; do not silently use stale capacity.

Occupancy stays the engine-reported physical block percentage. kv_tok is null because multiplying this percentage by an equivalent context capacity does not produce actual resident logical tokens. Dashboard now labels occupancy percentage / equivalent total tokens, and explains this is not arbitrary concurrency admission capacity. Existing prefill estimate retains its prior physical scale separately and is explicitly labeled as an estimate. No inference policy changed.

Two tests passed: correct session-bound log parsing excluding old report and wrong PID; proper meter capacity, null used-token count, no wrong fallback when report unavailable. JS syntax check passed. Three live frames after deployment returned kv_cap=768052, kind=hybrid_equivalent, source=active_engine_startup_log, ctx=524288 and kv_tok=null; inference health200. No browser visual inspection performed.

Rollback backup: /home/ubuntu/v100-monitor/backup-kv-20261213-010227/agent.py and index.html. Restore both and restart only systemctl --user restart v100-monitor.service. Before replacement, SHA256 guards verified unchanged production files. before/, patch.py and generated scripts.js are local investigation files, not committed.
