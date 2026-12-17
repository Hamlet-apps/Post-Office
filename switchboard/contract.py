"""Holding Post Office to its own manifest (the protocol's "How strictly this is held").

Switchboard checks every answer and event against the manifest and lists what does
not match on its Buildings page. These are the same checks, so the tests (and a
warning in the log) catch a mismatch before Switchboard does.

    manifest_problems()                      the manifest itself
    event_problems("email.bounced", data)    an event's data against its trigger's fields
    answer_problems("person.find", answer)   an action's answer against its output
"""
import re
from datetime import datetime

from . import manifest

TYPES = ("string", "int", "number", "bool", "datetime", "money", "list")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
OPTIONS_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$")
BRANCH_KEY_RE = re.compile(r"^[a-z0-9_]+$")
_MISSING = object()


def fits(value, type_):
    """Is this JSON value of the protocol type? (ids are strings; money and number are numbers, never text)."""
    if type_ == "string":
        return isinstance(value, str)
    if type_ == "bool":
        return isinstance(value, bool)
    if type_ == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_ in ("number", "money"):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_ == "datetime":
        if not isinstance(value, str):
            return False
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is not None
        except ValueError:
            return False
    if type_ == "list":
        return isinstance(value, list) and all(isinstance(item, dict) for item in value)
    return False


def lookup(data, key):
    node = data
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _paths(data, prefix=""):
    """Every dotted path to a leaf (a list counts as a leaf)."""
    for key, value in data.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            yield from _paths(value, path + ".")
        else:
            yield path


def data_problems(fields, data, strict=True):
    """What in `data` breaks the promise `fields` makes. A missing or null field is fine.

    strict also names keys the manifest does not declare (workflows could not use them).
    """
    if not isinstance(data, dict):
        return ["it is not an object"]
    problems = []
    declared = {f["key"]: f for f in fields}
    for key, spec in declared.items():
        value = lookup(data, key)
        if value is _MISSING or value is None:
            continue
        if not fits(value, spec["type"]):
            problems.append(f"{key} should be {spec['type']}, got {type(value).__name__}")
        elif spec["type"] == "list":
            if len(value) > 200:
                problems.append(f"{key} has more than 200 items")
            for item in value:
                problems += [f"{key}[]: {p}" for p in data_problems(spec.get("items") or [], item, strict)]
    if strict:
        problems += [f"{path} is not in the manifest" for path in _paths(data) if path not in declared]
    return problems


def event_problems(event_type, data):
    trigger = manifest.trigger(event_type)
    if trigger is None:
        return [f"the manifest has no trigger {event_type}"]
    return data_problems(trigger["fields"], data)


def answer_problems(name, answer, branches=None):
    """An action's answer (200, 202 or a resume's output) against its output fields."""
    action = manifest.action(name)
    if action is None:
        return [f"the manifest has no action {name}"]
    answer = dict(answer) if isinstance(answer, dict) else answer
    problems = []
    if isinstance(answer, dict) and "branch" in answer:
        branch = answer.pop("branch")
        allowed = [b["key"] for b in (action.get("branches") or {}).get("also", [])] + list(branches or [])
        if "branches" not in action:
            problems.append("branch in the answer of an action that does not branch")
        elif branches is not None and branch not in allowed:
            problems.append(f"branch {branch!r} is not one of the outputs")
    return problems + data_problems(action["output"], answer)


def _field_problems(where, spec, need_example=True):
    problems = []
    if not isinstance(spec.get("key"), str) or not spec.get("key"):
        return [f"{where}: a field without a key"]
    where = f"{where}.{spec['key']}"
    if spec.get("type") not in TYPES:
        problems.append(f"{where}: unknown type {spec.get('type')!r}")
        return problems
    if not spec.get("label"):
        problems.append(f"{where}: no label")
    if need_example:
        if "example" not in spec:
            problems.append(f"{where}: no example")
        elif not fits(spec["example"], spec["type"]):
            problems.append(f"{where}: the example is not {spec['type']}")
    if spec["type"] == "list":
        items = spec.get("items") or []
        if not items:
            problems.append(f"{where}: a list without items")
        if any(i.get("type") == "list" for i in items):
            problems.append(f"{where}: a list inside a list")
        for item in items:
            problems += _field_problems(where, item)
        if need_example and isinstance(spec.get("example"), list):
            if not spec["example"]:
                problems.append(f"{where}: the example needs at least one item")
            for example in spec["example"]:
                problems += [f"{where} example: {p}" for p in data_problems(items, example)]
    return problems


