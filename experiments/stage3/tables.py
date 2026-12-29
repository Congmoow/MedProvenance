"""从通过核验的原始记录生成表格。每个汇总量保留样本数和分母。"""

from __future__ import annotations

import csv
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLAN, rank, require  # noqa: E402
from models import trends  # noqa: E402
from records import DEST, read  # noqa: E402

OUT = DEST.parent / "tables"
MIB = 2**20


def groups(rows, *keys):
    result = defaultdict(list)
    for r in rows:
        result[tuple(r[k] for k in keys)].append(r)
    yield from sorted(result.items())


def mid(items):
    return rank(list(items), 50)


def hashes(rows, extra):
    for kind, records in (("planned", rows), ("sensitivity", extra)):
        for (sample, algorithm, engine), data in groups(records, "sample", "algorithm", "engine"):
            for phase in PLAN["e3"]["order"]:
                batch = [r[phase] for r in data]
                elapsed = [r["wall_ns"] for r in batch]
                yield dict(
                    batch=kind,
                    sample=sample,
                    algorithm=algorithm,
                    engine=engine,
                    phase=phase,
                    repeats=len(batch),
                    files=data[0]["objects"],
                    cases=data[0]["cases"],
                    bytes=data[0]["bytes"],
                    prep_ms=mid(r["prep_ns"] for r in data) / 1e6,
                    wall_ms=mid(elapsed) / 1e6,
                    minimum_ms=min(elapsed) / 1e6,
                    maximum_ms=max(elapsed) / 1e6,
                    cpu_ms=mid(r["cpu_ns"] for r in batch) / 1e6,
                    peak_mib=mid(r["peak_bytes"] for r in batch) / MIB,
                    per_file_io_us=mid(r["io_ns"] for r in batch) / data[0]["objects"] / 1e3,
                    per_file_digest_us=mid(r["hash_ns"] for r in batch) / data[0]["objects"] / 1e3,
                    file_p50_us=mid(r["file_p50_ns"] for r in batch) / 1e3,
                    file_p95_us=mid(r["file_p95_ns"] for r in batch) / 1e3,
                    mib_s=mid(r["mib_per_second"] for r in batch),
                    files_s=mid(r["files_per_second"] for r in batch),
                )


def version_table(rows):
    for (n, h, rate, growth), data in groups(rows, "n", "depth", "permille", "growth"):

        def summed(key, skip=0, data=data):
            return mid(sum(x[key] for x in item["versions"][skip:]) for item in data)

        def timing(key, data=data):
            return mid(x["totals"][key]["wall_ns"] for x in data) / 1e6

        def saving(first, second, skip=0, data=data):
            return mid(
                1
                - sum(x[second] for x in r["versions"][skip:])
                / sum(x[first] for x in r["versions"][skip:])
                for r in data
            )

        yield dict(
            n=n,
            depth=h,
            permille=rate,
            growth=growth,
            repeats=len(data),
            nt=data[0]["nt"],
            changed=data[0]["changed"],
            copy_bytes=summed("full_bytes"),
            unique_bytes=summed("new_file_bytes"),
            flat_bytes=summed("flat_bytes"),
            shard_bytes=summed("shard_bytes"),
            delta_bytes=summed("changeset_bytes"),
            content_saving=saving("full_bytes", "new_file_bytes"),
            subsequent_saving=saving("full_bytes", "new_file_bytes", 1),
            shard_write_saving=saving("flat_bytes", "shard_bytes", 1),
            reuse_fraction=mid(
                sum(v["reused"] for v in r["versions"][1:])
                / sum(v["reused"] + v["rebuilt"] for v in r["versions"][1:])
                for r in data
            ),
            full_copy_ms=timing("file_copy"),
            cas_ms=timing("file_cas"),
            build_root_ms=timing("root"),
            diff_ms=timing("diff"),
            materialize_ms=timing("materialize"),
            snapshots_ms=timing("snapshot"),
            serial_flat_ms=timing("flat_manifest"),
            serial_shard_ms=timing("shard_manifest"),
            bundle_bytes=mid(r["bundle_bytes"] for r in data),
            assembly_ms=mid(r["bundle_ns"] for r in data) / 1e6,
            replay_ms=mid(r["replay_ns"] for r in data) / 1e6,
            replay_cpu_ms=mid(r["replay_cpu_ns"] for r in data) / 1e6,
            replay_io_ms=mid(r["open_ns"] for r in data) / 1e6,
            replay_bytes=mid(r["read_bytes"] for r in data),
            file_check_ms=mid(r["file_check_ns"] for r in data) / 1e6,
            peak_mib=mid(r["peak_bytes"] for r in data) / MIB,
        )


