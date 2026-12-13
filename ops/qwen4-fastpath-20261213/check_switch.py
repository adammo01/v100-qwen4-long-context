"""Stage and undo both file replacements on temporary copies only."""

import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch
import switch


def main():
    with tempfile.TemporaryDirectory(dir=switch.ROOT) as tmp:
        copies = {name: Path(tmp) / name for name in switch.BASE}
        for name, path in copies.items():
            shutil.copy2(switch.ROOT / "before" / name, path)
        with patch.object(switch, "LIVE", copies):
            switch.install("candidate")
            assert all(switch.sha(copies[k]) == v for k, v in switch.NEW.items())
            switch.install("before")
            assert all(switch.sha(copies[k]) == v for k, v in switch.BASE.items())
            copies["admission_guard.py"].write_text("# changed externally")
            try:
                switch.install("candidate")
            except ValueError as err:
                assert "drift" in str(err)
            else:
                raise AssertionError("drift ignored")
            assert switch.sha(copies["serving.py"]) == switch.BASE["serving.py"]
            print("Isolated install, rollback and drift detection PASS")


if __name__ == "__main__":
    main()
