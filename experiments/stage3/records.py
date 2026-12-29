"""复核实验网格与脱敏字段。仅复制通过检查的统计行，不复制进程日志。"""

from __future__ import annotations

import argparse
import hashlib
import math
import re
import sys
from collections import defaultdict
from itertools import product
from pathlib import Path

import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import HERE, PLAN, ROOT, existing, require  # noqa: E402
from competition import series  # noqa: E402
from e1d import matrix  # noqa: E402
from metrics import OPERATIONS, SERVICES  # noqa: E402
from versions import settings, validate  # noqa: E402
from widths import validate as check_widths  # noqa: E402


# 冻结可公开报表的字段名、枚举与度量名称。新来源或新格式须先复核。
def names(text):
    return set(text.split())


FIELDS = names("""
1 2 3 4 5 6 Jobs N Overlap Refs Sync W accept_ns accepted_ns actual actual_mode added
additional_inputs_ns after algorithm amount append arch archive_bytes attempted_store_bytes
attempts attempts_materialized auto_clean baseline before besu binaries blocked bundle
bundle_bytes bundle_ns bytes bytes_per_object cached_manifest calls cas_calls cas_ns case
case_full_verify case_get_ns case_listing_bytes case_members case_ns case_proof_bytes
case_size cases change_count changed changed_rejected changeset_bytes changeset_write checked
client_cpu_ns clock cold_ns commit_created_to_publish_ns commit_ns
commit_observed_to_release_ns commits committed_member_rows config controls copy_cost copy_ns
count cpu_core_equivalents cpu_count cpu_ns db_growth_bytes decode_ns deleted deletions delta
depth design diff diff_ns digest dotnet download_ttfb_ns duration_ns elapsed_ns eligible
eligible_flags empty_calls engine entry_init entry_serializations entry_update event_counts
events expected expected_mode failures false_negative false_positive faults file_cas
file_check_ns file_copy file_mean_ns file_p50_ns file_p95_ns file_p99_ns files_per_second
final_ns first first_frame_ns first_verified_member_ns flat_bytes flat_full_verify
flat_manifest full full_bytes full_manifest full_ns group growth hash_ns heights history_ns
host images immediate_reread impact incremental independent_copy independent_sha_cpu_ns index
index_digest init initial internal_calls io_ns isolation kind labels lane latency_ns
leaf_calls load locate_flat locate_shards located lock_polls lookup_ns lower_bytes
manifest_bytes manifest_distinct materialize max_sampled_rss mean_n member_get_encode_ns
member_ns members mib_per_second mode n n0 needs_review network new_file_bytes node_reuse nt
number objects observations offline_proof_ns offline_shard_ns open_ns operations os
output_digest paths payload_digest peak_bytes pending_at_import permille persist
persisted_store_bytes pg_cpu_seconds pg_process_samples pg_read_bytes pg_rss_sum_peak
pg_write_bytes physical_cores plan_sha256 polls prep_ns prepare_ns proof_bytes proof_jcs_bytes
proofs publish python q_per_mille queries query_digest query_ns ram read_bytes read_ns
read_store_bytes reader_cpu_ns reads ready_ns rebuilt reconciliation recovery recovery_ns
redact_ns registration rejoin_ns related removed renewal repeat replay replay_cpu_ns replay_ns
requests resolution_ns response_bytes restart restore_ns restored_members restored_ns
result_code retained_edits retry_ns reused revision root root_equal rows run sample
sampled_lock_ns sampled_ns samples samples_ns scenario scope seed selected selected_bytes
selection_digest series setup_ns sha256_calls sha_ni shard_bytes shard_manifest snapshot
snapshot_ns source stage_ns stale_at_cas stale_during_preparation status submitted_ns
subset_digest successes successful_per_second synthetic t three_node_progress_ns to_fault_ns
total_ns totals transfer_ns unique_bytes unique_files unpack_verify_ns update upload_ns
upper_bytes upserts utc validators verification verification_ns verify versions view_bytes
wal_bytes wall_ns warm_ns withdrawal workers working_set write_bytes
""")
FIELDS.update(
    f"{kind}_HISTORY_{phase}"
    for kind in ("OBJECT", "CASE")
    for phase in (
        "init",
        "full",
        "warm",
        "cold",
        "load_query_full",
        "load_query_warm",
        "load_query_cold",
    )
)
FIELDS.update(f"{service}.{op}" for service in SERVICES for op in OPERATIONS)
BINARIES = names("""
mc.exe minio.exe temporal.exe besu mvm-minio:dev postgres:16.6-alpine
temporalio/auto-setup:1.25.2 grafana/grafana:11.5.2 prom/prometheus:v3.2.0 python:3.12-alpine
mirror.gcr.io/grafana/grafana:11.5.2 mirror.gcr.io/library/python:3.12-alpine
mirror.gcr.io/prom/prometheus:v3.2.0
""")
FIELDS.update(BINARIES)
FIELDS.add("transport_retries")
FIELDS.update(names("archive archive_nodes descriptor_bytes payload_bytes zip_bytes zip_objects"))
FIELDS.update(names("zip_resolve_ns zip_download_ns zip_check_ns"))
FIELDS.update(names("condition PathPadding MetadataPadding FileBytes logical_items top_bytes"))
FIELDS.update(names("member_tuple_bytes path_bytes metadata_text_bytes heap_bytes index_bytes"))
FIELDS.update(names("toast_bytes relations_bytes file_cpu_ns"))
FIELDS.update(names("loops processed_bytes"))
FIELDS.update(
    names("missing_current missing_ancestor blocked_input restored_input_count checks final")
)
REVIEW_FIELDS = names("""
utc plan_sha256 revision trust_basis release_requests objects unique_files cases bytes
selection_digest folded_requests page_requests full_stage_reads checked_files file_bytes leakage
lower_bytes upper_bytes changed_rejected shard_bytes upload_ns stage_ns commit_ns
pending_at_import auto_clean needs_review
""")
FIELDS.update(REVIEW_FIELDS)
FIELDS.update(names("audit_index passed shared_hits shared_reads"))
FIELDS.update(
    names("""
    stages publication lazy_registration ready_registration anchored_replay download_and_check
    prefix_rebuilt commit_samples_ns api_cpu_ns worker_cpu_ns api_peak_bytes worker_peak_bytes
    """)
)
DIGESTS = names("""
plan_sha256 design selection_digest root digest subset_digest output_digest payload_digest
index_digest query_digest
""")
WORDS = (
    names("""
OBJECT_HISTORY CASE_HISTORY case cold flat full random shards warm APPEND FULL_REBUILD REPLACE
insert append replace COLD MIXED COMMITTED OBJECT_CONFLICT SYNC_MOVED EXHAUSTED LAN LOCAL ORIGIN
DAMAGED_LOCAL mixed mr synthetic COPY_FILE_NO_BUFFERING POSIX_FADV_DONTNEED SHA-256 BLAKE3
CSHARP_PIPELINES PYTHON_HASHLIB RUST_C_ABI_RAYON QueryPerformanceCounter() X64
CHANGESET_MISMATCH CONFIRMED FILE_MISMATCH INCOMPLETE MANIFEST_MISMATCH
OFFLINE_DIGEST_DIFFERENT PENDING RECONCILE_FAILED RETRYABLE RUNNING changeset_changed
commitment_changed file_changed manifest_changed missing_parent missing_parent_manifest
missing_target parent_changed root_changed ANNOTATION_TARGET_STALE ANNOTATION_TARGET_MISSING
ADDED DELETED MODIFIED MOVED UNCHANGED MOVED_AND_MODIFIED PASS same removed added moved
replaced moved_modified metadata dicom_header volume mask sequential clock multiple rollback
queue mirror pinned EVIDENCE_UNAVAILABLE EVIDENCE_MISMATCH UNREACHABLE NOT_CHECKED
ACCESS_DENIED AVAILABLE EVIDENCE_REPLAY FULL short denied offline rpc_timeout changed
""")
    | OPERATIONS
)
FORMATS = {
    "trust_basis": r"LOCAL_SNAPSHOT",
    "leakage": r"SUBJECT_SPLIT_LEAKAGE",
    "utc": r"\d{4}-\d{2}-\d{2}T\d\d:\d\d:\d\d\.\d{3}\+00:00",
    "revision": r"[a-f0-9]{40}",
    "dotnet": r"\d+\.\d+\.\d+",
    "python": r"\d+\.\d+\.\d+",
    "os": r"Microsoft Windows \d+\.\d+\.\d+",
    "sample": r"(?:prostatex/(?:1000|10000|100000)|lung-pet-ct-dx/1000|ct-org/12)",
    "paths": r"(?:APPEND|REPLACE|FULL_REBUILD|MIXED|COLD)",
    "condition": r"(?:prior|current|base|PathPadding-(?:32|192)|MetadataPadding-(?:128|1024)"
    r"|FileBytes-(?:1000|8192))",
    "run": r"(?:history-(10|100)-[0-4]|scale-10{3,5}|"
    r"10{3,5}-(?:\d+|replace|append|insert)(?:-(?:\d+|True|False)){2,5})",
}


