"""将十步验收驱动的故障请求交给独立测试环境，等待实际观测。"""

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--action", required=True)
args = parser.parse_args()
directory = Path(os.environ["MVM_TEST_HOOK_DIR"])
base = directory / uuid.uuid4().hex
base.write_text(
    json.dumps({"action": args.action, "context": json.load(sys.stdin)}), encoding="utf8"
)
base.rename(base.with_suffix(".ask"))
until = time.monotonic() + 55
answer = base.with_suffix(".reply")
while not answer.exists():
    if time.monotonic() > until:
        raise TimeoutError(args.action)
    time.sleep(0.05)
print(answer.read_text(encoding="utf8"))
