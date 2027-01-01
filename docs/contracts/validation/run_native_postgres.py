"""在任务专用原生 PostgreSQL 16.6 cluster 中执行纯净绿地契约验证（42 表 + D-089/D-090/D-091 + 双会话并发锁序）及 Signer SQLite WAL 架构核验。

依赖固定安装到 ../.native-validation 的 PostgreSQL 16.6 平台包及 psycopg。
不连接现有数据库，不注册系统服务，不删除临时 cluster 日志；finally 停止自行启动的实例。
Windows 原生工具在中文目录中可能混用系统编码，因此二进制副本和 cluster 放入 ASCII 临时目录。
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
from uuid import uuid4

HERE = Path(__file__).resolve().parent
CONTRACTS = HERE.parent
WORK = CONTRACTS / ".native-validation"
# 重跑报告写入被忽略的验证工作区，已提交的 D-091 历史基线不得覆盖。
DEFAULT_REPORT = WORK / "reports/greenfield-native-pg-latest.json"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def run(command, **kwargs):
    return subprocess.run(
        [str(x) for x in command],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW,
        **kwargs,
    )


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_single_outer_transaction(path: Path) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines.count("BEGIN;") == lines.count("COMMIT;") == 1, f"{path.name} must have single BEGIN;/COMMIT;"
    start = lines.index("BEGIN;")
    assert all(not line.strip() or line.startswith("--") for line in lines[:start]), f"{path.name} has non-comment before BEGIN;"
    assert lines[-1] == "COMMIT;", f"{path.name} must end with COMMIT;"


def expect_pg_error(connection, expected_sqlstates, fn, label):
    try:
        with connection.transaction():
            fn(connection)
    except Exception as error:
        state = getattr(error, "sqlstate", None)
        assert state in expected_sqlstates, f"{label}: expected {expected_sqlstates}, got {state} ({error})"
        return state
    raise AssertionError(f"{label}: expected error {expected_sqlstates} but succeeded")


def copy_into(connection, table, columns, rows):
    with connection.cursor() as cursor, cursor.copy(f"COPY {table} ({columns}) FROM STDIN") as stream:
        for row in rows:
            stream.write_row(row)


def verify_signer_sqlite_schema(cluster_root: Path) -> dict:
    schema_path = CONTRACTS / "signer-sqlite-schema.sql"
    db_path = cluster_root / "signer-contract-check.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(schema_path.read_text(encoding="utf-8"))
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0].lower()
        fk_enabled = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert journal_mode == "wal", f"expected WAL journal_mode, got {journal_mode}"
        assert fk_enabled == 1, f"expected foreign_keys=1, got {fk_enabled}"

        tables = sorted(
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
        )
        assert tables == ["anchor_fence", "attempt", "nonce_recovery", "wallet"], f"unexpected signer tables: {tables}"

        addr = "0x" + "11" * 20
        ctx_hash = "aa" * 32
        tx_hash = "0x" + "bb" * 32
        anchor_id = str(uuid4())
        now_iso = "2026-12-26T00:00:00Z"

        conn.execute(
            "INSERT INTO wallet(chain_id, address, key_id, next_nonce, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("1337", addr, "dev-key-1", 0, now_iso),
        )
        conn.execute(
            "INSERT INTO anchor_fence(anchor_id, generation, closed_at, reason, updated_at) VALUES (?, ?, NULL, NULL, ?)",
            (anchor_id, 1, now_iso),
        )
        conn.execute(
            """INSERT INTO attempt(anchor_id, number, ref, network, chain_id, address, nonce, context_digest,
               unsigned_tx_digest, state, sealed_raw_tx, tx_hash, created_at, updated_at)
               VALUES (?, 1, 'ref-1', '1337', '1337', ?, 0, ?, NULL, 'PREPARED', NULL, ?, ?, ?)""",
            (anchor_id, addr, ctx_hash, tx_hash, now_iso, now_iso),
        )
        conn.commit()

        # 对已有日志再次执行建表，既有预留和交易哈希不得改变。
        conn.executescript(schema_path.read_text(encoding="utf-8"))
        assert conn.execute("SELECT ref, nonce, tx_hash FROM attempt").fetchall() == [("ref-1", 0, tx_hash)]
        rejections = {}
        cases = [
            (
                "recovery_without_attempt",
                """INSERT INTO nonce_recovery(attempt_ref, fence_generation, tx_hash, sealed_raw_tx, created_at)
                   VALUES ('absent', 1, ?, zeroblob(40), ?)""",
                (tx_hash, now_iso),
            ),
            (
                "incomplete_recovery_receipt",
                """INSERT INTO nonce_recovery(attempt_ref, fence_generation, tx_hash, sealed_raw_tx, created_at, confirmed_block)
                   VALUES ('ref-1', 1, ?, zeroblob(40), ?, 12)""",
                (tx_hash, now_iso),
            ),
            (
                "zero_address_wallet",
                "INSERT INTO wallet(chain_id, address, key_id, next_nonce, updated_at) VALUES ('1337', '0x0000000000000000000000000000000000000000', 'k0', 0, ?)",
                (now_iso,),
            ),
            (
                "duplicate_anchor_attempt_number",
                """INSERT INTO attempt(anchor_id, number, ref, network, chain_id, address, nonce, context_digest,
                   state, created_at, updated_at) VALUES (?, 1, 'ref-dup-num', '1337', '1337', ?, 1, ?, 'RESERVED', ?, ?)""",
                (anchor_id, addr, ctx_hash, now_iso, now_iso),
            ),
            (
                "duplicate_wallet_nonce",
                """INSERT INTO attempt(anchor_id, number, ref, network, chain_id, address, nonce, context_digest,
                   state, created_at, updated_at) VALUES (?, 2, 'ref-dup-nonce', '1337', '1337', ?, 0, ?, 'RESERVED', ?, ?)""",
                (anchor_id, addr, ctx_hash, now_iso, now_iso),
            ),
            (
                "invalid_attempt_state",
                """INSERT INTO attempt(anchor_id, number, ref, network, chain_id, address, nonce, context_digest,
                   state, created_at, updated_at) VALUES (?, 2, 'ref-bad-state', '1337', '1337', ?, 2, ?, 'BOGUS', ?, ?)""",
                (anchor_id, addr, ctx_hash, now_iso, now_iso),
            ),
        ]
        for label, sql, params in cases:
            try:
                conn.execute(sql, params)
                raise AssertionError(f"signer sqlite case {label} unexpectedly succeeded")
            except sqlite3.IntegrityError:
                rejections[label] = "IntegrityError"
        return {
            "status": "PASS",
            "journal_mode": journal_mode,
            "tables": tables,
            "rejections": rejections,
        }
    finally:
        conn.close()


def verify_dual_session_g4(dsn: str, commit_id, obj_id, report_file_id, d_manifest: str, d_merkle: str) -> dict:
    """G4 真实双会话锁序测试：验证 verification_items 与 verification_records 定稿之间的父行锁等待与终态冻结。"""
    import psycopg

    def connect():
        c = psycopg.connect(dsn)
        c.execute("SET ROLE mvm_runtime")
        c.execute("SET search_path = mvm, pg_catalog")
        c.execute("SET lock_timeout = '5s'")
        c.commit()
        return c

    results = []
    for first in ("item", "finalize"):
        vid = str(uuid4())
        with connect() as setup:
            setup.execute(
                """INSERT INTO verification_records(id, commit_id, manifest_digest_expected, merkle_root_expected,
                   verification_scope, trust_basis, evidence_availability, changeset_replay_status, status, started_at)
                   VALUES (%s, %s, %s, %s, 'FULL', 'LOCAL_SNAPSHOT', 'NOT_CHECKED', 'NOT_RUN', 'RUNNING', now())""",
                (vid, commit_id, d_manifest, d_merkle),
            )
            setup.commit()

        a, b = connect(), connect()
        qa: Queue[str] = Queue()
        started = Event()
        done = Event()
        insert_sql = "INSERT INTO verification_items VALUES (%s, %s, 'ERROR', NULL, NULL, '{}')"
        finalize_sql = "UPDATE verification_records SET status='ERROR', completed_at=now(), report_object_id=%s WHERE id=%s"

        if first == "item":
            a.execute(insert_sql, (vid, obj_id))
        else:
            a.execute(finalize_sql, (report_file_id, vid))

        pid = b.info.backend_pid

        def second():
            started.set()
            try:
                if first == "item":
                    b.execute(finalize_sql, (report_file_id, vid))
                else:
                    b.execute(insert_sql, (vid, obj_id))
                b.commit()
                qa.put("OK")
            except psycopg.Error as error:
                b.rollback()
                qa.put(error.sqlstate or "ERROR")
            finally:
                done.set()

        worker = Thread(target=second)
        worker.start()
        started.wait(2)
        observed = False
        with psycopg.connect(dsn, autocommit=True) as monitor:
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not done.is_set():
                row = monitor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s", (pid,)).fetchone()
                if row and row[0] == "Lock":
                    observed = True
                    break
                time.sleep(0.02)

        a.commit()
        worker.join(7)
        a.close()
        b.close()
        assert observed and not worker.is_alive(), f"G4 ({first}): 未观察到父行锁等待"
        outcome = qa.get_nowait()
        expected = "OK" if first == "item" else "55000"
        assert outcome == expected, f"G4 ({first}): expected {expected}, got {outcome}"
        with connect() as check:
            item_count = check.execute("SELECT count(*) FROM verification_items WHERE verification_id=%s", (vid,)).fetchone()[0]
            assert item_count == (1 if first == "item" else 0)
            completed = check.execute("SELECT completed_at IS NOT NULL FROM verification_records WHERE id=%s", (vid,)).fetchone()[0]
            assert completed is True
            # Verify finalized record cannot be mutated or deleted
            expect_pg_error(
                check,
                {"55000"},
                lambda c: c.execute("UPDATE verification_records SET status='PASS' WHERE id=%s", (vid,)),
                f"G4 ({first}) finalized record immutable",
            )
            expect_pg_error(
                check,
                {"55000"},
                lambda c: c.execute("DELETE FROM verification_records WHERE id=%s", (vid,)),
                f"G4 ({first}) finalized record delete blocked",
            )
        results.append({"first": first, "lock_wait_observed": True, "second": outcome, "items": item_count})
    return {"status": "PASS", "cases": results}


def verify_dual_session_ref_lock(dsn: str, ref_id) -> dict:
    """真实双会话 Ref 行锁观测：确认同一 dataset_refs 行的并发推进严格串行等待。"""
    import psycopg

    def connect():
        c = psycopg.connect(dsn)
        c.execute("SET ROLE mvm_runtime")
        c.execute("SET search_path = mvm, pg_catalog")
        c.execute("SET lock_timeout = '5s'")
        c.commit()
        return c

    a, b = connect(), connect()
    qa: Queue[str] = Queue()
    started = Event()
    done = Event()
    a.execute("SELECT id FROM dataset_refs WHERE id=%s FOR UPDATE", (ref_id,))
    pid = b.info.backend_pid

    def second():
        started.set()
        try:
            b.execute("SELECT id FROM dataset_refs WHERE id=%s FOR UPDATE", (ref_id,))
            b.commit()
            qa.put("ACQUIRED_AFTER_RELEASE")
        except psycopg.Error as error:
            b.rollback()
            qa.put(error.sqlstate or "ERROR")
        finally:
            done.set()

    worker = Thread(target=second)
    worker.start()
    started.wait(2)
    observed = False
    with psycopg.connect(dsn, autocommit=True) as monitor:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not done.is_set():
            row = monitor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s", (pid,)).fetchone()
            if row and row[0] == "Lock":
                observed = True
                break
            time.sleep(0.02)

    a.commit()
    worker.join(7)
    a.close()
    b.close()
    assert observed and not worker.is_alive(), "Ref dual-session lock wait not observed"
    outcome = qa.get_nowait()
    assert outcome == "ACQUIRED_AFTER_RELEASE", f"unexpected Ref lock outcome: {outcome}"
    return {"status": "PASS", "lock_wait_observed": True, "second": outcome}


def verify_greenfield_baseline(greenfield_dsn: str) -> dict:
    import psycopg
    from psycopg.types.json import Jsonb

    baseline_path = CONTRACTS / "greenfield-baseline.sql"
    check_single_outer_transaction(baseline_path)

    with psycopg.connect(greenfield_dsn, autocommit=True) as owner:
        with owner.cursor() as cur:
            cur.execute(baseline_path.read_text(encoding="utf-8"))
            while cur.nextset():
                pass
        tables = [
            r[0]
            for r in owner.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema='mvm' AND table_type='BASE TABLE' ORDER BY table_name"
            ).fetchall()
        ]
        assert len(tables) == 42, f"greenfield expected 42 tables, got {len(tables)}"
        not_valid = owner.execute(
            "SELECT count(*) FROM pg_constraint WHERE connamespace='mvm'::regnamespace AND NOT convalidated"
        ).fetchone()[0]
        assert not_valid == 0, f"greenfield has {not_valid} NOT VALID constraints"
        stmt_trigs = owner.execute(
            """
            SELECT count(*) FROM pg_trigger t
            JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='mvm' AND NOT t.tgisinternal
              AND (c.relname,t.tgname) IN (('changeset_items','new_changeset_item'),('commit_items','new_commit_item'),('manifest_entries','new_manifest_entry'))
              AND (t.tgtype & 1)=0 AND (t.tgtype & 2)=0 AND t.tgnewtable='new_rows'
            """
        ).fetchone()[0]
        assert stmt_trigs == 3, f"greenfield expected 3 statement triggers, got {stmt_trigs}"
        bad_privs = owner.execute(
            """
            SELECT table_name, privilege_type FROM information_schema.role_table_grants
            WHERE grantee='mvm_runtime' AND table_schema='mvm'
              AND (privilege_type IN ('TRUNCATE','TRIGGER','REFERENCES')
                   OR (table_name='audit_events' AND privilege_type IN ('UPDATE','DELETE'))
                   OR (table_name IN ('branch_requests','dataset_subjects','dataset_file_objects','idempotency_records','export_jobs','evidence_build_jobs') AND privilege_type='DELETE'))
            """
        ).fetchall()
        assert not bad_privs, f"unexpected mvm_runtime privileges in greenfield: {bad_privs}"
        public_funcs = owner.execute(
            """
            SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname='mvm' AND has_function_privilege('public', p.oid, 'EXECUTE')
            """
        ).fetchall()
        assert not public_funcs, f"functions executable by PUBLIC in greenfield: {public_funcs}"

    rejections: dict[str, str] = {}
    with psycopg.connect(greenfield_dsn, autocommit=True) as db:
        db.execute("SET ROLE mvm_runtime")
        db.execute("SET search_path = mvm, pg_catalog")

        u1, u2 = uuid4(), uuid4()
        subj = uuid4()
        ds1, ds2 = uuid4(), uuid4()
        ref1, ref2, ref_work = uuid4(), uuid4(), uuid4()
        ws1, ws2 = uuid4(), uuid4()
        obj1 = "018f2b1c-0000-7000-8000-000000001001"
        obj2 = "018f2b1c-0000-7000-8000-000000001002"
        obj3 = "018f2b1c-0000-7000-8000-000000001003"
        f_cs1, f_m1, f_data1, f_data2, f_bundle, f_report, f_quar, f_orphan, f_cs2, f_m2 = [uuid4() for _ in range(10)]
        digests = [f"{i:02x}" * 32 for i in range(1, 17)]
        d1, d2, d3, d4, d5, d6, d7, d8, d9, d10, d11, d12, d13, d14, d15, d16 = digests
        cs1, c1, m1, cr1 = [uuid4() for _ in range(4)]
        cs2, c2, m2, cr2 = [uuid4() for _ in range(4)]

        # 1. Users RBAC + OIDC uniqueness
        db.execute(
            "INSERT INTO users(id,username,display_name,status,platform_role,oidc_issuer,oidc_subject,created_at) VALUES (%s,'gf-owner','GF Owner','ACTIVE','DATA_STEWARD','https://idp.gf','sub-1',now())",
            (u1,),
        )
        db.execute(
            "INSERT INTO users(id,username,display_name,status,created_at) VALUES (%s,'gf-res','GF Researcher','ACTIVE',now())",
            (u2,),
        )
        assert db.execute("SELECT platform_role FROM users WHERE id=%s", (u2,)).fetchone() == ("RESEARCHER",)
        rejections["dup_oidc_identity"] = expect_pg_error(
            db,
            {"23505"},
            lambda c: c.execute(
                "INSERT INTO users(id,username,display_name,status,oidc_issuer,oidc_subject,created_at) VALUES (%s,'gf-dup','Dup','ACTIVE','https://idp.gf','sub-1',now())",
                (uuid4(),),
            ),
            "greenfield dup OIDC",
        )

        # 2. Subjects, datasets, objects, files (READY / QUARANTINED / unreferenced orphan)
        db.execute("INSERT INTO subjects VALUES (%s,'GF-CASE-1','gf','default',now())", (subj,))
        db.execute(
            "INSERT INTO datasets VALUES (%s,'gf-ds-1','','MIXED',%s,'ACTIVE',now(),now()),(%s,'gf-ds-2','','MIXED',%s,'ACTIVE',now(),now())",
            (ds1, u1, ds2, u1),
        )
        db.execute("INSERT INTO dataset_subjects VALUES (%s,%s,%s,now())", (ds1, subj, u1))
        db.execute(
            "INSERT INTO data_objects VALUES (%s,'IMAGE',%s,'gf-obj-1',now()),(%s,'OTHER',%s,'gf-obj-2',now()),(%s,'OTHER',%s,'gf-obj-3',now())",
            (obj1, subj, obj2, subj, obj3, subj),
        )
        for fid, sha, status in (
            (f_cs1, d1, "READY"),
            (f_m1, d2, "READY"),
            (f_data1, d3, "READY"),
            (f_data2, d4, "READY"),
            (f_bundle, d5, "READY"),
            (f_report, d6, "READY"),
            (f_quar, d9, "QUARANTINED"),
            (f_orphan, d10, "READY"),
            (f_cs2, d11, "READY"),
            (f_m2, d12, "READY"),
        ):
            db.execute("INSERT INTO file_objects VALUES (%s,'application/octet-stream',16,%s,%s,now())", (fid, sha, status))
        db.execute(
            "INSERT INTO dataset_file_objects VALUES (%s,%s,%s,now()),(%s,%s,%s,now())",
            (ds1, f_data1, u1, ds1, f_data2, u1),
        )

        # 3. DICOM non-unique UIDs + per-file image_instances uniqueness
        st1, st2, se1, se2 = [uuid4() for _ in range(4)]
        db.execute(
            "INSERT INTO studies(id,subject_id,study_instance_uid) VALUES (%s,%s,'1.2.840.10008.777'),(%s,%s,'1.2.840.10008.777')",
            (st1, subj, st2, subj),
        )
        db.execute(
            "INSERT INTO series(id,study_id,series_instance_uid,modality) VALUES (%s,%s,'1.2.840.10008.777.1','MR'),(%s,%s,'1.2.840.10008.777.1','MR')",
            (se1, st1, se2, st2),
        )
        db.execute(
            "INSERT INTO image_instances(id,series_id,sop_instance_uid,file_object_id) VALUES (%s,%s,'1.2.840.10008.777.1.1',%s),(%s,%s,'1.2.840.10008.777.1.1',%s)",
            (uuid4(), se1, f_data1, uuid4(), se2, f_data2),
        )
        rejections["dup_image_instance_file"] = expect_pg_error(
            db,
            {"23505"},
            lambda c: c.execute(
                "INSERT INTO image_instances(id,series_id,sop_instance_uid,file_object_id) VALUES (%s,%s,'1.2.840.10008.777.1.2',%s)",
                (uuid4(), se1, f_data1),
            ),
            "greenfield dup image_instances.file_object_id",
        )

        # 4. Refs, workspaces & reject legacy request_digest_version=1
        db.execute(
            "INSERT INTO dataset_refs(id,dataset_id,name,target_commit_id,updated_by,lock_version,updated_at,kind,state,purpose,created_by,created_at) VALUES (%s,%s,'main',NULL,%s,0,now(),'MAIN','ACTIVE','main',%s,now()),(%s,%s,'main',NULL,%s,0,now(),'MAIN','ACTIVE','main',%s,now())",
            (ref1, ds1, u1, u1, ref2, ds2, u1, u1),
        )
        db.execute(
            "INSERT INTO workspaces(id,dataset_id,target_ref_id,base_commit_id,owner_id,status,lock_version,base_ref_lock_version,created_at,updated_at) VALUES (%s,%s,%s,NULL,%s,'OPEN',0,0,now(),now()),(%s,%s,%s,NULL,%s,'OPEN',0,0,now(),now())",
            (ws1, ds1, ref1, u1, ws2, ds2, ref2, u1),
        )
        rejections["legacy_request_digest_v1"] = expect_pg_error(
            db,
            {"23514"},
            lambda c: c.execute(
                """INSERT INTO commit_requests(id,dataset_id,workspace_id,target_ref_id,requested_by_user_id,idempotency_key,
                   request_digest,request_digest_version,workspace_lock_version,expected_ref_lock_version,staging_digest,
                   candidate_commit_uuid,authored_at,status,created_at,updated_at)
                   VALUES (%s,%s,%s,%s,%s,'bad-v1',%s,1,0,0,%s,%s,date_trunc('milliseconds',now()),'PENDING',now(),now())""",
                (uuid4(), ds1, ws1, ref1, u1, d7, d7, uuid4()),
            ),
            "greenfield rejects request_digest_version=1",
        )

        # 5. D-090 workspace_changes dual-track WAL + provenance
        wc1 = uuid4()
        db.execute(
            """INSERT INTO workspace_changes(id,workspace_id,object_id,change_type,change_revision,before_state_json,after_state_json,
               actor_kind,source_layer,provenance_meta,detected_at,created_at)
               VALUES (%s,%s,%s,'ADDED',1,NULL,'{}','AI_AGENT','monai-seg-v2','{"model":"swinunetr"}'::jsonb,now(),now())""",
            (wc1, ws1, obj1),
        )
        rejections["invalid_actor_kind"] = expect_pg_error(
            db,
            {"23514"},
            lambda c: c.execute(
                """INSERT INTO workspace_changes(id,workspace_id,object_id,change_type,change_revision,actor_kind,source_layer,detected_at,created_at)
                   VALUES (%s,%s,%s,'ADDED',1,'UNKNOWN_BOT','default',now(),now())""",
                (uuid4(), ws1, obj2),
            ),
            "D-090 invalid actor_kind",
        )
        db.execute("DELETE FROM workspace_changes WHERE id=%s", (wc1,))

        # 6. D-091 Root commit (Manifest v4 / Merkle v2 + case_shards_json) via COPY
        authored = db.execute("SELECT date_trunc('milliseconds', now())").fetchone()[0]
        shard_meta = [{"case_id": "GF-CASE-1", "entry_count": 2, "case_shard_digest": d13, "case_merkle_root": d14}]
        with db.transaction():
            db.execute(
                """INSERT INTO changesets(id,dataset_id,workspace_id,author_id,message,changeset_schema_version,
                   changeset_digest,changeset_object_id,authored_at,item_count,created_at)
                   VALUES (%s,%s,%s,%s,'gf-root-v4','1.0',%s,%s,%s,2,now())""",
                (cs1, ds1, ws1, u1, d1, f_cs1, authored),
            )
            db.execute(
                """INSERT INTO dataset_commits(id,dataset_id,label,status,changeset_id,manifest_digest,merkle_root,
                   created_by,manifest_object_id,created_at)
                   VALUES (%s,%s,'gf-root-v4','COMMITTED',%s,%s,%s,%s,%s,now())""",
                (c1, ds1, cs1, d2, d8, u1, f_m1),
            )
            db.execute(
                """INSERT INTO manifests(id,dataset_id,commit_id,changeset_digest,manifest_digest,canonicalization_scheme,
                   manifest_schema_version,merkle_schema_version,hash_algorithm,entry_count,case_shard_count,case_shards_json,created_at)
                   VALUES (%s,%s,%s,%s,%s,'RFC8785-JCS','4.0','2.0','SHA-256',2,1,%s,now())""",
                (m1, ds1, c1, d1, d2, Jsonb(shard_meta)),
            )
            copy_into(
                db,
                "changeset_items",
                "changeset_id,object_id,change_type,before_file_object_id,after_file_object_id,before_path,after_path,before_state_json,after_state_json,metadata_diff_json",
                [
                    (cs1, obj1, "ADDED", None, f_data1, None, "img.png", None, Jsonb({"id": obj1}), Jsonb({})),
                    (cs1, obj2, "ADDED", None, f_data2, None, "misc.bin", None, Jsonb({"id": obj2}), Jsonb({})),
                ],
            )
            copy_into(
                db,
                "commit_items",
                "commit_id,object_id,file_object_id,case_id,format,relative_path,role,metadata_snapshot",
                [
                    (c1, obj1, f_data1, "GF-CASE-1", "PNG", "img.png", "IMAGE", Jsonb({})),
                    (c1, obj2, f_data2, "GF-CASE-1", "OTHER", "misc.bin", "OTHER", Jsonb({})),
                ],
            )
            copy_into(
                db,
                "manifest_entries",
                "manifest_id,object_id,case_id,role,format,relative_path,file_object_id,size_bytes,sha256,metadata_digest,semantic_metadata_digest,leaf_hash",
                [
                    (m1, obj1, "GF-CASE-1", "image", "PNG", "img.png", f_data1, 16, d3, d7, None, None),
                    (m1, obj2, "GF-CASE-1", "other", "OTHER", "misc.bin", f_data2, 16, d4, d7, None, None),
                ],
            )
            db.execute(
                """INSERT INTO commit_requests(id,dataset_id,workspace_id,target_ref_id,requested_by_user_id,idempotency_key,
                   request_digest,workspace_lock_version,expected_ref_lock_version,staging_digest,candidate_commit_uuid,
                   authored_at,commit_id,status,created_at,updated_at)
                   VALUES (%s,%s,%s,%s,%s,'gf-root',%s,0,0,%s,%s,%s,%s,'COMMITTED',now(),now())""",
                (cr1, ds1, ws1, ref1, u1, d7, d7, c1, authored, c1),
            )
            db.execute("UPDATE dataset_refs SET target_commit_id=%s,lock_version=1,updated_at=now() WHERE id=%s", (c1, ref1))
            db.execute("INSERT INTO audit_events VALUES (%s,%s,'REF_ADVANCED','commit',%s,NULL,'{}',%s,now())", (uuid4(), u1, c1, cr1))

        # 7. Late COPY rejected by statement triggers
        rejections["late_copy_commit_items"] = expect_pg_error(
            db,
            {"55000"},
            lambda c: copy_into(
                c,
                "commit_items",
                "commit_id,object_id,file_object_id,case_id,format,relative_path,role,metadata_snapshot",
                [(c1, obj3, f_data1, "GF-CASE-1", "OTHER", "late.bin", "OTHER", Jsonb({}))],
            ),
            "greenfield late COPY commit_items",
        )
        rejections["late_copy_manifest_entries"] = expect_pg_error(
            db,
            {"55000"},
            lambda c: copy_into(
                c,
                "manifest_entries",
                "manifest_id,object_id,case_id,role,format,relative_path,file_object_id,size_bytes,sha256,metadata_digest,semantic_metadata_digest,leaf_hash",
                [(m1, obj3, "GF-CASE-1", "other", "OTHER", "late.bin", f_data1, 16, d3, d7, None, None)],
            ),
            "greenfield late COPY manifest_entries",
        )

        # 8. D-089 QUARANTINED READY gate + PURGED GC terminal freeze
        rejections["quarantined_commit_item_blocked"] = expect_pg_error(
            db,
            {"55000", "23514"},
            lambda c: (
                c.execute(
                    """INSERT INTO changesets(id,dataset_id,workspace_id,parent_commit_id,author_id,message,changeset_schema_version,
                       changeset_digest,changeset_object_id,authored_at,item_count,created_at)
                       VALUES (%s,%s,%s,%s,%s,'bad-quar','1.0',%s,%s,%s,1,now())""",
                    (cs2, ds1, ws1, c1, u1, d11, f_cs2, authored),
                ),
                c.execute(
                    """INSERT INTO dataset_commits(id,dataset_id,parent_commit_id,label,status,changeset_id,manifest_digest,merkle_root,
                       created_by,manifest_object_id,created_at)
                       VALUES (%s,%s,%s,'bad-quar','COMMITTED',%s,%s,%s,%s,%s,now())""",
                    (c2, ds1, c1, cs2, d12, d15, u1, f_m2),
                ),
                copy_into(
                    c,
                    "commit_items",
                    "commit_id,object_id,file_object_id,case_id,format,relative_path,role,metadata_snapshot",
                    [(c2, obj3, f_quar, "GF-CASE-1", "OTHER", "quar.bin", "OTHER", Jsonb({}))],
                ),
            ),
            "D-089 quarantined file blocked on commit_items COPY",
        )
        rejections["purge_referenced_file_blocked"] = expect_pg_error(
            db,
            {"55000"},
            lambda c: c.execute("UPDATE file_objects SET content_status='PURGED' WHERE id=%s", (f_data1,)),
            "D-089 purge referenced file blocked",
        )
        db.execute("UPDATE file_objects SET content_status='PURGED' WHERE id=%s", (f_orphan,))
        rejections["purge_terminal_immutable"] = expect_pg_error(
            db,
            {"55000"},
            lambda c: c.execute("UPDATE file_objects SET content_status='READY' WHERE id=%s", (f_orphan,)),
            "D-089 PURGED terminal immutable",
        )

        # 9. D-091 Manifest paired schema version check (rejects 4.0+1.0 and 3.0+2.0)
        rejections["manifest_mixed_v4_m1"] = expect_pg_error(
            db,
            {"23514"},
            lambda c: (
                c.execute(
                    """INSERT INTO changesets(id,dataset_id,workspace_id,parent_commit_id,author_id,message,changeset_schema_version,
                       changeset_digest,changeset_object_id,authored_at,item_count,created_at)
                       VALUES (%s,%s,%s,%s,%s,'bad-pair','1.0',%s,%s,%s,0,now())""",
                    (cs2, ds1, ws1, c1, u1, d11, f_cs2, authored),
                ),
                c.execute(
                    """INSERT INTO dataset_commits(id,dataset_id,parent_commit_id,label,status,changeset_id,manifest_digest,merkle_root,
                       created_by,manifest_object_id,created_at)
                       VALUES (%s,%s,%s,'bad-pair','COMMITTED',%s,%s,%s,%s,%s,now())""",
                    (c2, ds1, c1, cs2, d12, d15, u1, f_m2),
                ),
                c.execute(
                    """INSERT INTO manifests(id,dataset_id,commit_id,parent_commit_id,parent_manifest_digest,changeset_digest,manifest_digest,
                       canonicalization_scheme,manifest_schema_version,merkle_schema_version,hash_algorithm,entry_count,created_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,'RFC8785-JCS','4.0','1.0','SHA-256',0,now())""",
                    (m2, ds1, c2, c1, d2, d11, d12),
                ),
            ),
            "D-091 manifest mixed (4.0, 1.0) rejected",
        )

        # 10. D-090 MERKLE_TREE derived index & digest freeze
        di_id = uuid4()
        db.execute(
            """INSERT INTO derived_indexes(id,dataset_id,commit_id,index_type,source_manifest_digest,source_changeset_digest,
               builder_version,build_mode,status)
               VALUES (%s,%s,%s,'MERKLE_TREE',%s,%s,'merkle-v2-builder-1.0','FULL_SNAPSHOT','BUILDING')""",
            (di_id, ds1, c1, d2, d1),
        )
        db.execute(
            "UPDATE derived_indexes SET status='READY',payload_digest=%s,index_digest=%s,payload_object_id=%s,built_at=now() WHERE id=%s",
            (d5, d15, f_bundle, di_id),
        )
        rejections["derived_index_digest_frozen"] = expect_pg_error(
            db,
            {"55000"},
            lambda c: c.execute("UPDATE derived_indexes SET payload_digest=%s WHERE id=%s", (d16, di_id)),
            "D-090 derived_indexes payload_digest frozen once indexed",
        )

        # 11. Branch requests NOT NULL branch_name + WORK branch creation
        rejections["branch_name_not_null"] = expect_pg_error(
            db,
            {"23502"},
            lambda c: c.execute(
                """INSERT INTO branch_requests(id,dataset_id,requested_by_user_id,idempotency_key,request_digest,source_ref_id,
                   base_commit_id,branch_name,purpose,status,created_at,updated_at)
                   VALUES (%s,%s,%s,'br-null',%s,%s,%s,NULL,'review','PENDING',now(),now())""",
                (uuid4(), ds1, u1, d7, ref1, c1),
            ),
            "greenfield branch_name NOT NULL",
        )
        br_id = uuid4()
        with db.transaction():
            db.execute(
                """INSERT INTO dataset_refs(id,dataset_id,name,target_commit_id,updated_by,lock_version,updated_at,kind,state,
                   fork_commit_id,fork_manifest_digest,origin_ref_id,origin_head_commit_id,origin_ref_lock_version,purpose,created_by,created_at)
                   VALUES (%s,%s,'seg-exp-a',%s,%s,0,now(),'WORK','ACTIVE',%s,%s,%s,%s,1,'segmentation',%s,now())""",
                (ref_work, ds1, c1, u1, c1, d2, ref1, c1, u1),
            )
            db.execute(
                """INSERT INTO branch_requests(id,dataset_id,requested_by_user_id,idempotency_key,request_digest,source_ref_id,
                   base_commit_id,result_ref_id,branch_name,purpose,status,created_at,updated_at)
                   VALUES (%s,%s,%s,'br-ok',%s,%s,%s,%s,'seg-exp-a','segmentation','COMMITTED',now(),now())""",
                (br_id, ds1, u1, d7, ref1, c1, ref_work),
            )
        rejections["branch_request_terminal_frozen"] = expect_pg_error(
            db,
            {"55000"},
            lambda c: c.execute("UPDATE branch_requests SET status='FAILED',error_code='X' WHERE id=%s", (br_id,)),
            "branch_requests terminal frozen",
        )

        # 12. Idempotency, export_jobs, evidence_build_jobs (+ D-089 one-active partial unique index)
        idem_id = uuid4()
        db.execute(
            "INSERT INTO idempotency_records VALUES (%s,%s,'PATCH','/datasets/{dataset_id}','idem-gf-1',%s,200,'{}',%s,now())",
            (idem_id, u1, d7, ds1),
        )
        rejections["idempotency_frozen"] = expect_pg_error(
            db, {"55000"}, lambda c: c.execute("UPDATE idempotency_records SET status_code=201 WHERE id=%s", (idem_id,)), "greenfield idem frozen"
        )
        rejections["idempotency_delete_denied"] = expect_pg_error(
            db, {"42501"}, lambda c: c.execute("DELETE FROM idempotency_records WHERE id=%s", (idem_id,)), "greenfield idem delete denied"
        )

        exp_id = uuid4()
        db.execute(
            """INSERT INTO export_jobs(id,dataset_id,commit_id,manifest_digest,requested_by_user_id,idempotency_key,
               request_digest,object_ids_json,subset_manifest_digest,status,created_at,updated_at)
               VALUES (%s,%s,%s,%s,%s,'exp-1',%s,'[]',%s,'PENDING',now(),now())""",
            (exp_id, ds1, c1, d2, u1, d7, d8),
        )
        db.execute("UPDATE export_jobs SET status='COMPLETED',artifact_file_object_id=%s,updated_at=now() WHERE id=%s", (f_bundle, exp_id))
        rejections["export_terminal_frozen"] = expect_pg_error(
            db,
            {"55000"},
            lambda c: c.execute("UPDATE export_jobs SET status='FAILED',artifact_file_object_id=NULL,error_code='X' WHERE id=%s", (exp_id,)),
            "greenfield export terminal frozen",
        )

        ev_id = uuid4()
        db.execute(
            """INSERT INTO evidence_build_jobs(id,dataset_id,commit_id,expected_manifest_digest,requested_by_user_id,status,created_at,updated_at)
               VALUES (%s,%s,%s,%s,%s,'PENDING',now(),now())""",
            (ev_id, ds1, c1, d2, u1),
        )
        rejections["evidence_build_one_active"] = expect_pg_error(
            db,
            {"23505"},
            lambda c: c.execute(
                """INSERT INTO evidence_build_jobs(id,dataset_id,commit_id,expected_manifest_digest,requested_by_user_id,status,created_at,updated_at)
                   VALUES (%s,%s,%s,%s,%s,'RUNNING',now(),now())""",
                (uuid4(), ds1, c1, d2, u1),
            ),
            "D-089 evidence_build_jobs_one_active",
        )
        db.execute(
            "UPDATE evidence_build_jobs SET status='COMPLETED',evidence_bundle_object_id=%s,evidence_bundle_digest=%s,updated_at=now() WHERE id=%s",
            (f_bundle, d5, ev_id),
        )
        rejections["evidence_terminal_frozen"] = expect_pg_error(
            db,
            {"55000"},
            lambda c: c.execute(
                "UPDATE evidence_build_jobs SET status='FAILED',evidence_bundle_object_id=NULL,evidence_bundle_digest=NULL,error_code='X' WHERE id=%s",
                (ev_id,),
            ),
            "greenfield evidence terminal frozen",
        )

        # 13. Release + D-091 chain_anchors (4.0/2.0 paired + reject 4.0/1.0) + chain_transactions + atomic RECONCILE_FAILED
        rejections["anchor_mixed_v4_m1"] = expect_pg_error(
            db,
            {"23514"},
            lambda c: c.execute(
                """INSERT INTO chain_anchors(id,network_id,contract_address,dataset_id,commit_id,manifest_digest,merkle_root,
                   commitment_digest,file_count,hash_algorithm,manifest_schema_version,merkle_schema_version,canonicalization_scheme,publisher_address,status)
                   VALUES (%s,'1337','0x2222222222222222222222222222222222222222',%s,%s,%s,%s,%s,2,'SHA-256','4.0','1.0','RFC8785-JCS','0x1111111111111111111111111111111111111111','PENDING')""",
                (uuid4(), ds1, c1, d2, d8, d16),
            ),
            "D-091 chain_anchors mixed (4.0, 1.0) rejected",
        )
        rel_id, tx_id = uuid4(), uuid4()
        with db.transaction():
            db.execute(
                """INSERT INTO release_requests(id,dataset_id,commit_id,idempotency_key,requested_by_user_id,publisher_address,status,
                   network_id,contract_address,signer_key_id,trust_profile_digest,contract_profile_digest,created_at,updated_at)
                   VALUES (%s,%s,%s,'rel-1',%s,'0x1111111111111111111111111111111111111111','RUNNING','1337','0x2222222222222222222222222222222222222222','k1',%s,%s,now(),now())""",
                (rel_id, ds1, c1, u1, d7, d7),
            )
            db.execute(
                """INSERT INTO release_records(id,release_request_id,dataset_id,commit_id,publisher_address,published_by_user_id,status,created_at)
                   VALUES (%s,%s,%s,%s,'0x1111111111111111111111111111111111111111',%s,'PENDING',now())""",
                (rel_id, rel_id, ds1, c1, u1),
            )
            db.execute(
                """INSERT INTO chain_anchors(id,network_id,contract_address,dataset_id,commit_id,manifest_digest,merkle_root,
                   commitment_digest,file_count,hash_algorithm,manifest_schema_version,merkle_schema_version,canonicalization_scheme,publisher_address,status)
                   VALUES (%s,'1337','0x2222222222222222222222222222222222222222',%s,%s,%s,%s,%s,2,'SHA-256','4.0','2.0','RFC8785-JCS','0x1111111111111111111111111111111111111111','PENDING')""",
                (rel_id, ds1, c1, d2, d8, d7),
            )
            db.execute("UPDATE release_records SET chain_anchor_id=%s,commitment_digest=%s,status='READY_TO_ANCHOR' WHERE id=%s", (rel_id, d7, rel_id))

        db.execute(
            """INSERT INTO chain_transactions(id,chain_anchor_id,idempotency_key,attempt_number,nonce,signer_attempt_ref,receipt_status,prepared_at,submitted_at)
               VALUES (%s,%s,'gf-tx-1',1,0,'gf-signer-1','PREPARED',now(),NULL)""",
            (tx_id, rel_id),
        )
        db.execute("UPDATE chain_transactions SET tx_hash=%s,receipt_status='SUBMITTED',submitted_at=now() WHERE id=%s", ("0x" + d3, tx_id))
        rejections["submitted_at_frozen"] = expect_pg_error(
            db, {"55000"}, lambda c: c.execute("UPDATE chain_transactions SET submitted_at=now()+interval '1s' WHERE id=%s", (tx_id,)), "greenfield submitted_at frozen"
        )
        rejections["receipt_missing_block_hash"] = expect_pg_error(
            db, {"23514"}, lambda c: c.execute("UPDATE chain_transactions SET receipt_status='CONFIRMED',block_number=1 WHERE id=%s", (tx_id,)), "greenfield validated receipt_block_evidence"
        )
        db.execute("UPDATE chain_transactions SET receipt_status='CONFIRMED',block_number=1,block_hash=%s,confirmed_at=now() WHERE id=%s", ("0x" + d4, tx_id))

        with db.transaction():
            db.execute("UPDATE chain_anchors SET status='CONFIRMED',anchored_at=now() WHERE id=%s", (rel_id,))
            db.execute("UPDATE release_records SET status='RELEASED',released_at=now() WHERE id=%s", (rel_id,))
            db.execute("UPDATE release_requests SET status='CONFIRMED',updated_at=now() WHERE id=%s", (rel_id,))

        rejections["non_atomic_reconcile_failed"] = expect_pg_error(
            db,
            {"23514"},
            lambda c: (
                c.execute("UPDATE chain_anchors SET status='RECONCILE_FAILED' WHERE id=%s", (rel_id,)),
                c.execute("SET CONSTRAINTS ALL IMMEDIATE"),
            ),
            "greenfield non-atomic RECONCILE_FAILED rejected",
        )

        with db.transaction():
            db.execute("UPDATE chain_anchors SET status='RECONCILE_FAILED' WHERE id=%s", (rel_id,))
            db.execute("UPDATE release_records SET status='RECONCILE_FAILED' WHERE id=%s", (rel_id,))
            db.execute("UPDATE release_requests SET status='RECONCILE_FAILED',error_code='CHAIN_RECONCILE_FAILED',updated_at=now() WHERE id=%s", (rel_id,))
        rejections["reconcile_failed_terminal"] = expect_pg_error(
            db, {"55000"}, lambda c: c.execute("UPDATE release_records SET status='RELEASED' WHERE id=%s", (rel_id,)), "greenfield RECONCILE_FAILED terminal"
        )

    # 14. Real dual-session lock-wait concurrency tests (G4 verification freeze + Ref lock)
    g4_result = verify_dual_session_g4(greenfield_dsn, c1, obj1, f_report, d2, d8)
    ref_lock_result = verify_dual_session_ref_lock(greenfield_dsn, ref1)

    return {
        "status": "PASS",
        "table_count": len(tables),
        "not_valid_constraints": 0,
        "statement_triggers": 3,
        "mvm_runtime_least_privilege": "PASS",
        "rejection_checks_count": len(rejections),
        "rejections": rejections,
        "dual_session_g4": g4_result,
        "dual_session_ref_lock": ref_lock_result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-isolated-cluster", action="store_true")
    parser.add_argument("--prepare-only", action="store_true", help="仅验证独立 cluster 启停和连接，不执行契约 SQL")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()
    if not args.allow_isolated_cluster:
        parser.error("需要 --allow-isolated-cluster；只创建任务专用临时 cluster")

    import psycopg

    package = WORK / "node_modules/@embedded-postgres/windows-x64"
    metadata = json.loads((package / "package.json").read_text(encoding="utf-8"))
    assert metadata["version"] == "16.6.0-beta.15", "平台包版本与契约不符"

    cluster_root = Path(tempfile.mkdtemp(prefix="mvm-pg16-gf-")).resolve()
    assert str(cluster_root).isascii(), "请将 TEMP 指向 ASCII 路径后重试"
    native = cluster_root / "native"
    shutil.copytree(package / "native", native)
    executables = {name: next(native.rglob(name + ".exe")) for name in ("initdb", "pg_ctl", "postgres")}

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    data = cluster_root / "data"
    hash_sources = [
        CONTRACTS / "greenfield-baseline.sql",
        CONTRACTS / "signer-sqlite-schema.sql",
        CONTRACTS.parent / "fixtures/archive-v4/manifest-v4-test-vectors.json",
        CONTRACTS.parent / "fixtures/archive-v4/merkle-v2-test-vectors.json",
        CONTRACTS.parent / "fixtures/archive-v4/commitment-v4-test-vectors.json",
        CONTRACTS.parent / "fixtures/archive-v3/manifest-v3-test-vectors.json",
        CONTRACTS.parent / "reference/manifest_v4.py",
        CONTRACTS.parent / "reference/version_control.py",
    ]
    source_hashes = {os.path.relpath(p, CONTRACTS).replace("\\", "/"): digest(p) for p in hash_sources}
    report = {
        "mode": "pure-greenfield-d091",
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "RUNNING",
        "package": metadata["name"] + "@" + metadata["version"],
        "source": "https://github.com/leinelissen/embedded-postgres",
        "server_binary": run([executables["postgres"], "--version"]).stdout.strip(),
        "psycopg_version": psycopg.__version__,
        "source_sha256": source_hashes,
        "cluster_directory": "<TEMP_CLUSTER_REDACTED>",
        "listen_address": "127.0.0.1",
        "port": port,
        "auth": "trust; isolated loopback contract-test cluster only",
        "service_registered": False,
    }

    start_attempted = False
    try:
        init = run([executables["initdb"], "-D", data, "-U", "mvm_test", "-A", "trust", "--encoding=UTF8", "--locale=C"], timeout=60)
        (cluster_root / "initdb.log").write_text(init.stdout + init.stderr, encoding="utf-8")
        with (data / "postgresql.conf").open("a", encoding="utf-8") as config:
            config.write(f"\nlisten_addresses = '127.0.0.1'\nport = {port}\nmax_connections = 16\n")
        start_attempted = True
        with (cluster_root / "pg_ctl.log").open("w", encoding="utf-8") as control_log:
            subprocess.run(
                [str(executables["pg_ctl"]), "-D", str(data), "-l", str(cluster_root / "postgres.log"), "-w", "-t", "30", "start"],
                check=True,
                stdout=control_log,
                stderr=control_log,
                creationflags=NO_WINDOW,
                timeout=40,
            )

        admin_dsn = f"host=127.0.0.1 port={port} user=mvm_test dbname=postgres connect_timeout=5"
        with psycopg.connect(admin_dsn, autocommit=True) as connection:
            report["server_version"] = connection.execute("SELECT version()").fetchone()[0]
            connection.execute("CREATE DATABASE mvm_greenfield_test")

        if args.prepare_only:
            report["status"] = "PREPARED"
            return

        greenfield_dsn = f"host=127.0.0.1 port={port} user=mvm_test dbname=mvm_greenfield_test connect_timeout=5"
        report["greenfield_baseline"] = verify_greenfield_baseline(greenfield_dsn)
        report["signer_sqlite_schema"] = verify_signer_sqlite_schema(cluster_root)

        assert source_hashes == {os.path.relpath(p, CONTRACTS).replace("\\", "/"): digest(p) for p in hash_sources}, "验证期间源文件发生变化，应重新执行"
        report["status"] = "PASS"
    except Exception as error:
        report["status"] = "FAIL"
        report["error"] = str(error)
        raise
    finally:
        report["server_stopped"] = not start_attempted
        if start_attempted:
            stop = subprocess.run(
                [str(executables["pg_ctl"]), "-D", str(data), "-w", "-t", "30", "-m", "fast", "stop"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=NO_WINDOW,
                timeout=40,
            )
            report["server_stopped"] = stop.returncode == 0
            report["stop_exit_code"] = stop.returncode
            if not report["server_stopped"]:
                report["status"] = "FAIL"
                report["stop_stderr"] = stop.stderr
        report["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": report["status"], "server_stopped": report["server_stopped"], "report": str(args.report)}, ensure_ascii=False))

    if report["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