def safe(value, field="", trail=""):
    if type(value) is dict:
        for k, v in value.items():
            require(k in FIELDS, "统计记录包含未审核字段")
            safe(v, k, trail + "/" + k)
    elif type(value) is list:
        for item in value:
            safe(item, field, trail)
    elif type(value) is str:
        if field in BINARIES:
            pattern = r"(?:sha256:)?[0-9a-f]{64}"
        elif field in DIGESTS:
            pattern = r"[0-9a-f]{64}"
        else:
            pattern = FORMATS.get(field)
        require(
            re.fullmatch(pattern, value) if pattern else value in WORDS,
            "统计记录含非预期文本，字段 " + trail,
        )
    else:
        require(
            value is None or (type(value) in (bool, int, float) and math.isfinite(value)),
            "非法数值 " + trail,
        )


def unique(actual, expected, name):
    given = list(actual)
    require(
        len(given) == len(set(given)) and set(given) == set(expected), name + " 取值或重复次数不符"
    )


def hashes(rows, extra):
    samples = [
        "prostatex/1000",
        "prostatex/10000",
        "prostatex/100000",
        "lung-pet-ct-dx/1000",
        "ct-org/12",
    ]
    counts = defaultdict(set)
    digests = defaultdict(set)
    spec = PLAN["e3"]
    for data, kinds, n in ((rows, samples, PLAN["repeats"]), (extra, ["prostatex/100000"], 1)):
        unique(
            ((x["sample"], x["engine"], x["algorithm"], x["repeat"]) for x in data),
            product(kinds, spec["engines"], spec["algorithms"], range(n)),
            "E3",
        )
        for x in data:
            require(
                x["workers"] == spec["workers"]
                and x["unique_files"] == x["objects"]
                and int(x["sample"].split("/")[1]) == x["objects"],
                "文件数量或工作线程数不符",
            )
            counts[x["sample"]].add((x["cases"], x["bytes"], x["selection_digest"]))
            digests[x["sample"], x["algorithm"]].add(x["output_digest"])
            if x["algorithm"] == "SHA-256":
                require(x["selection_digest"] == x["output_digest"], "实际结果与源清单不符")
            for phase in spec["order"]:
                measurement = x[phase]
                require(
                    measurement["output_digest"] == x["output_digest"]
                    and measurement["wall_ns"] > 0
                    and measurement["peak_bytes"] > 0,
                    "读回结果或规模错误",
                )
    for values in [*counts.values(), *digests.values()]:
        require(len(values) == 1, "选集或跨实现汇总摘要不一致")


