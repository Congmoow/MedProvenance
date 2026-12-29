"""固定成员数，在真实提交处理器和独立数据库中做单因素宽度对照。"""

from __future__ import annotations

import argparse
import hashlib
import random
import re
import sys
import tempfile
import time
from pathlib import Path

import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import HERE, existing, identity, record, require, scratch, wall  # noqa: E402
from competition import measure  # noqa: E402
from native_pg import cluster  # noqa: E402

SPEC = (HERE / "width-plan.json").read_bytes()
DESIGN = hashlib.sha256(SPEC).hexdigest()
WIDTH = orjson.loads(SPEC)


def cases(pilot):
    basis = WIDTH["baseline"]
    specs = [("base", basis)]
    for name, values in WIDTH["vary"].items():
        specs.extend((f"{name}-{value}", {**basis, name: value}) for value in values)
    for repeat in range(1 if pilot else WIDTH["repeats"]):
        chosen = list(specs)
        random.Random(WIDTH["seed"] + repeat).shuffle(chosen)
        for label, params in chosen:
            yield (
                label,
                dict(
                    N=1000 if pilot else WIDTH["n"],
                    W=1,
                    Jobs=1,
                    Refs=1,
                    Overlap=0,
                    Sync=False,
                    repeat=repeat,
                    **params,
                ),
            )


def storage(conn, home, cfg):
    def load(sha):
        require(re.fullmatch("[a-f0-9]{64}", sha), "无效内容地址")
        path = home / sha
        require(not path.is_symlink(), "不允许重定向文件")
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == sha, "对象原文摘要不符")
        return raw

    (current,) = conn.execute("""SELECT c.id,c.manifest_digest,s.changeset_digest,s.item_count
        FROM dataset_commits c JOIN changesets s ON c.changeset_id=s.id
        WHERE c.parent_commit_id IS NOT NULL""").fetchall()
    commit, manifest_sha, change_sha, count = current
    require(count == cfg["N"] // 100, "变化量不符")
    loaded = load(manifest_sha)
    delta = load(change_sha)
    top = orjson.loads(loaded)
    require(
        top["changeset_digest"] == change_sha
        and top["commit_id"] == str(commit)
        and top["total_entry_count"] == cfg["N"],
        "提交身份与实际清单不符",
    )
    shards = 0
    entries = 0
    digests = set()
    for ref in top["case_shards"]:
        raw = load(ref["case_manifest_digest"])
        shards += len(raw)
        shard = orjson.loads(raw)
        entries += len(shard["entries"])
        for item in shard["entries"]:
            require(item["size_bytes"] == cfg["FileBytes"], "缓存原文字节数不符")
            digests.add(item["sha256"])
    require(entries == cfg["N"] and len(digests) == cfg["N"] // 100, "条目或共享物理文件数不符")
    data = conn.execute(
        """SELECT sum(pg_column_size(i))::bigint,
            sum(octet_length(i.relative_path))::bigint,
            sum(octet_length(i.metadata_snapshot::text))::bigint
        FROM commit_items i WHERE i.commit_id=%s""",
        (commit,),
    ).fetchone()
    sizes = conn.execute("""SELECT sum(pg_relation_size(oid))::bigint,
            sum(pg_indexes_size(oid))::bigint,
            sum(CASE WHEN reltoastrelid=0 THEN 0
                ELSE pg_total_relation_size(reltoastrelid) END)::bigint,
            sum(pg_total_relation_size(oid))::bigint
        FROM pg_class
        WHERE oid IN ('mvm.commit_items'::regclass,'mvm.manifest_entries'::regclass)""").fetchone()
    cpu = time.process_time_ns()
    start = wall()
    actual = sum(len(load(sha)) for sha in sorted(digests))
    duration = wall() - start
    cpu = time.process_time_ns() - cpu
    require(actual == len(digests) * cfg["FileBytes"], "读回大小不符")
    return dict(
        change_count=count,
        logical_items=entries,
        unique_files=len(digests),
        top_bytes=len(loaded),
        shard_bytes=shards,
        changeset_bytes=len(delta),
        member_tuple_bytes=data[0],
        path_bytes=data[1],
        metadata_text_bytes=data[2],
        heap_bytes=sizes[0],
        index_bytes=sizes[1],
        toast_bytes=sizes[2],
        relations_bytes=sizes[3],
        file_check_ns=duration,
        file_cpu_ns=cpu,
        unique_bytes=actual,
    )


def validate(rows, pilot=False):
    expected = {(k, cfg["repeat"]): cfg for k, cfg in cases(pilot)}
    actual = {(x["condition"], x["config"]["repeat"]): x["config"] for x in rows}
    require(
        len(actual) == len(rows)
        and all(row["design"] == DESIGN for row in rows)
        and actual == expected,
        "宽度对照有缺失或偏移",
    )
    for repeat in range(1 if pilot else WIDTH["repeats"]):
        subset = [x for x in rows if x["config"]["repeat"] == repeat]
        base = next(r for r in subset if r["condition"] == "base")
        for item in subset:
            n = item["logical_items"]
            cfg = item["config"]
            require(
                item["change_count"] == n // 100
                and item["unique_files"] == n // 100
                and item["unique_bytes"] == cfg["FileBytes"] * item["unique_files"],
                "数据条数或物理字节数不一致",
            )
            require(
                item["top_bytes"] == base["top_bytes"]
                and item["path_bytes"] - base["path_bytes"] == cfg["PathPadding"] * n
                and item["shard_bytes"] - base["shard_bytes"] == cfg["PathPadding"] * n,
                "条目宽度与实际规范清单变化不一致",
            )
            require(item["successes"] == 1 and item["committed_member_rows"] == 2 * n, "提交未完成")


def run(target, pilot):
    output = target / ("pilot-widths.jsonl" if pilot else "widths.jsonl")
    if not pilot:
        validate(existing(target / "pilot-widths.jsonl"), True)
    previous = existing(output)
    require(all(x["design"] == DESIGN for x in previous), "方案不一致，请另选目录")
    done = {(r["condition"], r["config"]["repeat"]) for r in previous}
    revision = identity()
    for label, cfg in cases(pilot):
        if (label, cfg["repeat"]) in done:
            continue
        print("宽度组", label, cfg["repeat"], flush=True)
        with tempfile.TemporaryDirectory(prefix="mvm-width-", dir=target) as tmp:
            folder = Path(tmp)
            with cluster(folder) as (db, port, password):
                result = measure(folder, db, port, password, cfg)
                extra = storage(db, folder / "content", cfg)
        record(
            output,
            dict(revision=revision, condition=label, config=cfg, design=DESIGN, **result, **extra),
        )
    validate(existing(output), pilot)
    print("宽度对照通过", len(existing(output)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--pilot", action="store_true")
    args = p.parse_args()
    run(scratch(args.output), args.pilot)
