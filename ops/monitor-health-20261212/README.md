# Monitor health false-alarm fix — 2026-12-12

## Findings

The screenshot showed svc=activating with no API PID, despite GPU activity. At inspection the real API PID was 131550, alive for ~96,900 seconds (~27h), and :8084/health returned HTTP 200.

Old collector defects:
1. svc_pids searched literal vllm-venv/bin/vllm serve, missing the deployed vllm-161-venv executable.
2. svc_state used a 0.6s /v1/models JSON probe and fell back to systemctl is-active ninfer-serve.service. That retired unit actually was activating/auto-restart, failing 209/STDOUT because its old output path no longer existed (restart counter >11,000). Its state said nothing about the active vLLM service.
3. A single /metrics request failure cleared rate history and removed engine identity. Together these paths can produce the shown false service-down banner. We did not capture the screenshot's original timeout or establish why that individual HTTP request failed.

## Changes

- Discover vLLM serve CLI or Python module API process via /proc argv, independent of venv version; ignore shell searches/workers.
- Prefer the fresh metrics frame for service status. On telemetry failure, independently check empty-body HTTP 200 /health (1.5s timeout).
- Never derive current vLLM health from the retired ninfer unit.
- During a metrics gap with a known process, emit identity and metrics_stale only, without stale rates/queue values; distinguish healthy API from degraded (process exists but health fails) and unavailable.
- Preserve counter baseline over missing samples; existing counter-reset detection still clears incompatible lifetimes.
- Show a telemetry warning separately from failed API health; leave missing real-time values blank and retain process identity.

No inference settings or GPU process changed. Retired ninfer unit was inspected but not modified.

## Validation

Four tests pass: version-independent argv PID recognition, empty-body health versus failure and absent process, metrics failure retaining identity without old rates or legacy fallback, rate continuity through missing scrape and correct engine-counter reset.

Real server isolated probe: discovered PID 131550, then forced vllm_scrape to fail. Result had metrics_stale=true and svc=active with a real successful health check; no old rate was emitted. This did not inject failures into production.

After deployment, five live snapshots returned svc=active, pids=[131550], kind=vllm, fresh metrics, sampling cost 109–112 ms. Inference /health remained 200. HTML unique IDs and JavaScript syntax check pass. No browser visual inspection performed.

## Deployment / rollback

Live files: /home/ubuntu/v100-monitor/agent.py and index.html. Only systemctl --user restart v100-monitor.service was run.

Backup: /home/ubuntu/v100-monitor/backup-health-20261212-001148/ (original agent.py, index.html and SQLite backup if present). Restore the two files and restart only v100-monitor.service to roll back. Before deployment, SHA256 guards checked both files to avoid overwriting another edit.

agent.py here is the full deployed probe. before/ and generated scripts.js are local investigation artifacts, not committed.