def check_attempts(row):
    """从逐次尝试独立推回终态统计，防止重复逻辑请求掩盖缺失请求。"""
    config = row["config"]
    jobs = row["rows"]
    unique((job["number"] for job in jobs), range(config["Jobs"]), "逻辑提交序号")
    retry_limit = PLAN["e1b"]["extra_attempts"]
    sync = config["Sync"]
    allowed = ("COMMITTED", "SYNC_MOVED") if sync else ("COMMITTED", "OBJECT_CONFLICT", "EXHAUSTED")
    for job in jobs:
        attempts = job["attempts"]
        code = job["result_code"]
        require(
            job["lane"] == job["number"] % config["Refs"]
            and (len(attempts) == 1 if sync else 1 <= len(attempts) <= retry_limit + 1)
            and code in allowed
            and (code != "EXHAUSTED" or len(attempts) == retry_limit + 1)
            and (code != "OBJECT_CONFLICT" or len(attempts) <= retry_limit)
            and job["elapsed_ns"] >= sum(a["elapsed_ns"] for a in attempts),
            "逻辑提交终态或重试上限错误",
        )
        for i, attempt in enumerate(attempts):
            success = i == len(attempts) - 1 and code == "COMMITTED"
            require(
                attempt["elapsed_ns"] > 0
                and 0 <= attempt["stale_at_cas"] <= attempt["cas_calls"] <= 1
                and attempt["cas_calls"] - attempt["stale_at_cas"] == int(success)
                and (not sync or attempt["cas_calls"] == 1),
                "提交尝试与最终 CAS 结果不符",
            )
        require(
            job["stale_during_preparation"] == sum(a["cas_calls"] == 0 for a in attempts),
            "准备阶段拒绝计数错误",
        )
    flat = [a for job in jobs for a in job["attempts"]]
    require(
        row["attempts"] == len(flat)
        and row["cas_calls"] == sum(a["cas_calls"] for a in flat)
        and row["stale_at_cas"] == sum(a["stale_at_cas"] for a in flat)
        and row["attempts_materialized"] == sum(a["copy_ns"] != 0 for a in flat)
        and row["successes"] == sum(q["result_code"] == "COMMITTED" for q in jobs)
        and row["committed_member_rows"] == 2 * row["successes"] * config["N"],
        "并发统计与逐次尝试不符",
    )
    if config["Sync"]:
        require(row["successes"] == min(config["W"], config["Refs"]), "同步竞争不符合设定")


