"""真实HTTP端到端验收。--describe仅输出预期，不伪造服务/故障注入通过。
MVM_TEST_TOKEN为测试账号token；故障钩子是部署适配器，规范见README。
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

STEPS = [
 ('导入','两份合成DICOM为READY，object_id为UUIDv7'),
 ('部分暂存','工作区A/B，暂存A后预览selected=1/result=1'),
 ('V1','根Commit仅含A，B编辑保留'),
 ('发布','Request CONFIRMED、Record RELEASED、Commit仍COMMITTED'),
 ('篡改检测','改动A存储字节后FULL=FILE_MISMATCH，复原后新验证PASS'),
 ('V2','同工作区暂存B，新Commit父=V1、成员数2'),
 ('恢复','分别按目标Ref恢复MAIN和WORK，验证父版本、恢复来源与Merkle Root；WORK旧头返回REF_MOVED'),
 ('RPC超时','V3发布保持非终态，不得RELEASED/FAILED/ABANDONED'),
 ('Worker重启','停止/重启Worker并恢复RPC，同请求最终CONFIRMED'),
 ('重复发布','相同幂等键同请求；新键409；链上仅一个VersionAnchored')]

def require_ref(items, dataset_id, kind, *, ref_id=None):
    matches = [
        ref for ref in items
        if ref['dataset_id'] == dataset_id
        and ref['kind'] == kind
        and ref['state'] == 'ACTIVE'
        and (ref['id'] == ref_id if ref_id is not None else ref['name'] == 'main')
    ]
    assert len(matches) == 1, ('目标Ref不存在或不唯一', dataset_id, kind, ref_id)
    return matches[0]


def restore_request(ref):
    return {
        'target_ref_id': ref['id'],
        'expected_ref_target': ref['target_commit_id'],
        'expected_ref_lock_version': ref['lock_version'],
    }


def execute(args):
    base=args.base_url.rstrip('/')
    origin=urllib.parse.urlsplit(base)
    token=os.environ.get('MVM_TEST_TOKEN')
    if not token: raise ValueError('MVM_TEST_TOKEN required')
    results=[]
    def request(method,path,body=None,key=None,multipart=None,expected=(200,201,202)):
        url=path if path.startswith('http') else base+'/'+path.lstrip('/')
        target=urllib.parse.urlsplit(url)
        if (target.scheme,target.netloc)!=(origin.scheme,origin.netloc): raise ValueError('poll_url跨源拒绝')
        headers={'Authorization':'Bearer '+token}
        if method!='GET':headers['Idempotency-Key']=key or str(uuid.uuid4())
        if multipart:
            data,content_type=multipart;headers['Content-Type']=content_type
        else:
            data=None if body is None else json.dumps(body).encode();headers['Content-Type']='application/json'
        req=urllib.request.Request(url,data=data,method=method,headers=headers)
        # 不跟随跨源重定向，避免把认证头送到新主机。
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*unused): return None
        try:
            with urllib.request.build_opener(NoRedirect).open(req,timeout=30) as response:
                status=response.status;raw=response.read()
        except urllib.error.HTTPError as error: status=error.code;raw=error.read()
        assert status in expected,(method,path,status)
        return json.loads(raw)
    def poll(path,terminal):
        deadline=time.monotonic()+args.timeout
        while time.monotonic()<deadline:
            value=request('GET',path)
            if value['status'] in terminal:return value
            time.sleep(.5)
        raise TimeoutError('等待终态超时：'+path)
    def hook(action,context):
        result=subprocess.run([sys.executable,str(args.fault_hook),'--action',action],input=json.dumps(context),text=True,capture_output=True,timeout=60)
        if result.returncode:raise RuntimeError('故障适配器失败：'+action)
        evidence=json.loads(result.stdout)
        assert evidence.get('observed') is True,('未取得故障观测',action)
        return evidence
    def mark(index):results.append({'step':STEPS[index][0],'status':'PASS'});print(STEPS[index][0]+': PASS',flush=True)
    ds=request('POST','datasets',{'name':'e2e-'+str(uuid.uuid4()),'data_type':'DICOM'})['id']

    def current_ref(kind, *, ref_id=None):
        path = f'datasets/{ds}/refs'
        items = []
        page = request('GET', path)
        while True:
            items.extend(page['items'])
            if not page['has_more']:
                break
            page = request('GET', path + '?' + urllib.parse.urlencode({'cursor': page['next_cursor']}))
        return require_ref(items, ds, kind, ref_id=ref_id)

    def restore_path(source):
        return f'datasets/{ds}/commits/{source["id"]}/restore'

    def restore_workspace(source, ref):
        restored = request('POST', restore_path(source), restore_request(ref), expected=(201,))
        assert restored['target_ref_id'] == ref['id']
        assert restored['base_commit_id'] == ref['target_commit_id']
        assert restored['base_ref_lock_version'] == ref['lock_version']
        assert restored['restored_from_commit_id'] == source['id']
        return restored['id']

    main_ref = current_ref('MAIN')
    assert main_ref['target_commit_id'] is None
    subject_id = args.subject_id or request('POST', f'datasets/{ds}/subjects', {'deidentification_profile':'synthetic-test'})['id']
    objects=[]
    for i in range(2):
        path=args.images/f'image-{i:06d}.dcm'
        boundary='mvm'+uuid.uuid4().hex
        fields={'subject_id':subject_id,'object_type':'IMAGE','stable_key':ds+f'/{i}','relative_path':path.name,'role':'image'}
        chunks=[]
        for name,value in fields.items():
            content_type='\r\nContent-Type: application/json' if name=='metadata_snapshot' else ''
            chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"{content_type}\r\n\r\n{value}\r\n'.encode())
        chunks += [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\nContent-Type: application/dicom\r\n\r\n'.encode(),path.read_bytes(),f'\r\n--{boundary}--\r\n'.encode()]
        obj=request('POST',f'datasets/{ds}/objects',multipart=(b''.join(chunks),'multipart/form-data; boundary='+boundary))
        assert obj['content_status']=='READY' and uuid.UUID(obj['object_id']).version==7
        objects.append(obj)
    mark(0)
    ws=request('POST',f'datasets/{ds}/workspaces',{'target_ref_id':main_ref['id'],'base_commit_id':None});wid=ws['id']
    def current():return request('GET',f'workspaces/{wid}')
    def stage(ids):return request('POST',f'workspaces/{wid}/staging',{'expected_workspace_lock_version':current()['lock_version'],'object_ids':ids})
    def commit(message):
        job=request('POST',f'workspaces/{wid}/commit',{'message':message,'expected_workspace_lock_version':current()['lock_version']})
        done=poll(f'commit-requests/{job["id"]}',{'COMMITTED','FAILED'});assert done['status']=='COMMITTED',done.get('error_code')
        return request('GET',f'datasets/{ds}/commits/{done["commit_id"]}')
    for obj in objects:request('POST',f'workspaces/{wid}/changes',{'expected_workspace_lock_version':current()['lock_version'],'object_id':obj['object_id'],'after_state':obj['state']})
    stage([objects[0]['object_id']]);preview=request('GET',f'workspaces/{wid}/staging/preview')
    assert preview['selected_object_count']==preview['result_entry_count']==1 and preview['valid'];mark(1)
    v1=commit('V1 partial');assert v1['parent_commit_id'] is None and v1['entry_count']==1;mark(2)
    def release(c,key):return request('POST',f'datasets/{ds}/commits/{c["id"]}/release',{},key)
    r1=release(v1,str(uuid.uuid4()));assert poll(f'release-requests/{r1["release_request_id"]}',{'CONFIRMED','FAILED','RECONCILE_FAILED','ABANDONED'})['status']=='CONFIRMED'
    assert request('GET',f'datasets/{ds}/commits/{v1["id"]}/release')['status']=='RELEASED';mark(3)
    def verify(c):
        job=request('POST',f'datasets/{ds}/commits/{c["id"]}/verify',{'verification_scope':'FULL','expected_manifest_digest':c['manifest_digest'],'trust_basis':'CHAIN_ANCHOR'})
        return poll(f'verification/{job["verification_id"]}',{'PASS','FILE_MISMATCH','MANIFEST_MISMATCH','CHANGESET_MISMATCH','EVIDENCE_MISMATCH','MERKLE_MISMATCH','CHAIN_MISMATCH','INCOMPLETE','ERROR'})
    context={'dataset_id':ds,'commit_id':v1['id'],'file_object_id':objects[0]['file_object_id']}
    try:
        hook('tamper_file',context)
        assert verify(v1)['status']=='FILE_MISMATCH'
    finally:hook('restore_file',context)
    assert verify(v1)['status']=='PASS';mark(4)
    stage([objects[1]['object_id']]);v2=commit('V2 remainder');assert v2['parent_commit_id']==v1['id'] and v2['entry_count']==2;mark(5)
    main_at_v2 = current_ref('MAIN', ref_id=main_ref['id'])
    assert main_at_v2['target_commit_id'] == v2['id']
    wid = restore_workspace(v1, main_at_v2)
    v3 = commit('restore V1 content on main')
    assert v3['parent_commit_id'] == v2['id']
    assert v3['merkle_root'] == v1['merkle_root'] and v3['manifest_digest'] != v1['manifest_digest']
    main_at_v3 = current_ref('MAIN', ref_id=main_ref['id'])
    assert main_at_v3['target_commit_id'] == v3['id']

    work_at_fork = request('POST', f'datasets/{ds}/branches', {
        'source_ref_id': main_ref['id'],
        'base_commit_id': v1['id'],
        'name': 'e2e-restore',
        'purpose': '验证独立WORK分支的恢复与冲突',
        'expected_source_head': main_at_v3['target_commit_id'],
        'expected_source_lock_version': main_at_v3['lock_version'],
    }, expected=(201,))
    assert work_at_fork['kind'] == 'WORK' and work_at_fork['state'] == 'ACTIVE'
    assert work_at_fork['origin_ref_id'] == main_ref['id']
    assert work_at_fork['fork_commit_id'] == work_at_fork['target_commit_id'] == v1['id']
    work_workspace = request('POST', f'datasets/{ds}/workspaces', {
        'target_ref_id': work_at_fork['id'],
        'base_commit_id': v1['id'],
    })
    assert work_workspace['target_ref_id'] == work_at_fork['id']
    wid = work_workspace['id']
    request('POST', f'workspaces/{wid}/changes', {
        'expected_workspace_lock_version': current()['lock_version'],
        'object_id': objects[1]['object_id'],
        'after_state': objects[1]['state'],
    })
    stage([objects[1]['object_id']])
    work_added = commit('add image to WORK before restore')
    assert work_added['parent_commit_id'] == v1['id'] and work_added['entry_count'] == 2
    work_at_added = current_ref('WORK', ref_id=work_at_fork['id'])
    assert work_at_added['target_commit_id'] == work_added['id']
    assert work_at_added['lock_version'] == work_at_fork['lock_version'] + 1

    stale = request('POST', restore_path(v1), restore_request(work_at_fork), expected=(409,))
    assert stale['code'] == 'REF_MOVED'
    assert current_ref('WORK', ref_id=work_at_fork['id']) == work_at_added
    wid = restore_workspace(v1, work_at_added)
    work_restored = commit('restore V1 content on WORK')
    assert work_restored['parent_commit_id'] == work_added['id']
    assert work_restored['merkle_root'] == v1['merkle_root']
    assert work_restored['manifest_digest'] != v1['manifest_digest']
    assert current_ref('WORK', ref_id=work_at_fork['id'])['target_commit_id'] == work_restored['id']
    assert current_ref('MAIN', ref_id=main_ref['id']) == main_at_v3
    mark(6)
    context={'dataset_id':ds,'commit_id':v3['id']};key=str(uuid.uuid4())
    try:
        hook('rpc_timeout_on',context)
        r3=release(v3,key);context['release_request_id']=r3['release_request_id']
        hook('await_rpc_timeout_observed',context)
        state=request('GET',f'release-requests/{r3["release_request_id"]}')
        assert state['status'] in ('PENDING','RUNNING','RETRYABLE');mark(7)
        hook('worker_stop',context)
    finally:
        hook('rpc_timeout_off',context);hook('worker_start',context)
    assert poll(f'release-requests/{r3["release_request_id"]}',{'CONFIRMED','FAILED','RECONCILE_FAILED','ABANDONED'})['status']=='CONFIRMED';mark(8)
    assert release(v3,key)['release_request_id']==r3['release_request_id']
    conflict=request('POST',f'datasets/{ds}/commits/{v3["id"]}/release',{},str(uuid.uuid4()),expected=(409,))
    assert conflict['code']=='INVALID_STATE_TRANSITION'
    assert hook('count_version_anchored',context)['count']==1;mark(9)
    assert request('GET',f'datasets/{ds}/commits/{v1["id"]}')['status']=='COMMITTED'
    return {'status':'PASS','dataset_id':ds,'steps':results,'cleanup':'保留专用测试数据及证据，不自动删除'}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--describe',action='store_true');p.add_argument('--base-url');p.add_argument('--subject-id');p.add_argument('--images',type=Path);p.add_argument('--fault-hook',type=Path);p.add_argument('--timeout',type=int,default=300);p.add_argument('--report',type=Path)
    args=p.parse_args()
    if args.describe:print(json.dumps({'status':'NOT_RUN','steps':[{'step':a,'expected':b} for a,b in STEPS]},ensure_ascii=False,indent=2))
    else:
        if not all([args.base_url,args.images,args.fault_hook]):p.error('需要已部署专用测试API、生成影像与故障适配器；当前不能假定可运行')
        result=execute(args)
        if args.report:args.report.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=False))
