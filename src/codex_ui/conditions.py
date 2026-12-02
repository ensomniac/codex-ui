"""Wait for observable UI state without repeating an action."""
import math
import time

from .models import UIControlError, normalize_role, text_matches


def wait_for(args, observe):
    if not math.isfinite(args.timeout) or args.timeout < 0:
        raise UIControlError("--timeout must be finite and nonnegative")
    deadline = time.monotonic() + args.timeout
    role = normalize_role(args.role)
    while True:
        matches = [row for row in observe()
                   if (not role or normalize_role(row["role"]) == role)
                   and text_matches(row["name"], args.name, args.contains)]
        if args.state == "enabled":
            matches = [row for row in matches if row["enabled"]]
        if bool(matches) == (args.state != "absent"):
            return {"state": args.state, "matched_count": len(matches), "element": next(iter(matches), None)}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise UIControlError(f"Timed out waiting for {args.name!r} to be {args.state}")
        time.sleep(min(0.2, remaining))