def versions(rows, competition, l0, ordering):
    unique(
        ((r["n"], r["depth"], r["permille"], r["repeat"], r["growth"]) for r in rows),
        settings(False),
        "版本矩阵",
    )
    for row in rows:
        validate(row)
        require(
            row["peak_bytes"] > 0 and row["replay_ns"] > 0 and len(row["index"]) == 2,
            "版本结果缺项",
        )
        require(
            all(v["new_file_bytes"] <= v["full_bytes"] for v in row["versions"]), "物理文件计量异常"
        )
    configs = {"-".join(map(str, x.values())): x for x in series(False)}
    unique((r["run"] for r in competition), configs, "并发")
    for r in competition:
        require(configs[r["run"]] == r["config"], "并发组配置与计划不符")
        check_attempts(r)
    unique((r["run"] for r in l0), ("-".join(map(str, x.values())) for x in matrix(False)), "L0")
    require(
        all(
            r["mode"] == r["expected_mode"]
            and r["actual_mode"]
            == {"replace": "REPLACE", "append": "APPEND", "insert": "FULL_REBUILD"}[r["mode"]]
            and r["nt"] == r["n"]
            and r["upserts"] + r["deletions"] == r["delta"]
            for r in l0
        ),
        "L0 变更口径错误",
    )
    modes = ("sequential", "clock", "multiple", "rollback", "queue", "mixed", "cold")
    unique(
        ((r["mode"], r["repeat"]) for r in ordering),
        product(modes, range(PLAN["repeats"])),
        "UUIDv7",
    )
    for r in ordering:
        require(
            r["observations"] == len(r["paths"]) == len(r["latency_ns"]) == 100
            and r["root_equal"]
            and r["append"] == r["paths"].count("APPEND")
            and r["eligible"] == sum(r["eligible_flags"]),
            "UUIDv7 场景错误",
        )