def _param_problems(where, spec):
    problems = _field_problems(where, spec, need_example=False)
    if spec.get("type") == "list":
        problems.append(f"{where}.{spec.get('key')}: params are single values")
    type_ = spec.get("type")
    if "default" in spec and type_ in TYPES and not fits(spec["default"], type_):
        problems.append(f"{where}.{spec['key']}: the default is not {type_}")
    for choice in spec.get("choices") or []:
        if not isinstance(choice, dict) or "value" not in choice or not choice.get("label"):
            problems.append(f"{where}.{spec['key']}: a choice needs a value and a label")
        elif type_ in TYPES and not fits(choice["value"], type_):
            problems.append(f"{where}.{spec['key']}: the choice {choice['value']!r} is not {type_}")
    if "default" in spec and spec.get("choices") and spec["default"] not in [c.get("value") for c in spec["choices"]]:
        problems.append(f"{where}.{spec['key']}: the default is not one of the choices")
    if "options" in spec and (not OPTIONS_RE.match(str(spec["options"])) or spec["options"] not in manifest.OPTIONS):
        problems.append(f"{where}.{spec['key']}: options {spec['options']!r} is not a list Post Office serves")
    if spec.get("long") and type_ != "string":
        problems.append(f"{where}.{spec['key']}: only text can be long")
    if "max_length" in spec and type_ != "string":
        problems.append(f"{where}.{spec['key']}: max_length is for text")
    return problems


def manifest_problems(triggers=None, actions=None):
    """Everything in the manifest Switchboard would refuse or note."""
    triggers = manifest.TRIGGERS if triggers is None else triggers
    actions = manifest.ACTIONS if actions is None else actions
    problems, seen = [], set()
    for trigger in triggers:
        name = trigger.get("type", "")
        where = f"trigger {name}"
        if not NAME_RE.match(name):
            problems.append(f"{where}: the type must be lowercase words joined by dots")
        if name in seen:
            problems.append(f"{where}: listed twice")
        seen.add(name)
        for key in ("title", "description", "summary"):
            if not trigger.get(key):
                problems.append(f"{where}: no {key}")
        keys = [f.get("key") for f in trigger.get("fields") or []]
        if len(keys) != len(set(keys)):
            problems.append(f"{where}: a field is listed twice")
        for spec in trigger.get("fields") or []:
            problems += _field_problems(where, spec)
        for token in re.findall(r"\{([^{}]+)\}", trigger.get("summary") or ""):
            if token not in keys:
                problems.append(f"{where}: the summary uses {{{token}}}, which is not a field")
    seen = set()
    for action in actions:
        name = action.get("name", "")
        where = f"action {name}"
        if not NAME_RE.match(name):
            problems.append(f"{where}: the name must be lowercase words joined by dots")
        if name in seen:
            problems.append(f"{where}: listed twice")
        seen.add(name)
        if action.get("kind") not in ("lookup", "action"):
            problems.append(f"{where}: kind must be lookup or action")
        for key in ("title", "description"):
            if not action.get(key):
                problems.append(f"{where}: no {key}")
        params = action.get("params") or []
        keys = [p.get("key") for p in params]
        if len(keys) != len(set(keys)):
            problems.append(f"{where}: a param is listed twice")
        for spec in params:
            problems += _param_problems(where, spec)
        for spec in action.get("output") or []:
            problems += _field_problems(where, spec)
        if action.get("kind") == "lookup" and "found" not in [f.get("key") for f in action.get("output") or []]:
            problems.append(f"{where}: a lookup answers found")
        branches = action.get("branches")
        if branches is not None:
            if not branches.get("param") and not branches.get("also"):
                problems.append(f"{where}: branches needs a param or also")
            if branches.get("param") in keys:
                problems.append(f"{where}: the branches param must not be listed in params")
            if not 1 <= int(branches.get("max", 12)) <= 12:
                problems.append(f"{where}: at most 12 branches")
            for also in branches.get("also") or []:
                if not BRANCH_KEY_RE.match(str(also.get("key"))) or also.get("key") in ("main", "error") or not also.get("label"):
                    problems.append(f"{where}: a bad output in branches.also")
        waits = action.get("waits")
        if waits is not None and not 0 < int(waits.get("seconds", 86400)) <= 7 * 86400:
            problems.append(f"{where}: waits at most 7 days")
    return problems
