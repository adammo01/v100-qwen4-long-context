# Read-only by default. -Rollback starts an idle-checked recovery on the server.
[CmdletBinding()]
param([switch]$Rollback)
$ErrorActionPreference = "Stop"
$HostNameV100 = "ubuntu@192.168.1.53"
$DirectoryV100 = "/home/ubuntu/qwen4-token-fast-20261213"
$SshArgs = @("-o", "BatchMode=yes", "-o", "ConnectTimeout=6", $HostNameV100)
if ($Rollback) {
    $Run = "cd $DirectoryV100 && git diff --quiet v100-token-fast-20261213 -- release.py build.py before/tokenization_qwen4.py candidate/tokenization_qwen4.py && tmux new-session -d -s q4-token-rollback 'python3 -u release.py rollback > rollback.log 2>&1'"
    & ssh @SshArgs $Run
    if ($LASTEXITCODE -ne 0) { throw "Could not start rollback. Check the pinned files and active tmux jobs." }
    Write-Output "Rollback started in tmux. SSH disconnects do not stop the server task."
    for ($i=0; $i -lt 140; $i++) {
        Start-Sleep -Seconds 5
        & ssh @SshArgs "tmux has-session -t '=q4-token-rollback' 2>/dev/null"
        if ($LASTEXITCODE -eq 1) { break }
        if ($LASTEXITCODE -ne 0) { throw "Check rollback.log on the V100 host." }
    }
    & ssh @SshArgs "cd $DirectoryV100 && tail -15 rollback.log && grep -Eq '^(Ready |already original)' rollback.log && python3 release.py check && curl -fsS http://127.0.0.1:8084/health"
    if ($LASTEXITCODE -ne 0) { throw "Rollback not confirmed. Check rollback.log." }
} else {
    & ssh @SshArgs "cd $DirectoryV100 && python3 release.py check && curl -fsS http://127.0.0.1:8084/health -w 'HTTP %{http_code}\n'"
    if ($LASTEXITCODE -ne 0) { throw "Check release.log and tmux status." }
}