def authorized(cache, real):
    unique((r["n"] for r in cache), PLAN["sizes"], "合成稀疏读取")
    for r in cache:
        unique(
            ((m["source"], m["repeat"]) for m in r["rows"]),
            product(PLAN["e1e"]["states"], range(PLAN["repeats"])),
            "缓存层",
        )
        require(
            r["synthetic"]
            and r["unique_files"] == r["cases"] == 111
            and len({m["subset_digest"] for m in r["rows"]}) == 1,
            "合成输入不符",
        )
        for measure in r["rows"]:
            require(
                measure["requests"] == len(measure["samples"]) == 100
                and all(len(x) == 4 and x[1] > x[2] and x[3] > 0 for x in measure["samples"]),
                "稀疏证据缺项",
            )
    spec = (HERE / "real-read-plan.json").read_bytes()
    config = orjson.loads(spec)
    groups = {g["name"]: g for g in config["groups"]}
    unique((r["group"] for r in real), groups, "真实取件")
    for r in real:
        group = groups[r["group"]]
        require(
            r["design"] == hashlib.sha256(spec).hexdigest()
            and group["objects"] == r["objects"] == r["unique_files"] == r["full"]["checked"]
            and r["full"]["archive_bytes"] >= r["bytes"],
            "导出规模错误",
        )
        unique(
            ((m["mode"], m["repeat"]) for m in r["reads"]),
            product(config["modes"], range(config["repeats"])),
            "真实读取组",
        )
        for m in r["reads"]:
            require(
                m["checked"] == len(m["samples"]) == group["reads"]
                and all(
                    len(x) == 6 and x[5] == int(m["mode"] == "DAMAGED_LOCAL") for x in m["samples"]
                ),
                "真实取件数或缓存损坏检出错误",
            )


def review(rows, real):
    """门户复演独立归档，只与同一组选集比对，不进入读延迟拟合。"""
    require(len(rows) == 1 and rows[0].keys() == REVIEW_FIELDS, "门户复演缺项或包含多余字段")
    row = rows[0]
    mr = next(r for r in real if r["group"] == "mr")
    fixed = ("selection_digest", "objects", "unique_files", "cases", "bytes")
    require(
        all(row[key] == mr[key] for key in fixed)
        and row["objects"] == row["pending_at_import"] == row["needs_review"] == 100000
        and row["auto_clean"] == row["release_requests"] == 0
        and row["trust_basis"] == "LOCAL_SNAPSHOT",
        "门户复演选集、质检或信任依据不符",
    )
    require(
        row["folded_requests"] == row["full_stage_reads"] == 0
        and row["page_requests"] == [50, 50]
        and row["leakage"] == "SUBJECT_SPLIT_LEAKAGE"
        and 513 <= row["checked_files"] <= 1024
        and 0 < row["file_bytes"] < row["bytes"]
        and (row["lower_bytes"], row["upper_bytes"], row["changed_rejected"]) == (320, 224, 3)
        and all(row[k] > 0 for k in ("shard_bytes", "upload_ns", "stage_ns", "commit_ns")),
        "审阅分页、病例隔离或单病例抽检不符",
    )


def review_plan(rows):
    unique(
        ((r["n"], r["condition"]) for r in rows),
        [(3000, "prior"), (3000, "current"), (100000, "current")],
        "质检查询诊断",
    )
    for r in rows:
        require(
            r["passed"] * 10 == r["n"]
            and r["elapsed_ns"] > 0
            and r["loops"] > 0
            and min(r["shared_hits"], r["shared_reads"]) >= 0
            and type(r["audit_index"]) is bool,
            "质检查询计数或观测缺项",
        )


def check_cpu(rows, cache, real):
    raw = (HERE / "checksum-plan.json").read_bytes()
    config = orjson.loads(raw)
    unique(
        ((r["group"], r["repeat"]) for r in rows),
        product(config["groups"], range(config["repeats"])),
        "合批复查",
    )
    volumes = defaultdict(set)
    for snapshot in cache:
        for batch in snapshot["rows"]:
            volumes["synthetic"].add(sum(x[3] for x in batch["samples"]))
    for snapshot in real:
        for batch in snapshot["reads"]:
            volumes[snapshot["group"]].add(sum(x[3] for x in batch["samples"]))
    for r in rows:
        require(
            r["design"] == hashlib.sha256(raw).hexdigest()
            and r["requests"] == config["groups"][r["group"]]
            and r["calls"] == r["loops"] * r["requests"]
            and r["processed_bytes"] == r["bytes"] * r["loops"] >= config["minimum_bytes"]
            and volumes[r["group"]] == {r["bytes"]}
            and r["cpu_ns"] > 0,
            "合批复查输入变化",
        )


