"""在每个独立进程内复用固定的 Python L0 实现，对照原始全量实现。"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import random
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLAN, PY, ROOT, existing, identity, peak_bytes, record, require, scratch, wall  # noqa: E402

sys.path.insert(0, str(ROOT / "docs/reference"))
from l0_acceleration import CanonicalEntryStore, MerkleCache, manifest_parts  # noqa: E402
from run_l0_benchmark import measured_full  # noqa: E402
from test_l0_acceleration import entry_at  # noqa: E402
from version_control import canonical  # noqa: E402


def timed(fn):
    cpu = time.process_time_ns()
    start = wall()
    value = fn()
    return value, dict(wall_ns=wall() - start, cpu_ns=time.process_time_ns() - cpu)


def work(n, mode, amount, seed):
    rng = random.Random(seed)
    if mode == "replace":
        base = n
        count = amount
    elif mode == "insert":
        base = n - amount % 2
        count = (amount + 1) // 2
    else:
        base = n - amount
        count = amount
    before = [entry_at(i) for i in range(base)]
    updates = []
    remove = []
    if mode == "replace":
        positions = [0, n // 2, n - 1] if count == 3 else rng.sample(range(n), count)
        for i in positions:
            updates.append({**before[i], "relative_path": f"changed/{i:06d}.bin"})
    elif mode == "append":
        updates = [entry_at(i) for i in range(base, n)]
    else:
        for i in rng.sample(range(base), count):
            extra = entry_at(base + i)
            extra["object_id"] = str(uuid.UUID(int=i * 2 + 1))
            updates.append(extra)
            if len(remove) < amount // 2:
                remove.append(before[i]["object_id"])
    target = {item["object_id"]: item for item in before}
    for key in remove:
        del target[key]
    for item in updates:
        target[item["object_id"]] = item
    return before, updates, remove, [target[k] for k in sorted(target)]


def trial(params):
    n, mode, amount, seed = params["n"], params["mode"], params["amount"], params["seed"]
    before, updates, remove, after = work(n, mode, amount, seed)
    require(len(after) == n, "目标规模不符")
    require(len(updates) + len(remove) == amount, "变更量不符")
    cache, initial = timed(lambda: MerkleCache(before))
    child, clone = timed(lambda: copy.deepcopy(cache))
    updated, update = timed(lambda: child.update(updates, remove, expected_parent_root=cache.root))
    root, reference = measured_full(after)
    require(root == child.root and cache.root != child.root, "参考根与更新不符")
    store = CanonicalEntryStore()
    refs, entry_init = timed(lambda: {item["object_id"]: store.put(item) for item in before})

    def replace():
        for key in remove:
            del refs[key]
        for item in updates:
            refs[item["object_id"]] = store.put(item)
        return [refs[k] for k in sorted(refs)]

    ordered, entry_update = timed(replace)
    context = dict(
        manifest_schema_version="3.0",
        merkle_schema_version="1.0",
        hash_algorithm="SHA-256",
        canonicalization_scheme="RFC8785-JCS",
        dataset_id=str(uuid.UUID(int=10)),
        commit_id=str(uuid.UUID(int=20)),
        parent_commit_id=str(uuid.UUID(int=19)),
        parent_manifest_digest=hashlib.sha256(b"parent").hexdigest(),
        changeset_digest=hashlib.sha256(canonical(updates)).hexdigest(),
    )
    raw, encoded = timed(lambda: b"".join(manifest_parts(context, ordered, store)))
    full, scan = timed(lambda: canonical({**context, "files": after}))
    require(full == raw, "清单字节不一致")
    file = Path(params["folder"]) / "manifest.bin"
    _, persist = timed(lambda: file.write_bytes(raw))
    reread, load = timed(file.read_bytes)
    digest, verify = timed(lambda: hashlib.sha256(reread).hexdigest())
    require(digest == hashlib.sha256(full).hexdigest(), "缓存读回错误")
    internal = updated.internal_hash_calls + updated.reused_internal_nodes
    return dict(
        n0=len(before),
        nt=n,
        delta=len(updates) + len(remove),
        upserts=len(updates),
        deletions=len(remove),
        expected_mode=mode,
        actual_mode=updated.mode,
        initial=initial,
        copy_cost=clone,
        update=update,
        baseline=dict(
            wall_ns=round(reference["wall_seconds"] * 1e9),
            cpu_ns=round(reference["process_cpu_seconds"] * 1e9),
            sha256_calls=reference["sha256_calls"],
        ),
        entry_init=entry_init,
        entry_update=entry_update,
        entry_serializations=store.serializations - len(before),
        cached_manifest=encoded,
        full_manifest=scan,
        persist=persist,
        load=load,
        verify=verify,
        manifest_bytes=len(raw),
        leaf_calls=updated.leaf_hash_calls,
        internal_calls=updated.internal_hash_calls,
        empty_calls=updated.empty_hash_calls,
        node_reuse=updated.reused_internal_nodes / internal if internal else None,
        root=root,
        peak_bytes=peak_bytes(),
    )


def matrix(pilot):
    for n in PLAN["sizes"]:
        for mode in PLAN["e1d"]["modes"]:
            for amount in [
                3,
                *[
                    max(1, round(n * r / (1000 + r if mode == "append" else 1000)))
                    for r in PLAN["rates_per_mille"]
                ],
            ]:
                for rep in range(PLAN["repeats"]):
                    if pilot and (n != 1000 or amount != 3 or rep):
                        continue
                    yield dict(n=n, mode=mode, amount=amount, seed=PLAN["seed"] + rep, repeat=rep)


def collect(target, pilot):
    output = target / ("pilot-l0-v2.jsonl" if pilot else "l0.jsonl")
    if not pilot:
        sample = existing(target / "pilot-l0-v2.jsonl")
        require(
            len(sample) == 3 and all(r["amount"] == r["delta"] for r in sample), "先完成 1K 预验"
        )
    done = {row["run"] for row in existing(output)}
    code = identity()
    for cfg in matrix(pilot):
        label = "-".join(map(str, cfg.values()))
        if label in done:
            continue
        with tempfile.TemporaryDirectory(prefix="l0-", dir=target) as directory:
            child = subprocess.run(
                [*PY, __file__, "--child"],
                input=orjson.dumps({**cfg, "folder": directory}),
                capture_output=True,
                timeout=1200,
            )
            if child.returncode:
                record(
                    target / "failures.jsonl",
                    dict(revision=code, run=label, trial="L0", error="subprocess"),
                )
                raise RuntimeError(child.stderr.decode("utf8", errors="replace")[-450:])
            info = json.loads(child.stdout)
        record(output, dict(revision=code, run=label, **cfg, **info))
        print("L0 通过", label, info["actual_mode"], info["update"]["wall_ns"], flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        sys.stdout.buffer.write(orjson.dumps(trial(orjson.loads(sys.stdin.buffer.read()))))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--output", type=Path, required=True)
        parser.add_argument("--pilot", action="store_true")
        args = parser.parse_args()
        collect(scratch(args.output), args.pilot)
