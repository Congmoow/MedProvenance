"""原始单位下的单因素最小二乘拟合。规模标签、实际自变量及每点波动均保留。"""

import math
import statistics
from collections import defaultdict

from common import PLAN, rank, require

SIZES = PLAN["sizes"]


def fit(points):
    """每个规模只给回归线一个中位数，避免将同组内重复当作独立规模。"""
    ordered = sorted(points)
    require([n for n, _, _ in ordered] == SIZES, "规模拟合需要三个不同的计划规模")
    require(all(len(y) >= PLAN["repeats"] for _, _, y in ordered), "每个规模至少五次重复")
    xs = [x for _, x, _ in ordered]
    ys = [rank(observations, 50) for _, _, observations in ordered]
    require(len(set(xs)) > 1 and all(math.isfinite(v) for v in xs + ys), "自变量恒定或缺少有效测量")
    linear = statistics.linear_regression(xs, ys)
    total = sum((v - statistics.mean(ys)) ** 2 for v in ys)
    errors = [v - linear.intercept - linear.slope * x for x, v in zip(xs, ys, strict=True)]
    result = dict(
        points=len(xs),
        observations=sum(len(y) for _, _, y in ordered),
        slope=linear.slope,
        intercept=linear.intercept,
        r2=1 - sum(x * x for x in errors) / total if total else None,
    )
    for (n, x, values), y, residual in zip(ordered, ys, errors, strict=True):
        result.update(
            {
                f"x_{n}": x,
                f"repeats_{n}": len(values),
                f"value_{n}": y,
                f"min_{n}": min(values),
                f"max_{n}": max(values),
                f"sd_{n}": statistics.stdev(values),
                f"residual_{n}": residual,
            }
        )
    return result


