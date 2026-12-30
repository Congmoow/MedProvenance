"""将冻结 ObjectState 经 PostgreSQL JSONB 读回后交给正式 C# 协议核逐字节复核。"""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stack import ROOT, Stack  # noqa: E402


def verify(stack):
    source = ROOT / "docs/fixtures/archive-v3/changeset-v1-test-vectors.json"
    vectors = json.loads(source.read_bytes())["vectors"]
    states = [
        item[side]
        for v in vectors
        for item in v["changeset_object"]["items"]
        for side in ("before_state", "after_state")
        if item[side] is not None
    ]
    target = stack.temp / "states.json"
    encoded = stack.db.execute("SELECT %s::jsonb::text", (json.dumps(states),)).fetchone()[0]
    target.write_text(encoded, encoding="utf-8")
    subprocess.run(
        ["dotnet", "test", "tests/MedProvenance.Protocol.Tests", "-c", "Release", "--no-restore"],
        cwd=ROOT,
        env={**stack.appenv, "MVM_TEST_JSONB_STATES": str(target)},
        check=True,
    )
    print("A2 PASS", len(states), "个 ObjectState 经 JSONB 往返一致")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        verify(resources)