def restore(rows):
    unique((r["repeat"] for r in rows), range(PLAN["e2"]["repeats"]), "差异恢复")
    for r in rows:
        require(
            len({x["scenario"] for x in r["labels"]}) == len(r["labels"]) == 10
            and all(x["actual"] == x["expected"] for x in r["labels"])
            and set(r["blocked"]) == {"ANNOTATION_TARGET_MISSING", "ANNOTATION_TARGET_STALE"}
            and r["commits"] == 3
            and r["root_equal"]
            and r["manifest_distinct"]
            and r["replay"] == "PASS"
            and r["retained_edits"] == 1,
            "恢复结果异常",
        )


def published(rows, proofs):
    unique((r["repeat"] for r in rows), range(PLAN["e4"]["repetitions"]), "发布")
    required = {
        "missing_parent": "INCOMPLETE",
        "missing_parent_manifest": "INCOMPLETE",
        "missing_target": "INCOMPLETE",
        "manifest_changed": "MANIFEST_MISMATCH",
        "changeset_changed": "CHANGESET_MISMATCH",
        "file_changed": "FILE_MISMATCH",
        "root_changed": "OFFLINE_DIGEST_DIFFERENT",
        "parent_changed": "OFFLINE_DIGEST_DIFFERENT",
        "commitment_changed": "OFFLINE_DIGEST_DIFFERENT",
    }
    for r in rows:
        require(
            r["validators"] == 4
            and r["network"] == 133704
            and r["event_counts"] == [1, 1, 1]
            and r["heights"][0] < r["heights"][1] < r["heights"][2]
            and r["reconciliation"]["status"] == "RECONCILE_FAILED",
            "四节点结果不符",
        )
        faults = r["verification"]["faults"]
        require(
            len(faults) == len(required)
            and {i["case"]: i["status"] for i in faults} == required
            and all(i["located"] for i in faults),
            "缺证、损坏或承诺定位不符",
        )
    spec = (HERE / "e4b-plan.json").read_bytes()
    config = orjson.loads(spec)
    lookup = config["withdrawal"]
    reps = config["repeats"]
    unique(
        (r["run"] for r in proofs),
        [f"scale-{n}" for n in PLAN["sizes"]]
        + [f"history-{d}-{i}" for d in lookup["depths"] for i in range(reps)],
        "抽检与撤回",
    )
    for r in proofs:
        archive = r["archive"]
        require(
            archive["archive_nodes"] == r.get("depth", 1)
            and min(
                archive[k]
                for k in (
                    "descriptor_bytes",
                    "payload_bytes",
                    "zip_bytes",
                    "zip_objects",
                    "zip_resolve_ns",
                    "zip_download_ns",
                    "zip_check_ns",
                )
            )
            > 0,
            "缺少 ZIP 自包含证据成本",
        )
        require(r["design"] == hashlib.sha256(spec).hexdigest(), "抽检方案不符")
        if "depth" in r:
            data = r["impact"]
            require(
                data["commits"] == r["depth"]
                and data["related"] == lookup["linked"]
                and r["controls"] == lookup["negative"]
                and data["false_positive"] == data["false_negative"] == 0
                and [x[0] for x in r["reads"]] == ["ORIGIN", "LOCAL"],
                "撤回反查或后续取件异常",
            )
        else:
            unique((s["repeat"] for s in r["samples"]), range(reps), "同版本核验次数")
            for s in r["samples"]:
                require(
                    s["changed_rejected"] == 3
                    and s["full_ns"] > 0
                    and s["proof_jcs_bytes"] > s["lower_bytes"] + s["upper_bytes"]
                    and s["shard_bytes"] > 0,
                    "证明或全验计量缺项",
                )
                if r["n"] == 100000:
                    require(
                        (s["lower_bytes"], s["upper_bytes"]) == (320, 224), "十万成员证明结构不符"
                    )


