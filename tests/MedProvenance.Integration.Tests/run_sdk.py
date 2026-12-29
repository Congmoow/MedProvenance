"""使用真实服务检查惰性取件、固定子集、跨版本与撤权。"""

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_cache import CachePair  # noqa: E402
from live_client import Client  # noqa: E402
from live_stack import ROOT, Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_b4 import cross_case  # noqa: E402
from run_b5 import experiment, registration, save_inputs  # noqa: E402

sys.path.insert(0, str(ROOT / "packages/sdk-python/src"))
from medprovenance_sdk import AuthorizedDataset, IntegrityMismatchError, SnapshotPin  # noqa: E402


def pinned(commit):
    return SnapshotPin(
        commit["dataset_id"], commit["id"], commit["manifest_digest"], commit["merkle_root"]
    )


def verify(stack):
    c, p, w, (a, b, d) = cross_case(stack)
    stack.start_worker()
    c.send(w + "/changes:batch", revision(0, items=[edit(row) for row in (a, b, d)]))
    c.send(w + "/staging", revision(1, stage_all=True))
    commit = verify_commit(c, p, submit(c, w, "sdk"), [a, b, d])
    e = experiment(c, "按需取件")
    body = registration(commit, [a, b])
    save_inputs(c, e, body)
    frozen = c.send(e + "/inputs", body, status=201, key="original")
    cache = CachePair(stack)
    reader = Client(stack, "researcher-1")
    uid = reader.send("/users/me")["id"]
    c.send(p + "/members", dict(user_id=uid, role="VIEWER"))

    def token():
        return reader.token

    options = dict(pin=pinned(commit), page_size=1, proof_mode="case", cache_url=cache.url)
    ds = AuthorizedDataset.from_experiment(stack.api, token, frozen, **options)
    assert len(ds) == 2 and not list(cache.local.glob("*.blob"))
    v = c.send(w)["lock_version"]
    c.send(w + "/changes", revision(v, object_id=a["object_id"], after_state=None), status=201)
    c.send(w + "/staging", revision(v + 1, stage_all=True))
    verify_commit(c, p, submit(c, w, "advance"), [b, d])
    for i in range(len(ds)):
        member, data, stats = ds.read(i)
        assert member.object_id == frozen["object_list"][i]
        assert stats.source == "ORIGIN" and stats.alerts == 0
        assert stats.file_bytes == len(data) and hashlib.sha256(data).hexdigest() == member.sha256
        assert (stats.shard_bytes > 0) == (i == 0) and (stats.proof_bytes > 0) == (i == 0)
        assert ds.read(i)[2].source == "LOCAL"
    direct = AuthorizedDataset(
        stack.api, token, pinned(commit), filters={"object_ids": [a["object_id"]]}
    )
    assert direct[0][1] == ds[0][1] and direct.pin == ds.pin
    assert not len(AuthorizedDataset(stack.api, token, pinned(commit), filters={"object_ids": []}))
    try:
        AuthorizedDataset.from_experiment(
            stack.api, token, {**frozen, "subset_manifest_digest": "a" * 64}, **options
        )
        raise AssertionError("错误固定摘要未被拒绝")
    except IntegrityMismatchError:
        pass
    c.send(p + "/members/" + uid, method="DELETE")
    for selected in (direct, ds):
        try:
            _ = selected[0]
            raise AssertionError("撤权后仍可取件")
        except PermissionError:
            pass
    print("SDK PASS 延迟读取、原始病例与单对象证明、固定实验、分支前移、缓存撤权")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
