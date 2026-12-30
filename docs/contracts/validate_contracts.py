"""OpenAPI、冻结向量传输映射、Activity载体及配置schema的一致性检查。"""
from dataclasses import replace
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import runpy
import shutil
import sys
import tempfile
import yaml
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate

HERE=Path(__file__).resolve().parent

def assert_openapi_generated_matches() -> None:
    """在隔离目录重建 OpenAPI，避免校验过程改写已跟踪产物。"""
    with tempfile.TemporaryDirectory(prefix='mvm-openapi-drift-') as temp:
        generated = Path(temp) / 'build_openapi.py'
        shutil.copyfile(HERE / 'build_openapi.py', generated)
        runpy.run_path(str(generated), run_name='__main__')
        expected = (HERE / 'openapi.yaml').read_bytes()
        actual = (generated.with_name('openapi.yaml')).read_bytes()
        expected_normalized = expected.replace(b'\r\n', b'\n')
        actual_normalized = actual.replace(b'\r\n', b'\n')
        if actual_normalized != expected_normalized:
            raise AssertionError('openapi.yaml 与 build_openapi.py 生成结果漂移')

def module(name):
    spec=importlib.util.spec_from_file_location(name,HERE/(name+'.py'))
    value=importlib.util.module_from_spec(spec);sys.modules[name]=value;spec.loader.exec_module(value);return value

