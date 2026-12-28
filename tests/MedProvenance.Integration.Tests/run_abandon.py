"""在从未生成签名的隔离场景中核对永久终结的围栏与权限。"""

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa:E402
from live_stack import Stack  # noqa:E402
from run_a4 import edit, prepare, revision  # noqa:E402
from run_a5 import submit, verify_commit  # noqa:E402
from run_a7 import wait_release  # noqa:E402
from test_chain import Chain  # noqa:E402

with Stack() as stack:
    stack.start()
    stack.start_temporal()
    chain = Chain(stack)
    chain.start()
    stack.worker_settings = chain.worker_settings
    stack.start_worker()
    c, p, w, (a, _) = prepare(stack)
    c.send(w + "/changes", revision(0, **edit(a)), status=201)
    c.send(w + "/staging", revision(1, stage_all=True))
    commit = verify_commit(c, p, submit(c, w, "test"), [a])
    path = p + "/commits/" + commit["id"] + "/release"
    job = c.send(path, {}, status=202)
    wait_release(c, job, "RETRYABLE")
    stack.stop_worker()
    reviewer = Client(stack, "reviewer-1")
    actor = reviewer.send("/users/me")["id"]
    c.send(p + "/members", dict(user_id=actor, role="REVIEWER"))
    route = "/release-requests/" + job["release_request_id"] + "/abandon"
    payload = {"reason": "本地验收，确认未签名", "expected_status": "RETRYABLE"}
    c.send(route, payload, status=403)
    reviewer.send(route, {**payload, "expected_status": "ANCHORING"}, status=409)
    chain.start_signer()
    with ThreadPoolExecutor(1) as pool:
        wait = pool.submit(reviewer.send, route, payload, key="stop")
        end = time.monotonic() + 8
        while (
            stack.db.execute("SELECT error_code FROM release_requests").fetchone()[0]
            != "ABANDON_PENDING"
        ):
            if time.monotonic() > end:
                raise TimeoutError()
            time.sleep(0.1)
        stack.start_worker()
        result = wait.result()
    assert result["status"] == result["anchor_status"] == "ABANDONED"
    assert reviewer.send(route, payload, key="stop") == result
    assert c.send(path)["status"] == "ABANDONED"
    assert c.send(path, {}, status=409)["code"] == "INVALID_STATE_TRANSITION"
    assert chain.event_count(commit["dataset_id"], commit["id"]) == 0
    print("永久放弃 PASS 权限、过期状态、签名围栏、独立链查询、三表同步与拒绝重发")
