"""Validate a whole action plan before its first desktop interaction."""
import json
import math
from functools import lru_cache
from importlib.resources import files
from pathlib import Path

import fastjsonschema

from .models import PlanStepError, UIControlError


@lru_cache(maxsize=1)
def validators():
    schema = json.loads(files("codex_ui").joinpath("data/plan.schema.json").read_text(encoding="utf-8"))
    # Validate steps individually to report the specific failing field and step.
    actions = schema["properties"]["actions"].pop("items")["oneOf"]
    return (fastjsonschema.compile(schema),
            {a["properties"]["type"]["const"]: fastjsonschema.compile(a) for a in actions})


def load_plan(args):
    raw = Path(args.plan_file).read_text(encoding="utf-8-sig") if args.plan_file else args.plan

    def invalid_number(value):
        raise UIControlError(f"{value} is not a JSON number")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise UIControlError(f"Plan number {value} is outside the finite float range")
        return number

    plan = json.loads(raw, parse_constant=invalid_number, parse_float=finite_float)
    if isinstance(plan, dict):
        # Older callers omitted target to act on the foreground window.
        plan.setdefault("target", {})
    envelope, actions = validators()
    try:
        envelope(plan)
    except fastjsonschema.JsonSchemaException as exc:
        raise UIControlError(f"Invalid plan: {exc.message}") from exc
    for index, step in enumerate(plan["actions"], 1):
        kind = step.get("type") if isinstance(step, dict) else None
        normalized = kind.replace("-", "_") if isinstance(kind, str) else None
        if normalized not in actions:
            raise UIControlError(f"Action {index}: unknown action type {kind!r}")
        try:
            actions[normalized]({**step, "type": normalized})
        except fastjsonschema.JsonSchemaException as exc:
            raise UIControlError(f"Action {index} ({kind}): {exc.message}") from exc
    return plan


def run_steps(actions, perform):
    completed = []
    for index, action in enumerate(actions, 1):
        try:
            value = perform(index, action)
        except Exception as exc:
            # The current action may have had effects before its provider failed.
            raise PlanStepError(index, action["type"], completed, exc) from exc
        completed.append({"index": index, "type": action["type"], "result": value})
    return completed
