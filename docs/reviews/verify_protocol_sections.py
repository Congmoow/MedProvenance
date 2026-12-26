"""只读复算当前规范与冻结摘要；从不重写期望值。"""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parents[2]
RECORD = Path(__file__).with_name("2026-12-26-d091-protocol-hashes.json")


def normalize(raw):
    # 等价于此前 Path.read_text(encoding='utf-8') 的通用换行读取。
    return raw.decode("utf-8", errors="strict").replace("\r\n", "\n").replace("\r", "\n")


def extract(text, start, end):
    def offset(marker):
        matches, position = [], 0
        for line in text.splitlines(keepends=True):
            if line.removesuffix("\n") == marker:
                matches.append(position)
            position += len(line)
        if len(matches) != 1:
            raise ValueError(f"标题必须唯一且独占一行: {marker}")
        return matches[0]
    left, right = offset(start), offset(end)
    if left >= right:
        raise ValueError("无效分段顺序")
    return text[left:right].encode("utf-8")


def main():
    record = json.loads(RECORD.read_text(encoding="utf-8"))
    sha = lambda raw: hashlib.sha256(raw).hexdigest()
    current = normalize((ROOT / "docs/03-data-model-and-version-specification.md").read_bytes())
    results = []
    for item in record["frozen_protocol_sections"]:
        frozen = extract(current, item["start_marker"], item["end_marker"])
        if sha(frozen) != item["sha256"] or len(frozen) != item["normalized_byte_length"]:
            raise ValueError(f"冻结分段不符: {item['section']}")
        if item.get("unchanged_since_2026_11_08") and sha(frozen) != item["historical_v3_sha256"]:
            raise ValueError(f"未授权修改既有冻结分段: {item['section']}")
        results.append({
            "section": item["section"],
            "bytes": len(frozen),
            "sha256": sha(frozen),
            "unchanged_since_2026_11_08": item.get("unchanged_since_2026_11_08", False),
        })
    print(json.dumps({"decision": record["decision"], "verified_sections": len(results),
                      "results": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