def main():
    assert_openapi_generated_matches()
    spec=yaml.safe_load((HERE/'openapi.yaml').read_text(encoding='utf-8'));validate(spec)
    ops={(method.upper(),path) for path,methods in spec['paths'].items() for method in methods}
    docs=(HERE.parent/'02-system-overall-design.md').read_text(encoding='utf-8')
    documented=re.findall(r'\| `(GET|POST|PATCH|DELETE)` \| `([^`]+)`',docs)
    for method,path in documented:
        path=path.split('?')[0]
        assert (method,path) in ops,(method,path)
    assert {(m,p.split('?')[0]) for m,p in documented} == ops, '总体设计接口清单与 OpenAPI 不一致'
    errors_doc=(HERE/'errors.md').read_text(encoding='utf-8')
    documented_errors=set(re.findall(r'^\| \d{3} \| ([A-Z0-9_]+) \|',errors_doc,re.M))
    openapi_errors=set(spec['components']['schemas']['Error']['properties']['code']['enum'])
    assert documented_errors == openapi_errors, ('errors.md 与 OpenAPI 错误码不一致', documented_errors ^ openapi_errors)
    for path,methods in spec['paths'].items():
        for method,operation in methods.items():
            if method in ('post','patch','delete'):
                assert any(p.get('$ref')=='#/components/parameters/IdempotencyKey' for p in operation.get('parameters',[])),(method,path)
    release_example = docs.split('### 4.3 发布请求契约',1)[1].split('```json',2)[2].split('```',1)[0]
    Draft202012Validator({'$ref':'#/components/schemas/ReleaseRequest','components':spec['components']}).validate(json.loads(release_example))
    schemas=spec['components']['schemas']
    vectors=json.loads((HERE.parent/'fixtures/archive-v3/changeset-v1-test-vectors.json').read_text(encoding='utf-8'))['vectors']
    state_schema={'$ref':'#/components/schemas/ObjectState','components':spec['components']}
    states=0
    for vector in vectors:
        for item in vector['changeset_object']['items']:
            for side in ('before_state','after_state'):
                if item[side] is not None:Draft202012Validator(state_schema).validate(item[side]);states+=1
    w=module('workflow_types')
    uid='018f2b1c-0000-7000-8000-000000000001';digest='a'*64
    blob=w.BlobRef(uid,digest,1,uid,None)
    context=w.FrozenCommitContext('1.0',w.Stage.LOADED,uid,uid,uid,uid,None,None,digest,digest,digest,1,'0x'+'1'*40,uid,'1337','0x'+'2'*40,digest,digest,'test-key',blob,blob,blob,
                                  manifest_schema_version='4.0',merkle_schema_version='2.0')
    assert w.from_json(w.to_json(context))==context
    historical=replace(context,dataset_id='00000000-0000-0000-0000-000000000001')
    assert w.from_json(w.to_json(historical))==historical
    try:w.to_json(replace(context,dataset_id='00000000-0000-0000-0000-000000000000'));raise AssertionError('NIL UUID accepted')
    except ValueError:pass
    run={'id':uid,'experiment_id':uid,'experiment_input_id':uid,'code_repository':'https://example.invalid/test',
         'code_commit_id':'test','parameters':{},'environment':{},'container_image_digest':digest,
         'started_at':None,'completed_at':None,'status':'PENDING','parameters_digest':digest,'artifacts':[],'metrics_json':{},'error_code':None}
    Draft202012Validator({'$ref':'#/components/schemas/ExperimentRun','components':spec['components']}).validate(run)
    bad=json.loads(w.to_json(context));bad['orm_object']={}
    try:w.from_json(json.dumps(bad));raise AssertionError('extra field accepted')
    except TypeError:pass
    try:w.to_json(replace(context,stage=w.Stage.FILES_VERIFIED));raise AssertionError('missing report accepted')
    except ValueError:pass
    c=replace(context,stage=w.Stage.FILES_VERIFIED,file_check_report=blob)
    c=replace(c,stage=w.Stage.MANIFEST_BUILT,candidate_manifest=blob)
    c=replace(c,stage=w.Stage.MERKLE_BUILT,candidate_merkle_root=digest)
    c=replace(c,stage=w.Stage.DIGESTS_VERIFIED)
    c=replace(c,stage=w.Stage.COMMITMENT_BUILT,commitment=blob,commitment_digest=digest)
    c=replace(c,stage=w.Stage.PERSISTED,chain_anchor_id=uid)
    c=replace(c,stage=w.Stage.SUBMITTED,transaction_id=uid,tx_hash='0x'+digest)
    c=replace(c,stage=w.Stage.RECEIPT_FOUND,receipt=w.ReceiptRef(uid,'0x'+digest,10,'0x'+'b'*64,0,'SUCCESS'))
    c=replace(c,stage=w.Stage.FINALIZED);assert w.from_json(w.to_json(c))==c
    for sample in (context, c):
        for manifest, merkle in [('4.0','2.0'),('3.0','1.0')]:
            expected = replace(sample,manifest_schema_version=manifest,merkle_schema_version=merkle)
            assert w.from_json(w.to_json(expected)) == expected
        for manifest, merkle in [('4.0','1.0'),('3.0','2.0'),('5.0','2.0'),('4.0','9.0')]:
            try:
                w.to_json(replace(sample,manifest_schema_version=manifest,merkle_schema_version=merkle))
                raise AssertionError('非法协议组合被接受')
            except ValueError as exc:
                assert str(exc) == 'protocol'
        raw = json.loads(w.to_json(sample))
        del raw['manifest_schema_version'],raw['merkle_schema_version']
        assert w.from_json(json.dumps(raw)) == replace(sample,manifest_schema_version='3.0',merkle_schema_version='1.0')
        for field, version in [('manifest_schema_version','3.0'),('merkle_schema_version','1.0')]:
            try:
                w.from_json(json.dumps({**raw, field: version}))
                raise AssertionError('不完整版本被接受')
            except ValueError:
                pass
    config=module('check_configuration')
    root={'schema_version':'1.0','network_id':'1337','chain_id':'1337','genesis_block_hash':'0x'+'1'*64,'contract_address':'0x'+'2'*40,'contract_code_sha256':'3'*64,'deployment_block':1,'checkpoint_block':2,'checkpoint_hash':'0x'+'4'*64,'consensus':'QBFT','validators':['0x'+'5'*40],'publishers':[{'address':'0x'+'6'*40,'key_id':'test-only','from_block':1,'through_block':None}]}
    raw=json.dumps(root).encode();config.validate(raw,hashlib.sha256(raw).hexdigest())
    try:config.validate(raw,'0'*64);raise AssertionError('untrusted root accepted')
    except ValueError:pass
    assert set(schemas['ObjectState']['required'])=={'object_state_schema_version','object_id','case_id','role','format','relative_path','size_bytes','sha256','metadata_snapshot'}
    assert 'RUNNING' in schemas['VerificationRecord']['properties']['status']['enum']
    assert 'platform_role' in schemas['UserProfile']['properties']
    assert 'OTHER' in schemas['ObjectUploadRequest']['properties']['object_type']['enum']
    assert {'target_ref_id','changeset_digest','manifest_digest','merkle_root'} <= set(schemas['CommitRequest']['properties'])
    assert 'RECONCILE_FAILED' in schemas['ReleaseRequest']['properties']['status']['enum']
    assert 'RECONCILE_FAILED' in schemas['ReleaseRecord']['properties']['status']['enum']
    assert 'anchor_status' in schemas['ReleaseRequest']['properties'] and 'anchor_status' in schemas['ReleaseRecord']['properties']
    assert set(schemas['AbandonRelease']['properties']) == {'reason','expected_status','operator_notes'}
    assert {'updated_by','updated_at'} <= set(schemas['DatasetRef']['properties'])
    assert 'prepared_at' in schemas['ChainTransaction']['properties'] and {'type':'null'} in schemas['ChainTransaction']['properties']['submitted_at']['anyOf']
    assert {'type':'null'} in schemas['ChainTransaction']['properties']['tx_hash']['anyOf']
    assert ('POST','/datasets/{dataset_id}/files/preflight') in ops
    assert ('POST','/datasets/{dataset_id}/objects:batch-register') in ops
    assert ('POST','/workspaces/{workspace_id}/changes:batch') in ops
    assert ('POST','/workspaces/{workspace_id}/staging:unstage-batch') in ops
    assert ('POST','/datasets/{dataset_id}/commits/{commit_id}/views:resolve') in ops
    assert ('GET','/datasets/{dataset_id}/commits/{commit_id}/proofs/merkle') in ops
    assert ('GET','/datasets/{dataset_id}/commits/{commit_id}/shards') in ops
    assert ('POST','/datasets/{dataset_id}/splits:validate') in ops
    assert ('GET','/datasets/{dataset_id}/subjects/{subject_id}/blast-radius') in ops
    assert ('POST','/datasets/{dataset_id}/subjects/{subject_id}/redaction-workspace') in ops
    assert 'FILE_QUARANTINED' in openapi_errors
    assert 'SUBJECT_SPLIT_LEAKAGE' in openapi_errors
    assert 'MERKLE_TREE' in schemas['IndexItem']['properties']['index_type']['enum']
    assert '2.0' in schemas['MerkleProofBundle']['properties']['merkle_schema_version']['enum']
    assert {'case_id','entry_count','case_manifest_digest','case_merkle_root'} <= set(schemas['CaseShardRef']['properties'])
    assert 'source_layers' in schemas['StageRequest']['properties']
    assert {'semantic_triage','domain_guard_checks'} <= set(schemas['StagingPreview']['properties'])
    assert 'stage_all' in schemas['StageRequest']['properties']
    assert {'dataset_id','existing_in_dataset','missing_in_dataset'} == set(schemas['FilePreflightResponse']['properties'])
    assert set(schemas['FilePreflightCandidate']['required']) == {'sha256','size_bytes'}
    results={'status':'PASS','openapi_paths':len(spec['paths']),'operations':len(ops),'schemas':len(schemas),'documented_operations_covered':len(documented),'error_codes_matched':len(openapi_errors),'fixture_object_states_validated':states,'workflow_roundtrip':'PASS','workflow_extra_fields_and_stage_rejection':'PASS','trust_root_schema_and_pin':'PASS','trust_root_test_values':'synthetic memory-only; not deployed'}
    if '--report' in sys.argv:
        Path(sys.argv[sys.argv.index('--report')+1]).write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(results,ensure_ascii=False))
if __name__=='__main__':main()