def online(rows, pilot=False):
    raw = (HERE / "online-plan.json").read_bytes()
    cfg = orjson.loads(raw)
    limit = cfg["budget"]
    if pilot:
        expected = [(cfg["pilot"]["size"], 0, depth) for depth in cfg["pilot"]["depths"]]
    else:
        expected = [
            (int(size), idx, depth)
            for size, depths in cfg["milestones"].items()
            for idx in range(cfg["repeats"])
            for depth in depths
        ]
        expected.append((limit["size"], limit["repeat"], limit["depth"]))
    unique(((r["n"], r["repeat"], r["depth"]) for r in rows), expected, "在线取证")
    require(len({r["unique_bytes"] for r in rows}) == 1, "物理文件总字节变化")
    for row in rows:
        h = row["depth"]
        first = row["first"]
        bundle = row["archive"]
        phases = row["stages"]
        samples = row["commit_samples_ns"]
        require(
            row["design"] == hashlib.sha256(raw).hexdigest()
            and row["unique_files"] == cfg["unique_files"]
            and row["cases"] == cfg["subjects"]
            and row["change_count"] == h * row["n"] * cfg["permille"] // 1000
            and len(samples) == h
            and min(samples) > 0
            and sum(samples) == row["history_ns"]
            and row["events"] == 1,
            "在线取证历史条件不符",
        )
        require(
            list(phases) == cfg["checkpoint_order"]
            and min(v["elapsed_ns"] for v in phases.values()) > 0
            and row["publish"]["polls"][-1][0] == "CONFIRMED"
            and 0 < first["accepted_ns"] < first["ready_ns"] < first["total_ns"]
            and first["ready_ns"] + first["retry_ns"] == first["total_ns"]
            and bundle["archive_nodes"] == h + 1
            and bundle["zip_objects"] >= (h + 1) * 2 + cfg["subjects"]
            and min(bundle.values()) > 0
            and row["replay_ns"] > 0,
            "在线取证阶段顺序、首次登记或包覆盖不完整",
        )
        for stage, op in (
            ("publication", "Worker.ReleaseCheck"),
            ("lazy_registration", "Worker.EvidenceReplay"),
            ("lazy_registration", "Api.EvidenceReplay"),
            ("ready_registration", "Api.EvidenceReplay"),
            ("anchored_replay", "Worker.EvidenceReplay"),
        ):
            require(
                phases[stage]["observations"].get(op, {}).get("calls", 0) >= 1,
                "在线取证缺少阶段观测 " + stage + "/" + op,
            )


def evidence_controls(rows):
    expected = {
        ("EVIDENCE_REPLAY", "denied"): ("INCOMPLETE", "ACCESS_DENIED"),
        ("EVIDENCE_REPLAY", "offline"): ("INCOMPLETE", "UNREACHABLE"),
        ("EVIDENCE_REPLAY", "changed"): ("EVIDENCE_MISMATCH", "NOT_CHECKED"),
        ("FULL", "short"): ("FILE_MISMATCH", "AVAILABLE"),
        ("FULL", "denied"): ("INCOMPLETE", "ACCESS_DENIED"),
        ("FULL", "rpc_timeout"): ("INCOMPLETE", "UNREACHABLE"),
    }
    for row in rows:
        actual = {(scope, case): (status, reason) for scope, case, status, reason in row["checks"]}
        require(
            row["missing_current"] == "RETRYABLE"
            and row["missing_ancestor"] == "INCOMPLETE"
            and row["blocked_input"] == "EVIDENCE_UNAVAILABLE"
            and row["restored_input_count"] == row["events"] == 1
            and row["final"] == "PASS"
            and row["archive"]["archive_nodes"] == 3
            and len(row["checks"]) == len(expected)
            and actual == expected,
            "独立故障对照不符合预期",
        )


NAMES = (
    "versions",
    "widths",
    "competition",
    "l0",
    "id-order",
    "e1e",
    "real-read",
    "large-review",
    "review-plan",
    "checksum",
    "e2",
    "e3",
    "sensitivity",
    "e4",
    "e4b",
    "online",
    "evidence-controls",
    "monitor",
)
DEST = ROOT / "docs/reviews/stage3/raw"


