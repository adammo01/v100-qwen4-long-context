"""Move a plaintext CIFS credential out of a shell script into a 600 credential file.

No credential literal is stored here: username/password are parsed from the
mount line that is being rewritten, so this file is safe to publish.

Usage: python3 scrub_nas_cred.py [/path/to/script.sh]
Idempotent: re-running on an already-scrubbed script reports ALREADY_SCRUBBED.
"""
import datetime
import pathlib
import re
import shutil
import subprocess
import sys

DEFAULT_SCRIPT = pathlib.Path("/home/ubuntu/cuda83-install.sh")
CRED = pathlib.Path("/home/ubuntu/.nas-cred")

# mount -t cifs '<share>' <mountpoint> -o username=<u>,password=<p>,<options>
MOUNT_RE = re.compile(
    r"(mount -t cifs\s+'(?P<share>[^']+)'\s+(?P<mp>\S+)\s+-o\s+)"
    r"username=(?P<user>[^,]+),password=(?P<pass>[^,]+)"
)


def main() -> int:
    script = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SCRIPT
    text = script.read_text(encoding="utf-8")

    m = MOUNT_RE.search(text)
    if not m:
        print("NO_MATCH (already scrubbed, or no plaintext credential found)")
        return 0

    user, password = m.group("user"), m.group("pass")

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = script.with_suffix(script.suffix + ".bak-creds-%s" % ts)
    shutil.copy2(script, bak)
    print("backup:", bak)

    CRED.write_text("username=%s\npassword=%s\n" % (user, password), encoding="utf-8")
    CRED.chmod(0o600)
    print("cred file:", CRED, oct(CRED.stat().st_mode & 0o777))

    new_line = (
        m.group(1)
        + "credentials=%s,vers=3.0,iocharset=utf8" % CRED
    )
    script.write_text(text.replace(m.group(0), new_line), encoding="utf-8")
    print("script scrubbed")

    r = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    print("bash -n rc=%d %s" % (r.returncode, r.stderr.strip()))

    if password in script.read_text(encoding="utf-8"):
        print("FAIL: password still present in script")
        return 3

    hits = subprocess.run(
        ["grep", "-rIl", password, str(script.parent)], capture_output=True, text=True
    ).stdout.split()
    print("files still containing password:", hits or "(none)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
