"""Verify boot decisions without stopping processes or programming GPU registers."""

from unittest.mock import patch
import boot

with (
    patch.object(boot.q, "pane", return_value=None),
    patch.object(boot.q.watch, "busy", return_value=False),
    patch.object(boot.q.svc, "process", return_value=None),
    patch.object(boot.q, "stage") as stage,
    patch.object(boot.q, "spawn") as spawn,
):
    boot.main()
    stage.assert_called_once()
    spawn.assert_called_once()
    print("Empty host selects verified staging and startup PASS")

for guarded, health, busy in ((True, False, False), (False, True, True)):
    with (
        patch.object(boot.q, "pane", return_value=1 if guarded else None),
        patch.object(boot.q.watch, "ready", return_value=health),
        patch.object(boot.q.watch, "busy", return_value=busy),
        patch.object(boot.q, "spawn") as spawn,
    ):
        try:
            boot.main()
        except RuntimeError:
            spawn.assert_not_called()
        else:
            raise AssertionError("Should refuse startup")
        print("Unhealthy guard or occupied endpoint refuses duplicate PASS")
boot.main()
print("Existing real process adoption PASS")
