"""两个合成病例的真实文件差异、拒绝读取与恢复。只改隔离 Worker 的读回副本。"""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_portal import WEB, browser_env, portal  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a8 import download, outcome  # noqa: E402


def setup(stack):
    hooks = stack.temp / "report-hooks"
    hooks.mkdir()
    stack.worker_settings["MVM_TEST_FAULT_DIR"] = str(hooks)
    stack.start_worker()
    c, p, w, (first, _) = prepare(stack)
    other = c.send(p + "/subjects", {"deidentification_profile": "synthetic-test"}, status=201)
    data = (stack.temp / "images/image-000001.dcm").read_bytes()
    source = c.upload(p, data, other, relative_path="scan/target.dcm")["state"]
    assert first["case_id"] != source["case_id"] and first["sha256"] != source["sha256"]
    c.send(w + "/changes:batch", revision(0, items=[edit(first), edit(source)]))
    c.send(w + "/staging", revision(1, stage_all=True))
    current = verify_commit(c, p, submit(c, w, "核验两例合成影像"), [first, source])
    path = p + "/commits/" + current["id"]
    job = c.send(
        path + "/evidence?expected_manifest_digest=" + current["manifest_digest"], status=202
    )
    assert outcome(c, "/evidence-jobs/" + job["id"])["status"] == "COMPLETED"
    altered = hooks / (source["sha256"] + ".changed")
    denied = hooks / (first["sha256"] + ".denied")
    altered.touch()
    denied.touch()
    try:
        request = c.send(
            path + "/verify",
            {
                "expected_manifest_digest": current["manifest_digest"],
                "trust_basis": "LOCAL_SNAPSHOT",
            },
            status=202,
        )
        check = outcome(c, "/verification/" + request["verification_id"])
        assert check["status"] == "FILE_MISMATCH" and check["changeset_replay_status"] == "PASS"
        report = json.loads(download(c, check["report_download_url"]))
        assert report["verification_id"] == check["id"] and len(report["files"]) == 2
        actual = hashlib.sha256(bytes([data[0] ^ 1]) + data[1:]).hexdigest()
        items = {item["object_id"]: item for item in report["files"]}
        assert items[source["object_id"]] == {
            "object_id": source["object_id"],
            "issue_code": "FILE_MISMATCH",
            "expected_sha256": source["sha256"],
            "actual_sha256": actual,
        }
        assert items[first["object_id"]]["issue_code"] == "ACCESS_DENIED"
        assert items[first["object_id"]]["actual_sha256"] is None
    finally:
        altered.unlink()
        denied.unlink()

    uid = Client(stack, "reviewer-1").send("/users/me")["id"]
    c.send(p + "/members", dict(user_id=uid, role="REVIEWER"))
    return dict(
        dataset=current["dataset_id"],
        ref=c.send(p + "/refs")["items"][0]["id"],
        commit=current["id"],
        verification=check["id"],
        case=source["case_id"],
        target=source["object_id"],
        expected=source["sha256"],
        actual=actual,
        path=source["relative_path"],
        reviewer=uid,
    )


def run(output):
    with Stack() as stack:
        stack.start()
        stack.start_temporal()
        data = setup(stack)
        config = dict(data=data, url=portal(stack, ""), issuer=stack.issuer, section="differences")
        if output:
            output.mkdir(exist_ok=True, parents=True)
            config["output"] = str(output.resolve())
        subprocess.run(
            ["node", "tests/portal.mjs"],
            input=json.dumps(config),
            cwd=WEB,
            text=True,
            env=browser_env(),
            check=True,
            timeout=190,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="只保存合成数据复演截图")
    run(parser.parse_args().output)
