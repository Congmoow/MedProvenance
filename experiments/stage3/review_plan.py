"""在本轮原生 PostgreSQL 临时库中检查审阅页的质检查询，不读取本地影像。"""

import argparse
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, identity, record, require, scratch  # noqa: E402
from native_pg import cluster  # noqa: E402


def query():
    path = ROOT / "src/MedProvenance.Application/SemanticReview.cs"
    text = path.read_text(encoding="utf8")
    marker = 'db.ManyAsync<Assessment>("""'
    require(text.count(marker) == 1, "审阅查询入口已变化")
    body = text.split(marker)[1].split('"""', 1)[0]
    require(body.strip().startswith("SELECT ") and ";" not in body, "仅允许单条查询")
    return body.replace("@scope", "%(scope)s").replace("@fileIds", "%(files)s")


def audit_scan(node):
    if node.get("Relation Name") == "audit_events":
        yield node
    for child in node.get("Plans", []):
        yield from audit_scan(child)


def diagnose(connection, count):
    actor = connection.execute(
        """INSERT INTO users(id,username,display_name,status,created_at)
           VALUES(gen_random_uuid(),'test','plan','ACTIVE',now()) RETURNING id"""
    ).fetchone()[0]
    scope = str(uuid.uuid4())
    connection.execute(
        """INSERT INTO file_objects(id,media_type,size_bytes,sha256,content_status,created_at)
           SELECT gen_random_uuid(),'application/octet-stream',64,
                  lpad(to_hex(n),64,'0'),'READY',now()
           FROM generate_series(1,%s) n""",
        (count,),
    )
    connection.execute(
        """INSERT INTO audit_events
           (id,actor_user_id,action,resource_type,resource_id,after_json,request_id,created_at)
           SELECT gen_random_uuid(),%s,'IMPORT_CHECK','FILE_OBJECT',id,
                  jsonb_build_object('dataset_id',%s::text,'sha256',sha256),gen_random_uuid(),now()
           FROM file_objects""",
        (actor, scope),
    )
    connection.execute(
        """INSERT INTO audit_events
           (id,actor_user_id,action,resource_type,resource_id,after_json,request_id,created_at)
           SELECT gen_random_uuid(),%s,'QC_COMPLETED','FILE_OBJECT',id,
                  jsonb_build_object('dataset_id',%s::text,'sha256',sha256,'outcome','PASS',
                                     'findings','[]'::jsonb),gen_random_uuid(),now()
           FROM file_objects ORDER BY id LIMIT %s""",
        (actor, scope, count // 10),
    )
    connection.execute("ANALYZE file_objects")
    connection.execute("ANALYZE audit_events")
    ids = [row[0] for row in connection.execute("SELECT id FROM file_objects")]
    params = dict(files=ids, scope=scope)
    actual = query()
    before, sep, after = actual.partition("WHERE resource_type='FILE_OBJECT'")
    require(sep and "ORDER BY created_at" in after, "限定范围或排序已变化")
    original = (
        before
        + "WHERE action='QC_COMPLETED' AND resource_id=f.id "
        + "AND after_json->>'dataset_id'=%(scope)s "
        + "ORDER BY created_at"
        + after.split("ORDER BY created_at", 1)[1]
    )
    # 十万组只检查当前路径。旧路径的重复扫描以较小独立样本衡量。
    candidates = [("current", actual)]
    if count == 3000:
        candidates.insert(0, ("prior", original))
    baseline = None
    results = []
    with connection.transaction():
        connection.execute("SET TRANSACTION READ ONLY")
        connection.execute("SET LOCAL ROLE mvm_app")
        connection.execute("SET LOCAL statement_timeout='90s'")
        connection.execute("SET LOCAL jit=off")
        for condition, statement in candidates:
            block = connection.execute(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, params
            ).fetchone()[0][0]
            (scan,) = audit_scan(block["Plan"])
            rows = sorted(connection.execute(statement, params).fetchall())
            passed = sum(1 for row in rows if row[2] == "PASS")
            require(
                len(rows) == count
                and passed == count // 10
                and (baseline is None or baseline == rows),
                "预期质检数或结果集合不一致",
            )
            baseline = rows
            results.append(
                dict(
                    condition=condition,
                    n=count,
                    passed=passed,
                    elapsed_ns=round(block["Execution Time"] * 1e6),
                    loops=scan["Actual Loops"],
                    shared_hits=scan["Shared Hit Blocks"],
                    shared_reads=scan["Shared Read Blocks"],
                    audit_index=scan.get("Index Name") == "audit_resource",
                )
            )
    return results


def run(folder):
    output = folder / "review-plan.jsonl"
    require(not output.exists(), "请使用新的诊断目录")
    results = []
    revision = identity()
    for count in (3000, 100000):
        with tempfile.TemporaryDirectory(dir=folder) as work, cluster(Path(work)) as (db, _, _):
            results.extend(diagnose(db, count))
    for result in results:
        record(output, dict(revision=revision, **result))
        print(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    run(scratch(parser.parse_args().output))
