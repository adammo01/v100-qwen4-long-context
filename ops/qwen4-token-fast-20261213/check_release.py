"""Check both directions and drift protection against a disposable file."""

from pathlib import Path
from tempfile import TemporaryDirectory
import release as r

r.verify()
r.preflight()
with TemporaryDirectory() as d:
    r.TARGET = Path(d) / r.NAME
    original = (r.ROOT / "before" / r.NAME).read_bytes()
    r.TARGET.write_bytes(original)
    r.install("candidate")
    r.require(r.TARGET, r.NEW)
    r.install("before")
    assert r.TARGET.read_bytes() == original
    r.TARGET.write_bytes(b"edited")
    try:
        r.install("candidate")
    except ValueError:
        assert r.TARGET.read_bytes() == b"edited"
    else:
        raise AssertionError("drift was ignored")
print("backup, candidate, rollback and drift PASS")
