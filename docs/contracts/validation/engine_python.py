"""Frozen restricted-JCS/Merkle adapter; JSON lines on stdin/stdout."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

spec = importlib.util.spec_from_file_location("version_control", Path(__file__).parents[2] / "reference/version_control.py")
v = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = v
spec.loader.exec_module(v)


def unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate JSON key")
        out[key] = value
    return out


def execute(request):
    value = json.loads(request["json"], object_pairs_hook=unique,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite")))
    if request["op"] == "canonical":
        raw = v.canonical(value)
        return {"hex": raw.hex(), "sha256": hashlib.sha256(raw).hexdigest()}
    if request["op"] == "merkle":
        ids = [e["object_id"] for e in value]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate object_id")
        return {"root": v.merkle_root(value)}
    raise ValueError("unknown operation")


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            result = execute(json.loads(line))
        except (ValueError, TypeError, KeyError):
            result = {"error": "REJECTED"}
        print(json.dumps(result))
