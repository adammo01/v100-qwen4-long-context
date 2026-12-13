# Read-only unless -Action rollback or -Action apply is supplied explicitly.
[CmdletBinding()]
param([ValidateSet("check","rollback","apply")][string]$Action="check")
$ErrorActionPreference = "Stop"
$TargetV100 = "ubuntu@192.168.1.53"
$RepoV100 = "/home/ubuntu/qwen4-oom-20261213"
$ArgsV100 = @("-o","BatchMode=yes","-o","ConnectTimeout=7",$TargetV100)
if ($Action -ne "check") {
    $GuardCommand = "cd $RepoV100 && git diff --quiet v100-q4-guard-20261213 -- before.sh guarded.sh q4_preheat.py rollout.py watch.py && tmux new-session -d -s q4-guard-control -c $RepoV100 'python3 -u rollout.py $Action > control.log 2>&1 && echo CONTROL_OK >> control.log'"
    & ssh @ArgsV100 $GuardCommand
    if ($LASTEXITCODE -ne 0) { throw "Could not start control job. Check the pinned scripts and active sessions." }
    Write-Output "Waiting for idle and service reload. The job continues in tmux after SSH disconnects."
    & ssh @ArgsV100 "cd $RepoV100 && while tmux has-session -t '=q4-guard-control' 2>/dev/null; do sleep 5; done; tail -16 control.log; grep -qx CONTROL_OK control.log"
    if ($LASTEXITCODE -ne 0) { throw "Change not confirmed. Inspect control.log on the V100 host." }
}
& ssh @ArgsV100 "cd $RepoV100 && python3 rollout.py check && curl -fsS --max-time 6 http://127.0.0.1:8084/health -w 'HTTP %{http_code}\n'"
if ($LASTEXITCODE -ne 0) { throw "Check watch.log and the latest engine log on V100." }
