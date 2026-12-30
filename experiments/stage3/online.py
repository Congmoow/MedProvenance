"""补测同一条历史不同深度上的发布、首次登记和实际 ZIP 取回成本。"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path

import orjson
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle_check import archive  # noqa: E402
from common import existing, identity, record, require, scratch, wall  # noqa: E402
from e1e import seed  # noqa: E402
from e4 import attempt_log, confirmed, first_input, release, verify  # noqa: E402
from metrics import Summary  # noqa: E402
from qbft import ResearchChain  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import poll  # noqa: E402
from run_b5 import experiment, registration  # noqa: E402
from services import artifacts, isolated  # noqa: E402
from transport import LocalTransport, post  # noqa: E402

SPEC = Path(__file__).with_name("online-plan.json").read_bytes()
DESIGN = hashlib.sha256(SPEC).hexdigest()
PARAMS = orjson.loads(SPEC)
TIMEOUT = PARAMS["per_operation_seconds"]


def histories(pilot):
    if pilot:
        yield PARAMS["pilot"]["size"], 0, PARAMS["pilot"]["depths"]
        return
    limit = PARAMS["budget"]
    for size, milestones in PARAMS["milestones"].items():
        for repeat in range(PARAMS["repeats"]):
            depths = list(milestones)
            if int(size) == limit["size"] and repeat == limit["repeat"]:
                depths.append(limit["depth"])
            yield int(size), repeat, depths


def minimum_free_gib(n, depths):
    """深历史按完整前缀备齐磁盘，已跳过的批次不计入下一条历史。"""
    limit = PARAMS["budget"]
    if n >= limit["size"]:
        if max(depths) >= limit["depth"]:
            return limit["min_free_gib"]
        # 十万成员常规组最多 11 个快照，沿用同规模并发实验的启动余量。
        return 20
    return 12


class Edits:
    def __init__(self):
        self.workspace = None
        self.chosen = []

    def capture(self, workspace, offset, states):
        require(self.workspace in (None, workspace), "意外切换工作区")
        self.workspace = workspace
        step = 1000 // PARAMS["permille"]
        self.chosen.extend(states[-offset % step :: step])

    def advance(self, c, current, depth):
        start = wall()
        w = self.workspace
        v = c.send(w)["lock_version"]
        # 总是修改同一批对象，目录名等长、文件字节与对象身份保持不变。
        changes = [
            edit(dict(x, relative_path=f"revision-{depth:03d}/" + x["relative_path"]))
            for x in self.chosen
        ]
        result = post(c, w + "/changes:batch", revision(v, items=changes))
        require(result["recorded_count"] == len(changes), "工作区变化数不符")
        staged = post(c, w + "/staging", revision(result["workspace_lock_version"], stage_all=True))
        require(len(staged["items"]) == len(changes), "暂存数错误")
        job = post(
            c,
            w + "/commit",
            revision(staged["workspace_lock_version"], message=f"移动 {depth}"),
            202,
        )
        commit = poll(c, job, timeout=TIMEOUT)
        path = f"/datasets/{current['dataset_id']}/commits/{commit['commit_id']}"
        head = c.send(path)
        delta = c.send(path + "/changeset?limit=1")
        require(
            head["parent_commit_id"] == current["id"]
            and delta["parent_manifest_digest"] == current["manifest_digest"]
            and delta["item_count"] == len(changes)
            and head["entry_count"] == current["entry_count"]
            and head["case_shard_count"] == PARAMS["subjects"],
            "分支、变更或提交规模不符",
        )
        return head, wall() - start


def cpu(proc):
    times = proc.cpu_times()
    return round((times.user + times.system) * 1e9)


class Meter:
    """进程 CPU 与每段结束时已导出的调用按差分记录。峰值覆盖进程至今的整个生命周期。"""

    def __init__(self, c, trace):
        self.c = c
        self.summary = Summary(trace)
        self.api = psutil.Process(c.stack.process.pid)
        self.worker = psutil.Process(c.stack.worker.pid)
        self.stages = {}

    def snapshot(self):
        self.summary.update()
        require(not self.summary.rejected, "服务观测含未核准字段")
        return {
            service + "." + op: (g["count"], g["ns"], g["errors"])
            for (service, op), g in self.summary.values.items()
        }

    def measure(self, label, action):
        self.c.token = self.c.stack.login("steward-1")["access_token"]
        before = self.snapshot()
        retries = self.c.transport.retries
        api, worker = cpu(self.api), cpu(self.worker)
        start = wall()
        result = action()
        stage = dict(
            elapsed_ns=wall() - start,
            api_cpu_ns=cpu(self.api) - api,
            worker_cpu_ns=cpu(self.worker) - worker,
            transport_retries=self.c.transport.retries - retries,
        )
        calls = {}
        for key, values in self.snapshot().items():
            a, b, d = before.get(key, (0, 0, 0))
            if values[0] != a:
                calls[key] = dict(
                    calls=values[0] - a, elapsed_ns=values[1] - b, failures=values[2] - d
                )
        self.stages[label] = dict(**stage, observations=calls)
        return result


def measure_point(c, chain, meter, current, chosen, depth):
    path = f"/datasets/{current['dataset_id']}/commits/{current['id']}"
    meter.stages.clear()
    row, timing = meter.measure("publication", lambda: release(c, path, timeout=TIMEOUT))
    root, _, timing["submitted_ns"] = confirmed(c, chain, current, row)
    require(root == current["merkle_root"], "独立事件根与提交不符")
    frozen, first = meter.measure(
        "lazy_registration", lambda: first_input(c, current, chosen, timeout=TIMEOUT)
    )
    digest = frozen["evidence_bundle_digest"]
    require(
        frozen["object_list"] == [chosen["object_id"]]
        and frozen["release_commitment_digest"] == row["commitment_digest"],
        "首次登记未锁定相同成员或发布承诺",
    )
    c.token = c.stack.login("steward-1")["access_token"]
    other = experiment(c, "相同输入重新登记")
    data = dict(
        **registration(current, [chosen]),
        require_chain_anchor=True,
        expected_evidence_bundle_digest=digest,
    )
    again = meter.measure("ready_registration", lambda: c.send(other + "/inputs", data, status=201))
    require(
        again["evidence_verification_id"] != frozen["evidence_verification_id"]
        and again["subset_manifest_digest"] == frozen["subset_manifest_digest"]
        and again["evidence_bundle_digest"] == digest
        and again["release_commitment_digest"] == row["commitment_digest"],
        "已有证据包重新登记时未独立验证同一输入",
    )
    valid, replay_ns = meter.measure(
        "anchored_replay",
        lambda: verify(c, path, current, "EVIDENCE_REPLAY", timeout=TIMEOUT),
    )
    require(
        valid["evidence_bundle_digest_actual"] == digest
        and valid["commitment_digest_actual"] == row["commitment_digest"],
        "独立重放与发布承诺不符",
    )
    packed = meter.measure(
        "download_and_check", lambda: archive(c, path, current, digest, timeout=TIMEOUT)
    )
    require(packed["archive_nodes"] == depth + 1, "下载依赖没有完整覆盖全部祖先")
    require(list(meter.stages) == PARAMS["checkpoint_order"], "测量顺序改变")
    events = chain.event_count(current["dataset_id"], current["id"])
    require(events == 1, "没有找到唯一目标事件")
    return dict(
        publish=timing,
        first=first,
        replay_ns=replay_ns,
        archive=packed,
        events=events,
        stages=dict(meter.stages),
        api_peak_bytes=meter.api.memory_info().peak_wset,
        worker_peak_bytes=meter.worker.memory_info().peak_wset,
    )


def run_history(stack, trace, chain, n, repeat, depths, target, previous):
    group = Edits()
    c, pin, _, files, stats = seed(stack, n, capture=group.capture)
    require(
        len(files) == PARAMS["unique_files"]
        and len(group.chosen) == n * PARAMS["permille"] // 1000,
        "合成规模或更新比例不符",
    )
    c.transport = LocalTransport(stack.api, timeout=TIMEOUT)
    stack.callback(c.transport.close)
    head = c.send(f"/datasets/{pin.dataset_id}/commits/{pin.commit_id}")
    require(head.get("parent_commit_id") is None, "历史起点不是根提交")
    meter = Meter(c, trace)
    costs = []
    for depth in range(1, max(depths) + 1):
        if depth % 10 == 1:
            c.token = stack.login("steward-1")["access_token"]
        head, elapsed = group.advance(c, head, depth)
        costs.append(elapsed)
        if depth % 10 == 0:
            print("已推进深度", n, repeat, depth, flush=True)
        if depth not in depths:
            continue
        print("在线取证", n, repeat, depth, flush=True)
        point = measure_point(c, chain, meter, head, group.chosen[0], depth)
        if depth not in previous:
            record(
                target,
                dict(
                    revision=identity(),
                    design=DESIGN,
                    n=n,
                    repeat=repeat,
                    depth=depth,
                    change_count=len(group.chosen) * depth,
                    prefix_rebuilt=bool(previous),
                    history_ns=sum(costs),
                    commit_samples_ns=list(costs),
                    binaries=dict(**artifacts(None), besu=chain.node_identity),
                    **stats,
                    **point,
                ),
            )
            print("在线取证通过", n, repeat, depth, point["archive"]["zip_bytes"], flush=True)


def run(args):
    target = args.output / ("pilot-online.jsonl" if args.pilot else "online.jsonl")
    if not args.pilot:
        pilot = existing(args.output / "pilot-online.jsonl")
        require(
            [r["depth"] for r in pilot] == PARAMS["pilot"]["depths"]
            and all(r["design"] == DESIGN for r in pilot),
            "请先完成在线历史预验",
        )
    past = existing(target)
    require(all(r["design"] == DESIGN for r in past), "在线历史方案已改变")
    for n, repeat, depths in histories(args.pilot):
        if args.group not in ("all", str(n)):
            continue
        done = [r["depth"] for r in past if r["n"] == n and r["repeat"] == repeat]
        require(done == depths[: len(done)], "历史检查点顺序不符")
        if done == depths:
            continue
        required = minimum_free_gib(n, depths)
        require(shutil.disk_usage(args.output).free > required * 1024**3, "运行目录空间不足")
        print("在线历史", n, repeat, depths, flush=True)
        with attempt_log(args, f"online-{n}-{repeat}"), isolated(args.output) as (stack, trace):
            chain = ResearchChain(stack)
            chain.start()
            chain.start_signer()
            stack.worker_settings.update(chain.worker_settings)
            stack.start_worker()
            run_history(stack, trace, chain, n, repeat, depths, target, done)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--group", choices=["all", *PARAMS["milestones"]], default="all")
    args = parser.parse_args()
    args.output = scratch(args.output)
    require(__debug__, "验收必须启用断言")
    run(args)
