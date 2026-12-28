"""Compare exact canonical UTF-8 bytes, digests and Merkle roots in three runtimes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def corpus():
    cases = []
    def add(name, value, op="canonical", expected=None, raw=None):
        cases.append({"name": name, "request": {"op": op, "json": raw if raw is not None else json.dumps(value, ensure_ascii=True)}, "expected": expected})
    specs = [("manifest-v3", "manifest", "manifest_digest"),
             ("changeset-v1", "changeset", "changeset_digest"),
             ("commitment-v3", "commitment", "commitment_digest"),
             ("subset-manifest-v1", "subset_manifest", "subset_manifest_digest")]
    for file, field, digest in specs:
        vectors = json.loads((ROOT / "fixtures/archive-v3" / (file + "-test-vectors.json")).read_text(encoding="utf-8"))["vectors"]
        for item in vectors:
            name = file + "/" + item["id"]
            value = item[field + "_object"]
            add(name, value, expected={"sha256": item["expected_" + digest]})
            if field == "manifest":
                add(name + "/merkle", value["files"], "merkle", {"root": item["expected_merkle_root"]})
                for oid, metadata in item["metadata_snapshots"].items():
                    expected = next(e["metadata_digest"] for e in value["files"] if e["object_id"] == oid)
                    add(name + "/metadata/" + oid, metadata, expected={"sha256": expected})
    # 现行 D-091 协议至少通过三语言规范化核对 Manifest v4 与
    # ReleaseCommitment v4 摘要；Merkle v2 证明仍由专用向量脚本负责。
    current_specs = [
        ("manifest-v4", "manifest-v4-test-vectors.json", "manifest_object", "expected_manifest_digest"),
        ("commitment-v4", "commitment-v4-test-vectors.json", "commitment_object", "expected_commitment_digest"),
    ]
    for name, filename, object_key, digest_key in current_specs:
        vectors = json.loads((ROOT / "fixtures/archive-v4" / filename).read_text(encoding="utf-8"))["vectors"]
        for item in vectors:
            add(f"archive-v4/{name}/{item['id']}", item[object_key], expected={"sha256": item[digest_key]})
    rng = random.Random(20261111)
    value = {"\ue000": 0, "\U00010000": 1, "中": [None, True, False, "\n\t\"\\"], "z": 9007199254740991, "a": -9007199254740991}
    # U+10000 must sort before U+E000 in UTF-16 order, unlike code point order.
    exact = '{"a":-9007199254740991,"z":9007199254740991,"中":[null,true,false,"\\n\\t\\\"\\\\"],"𐀀":1,"":0}'.encode()
    for i in range(100):
        pairs = list(value.items()); rng.shuffle(pairs)
        add(f"property/key-permutation/{i}", dict(pairs), expected={"hex": exact.hex(), "sha256": hashlib.sha256(exact).hexdigest()})
    for i, raw in enumerate(['1.5', '1.0', '1e0', 'NaN', 'Infinity', '9007199254740992', '-9007199254740992', '"\\ud800"', '"\\udfff"', '{"x":1,"x":2}', '{"x":{"a":0,"a":1}}', '[1,]', '{"x":0} garbage']):
        add(f"reject/{i}", None, raw=raw, expected={"error": "REJECTED"})
    leaf = {"object_id": "018f2b1c-0000-7000-8000-000000000101", "value": "x"}
    add("reject/duplicate-object-id", [leaf, leaf], "merkle", {"error": "REJECTED"})
    add("merkle/empty", [], "merkle", {"root": hashlib.sha256(b"\x02MVM-MERKLE-V1-EMPTY").hexdigest()})
    for size in (1, 2, 3, 5, 17):
        leaves = [{"object_id": f"018f2b1c-0000-7000-8000-{i:012x}", "payload": i} for i in range(size)]
        rng.shuffle(leaves)
        add(f"merkle/odd-and-order/{size}", leaves, "merkle")
    def recipe(i):
        return {'object_id':str(uuid.UUID(int=2*(i+1))), 'case_id':'CASE001', 'role':'image',
                'format':'OTHER', 'relative_path':f'CASE001/{i:06d}.bin', 'size_bytes':1024,
                'sha256':hashlib.sha256(f'file:{i}'.encode()).hexdigest(),
                'metadata_digest':hashlib.sha256(b'{}').hexdigest(), 'semantic_metadata_digest':None}
    l0=json.loads((ROOT/'fixtures/l0-v1/merkle-incremental-v1.json').read_text(encoding='utf-8'))
    for vector in l0['vectors']:
        n=vector['initial_count'];before=[recipe(i) for i in range(n)]
        after={e['object_id']:dict(e) for e in before}
        for i in vector.get('delete_indices',[]):del after[recipe(i)['object_id']]
        for i in vector.get('replace_indices',[]):after[recipe(i)['object_id']]['relative_path']=f'changed/{i:06d}.bin'
        for i in range(n,n+vector.get('append_count',0)):
            entry=recipe(i);after[entry['object_id']]=entry
        if vector.get('insert_at_front'):
            entry=recipe(-1);entry['object_id']=str(uuid.UUID(int=1));after[entry['object_id']]=entry
        add('l0/'+vector['id']+'/before',before,'merkle',{'root':vector['before_root']})
        add('l0/'+vector['id']+'/after',list(after.values()),'merkle',{'root':vector['after_root']})
    return cases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path)
    parser.add_argument("--target", help="可选 Rust target，例如已安装 MinGW 的 x86_64-pc-windows-gnu")
    args = parser.parse_args()
    subprocess.run(["cargo", "build", "--locked", "--manifest-path", str(HERE / "rust/Cargo.toml")] + (["--target", args.target] if args.target else []), check=True)
    binary = Path(os.environ.get('CARGO_TARGET_DIR', HERE / "rust/target")) / (args.target or "") / "debug" / ("mvm-protocol-check.exe" if os.name == "nt" else "mvm-protocol-check")
    engines = {"python": [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "engine_python.py")],
               "javascript": ["node", str(HERE / "engine_js.mjs")], "rust": [str(binary)]}
    cases = corpus()
    payload = "".join(json.dumps(c["request"]) + "\n" for c in cases)
    outputs = {}
    for name, command in engines.items():
        result = subprocess.run(command, input=payload, text=True, encoding="utf-8", capture_output=True, check=True)
        outputs[name] = [json.loads(line) for line in result.stdout.splitlines()]
        assert len(outputs[name]) == len(cases), (name, result.stderr)
    for i, case in enumerate(cases):
        values = [outputs[k][i] for k in engines]
        assert values[0] == values[1] == values[2], (case["name"], values)
        for key, expected in (case["expected"] or {}).items():
            assert values[0].get(key) == expected, (case["name"], key, values[0], expected)
        if not case["name"].startswith("reject/"):
            assert "error" not in values[0], case["name"]
    report = {"status": "PASS", "cases": len(cases), "engines": list(engines),
              "scope": "restricted JCS exact bytes, SHA-256, Merkle v1 plus archive-v4 Manifest/Commitment canonical digests; not a Rust business-state-machine implementation",
              "seed": 20261111, "fixtures": "archive-v3 + archive-v4 Manifest/Commitment + l0-v1 (Rust full rebuild oracle, not incremental cache performance)", "case_names": [c["name"] for c in cases]}
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "case_names"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