def trends(data):
    experiments = defaultdict(lambda: defaultdict(list))

    def add(study, conditions, x_unit, metric, n, x, y):
        experiments[study, conditions, x_unit, metric][n].append((x, y))

    for row in data["versions"]:
        h = row["depth"]
        if row["growth"] or h not in (1, 10):
            continue
        n = row["n"]
        rate = row["permille"]
        conditions = f"H{h}-per_mille{rate}"
        cost = row["totals"]
        for name in ("materialize", "snapshot", "flat_manifest", "shard_manifest", "diff"):
            ms = cost[name]["wall_ns"] / 1e6
            add("E1", conditions, "members", name + "_ms", n, n, ms)
            if name in ("materialize", "snapshot", "diff"):
                add("E1", conditions, "members_log2_members", name + "_ms", n, n * math.log2(n), ms)
        add(
            "E1",
            conditions,
            "flat_bytes",
            "flat_manifest_ms",
            n,
            cost["flat_manifest"]["write_bytes"],
            cost["flat_manifest"]["wall_ns"] / 1e6,
        )
        add("E1", conditions, "members", "copy_bytes", n, n, cost["file_copy"]["write_bytes"])
        add("E1", conditions, "members", "unique_bytes", n, n, cost["file_cas"]["write_bytes"])
        add(
            "E4",
            conditions,
            "file_bytes",
            "file_check_ms",
            n,
            n * row["bytes_per_object"],
            row["file_check_ns"] / 1e6,
        )
        add("E4", conditions, "members", "replay_ms", n, n, row["replay_ns"] / 1e6)
        add(
            "E4",
            conditions,
            "replay_bytes",
            "replay_ms",
            n,
            row["read_bytes"],
            row["replay_ns"] / 1e6,
        )
        add("E4", conditions, "members", "bundle_bytes", n, n, row["bundle_bytes"])
        add("E4", conditions, "members", "peak_mib", n, n, row["peak_bytes"] / 2**20)
        variants = [conditions]
        if row["changed"] == 100 * h:
            variants.append(f"H{h}-fixed_delta100")
        for variant in variants:
            for item in row["index"]:
                for mode in ("baseline", "incremental", "restart"):
                    add(
                        "E1a",
                        variant + "-" + item["kind"],
                        "members",
                        mode + "_ms",
                        n,
                        n,
                        item[mode]["wall_ns"] / 1e6,
                    )
        if h == 1:
            for query in row["queries"]:
                subgroup = conditions + f"-{query['scope']}-q{query['q_per_mille']}-{query['mode']}"
                add("E1c", subgroup, "members", "locate_cold_ms", n, n, query["cold_ns"] / 1e6)
                add(
                    "E1c",
                    subgroup,
                    "members",
                    "locate_warm_ms",
                    n,
                    n,
                    rank(query["warm_ns"], 50) / 1e6,
                )
    for row in data["online"]:
        if row["depth"] not in (1, 10):
            continue
        n = row["n"]
        cond = "H" + str(row["depth"]) + "-per_mille10"
        for name, ns in (
            ("publish", row["publish"]["duration_ns"]),
            ("first", row["first"]["total_ns"]),
            ("ready_registration", row["stages"]["ready_registration"]["elapsed_ns"]),
            ("replay", row["replay_ns"]),
            ("zip_download", row["archive"]["zip_download_ns"]),
            ("zip_check", row["archive"]["zip_check_ns"]),
        ):
            add("E4-online", cond, "members", name + "_ms", n, n, ns / 1e6)
        add(
            "E4-online",
            cond,
            "payload_bytes",
            "replay_ms",
            n,
            row["archive"]["payload_bytes"],
            row["replay_ns"] / 1e6,
        )
    for row in data["l0"]:
        n = row["n"]
        mode = row["mode"]
        changes = row["amount"]
        if changes == PLAN["e1d"]["fixed_count"]:
            variant = mode + "-fixed_delta3"
        else:
            (rate,) = [
                p
                for p in PLAN["rates_per_mille"]
                if max(1, round(n * p / (1000 + p if mode == "append" else 1000))) == changes
            ]
            variant = mode + f"-per_mille{rate}"
        calls = row["leaf_calls"] + row["internal_calls"] + row["empty_calls"]
        elapsed = row["update"]["wall_ns"] / 1e6
        add("E1d", variant, "sha256_calls", "update_ms", n, calls, elapsed)
        add("E1d", variant, "delta_log2_members", "update_ms", n, changes * math.log2(n), elapsed)
        add("E1d", variant, "members", "initial_ms", n, n, row["initial"]["wall_ns"] / 1e6)
        add("E1d", variant, "members", "full_ms", n, n, row["baseline"]["wall_ns"] / 1e6)
    for row in data["e1e"]:
        n = row["n"]
        for sample in row["rows"]:
            latencies = [r[0] for r in sample["samples"]]
            for name, ns in (
                ("first", sample["first_verified_member_ns"]),
                ("p50", rank(latencies, 50)),
                ("p95", rank(latencies, 95)),
            ):
                add("E1e", sample["source"], "members", name + "_ms", n, n, ns / 1e6)
    for row in data["e3"]:
        if not row["sample"].startswith("prostatex/"):
            continue
        for phase in PLAN["e3"]["order"]:
            for label in ("cpu", "wall"):
                conditions = "-".join((row["algorithm"], row["engine"], phase))
                add(
                    "E3",
                    conditions,
                    "file_bytes",
                    label + "_ms",
                    row["objects"],
                    row["bytes"],
                    row[phase][label + "_ns"] / 1e6,
                )
    for row in data["e4b"]:
        if "n" in row:
            n = row["n"]
            for s in row["samples"]:
                for key in ("offline_proof", "offline_shard", "full"):
                    add("E4b", "fixed_snapshot", "members", key + "_ms", n, n, s[key + "_ns"] / 1e6)
    for (study, variant, x_unit, metric), by_size in sorted(experiments.items()):
        points = [
            (n, rank([x for x, _ in trials], 50), [v for _, v in trials])
            for n, trials in by_size.items()
        ]
        yield dict(study=study, variant=variant, x_unit=x_unit, metric=metric, **fit(points))