def operations(records):
    for name in ("e1e", "e4", "e4b"):
        totals = defaultdict(Counter)
        for r in records[name]:
            for key, row in r["observations"].items():
                totals[key].update(row)
        for key, data in sorted(totals.items()):
            yield dict(
                study=name,
                operation=key,
                calls=data["calls"],
                failed=data["failures"],
                mean_ms=data["elapsed_ns"] / data["calls"] / 1e6,
            )


def summarize(data):
    result = {
        "versions": list(version_table(data["versions"])),
        "widths": list(width_table(data["widths"])),
        "history": list(history(data["versions"])),
        "lookups": list(lookups(data["versions"])),
        "contention": list(contention(data["competition"])),
        "l0": list(l0(data["l0"])),
        "uuid": list(ids(data["id-order"])),
        "uuid-workload": list(order_cost(data["id-order"])),
        "cache": list(cache(data["e1e"])),
        "real": list(local(data["real-read"])),
        "checksum": list(checksum(data["checksum"])),
        "diff": list(diffs(data["e2"])),
        "classification": list(classification(data["e2"])),
        "hashes": list(hashes(data["e3"], data["sensitivity"])),
        "workflow": list(workflow(data["e4"])),
        "faults": list(faults(data["e4"])),
        "proofs": list(proofs(data["e4b"])),
        "withdrawal": list(withdrawal(data["e4b"])),
        "bundles": [dict(run=r["run"], **r["archive"]) for r in data["e4b"]],
        "online": list(online(data["online"])),
        "online-stages": list(online_stages(data["online"])),
        "operations": list(operations(data)),
    }
    result["fits"] = list(trends(data))
    return result