def interruptions(directory):
    """只摘出失败的组别和有限枚举。进程消息、堆栈及完整请求均不进入公开记录。"""
    allowed = {
        "trial": r"real_read|competition|versions|L0|E3|e4-[0-4]|online-10{3,5}-[0-4]"
        r"|e4b-(?:history-(?:10|100)-[0-4]|scale-10{3,5})",
        "error": r"AssertionError|TypeError|URLError|ValueError|RuntimeError|OSError|TimeoutError"
        r"|VerificationFailure|ConnectionError|CalledProcessError|TimeoutExpired|subprocess",
        "utc": FORMATS["utc"],
        "revision": FORMATS["revision"],
        "plan_sha256": r"[0-9a-f]{64}",
        "run": FORMATS["run"],
        "group": r"mr|mixed",
        "scope": r"FULL|EVIDENCE_REPLAY",
        "observed": r"PASS|INCOMPLETE|(?:FILE|EVIDENCE|CHANGESET|MANIFEST|MERKLE|CHAIN)_MISMATCH",
        "step": r"restore_file",
        "evidence_source": r"process_log",
    }
    allowed["expected"] = allowed["observed"]
    rows = []
    for sub in ("", "compose-trial", "sensitivity", "standalone"):
        for raw in existing(directory / sub / "failures.jsonl"):
            require(
                {"utc", "revision", "trial", "error"} <= raw.keys(),
                "失败记录缺少组别或运行身份",
            )
            item = {}
            for field, pattern in allowed.items():
                if field in raw:
                    value = raw[field]
                    require(
                        type(value) is str and re.fullmatch(pattern, value),
                        "失败记录需要复核的字段 " + field,
                    )
                    item[field] = value
            if "pilot" in raw:
                require(type(raw["pilot"]) is bool, "试跑标识必须为布尔值")
                item["pilot"] = raw["pilot"]
            if directory == DEST:
                require(item == raw, "公开失败记录含非白名单字段")
            rows.append(item)
    return sorted(rows, key=lambda row: row["utc"])


def read(directory):
    dataset = {}
    for name in NAMES:
        path = directory / (name + ".jsonl")
        if directory != DEST:
            if name == "sensitivity":
                path = directory / "sensitivity/e3.jsonl"
            elif name in ("large-review", "review-plan"):
                path = directory / "standalone" / path.name
            elif (
                name in ("e4", "e4b", "e2", "evidence-controls", "online")
                and (directory / "compose-trial" / path.name).is_file()
            ):
                path = directory / "compose-trial" / path.name
        require(path.is_file(), name + " 缺少正式采集文件")
        rows = existing(path)
        require(
            rows and all(row["revision"] and row["utc"] for row in rows), name + " 缺少运行标识"
        )
        safe(rows)
        dataset[name] = rows
    versions(dataset["versions"], dataset["competition"], dataset["l0"], dataset["id-order"])
    check_widths(dataset["widths"])
    authorized(dataset["e1e"], dataset["real-read"])
    review(dataset["large-review"], dataset["real-read"])
    review_plan(dataset["review-plan"])
    check_cpu(dataset["checksum"], dataset["e1e"], dataset["real-read"])
    hashes(dataset["e3"], dataset["sensitivity"])
    restore(dataset["e2"])
    published(dataset["e4"], dataset["e4b"])
    online(dataset["online"])
    evidence_controls(dataset["evidence-controls"])
    for entry in dataset["monitor"]:
        require(
            entry["series"]["5"] == 4
            and len(entry["series"]) == 6
            and min(entry["series"].values()) > 0,
            "监控面板缺失",
        )
    failures = interruptions(directory)
    if failures:
        dataset["failures"] = failures
    return dataset


def output(dataset):
    DEST.mkdir(parents=True, exist_ok=True)
    for tag, rows in dataset.items():
        require(tag in NAMES or tag == "failures", "未知记录类型")
        target = DEST / (tag + ".jsonl")
        payload = b"".join(orjson.dumps(r) + b"\n" for r in rows)
        require(not target.is_symlink(), "不能写入符号链接")
        if target.exists():
            require(target.read_bytes() == payload, "请先复核现有记录的差异，禁止覆盖")
        else:
            with target.open("xb") as destination:
                destination.write(payload)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEST)
    parser.add_argument("--copy-checked", action="store_true")
    args = parser.parse_args()
    directory = args.source.resolve(strict=True)
    dataset = read(directory)
    if args.copy_checked:
        require(not directory.is_relative_to(ROOT), "仅从独立采集目录导入")
        output(dataset)
        require(read(DEST) == dataset, "写入记录内容不符")
    for key, rows in dataset.items():
        print(key, len(rows))
    print("覆盖、取值、摘要和字段校验通过")
