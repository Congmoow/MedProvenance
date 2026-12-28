"""验证两维授权、成员即时撤权、工作区关闭与审计裁剪。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import revision  # noqa: E402


def verify(stack):
    owner = Client(stack)
    reviewer = Client(stack, "reviewer-1")
    user = Client(stack, "researcher-1")
    admin = Client(stack, "sysadmin-1")
    prefix, _ = owner.new_dataset()
    profile = owner.send("/users/me")
    data = owner.send(
        prefix, {"name": "肺部科研测试", "description": "隔离验收"}, method="PATCH", key="update"
    )
    assert data["name"] == "肺部科研测试"
    assert owner.send(prefix + "/members")["items"][0]["role"] == "OWNER"
    assert (
        owner.send(prefix + "/members", {"role": "VIEWER", "user_id": profile["id"]}, status=403)[
            "code"
        ]
        == "FORBIDDEN"
    )
    assert (
        owner.send(prefix + "/members/" + profile["id"], method="DELETE", status=403)["code"]
        == "FORBIDDEN"
    )
    admin.send(prefix, status=404)
    for person, role in ((user, "EDITOR"), (reviewer, "REVIEWER"), (admin, "VIEWER")):
        actor = person.send("/users/me")
        grant = owner.send(prefix + "/members", dict(user_id=actor["id"], role=role))
        assert grant["role"] == role and person.send(prefix)["membership_role"] == role
        person.send(prefix + "/members", status=403)
        person.send(prefix + "/members", dict(user_id=profile["id"], role="EDITOR"), status=403)
    assert owner.send(prefix + "/members?limit=2")["has_more"]
    reviewer.send(prefix + "/workspaces", {}, status=403)
    admin.send(prefix + "/subjects", dict(deidentification_profile="synthetic-test"), status=403)
    reviewer.send(prefix, {"status": "ARCHIVED"}, method="PATCH", status=403)
    workspace = user.send(prefix + "/workspaces", {}, status=201)
    path = "/workspaces/" + workspace["id"]
    assert user.send(prefix + "/workspaces")["items"] == [workspace]
    assert not owner.send(prefix + "/workspaces")["items"]
    user.send(path + "/close", revision(8), status=409)
    assert user.send(path + "/close", revision(0))["status"] == "CLOSED"
    assert not user.send(prefix + "/workspaces")["items"]
    events = reviewer.send(prefix + "/audit-events")["items"]
    assert "MEMBER_GRANTED" in [x["action"] for x in events]
    assert all(
        set(x) == {"id", "action", "resource_type", "resource_id", "created_at"} for x in events
    )
    user.send(prefix + "/audit-events", status=403)
    actor = user.send("/users/me")
    removed = owner.send(prefix + "/members/" + actor["id"], method="DELETE", key="revoke")
    assert removed["role"] == "EDITOR"
    assert owner.send(prefix + "/members/" + actor["id"], method="DELETE", key="revoke") == removed
    user.send(prefix, status=404)
    user.send(path, status=404)
    assert user.send("/datasets")["items"] == []
    assert owner.send(prefix, {"status": "ARCHIVED"}, method="PATCH")["status"] == "ARCHIVED"
    owner.send(prefix, {"status": "ACTIVE"}, method="PATCH", status=409)
    owner.send(prefix + "/workspaces", {}, status=409)
    assert owner.send(prefix)["status"] == "ARCHIVED"
    print("B1 PASS 四角色、成员变更、撤权、工作区关闭和审计可见性")


if __name__ == "__main__":
    with Stack() as stack:
        stack.start()
        verify(stack)