def save(summary, target):
    target.mkdir(exist_ok=True, parents=True)
    for name, rows in summary.items():
        require(rows and all(list(row) == list(rows[0]) for row in rows), name + " 汇总表缺项")
        with (target / (name + ".csv")).open("w", encoding="utf8", newline="") as dest:
            writer = csv.DictWriter(dest, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow(
                    {k: format(v, ".9g") if isinstance(v, float) else v for k, v in row.items()}
                )


def width_table(rows):
    for (key,), data in groups(rows, "condition"):
        cfg = data[0]["config"]
        yield dict(
            condition=key,
            repeats=len(data),
            n=cfg["N"],
            cases=data[0]["unique_files"],
            path_padding=cfg["PathPadding"],
            metadata_padding=cfg["MetadataPadding"],
            file_size=cfg["FileBytes"],
            file_check_ms=mid(q["file_check_ns"] for q in data) / 1e6,
            file_cpu_ms=mid(q["file_cpu_ns"] for q in data) / 1e6,
            commit_ms=mid(q["elapsed_ns"] for q in data) / 1e6,
            client_cpu_ms=mid(q["client_cpu_ns"] for q in data) / 1e6,
            setup_ms=mid(q["setup_ns"] for q in data) / 1e6,
            **{
                name: mid(q[name] for q in data)
                for name in (
                    "unique_bytes",
                    "top_bytes",
                    "shard_bytes",
                    "changeset_bytes",
                    "path_bytes",
                    "metadata_text_bytes",
                    "member_tuple_bytes",
                    "heap_bytes",
                    "index_bytes",
                    "toast_bytes",
                    "relations_bytes",
                    "wal_bytes",
                    "db_growth_bytes",
                    "pg_read_bytes",
                    "pg_write_bytes",
                    "attempted_store_bytes",
                    "persisted_store_bytes",
                    "read_store_bytes",
                )
            },
        )


def cache(rows):
    for bundle in rows:
        for (source,), records in groups(bundle["rows"], "source"):
            samples = [v for item in records for v in item["samples"]]
            latency = [r[0] for r in samples]
            yield dict(
                n=bundle["n"],
                source=source,
                unique_files=bundle["unique_files"],
                cases=bundle["cases"],
                auto_clean=bundle["auto_clean"],
                needs_review=bundle["needs_review"],
                repeats=len(records),
                requests=len(samples),
                median_ms=mid(latency) / 1e6,
                p95_ms=rank(latency, 95) / 1e6,
                resolution_ms=mid(r["resolution_ns"] for r in records) / 1e6,
                first_ms=mid(r["first_verified_member_ns"] for r in records) / 1e6,
                reader_cpu_ms=mid(r["reader_cpu_ns"] for r in records) / 1e6,
                sha_cpu_ms=mid(r["independent_sha_cpu_ns"] for r in records) / 1e6,
                view_bytes=mid(r["view_bytes"] for r in records),
                proof_bytes=mid(x[1] for x in samples),
                siblings_bytes=mid(x[2] for x in samples),
                mean_file_bytes=statistics.mean(x[3] for x in samples),
            )


def local(rows):
    for r in rows:
        for (mode,), sets in groups(r["reads"], "mode"):
            samples = [v for record in sets for v in record["samples"]]
            delays = [x[0] for x in samples]
            yield dict(
                group=r["group"],
                mode=mode,
                files=r["objects"],
                cases=r["cases"],
                bytes=r["bytes"],
                pending=r["pending_at_import"],
                transport_retries=r.get("transport_retries", 0),
                auto_clean=r["auto_clean"],
                needs_review=r["needs_review"],
                upload_s=r["upload_ns"] / 1e9,
                commit_s=r["commit_ns"] / 1e9,
                export_s=r["full"]["ready_ns"] / 1e9,
                archive_bytes=r["full"]["archive_bytes"],
                whole_ttfb_ms=r["full"]["download_ttfb_ns"] / 1e6,
                whole_download_s=r["full"]["transfer_ns"] / 1e9,
                whole_verify_s=r["full"]["unpack_verify_ns"] / 1e9,
                whole_frame_s=r["full"]["first_frame_ns"] / 1e9,
                whole_s=r["full"]["elapsed_ns"] / 1e9,
                subset=sets[0]["checked"],
                repeats=len(sets),
                requests=len(samples),
                first_frame_ms=mid(v["first_frame_ns"] for v in sets) / 1e6,
                median_ms=mid(delays) / 1e6,
                p95_ms=rank(delays, 95) / 1e6,
                subset_ms=mid(v["elapsed_ns"] for v in sets) / 1e6,
                client_cpu_ms=mid(v["cpu_ns"] for v in sets) / 1e6,
                sha_cpu_ms=mid(sum(x[4] for x in v["samples"]) for v in sets) / 1e6,
                view_bytes=mid(v["view_bytes"] for v in sets),
                proof_bytes=mid(sum(x[1] for x in v["samples"]) for v in sets),
                file_bytes=mid(sum(x[3] for x in v["samples"]) for v in sets),
                alerts=sum(x[5] for x in samples),
            )


def checksum(rows):
    for (group,), items in groups(rows, "group"):
        first = items[0]
        yield dict(
            group=group,
            repeats=len(items),
            members=first["requests"],
            passes=first["loops"],
            calls=first["calls"],
            verified_bytes=first["processed_bytes"],
            cpu_us_per_item=mid(r["cpu_ns"] / r["calls"] for r in items) / 1e3,
            cpu_ms_per_selected_set=mid(r["cpu_ns"] / r["loops"] for r in items) / 1e6,
            elapsed_ms_per_selected_set=mid(r["elapsed_ns"] / r["loops"] for r in items) / 1e6,
        )


def diffs(rows):
    for (scenario,), data in groups([v for r in rows for v in r["labels"]], "scenario"):
        yield dict(
            scenario=scenario,
            expected=data[0]["expected"],
            n=len(data),
            correct=sum(v["expected"] == v["actual"] for v in data),
            false_positive=sum(
                v["expected"] == "UNCHANGED" and v["actual"] != "UNCHANGED" for v in data
            ),
            false_negative=sum(
                v["actual"] == "UNCHANGED" and v["expected"] != "UNCHANGED" for v in data
            ),
            wrong_class=sum(
                v["expected"] != v["actual"] and "UNCHANGED" not in [v["expected"], v["actual"]]
                for v in data
            ),
        )


def classification(rows):
    labels = [entry for row in rows for entry in row["labels"]]
    classes = {entry["expected"] for entry in labels} | {entry["actual"] for entry in labels}
    for name in sorted(classes):
        predicted = sum(entry["actual"] == name for entry in labels)
        actual = sum(entry["expected"] == name for entry in labels)
        tp = sum(entry["expected"] == entry["actual"] == name for entry in labels)
        yield dict(
            label=name,
            expected=actual,
            predicted=predicted,
            true_positive=tp,
            false_positive=predicted - tp,
            false_negative=actual - tp,
            precision=tp / predicted if predicted else None,
            recall=tp / actual if actual else None,
            f1=2 * tp / (actual + predicted),
        )


def workflow(rows):
    for r in rows:
        yield dict(
            repeat=r["repeat"],
            recovery_ms=r["recovery"]["recovery_ns"] / 1e6,
            progress_ms=r["three_node_progress_ns"] / 1e6,
            rejoin_ms=r["rejoin_ns"] / 1e6,
            publish_ms=r["publish"]["duration_ns"] / 1e6,
            commit_to_publish_ms=r["publish"]["commit_created_to_publish_ns"] / 1e6,
            chain_pending_ms=r["publish"]["submitted_ns"] / 1e6,
            replay_ms=r["verification"]["replay_ns"] / 1e6,
            full_ms=r["verification"]["full_ns"] / 1e6,
            restored_ms=r["verification"]["restored_ns"] / 1e6,
            registration_ms=r["registration"]["total_ns"] / 1e6,
            registration_ready_ms=r["registration"]["ready_ns"] / 1e6,
            registration_retry_ms=r["registration"]["retry_ns"] / 1e6,
            reconcile_failure_ms=r["reconciliation"]["duration_ns"] / 1e6,
            events=sum(r["event_counts"]),
            duplicates=sum(max(0, n - 1) for n in r["event_counts"]),
        )


def faults(rows):
    for (label,), data in groups([x for r in rows for x in r["verification"]["faults"]], "case"):
        yield dict(
            scenario=label,
            status=data[0]["status"],
            n=len(data),
            located=sum(x["located"] for x in data),
            p50_ms=mid(x["elapsed_ns"] for x in data) / 1e6,
        )


def proofs(rows):
    for r in sorted([x for x in rows if "n" in x], key=lambda x: x["n"]):
        trials = r["samples"]
        yield dict(
            n=r["n"],
            cases=r["cases"],
            files=r["unique_files"],
            repeats=len(trials),
            publish_ms=r["publish"]["duration_ns"] / 1e6,
            lower_bytes=mid(x["lower_bytes"] for x in trials),
            upper_bytes=mid(x["upper_bytes"] for x in trials),
            canonical_bytes=mid(x["proof_jcs_bytes"] for x in trials),
            response_bytes=mid(x["response_bytes"] for x in trials),
            shard_bytes=mid(x["shard_bytes"] for x in trials),
            whole_case_payload=mid(
                x["shard_bytes"] + x["case_listing_bytes"] + x["response_bytes"] for x in trials
            ),
            proof_ms=mid(x["offline_proof_ns"] for x in trials) / 1e6,
            shard_ms=mid(x["offline_shard_ns"] for x in trials) / 1e6,
            with_requests_ms=mid(x["total_ns"] for x in trials) / 1e6,
            full_ms=mid(x["full_ns"] for x in trials) / 1e6,
            full_first_ms=trials[0]["full_ns"] / 1e6,
            negative_rejected=sum(x["changed_rejected"] for x in trials),
        )


def withdrawal(rows):
    for (h,), data in groups([x for x in rows if "depth" in x], "depth"):
        yield dict(
            depth=h,
            repeats=len(data),
            total_impacted=sum(x["impact"]["related"] for x in data),
            controls=sum(x["controls"] for x in data),
            false_positive=sum(x["impact"]["false_positive"] for x in data),
            false_negative=sum(x["impact"]["false_negative"] for x in data),
            lookup_ms=mid(x["impact"]["lookup_ns"] for x in data) / 1e6,
            clean_commit_ms=mid(x["impact"]["redact_ns"] for x in data) / 1e6,
            original_registration_ms=mid(x["first"]["total_ns"] for x in data) / 1e6,
            publish_new_ms=mid(x["after"]["duration_ns"] for x in data) / 1e6,
            renewal_ms=mid(x["renewal"]["total_ns"] for x in data) / 1e6,
            origin_ms=mid(x["reads"][0][2] for x in data) / 1e6,
            local_ms=mid(x["reads"][1][2] for x in data) / 1e6,
        )


def online(rows):
    for (n, h), data in groups(rows, "n", "depth"):
        # 状态轮询只能给出 PENDING 结束时刻的上下界，不能把首次观测当成事务时钟。
        lower = []
        upper = []
        for row in data:
            polls = row["publish"]["polls"]
            lower.append(polls[0][1] if polls[0][0] == "PENDING" else 0)
            upper.append(next(elapsed for state, elapsed in polls if state != "PENDING"))
        yield dict(
            n=n,
            depth=h,
            repeats=len(data),
            prefix_rebuilt=sum(r["prefix_rebuilt"] for r in data),
            changes=data[0]["change_count"],
            physical_bytes=data[0]["unique_bytes"],
            history_s=mid(r["history_ns"] for r in data) / 1e9,
            publish_ms=mid(r["publish"]["duration_ns"] for r in data) / 1e6,
            pending_last_ms=mid(lower) / 1e6,
            first_other_ms=mid(upper) / 1e6,
            submitted_ms=mid(r["publish"]["submitted_ns"] for r in data) / 1e6,
            first_ready_ms=mid(r["first"]["ready_ns"] for r in data) / 1e6,
            first_retry_ms=mid(r["first"]["retry_ns"] for r in data) / 1e6,
            first_total_ms=mid(r["first"]["total_ns"] for r in data) / 1e6,
            warm_ms=mid(r["stages"]["ready_registration"]["elapsed_ns"] for r in data) / 1e6,
            replay_ms=mid(r["replay_ns"] for r in data) / 1e6,
            zip_resolve_ms=mid(r["archive"]["zip_resolve_ns"] for r in data) / 1e6,
            zip_download_ms=mid(r["archive"]["zip_download_ns"] for r in data) / 1e6,
            zip_check_ms=mid(r["archive"]["zip_check_ns"] for r in data) / 1e6,
            descriptor_bytes=mid(r["archive"]["descriptor_bytes"] for r in data),
            payload_bytes=mid(r["archive"]["payload_bytes"] for r in data),
            zip_bytes=mid(r["archive"]["zip_bytes"] for r in data),
            zip_objects=mid(r["archive"]["zip_objects"] for r in data),
            api_peak_mib=max(r["api_peak_bytes"] for r in data) / MIB,
            worker_peak_mib=max(r["worker_peak_bytes"] for r in data) / MIB,
        )


def online_stages(rows):
    for r in rows:
        for name, stage in r["stages"].items():
            counters = stage["observations"]
            item = dict(
                n=r["n"],
                depth=r["depth"],
                repeat=r["repeat"],
                phase=name,
                elapsed_ms=stage["elapsed_ns"] / 1e6,
                worker_cpu_ms=stage["worker_cpu_ns"] / 1e6,
                api_cpu_ms=stage["api_cpu_ns"] / 1e6,
                retries=stage["transport_retries"],
            )
            for key in (
                "Worker.ReleaseCheck",
                "Worker.ContentRead",
                "Worker.Digest",
                "Worker.ChainRpc",
                "Worker.EvidenceReplay",
                "Api.EvidenceReplay",
                "Api.ContentRead",
                "Signer.Signing",
            ):
                item[key + "_calls"] = counters.get(key, {}).get("calls", 0)
                item[key + "_ms"] = counters.get(key, {}).get("elapsed_ns", 0) / 1e6
            yield item


def history(rows):
    for (n, h, rate, growth), data in groups(rows, "n", "depth", "permille", "growth"):
        for (kind,), records in groups([s for v in data for s in v["index"]], "kind"):
            for name, mode in (("baseline", "full"), ("incremental", "warm"), ("restart", "cold")):
                selected = [v[name] for v in records]
                queries = [q for v in records for q in v["queries"] if q["mode"] == mode]
                samples = [ns for r in queries for ns in r["query_ns"]]
                yield dict(
                    n=n,
                    depth=h,
                    permille=rate,
                    growth=growth,
                    kind=kind,
                    mode=mode,
                    repeats=len(selected),
                    p50_ms=mid(v["wall_ns"] for v in selected) / 1e6,
                    p95_ms=rank([v["wall_ns"] for v in selected], 95) / 1e6,
                    max_working_set_mib=max(v["working_set"] for v in selected) / MIB,
                    full_over_route=mid(
                        r["baseline"]["wall_ns"] / r[name]["wall_ns"] for r in records
                    ),
                    cpu_ms=mid(v["cpu_ns"] for v in selected) / 1e6,
                    input_bytes=mid(v["read_bytes"] for v in selected),
                    output_bytes=mid(v["write_bytes"] for v in selected),
                    preparation_ms=mid(r["init"]["wall_ns"] for r in records) / 1e6
                    if mode == "warm"
                    else 0,
                    load_and_query_ms=mid(q["elapsed_ns"] for q in queries) / 1e6,
                    lookup_count=len(samples),
                    lookup_p50_us=mid(samples) / 1e3,
                    lookup_p95_us=rank(samples, 95) / 1e3,
                    events=queries[0]["events"],
                )


def lookups(rows):
    for (n, rate), data in groups(
        [x for x in rows if x["depth"] == 1 and not x["growth"]], "n", "permille"
    ):
        pairs = defaultdict(list)
        for r in data:
            for x, y in zip(r["queries"][::2], r["queries"][1::2], strict=True):
                require(x["mode"] == "flat" and y["mode"] == "shards", "查询路径顺序错误")
                pairs[y["scope"], y["q_per_mille"]].append((x, y))
        for (scope, q), entries in sorted(pairs.items()):
            (left, right) = zip(*entries, strict=True)
            cold = 1 - mid(y["cold_ns"] for y in right) / mid(x["cold_ns"] for x in left)
            write = mid(
                1 - x["versions"][1]["shard_bytes"] / x["versions"][1]["flat_bytes"] for x in data
            )
            flat_p95 = rank([x["verification_ns"] for x in left], 95)
            case_p95 = rank([x["verification_ns"] for x in right], 95)
            verify = case_p95 / flat_p95 - 1
            fraction = mid((x["decode_ns"] + x["lookup_ns"]) / x["cold_ns"] for x in left)
            cold_p95 = rank([x["cold_ns"] for x in left], 95) / 1e6
            limit = PLAN["e1c"]
            yield dict(
                n=n,
                permille=rate,
                scope=scope,
                query_permille=q,
                repeats=len(entries),
                selected=left[0]["selected"],
                case_count=mid(s["cases"] for s in right),
                flat_read_bytes=mid(x["read_bytes"] for x in left),
                case_read_bytes=mid(x["read_bytes"] for x in right),
                flat_cold_ms=mid(x["cold_ns"] for x in left) / 1e6,
                case_cold_ms=mid(x["cold_ns"] for x in right) / 1e6,
                flat_warm_p95_us=rank([t for x in left for t in x["warm_ns"]], 95) / 1e3,
                case_warm_p95_us=rank([t for x in right for t in x["warm_ns"]], 95) / 1e3,
                flat_verify_ms=mid(x["verification_ns"] for x in left) / 1e6,
                case_verify_ms=mid(x["verification_ns"] for x in right) / 1e6,
                cold_saving=cold,
                subsequent_write_saving=write,
                verification_regression=verify,
                flat_verify_p95_ms=flat_p95 / 1e6,
                case_verify_p95_ms=case_p95 / 1e6,
                flat_decode_lookup_fraction=fraction,
                flat_cold_p95_ms=cold_p95,
                flat_amplification=mid(x["read_bytes"] / x["selected_bytes"] for x in left),
                case_amplification=mid(x["read_bytes"] / x["selected_bytes"] for x in right),
                microbenchmark_meets_all=bool(
                    n == 100000
                    and rate <= 10
                    and q <= 10
                    and fraction >= limit["metadata_fraction_threshold"]
                    and cold_p95 >= limit["request_ms_threshold"]
                    and verify <= limit["verification_regression_limit"]
                    and cold >= limit["lookup_saving_target"]
                    and write >= limit["write_saving_target"]
                ),
            )


def contention(rows):
    prepared = [dict(**r, **{k: v for k, v in r["config"].items() if k != "repeat"}) for r in rows]
    for (n, w, overlap, refs, sync), data in groups(prepared, "N", "W", "Overlap", "Refs", "Sync"):
        jobs = [entry for d in data for entry in d["rows"]]
        attempts = [a for job in jobs for a in job["attempts"]]
        counters = Counter(x["result_code"] for x in jobs)

        def counter(key, data=data):
            return sum(x[key] for x in data)

        accepted = counters["COMMITTED"]
        cas = counter("cas_calls")
        durations = [v["elapsed_ns"] for v in jobs]
        win = [v["elapsed_ns"] for v in jobs if v["result_code"] == "COMMITTED"]
        lost = [v["elapsed_ns"] for v in jobs if v["result_code"] != "COMMITTED"]
        extra_attempts = len(attempts) - len(jobs)
        missed_lanes = 0
        for trial in data:
            used = {r["lane"] for r in trial["rows"]}
            committed = {r["lane"] for r in trial["rows"] if r["result_code"] == "COMMITTED"}
            missed_lanes += len(used - committed)
        yield dict(
            n=n,
            workers=w,
            overlap=overlap,
            refs=refs,
            sync=sync,
            repeats=len(data),
            jobs=len(jobs),
            succeeded=accepted,
            exhausted=counters["EXHAUSTED"],
            ref_moved=counters["SYNC_MOVED"],
            object_conflict=counters["OBJECT_CONFLICT"],
            object_conflict_rate=counters["OBJECT_CONFLICT"] / len(jobs),
            exhaustion_rate=counters["EXHAUSTED"] / len(jobs),
            active_refs_without_success=missed_lanes,
            attempts=len(attempts),
            retry_rate=extra_attempts / len(attempts),
            mean_retries=extra_attempts / len(jobs),
            attempts_per_success=len(attempts) / accepted if accepted else None,
            cas=cas,
            stopped_before_cas=sum(q["stale_during_preparation"] for q in jobs),
            stale_at_cas=counter("stale_at_cas"),
            cas_failure=counter("stale_at_cas") / cas if cas else None,
            successes_per_s=accepted * 1e9 / counter("elapsed_ns"),
            setup_ms=mid(r["setup_ns"] for r in data) / 1e6,
            p50_ms=mid(durations) / 1e6,
            p95_ms=rank(durations, 95) / 1e6,
            successful_p50_ms=mid(win) / 1e6 if win else None,
            successful_p95_ms=rank(win, 95) / 1e6 if win else None,
            unsuccessful_p50_ms=mid(lost) / 1e6 if lost else None,
            unsuccessful_p95_ms=rank(lost, 95) / 1e6 if lost else None,
            max_ms=max(durations) / 1e6,
            mean_wal_mib=counter("wal_bytes") / len(data) / MIB,
            wal_per_success=counter("wal_bytes") / accepted if accepted else None,
            mean_db_growth_mib=counter("db_growth_bytes") / len(data) / MIB,
            client_cpu_s=counter("client_cpu_ns") / 1e9,
            pg_cpu_s=counter("pg_cpu_seconds"),
            pg_read_bytes=counter("pg_read_bytes"),
            pg_write_bytes=counter("pg_write_bytes"),
            pg_peak_mib=max(x["pg_rss_sum_peak"] for x in data) / MIB,
            client_peak_mib=max(x["peak_bytes"] for x in data) / MIB,
            sampled_lock_s=counter("sampled_lock_ns") / 1e9,
            lock_polls=counter("lock_polls"),
            cas_attempt_ms=sum(x["cas_ns"] for x in attempts) / 1e6,
            prepare_ms=sum(x["prepare_ns"] for x in attempts) / 1e6,
            finalize_ms=sum(x["final_ns"] for x in attempts) / 1e6,
            copy_ms=sum(x["copy_ns"] for x in attempts) / 1e6,
            committed_member_rows=counter("committed_member_rows"),
            attempts_materialized=counter("attempts_materialized"),
            persisted_bytes=counter("persisted_store_bytes"),
            attempted_bytes=counter("attempted_store_bytes"),
        )


def l0(rows):
    for (n, mode, amount), data in groups(rows, "n", "mode", "amount"):
        yield dict(
            n=n,
            mode=mode,
            amount=amount,
            repeats=len(data),
            actual=data[0]["actual_mode"],
            before=data[0]["n0"],
            after=data[0]["nt"],
            change_fraction=amount / data[0]["n0"],
            upserts=data[0]["upserts"],
            deletions=data[0]["deletions"],
            manifest_bytes=mid(r["manifest_bytes"] for r in data),
            serializations=mid(r["entry_serializations"] for r in data),
            leaf_calls=mid(r["leaf_calls"] for r in data),
            internal_calls=mid(r["internal_calls"] for r in data),
            empty_calls=mid(r["empty_calls"] for r in data),
            reuse=mid(r["node_reuse"] for r in data),
            calls=mid(r["leaf_calls"] + r["internal_calls"] + r["empty_calls"] for r in data),
            baseline_calls=mid(r["baseline"]["sha256_calls"] for r in data),
            warm_cost_ms=mid(
                sum(
                    r[k]["wall_ns"]
                    for k in ("copy_cost", "update", "entry_update", "cached_manifest")
                )
                for r in data
            )
            / 1e6,
            full_cost_ms=mid(r["full_manifest"]["wall_ns"] + r["baseline"]["wall_ns"] for r in data)
            / 1e6,
            peak_mib=mid(x["peak_bytes"] for x in data) / MIB,
            **{
                key + suffix: mid(r[key][field] for r in data) / 1e6
                for field, suffix in (("wall_ns", "_ms"), ("cpu_ns", "_cpu_ms"))
                for key in (
                    "initial",
                    "copy_cost",
                    "update",
                    "baseline",
                    "entry_init",
                    "entry_update",
                    "cached_manifest",
                    "full_manifest",
                    "persist",
                    "load",
                    "verify",
                )
            },
        )


def ids(rows):
    for (mode,), data in groups(rows, "mode"):
        latencies = [ns for r in data for ns in r["latency_ns"]]
        yield dict(
            mode=mode,
            repeats=len(data),
            batches=sum(r["observations"] for r in data),
            eligible=sum(r["eligible"] for r in data),
            appended=sum(r["append"] for r in data),
            full_rebuild=sum(r["paths"].count("FULL_REBUILD") for r in data),
            mixed=sum(r["paths"].count("MIXED") for r in data),
            cold=sum(r["paths"].count("COLD") for r in data),
            p50_ms=mid(latencies) / 1e6,
            p95_ms=rank(latencies, 95) / 1e6,
        )


def order_cost(rows):
    # 固定七类到达顺序，每个真实测得的批次只计一次。这里不拟合生产环境的到达分布。
    by_path = defaultdict(list)
    for r in rows:
        for path, ns in zip(r["paths"], r["latency_ns"], strict=True):
            by_path[path].append(ns)
    all_samples = [v for samples in by_path.values() for v in samples]
    if not all_samples:
        return
    for path, values in [*sorted(by_path.items()), ("ALL", all_samples)]:
        yield dict(
            mode=path,
            batches=len(values),
            fraction=len(values) / len(all_samples),
            total_ms=sum(values) / 1e6,
            mean_ms=statistics.mean(values) / 1e6,
            p50_ms=mid(values) / 1e6,
            p95_ms=rank(values, 95) / 1e6,
            weighted_ms=sum(values) / len(all_samples) / 1e6,
        )


if __name__ == "__main__":
    results = summarize(read(DEST))
    save(results, OUT)
    print("汇总表格", len(results))
