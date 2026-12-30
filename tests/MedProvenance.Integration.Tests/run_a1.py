"""A1 真实依赖验收。执行前构建 Release API，准备 mvm-minio:dev 镜像。"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stack import Stack, request  # noqa: E402

from mvm_oidc_mock.jwt_rs256 import sign_jwt_rs256  # noqa: E402


def verify(stack):
    db, api = stack.db, stack.api
    stack.wait_for("/readyz")
    assert request(api, "/auth/configuration") == {
        "audience": "mvm-platform",
        "client_id": "mvm-web-dev",
        "issuer": stack.issuer,
    }
    login = stack.login("steward-1")
    token = login["access_token"]
    other = stack.login("sysadmin-1")["access_token"]
    me = request(api, "/users/me", token)
    assert me["platform_role"] == "DATA_STEWARD"
    now = int(time.time())
    claims = dict(
        iss=stack.issuer,
        aud="mvm-platform",
        sub="dev-oidc-sub-steward-1",
        iat=now - 600,
        exp=now + 100,
        token_use="access",
    )
    for invalid in (
        None,
        login["id_token"],
        sign_jwt_rs256({**claims, "aud": "wrong"}, stack.auth.keypair),
        sign_jwt_rs256({**claims, "exp": now - 500}, stack.auth.keypair),
    ):
        assert request(api, "/users/me", invalid, status=401)["code"] == "UNAUTHENTICATED"
    db.execute("UPDATE users SET status='DISABLED' WHERE id=%s", (me["id"],))
    assert request(api, "/users/me", token, status=403)["code"] == "FORBIDDEN"
    db.execute("UPDATE users SET status='ACTIVE' WHERE id=%s", (me["id"],))
    print("OIDC + PKCE、错误受众、过期令牌、ID 令牌、停用账号通过", flush=True)

    def create(name, key, status=201):
        return request(
            api,
            "/datasets",
            token,
            method="POST",
            key=key,
            status=status,
            body={"name": name, "data_type": "MIXED"},
        )

    assert create("无键", None, 422)["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert create(" ", "invalid", 422)["code"] == "VALIDATION_ERROR"
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda _: create("回归测试", "one"), range(6)))
    assert results == [results[0]] * 6
    ds = results[0]
    assert ds["owner_id"] == me["id"]
    assert create("异载荷", "one", 409)["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert db.execute("""SELECT (SELECT count(*) FROM datasets),
            (SELECT count(*) FROM dataset_members),
            (SELECT count(*) FROM dataset_refs),(SELECT count(*) FROM audit_events
             WHERE action='DATASET_CREATED'),(SELECT count(*) FROM idempotency_records)
            """).fetchone() == (1, 1, 1, 1, 1)
    path = "/datasets/" + ds["id"]
    assert request(api, path, token) == ds
    [ref] = request(api, path + "/refs", token)["items"]
    assert ref["name"] == "main" and ref["target_commit_id"] is None and ref["lock_version"] == 0
    assert request(api, "/datasets", other)["items"] == []
    for url in [path, path + "/refs"]:
        assert request(api, url, other, status=404)["code"] == "NOT_FOUND"
    db.execute("""CREATE FUNCTION fail_audit() RETURNS trigger LANGUAGE plpgsql AS $$
           BEGIN RAISE EXCEPTION 'test-only'; END $$;
           CREATE TRIGGER fail_audit BEFORE INSERT ON audit_events
           FOR EACH ROW EXECUTE FUNCTION fail_audit()""")
    assert create("回滚", "rollback", 500)["code"] == "INTERNAL_ERROR"
    db.execute("DROP TRIGGER fail_audit ON audit_events")
    assert db.execute("SELECT count(*) FROM datasets").fetchone() == (1,)
    assert db.execute("SELECT count(*) FROM idempotency_records").fetchone() == (1,)
    newer = create("回滚", "rollback")
    head = request(api, "/datasets?limit=1", token)
    assert head["items"] == [newer] and head["has_more"]
    next_page = "/datasets?cursor=" + head["next_cursor"]
    assert request(api, next_page, token)["items"] == [ds]
    request(api, next_page, other, status=422)
    request(api, next_page + "x", token, status=422)
    request(api, "/datasets?limit=201", token, status=422)
    stack.stop_api()
    stack.start_api()
    assert create("回归测试", "one") == ds
    assert request(api, path + "/refs", token)["items"] == [ref]
    print("并发 6 次、强制回滚、授权隔离、游标绑定、API 重启后读回通过", flush=True)
    # 在临时项目内分别检查应用权限和桶配置，应用进程始终不持有管理凭据。
    stack.compose(
        "run",
        "--rm",
        "--no-deps",
        "--entrypoint",
        "/bin/sh",
        "minio-init",
        "-ec",
        """
        mc alias set app http://minio:9000 "$MVM_S3_ACCESS_KEY" "$MVM_S3_SECRET_KEY"
        printf probe | mc pipe "app/$MVM_S3_BUCKET/probe"
        test "$(mc cat "app/$MVM_S3_BUCKET/probe")" = probe
        if mc rm "app/$MVM_S3_BUCKET/probe" 2>/dev/null; then exit 1; fi
        test "$(mc cat "app/$MVM_S3_BUCKET/probe")" = probe
        mc alias set owner http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD"
        mc version suspend "owner/$MVM_S3_BUCKET"
        """,
    )
    stack.wait_for("/readyz", 503)
    stack.compose("run", "--rm", "--no-deps", "minio-init")
    stack.wait_for("/readyz")
    print("受限应用读写、禁止删除、暂停及恢复版本控制通过", flush=True)
    for service in ("minio", "postgres"):
        stack.compose("stop", "-t", "1", service)
        error = stack.wait_for("/readyz", 503)
        assert error["code"] == "DEPENDENCY_UNAVAILABLE"
        assert not any(
            v in json.dumps(error)
            for k, v in stack.env.items()
            if k.endswith(("_PASSWORD", "_SECRET_KEY"))
        )
        assert request(stack.origin, "/healthz")["status"] == "ok"
        stack.compose("start", service)
        stack.wait_for("/readyz")
        print(f"{service} 断开与恢复通过", flush=True)


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        verify(resources)
    print("A1 PASS")
