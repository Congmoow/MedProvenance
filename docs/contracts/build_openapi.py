"""生成 OpenAPI 3.1 契约；不生成业务实现。运行后必须执行 validate_contracts.py。"""
import json
from pathlib import Path
import yaml

OUT = Path(__file__).with_name('openapi.yaml')
S = {}
# 内联的新响应不共享 YAML 对象身份，以免重排无关契约的锚点。
def inline_schema(value): return json.loads(json.dumps(value))
def ref(name): return {'$ref': '#/components/schemas/' + name}
def nullable(schema): return {'anyOf': [schema, {'type': 'null'}]}
def arr(schema): return {'type': 'array', 'items': schema}
def enum(*values): return {'type': 'string', 'enum': list(values)}
def obj(props, optional=()):
    return {'type': 'object', 'additionalProperties': False, 'properties': props,
            'required': [x for x in props if x not in optional]}
def add(name, props, optional=()): S[name] = obj(props, optional); return ref(name)
U = {'type':'string','format':'uuid','pattern':'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$','not':{'const':'00000000-0000-0000-0000-000000000000'}}
V7 = {**U, 'pattern':'^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'}
D = {'type':'string','pattern':'^[0-9a-f]{64}$'}
T = {'type':'string','format':'date-time'}
STR = {'type':'string'}
N = {'type':'integer','minimum':0,'maximum':9007199254740991}
URL = {'type':'string','format':'uri-reference'}
ADDR = {'type':'string','pattern':'^0x[0-9a-f]{40}$'}
TX = {'type':'string','pattern':'^0x[0-9a-f]{64}$'}
CHANGE = enum('ADDED','DELETED','MODIFIED','MOVED','MOVED_AND_MODIFIED','UNCHANGED')
S['JsonValue'] = {'anyOf':[{'type':'null'},{'type':'boolean'},N,STR,arr(ref('JsonValue')),{'type':'object','additionalProperties':ref('JsonValue')}]}
S['JsonValue']['anyOf'][2] = {'type':'integer','minimum':-9007199254740991,'maximum':9007199254740991}
add('AnnotationTarget',{'object_id':U,'file_sha256':D,'semantic_metadata_digest':nullable(D)})
S['MetadataSnapshot'] = {'type':'object','properties':{'semantic':{'type':'object','additionalProperties':ref('JsonValue')},'annotation_targets':{'type':'array','minItems':1,'items':ref('AnnotationTarget')}},'additionalProperties':ref('JsonValue'),'description':'完整冻结元数据；DICOM/NIfTI semantic 字段白名单、数字规范字符串、标注约束按03§6和§12.2校验。不可从当前业务表补齐。JSON数字仅安全整数；小数为规范十进制字符串。'}
state={'object_state_schema_version':{'const':'1.0'},'object_id':U,'case_id':{'type':'string','minLength':1},'role':enum('image','annotation','metadata','other'),'format':enum('DICOM','NIfTI','JSON','CSV','PNG','OTHER'),'relative_path':{'type':'string','minLength':1,'description':'NFC、相对路径、/分隔；禁止空段、.、..、反斜杠、冒号和NUL。'},'size_bytes':N,'sha256':D,'metadata_snapshot':ref('MetadataSnapshot')}
add('ObjectState',state)
S['ObjectState']['allOf']=[{'if':{'properties':{'role':{'const':'annotation'}}},'then':{'properties':{'metadata_snapshot':{'required':['annotation_targets']}}},'else':{'properties':{'metadata_snapshot':{'not':{'required':['annotation_targets']}}}}}]
entry={k:v for k,v in state.items() if k not in ('object_state_schema_version','metadata_snapshot')}
entry.update(metadata_digest=D,semantic_metadata_digest=nullable(D)); add('ManifestEntry',entry)
add('ErrorDetails',{'release_request_id':U,'expected_ref_target':nullable(U),'actual_ref_target':nullable(U),'expected_lock_version':N,'actual_lock_version':N,'object_ids':arr(U),'paths':arr(STR),'field':STR,'reason':STR,'retry_after_seconds':N},optional=('release_request_id','expected_ref_target','actual_ref_target','expected_lock_version','actual_lock_version','object_ids','paths','field','reason','retry_after_seconds'))
codes=['UNAUTHENTICATED','FORBIDDEN','NOT_FOUND','VERSION_IMMUTABLE','REF_MOVED','WORKSPACE_MOVED','WORKSPACE_BUSY','OBJECT_CONFLICT','PATH_CONFLICT','RESTORE_RESTART_REQUIRED','IDEMPOTENCY_KEY_REUSED','IDEMPOTENCY_KEY_REQUIRED','INVALID_STATE_TRANSITION','ANNOTATION_TARGET_REQUIRED','ANNOTATION_TARGET_MISSING','ANNOTATION_TARGET_STALE','INVALID_TARGET_ORDER','FILE_NOT_IN_DATASET','FILE_QUARANTINED','SUBJECT_SPLIT_LEAKAGE','VALIDATION_ERROR','MANIFEST_MISMATCH','DEPENDENCY_UNAVAILABLE','EVIDENCE_UNAVAILABLE','ABANDONMENT_UNSAFE','EMPTY_CHANGESET','BRANCH_NAME_EXISTS','BRANCH_NAME_INVALID','BASE_COMMIT_NOT_READY','SOURCE_COMMIT_NOT_REACHABLE','SOURCE_REF_MOVED','BRANCH_ARCHIVED','MAIN_ARCHIVE_FORBIDDEN','RESTORE_OUTSIDE_BRANCH_HISTORY','INTERNAL_ERROR']
add('Error',{'code':enum(*codes),'message':STR,'request_id':U,'details':ref('ErrorDetails')},('details',))
add('DatasetCreate',{'name':{'type':'string','minLength':1,'maxLength':200},'description':STR,'data_type':enum('DICOM','NIFTI','MIXED')},('description',))
add('DatasetUpdate',{'name':{'type':'string','minLength':1,'maxLength':200},'description':STR,'status':enum('ACTIVE','ARCHIVED')},('name','description','status'))
S['DatasetUpdate']['minProperties']=1
S['DatasetUpdate']['description']='至少提供一个待更新字段；仅数据集 OWNER 可编辑名称/描述或将 ACTIVE 数据集归档为 ARCHIVED。非法状态转换返回 409 INVALID_STATE_TRANSITION。'
add('Dataset',{'id':U,'name':STR,'description':STR,'data_type':enum('DICOM','NIFTI','MIXED'),'owner_id':U,'status':enum('ACTIVE','ARCHIVED'),'created_at':T,'updated_at':T})
S['Dataset']['properties']['membership_role']=enum('OWNER','EDITOR','REVIEWER','VIEWER')
S['Dataset']['properties'].update(main_commit_id=nullable(U),head_label=nullable(STR),entry_count=N,
    case_count=N,total_bytes=N,cover_object_id=nullable(U),release_status=nullable(STR))
add('ObjectUploadRequest',{'file':{'type':'string','format':'binary'},'subject_id':U,'object_type':enum('CASE','IMAGE','ANNOTATION','METADATA','OTHER'),'stable_key':STR,'relative_path':STR,'role':state['role'],'format':state['format'],'metadata_snapshot':ref('MetadataSnapshot')},('format','metadata_snapshot'))
S['ObjectUploadRequest']['description']='format 和 metadata_snapshot.semantic 仅为可选校验提示。服务端从读回字节独立提取并比对（DICOM 顶层 8 键、精确十进制与 NIfTI 16 元素矩阵/-0.0 归零遵循 D-088），冲突返回 422；验收通过后原子绑定 dataset_file_objects。标注（SEG/NIfTI Mask）须提供 annotation_targets；DICOM-SR 建议归为 role=metadata；.xlsx/.xls/.txt/.xml/.zip 归为 format=OTHER。'
add('ObjectUpload',{'object_id':V7,'file_object_id':U,'sha256':D,'size_bytes':N,'content_status':{'const':'READY'},'state':ref('ObjectState')})
add('ObjectBatchRegisterItem',{'subject_id':U,'object_type':enum('CASE','IMAGE','ANNOTATION','METADATA','OTHER'),'stable_key':STR,'relative_path':STR,'role':state['role'],'file_object_id':U,'expected_sha256':D,'metadata_snapshot':ref('MetadataSnapshot')},('metadata_snapshot',))
add('ObjectBatchRegisterRequest',{'items':{'type':'array','minItems':1,'maxItems':1000,'items':ref('ObjectBatchRegisterItem')}})
S['ObjectBatchRegisterRequest']['description']='基于本数据集已授权且 content_status=READY 的既有 file_object_id 免上传字节批量注册新逻辑对象（服务端生成 UUIDv7，上限 1000 项，闭合 preflight 秒传链路）。服务端核对 (dataset_id, file_object_id) 归属、expected_sha256 与 READY 状态（未绑定返回 422 FILE_NOT_IN_DATASET，已隔离返回 409 FILE_QUARANTINED），并独立读回/校验权威语义元数据，禁止客户端覆盖。'
add('ObjectBatchRegisterResponse',{'dataset_id':U,'items':arr(ref('ObjectUpload'))})
add('FileUploadRequest',{'file':{'type':'string','format':'binary'},'format':state['format'],'semantic_metadata':{'type':'object','additionalProperties':ref('JsonValue')}},('format','semantic_metadata'))
S['FileUploadRequest']['description']='仅上传物理文件字节而不新建逻辑对象，用于为既有 object_id 提交文件修订。format 和 semantic_metadata 仅为可选校验提示，服务端从读回字节独立检测并提取，冲突返回 422。'
add('FileUpload',{'file_object_id':U,'sha256':D,'size_bytes':N,'format':state['format'],'semantic_metadata':nullable({'type':'object','additionalProperties':ref('JsonValue')}),'content_status':{'const':'READY'}})
add('FilePreflightCandidate',{'sha256':D,'size_bytes':N})
add('FilePreflightRequest',{'files':{'type':'array','minItems':1,'maxItems':1000,'items':ref('FilePreflightCandidate')}})
S['FilePreflightRequest']['description']='数据集作用域秒传预检请求；使用 POST Body 避免文件摘要进入 URL 日志。单次最多 1000 项（批量超千文件时客户端须自动分片调用）；服务端仅在当前数据集授权域（dataset_file_objects 与本数据集历史 Commit 成员）内核对，严禁探测全局 file_objects。'
add('FilePreflightMatch',{'sha256':D,'file_object_id':U,'size_bytes':N})
add('FilePreflightResponse',{'dataset_id':U,'existing_in_dataset':arr(ref('FilePreflightMatch')),'missing_in_dataset':arr(D)})
S['FilePreflightResponse']['description']='仅返回已绑定至当前数据集或存在于本数据集历史 Commit 成员中的 READY 文件；即使相同字节已存在于其他数据集的全局 file_objects，本数据集仍返回 missing_in_dataset 并须走完整上传与脱敏检验。'
add('WorkspaceCreate',{'target_ref_id':nullable(U),'base_commit_id':nullable(U)},('target_ref_id','base_commit_id'))
add('Workspace',{'id':U,'dataset_id':U,'target_ref_id':U,'base_commit_id':nullable(U),'owner_id':U,'status':enum('OPEN','COMMITTING','CLOSED'),'lock_version':N,'base_ref_lock_version':N,'restored_from_commit_id':nullable(U),'created_at':T,'updated_at':T})
add('WorkspaceCloseRequest',{'expected_workspace_lock_version':N})
ACTOR_KIND = enum('HUMAN','QC_WORKER','AI_AGENT')
PROV_META = {'type':'object','additionalProperties':ref('JsonValue')}
add('ChangeRequest',{'expected_workspace_lock_version':N,'object_id':U,'after_state':nullable(ref('ObjectState')),'actor_kind':{**ACTOR_KIND,'default':'HUMAN'},'source_layer':{'type':'string','minLength':1,'maxLength':64,'default':'default'},'provenance_meta':PROV_META},('actor_kind','source_layer','provenance_meta'))
S['ChangeRequest']['description']='after_state 非空时，其 sha256 对应的 file_object 必须为 READY 且已通过 dataset_file_objects 绑定至当前数据集，或存在于当前数据集历史 Commit 成员中；跨数据集探测或引用未绑定文件摘要将被拒绝（422 FILE_NOT_IN_DATASET，无数据集权限返回 403 FORBIDDEN），已被深度质检或合规隔离的文件返回 409 FILE_QUARANTINED。actor_kind/source_layer/provenance_meta 为非协议工作区协作元数据（D-090），不进入冻结 Manifest v3/Changeset v1。'
add('BatchChangeItem',{'object_id':U,'after_state':nullable(ref('ObjectState')),'actor_kind':{**ACTOR_KIND,'default':'HUMAN'},'source_layer':{'type':'string','minLength':1,'maxLength':64,'default':'default'},'provenance_meta':PROV_META},('actor_kind','source_layer','provenance_meta'))
add('BatchChangeRequest',{'expected_workspace_lock_version':N,'items':{'type':'array','minItems':1,'maxItems':1000,'items':ref('BatchChangeItem')}})
S['BatchChangeRequest']['description']='批量记录工作区对象净变化（单批 1–1000 项，单数据库事务原子校验并推进一次 workspace_lock_version，用于 100K 规模批量导入与 Worker/Agent 双轨 WAL 写入）。批内禁止重复 object_id；所有非空 after_state.sha256 均须属于当前数据集且 content_status=READY，任一项失败整体回滚。'
add('WorkspaceChange',{'id':U,'workspace_id':U,'object_id':U,'change_type':CHANGE,'change_revision':N,'before_state':nullable(ref('ObjectState')),'after_state':nullable(ref('ObjectState')),'actor_kind':ACTOR_KIND,'source_layer':STR,'provenance_meta':PROV_META,'workspace_lock_version':N},('actor_kind','source_layer','provenance_meta'))
add('BatchChangeResponse',{'workspace_id':U,'workspace_lock_version':N,'recorded_count':N,'items':arr(ref('WorkspaceChange'))})
LAYER_FILTER={'type':'string','minLength':1,'maxLength':64}
CHANGE_FILTER=obj({'actor_kind':ACTOR_KIND,'source_layer':LAYER_FILTER,'all_changes':{'type':'boolean'}},('actor_kind','source_layer','all_changes'))
CHANGE_FILTER['anyOf']=[{'required':['actor_kind']},{'required':['source_layer']},{'required':['all_changes'],'properties':{'all_changes':{'const':True}}}]
CHANGE_FILTER['description']='对当前净变更取来源与逻辑层交集，或仅传 all_changes=true 选择全部净变更。不得与其他选择器混用。'
add('StageRequest',{'expected_workspace_lock_version':N,'object_ids':{'type':'array','minItems':1,'maxItems':1000,'uniqueItems':True,'items':U},'stage_all':{'type':'boolean','default':False},'source_layers':{'type':'array','minItems':1,'maxItems':32,'uniqueItems':True,'items':{'type':'string','minLength':1,'maxLength':64}}},('object_ids','stage_all','source_layers'))
S['StageRequest']['anyOf']=[{'required':['object_ids']},{'properties':{'stage_all':{'const':True}},'required':['stage_all']},{'required':['source_layers']}]
S['StageRequest']['description']='将指定 object_ids（最多 1000 项）、指定逻辑叠加层（source_layers，如 annotations/curation）或工作区全部未暂存变更（stage_all=true）固定加入 Staging Index；三者至少提供一个。'
add('UnstageBatchRequest',{'expected_workspace_lock_version':N,'object_ids':{'type':'array','minItems':1,'maxItems':1000,'uniqueItems':True,'items':U},'unstage_all':{'type':'boolean','default':False}},('object_ids','unstage_all'))
S['UnstageBatchRequest']['anyOf']=[{'required':['object_ids']},{'properties':{'unstage_all':{'const':True}},'required':['unstage_all']}]
S['UnstageBatchRequest']['description']='批量取消指定 object_ids（最多 1000 项）或全部已暂存项（unstage_all=true），保留工作区未提交编辑并推进一次 workspace_lock_version。'
for kind in ('StageRequest','UnstageBatchRequest'):
    S[kind]['properties']['change_filter']=inline_schema(CHANGE_FILTER)
    S[kind]['anyOf'].append({'required':['change_filter']})
    S[kind]['description']+='也可单独提供 change_filter，按同一工作区修订一次处理筛选组。'
add('StagingItem',{'object_id':U,'source_change_revision':N,'before_state':nullable(ref('ObjectState')),'staged_state':nullable(ref('ObjectState')),'staged_state_digest':D,'selected':{'type':'boolean'}})
add('StagingIndex',{'workspace_id':U,'workspace_lock_version':N,'staging_digest':D,'items':arr(ref('StagingItem'))})
add('LayerSummary',{'source_layer':STR,'change_count':N})
add('AnomalyBucket',{'category':enum('QUARANTINED_FILE','PHI_RISK','SPATIAL_GEOMETRY_DRIFT','CROSS_CASE_DUPLICATE_PIXEL','SUBJECT_SPLIT_LEAKAGE','ANNOTATION_TARGET_STALE'),'severity':enum('BLOCKING','WARNING'),'count':N,'sample_object_ids':arr(U)})
add('SemanticTriageSummary',{'subject_count':N,'series_count':N,'auto_clean_count':N,'review_required_count':N,'human_change_count':N,'qc_worker_change_count':N,'ai_agent_change_count':N,'by_layer':arr(ref('LayerSummary')),'anomaly_buckets':arr(ref('AnomalyBucket'))})
add('DomainGuardReport',{'blocking_passed':{'type':'boolean'},'subject_split_leakage_cases':arr(STR),'cross_case_duplicate_sha256':arr(D),'quarantined_object_ids':arr(U)})
add('StagingPreview',{'workspace_id':U,'workspace_lock_version':N,'base_commit_id':nullable(U),'staging_digest':D,'selected_object_count':N,'result_entry_count':N,'added':N,'deleted':N,'modified':N,'moved':N,'moved_and_modified':N,'valid':{'type':'boolean'},'conflicts':arr(ref('Error')),'semantic_triage':ref('SemanticTriageSummary'),'domain_guard_checks':ref('DomainGuardReport')},('semantic_triage','domain_guard_checks'))
add('CommitCreate',{'message':STR,'expected_workspace_lock_version':N})
add('CommitRequest',{'id':U,'dataset_id':U,'workspace_id':U,'target_ref_id':U,'candidate_commit_uuid':U,'commit_id':nullable(U),'changeset_digest':nullable(D),'manifest_digest':nullable(D),'merkle_root':nullable(D),'status':enum('PENDING','PREPARING','READY','COMMITTED','FAILED'),'error_code':nullable(STR),'poll_url':URL,'created_at':T,'updated_at':T})
S['CommitRequest']['allOf']=[{'if':{'properties':{'status':{'const':'COMMITTED'}}},'then':{'properties':{'commit_id':U,'changeset_digest':D,'manifest_digest':D,'merkle_root':D}},'else':{'properties':{'commit_id':{'type':'null'},'changeset_digest':{'type':'null'},'manifest_digest':{'type':'null'},'merkle_root':{'type':'null'}}}}]
add('RefreshRequest',{'expected_workspace_lock_version':N})
add('RestoreRequest',{'target_ref_id':U,'expected_ref_target':nullable(U),'expected_ref_lock_version':N})
add('DatasetCommitDetail',{'id':U,'dataset_id':U,'commit_number':N,'label':STR,'message':STR,'authored_at':T,'restored_from_commit_id':nullable(U),'status':{'const':'COMMITTED'},'parent_commit_id':nullable(U),'changeset_id':U,'changeset_digest':D,'manifest_digest':D,'merkle_root':D,'manifest_object_id':U,'manifest_schema_version':enum('4.0','3.0'),'merkle_schema_version':enum('2.0','1.0'),'entry_count':N,'case_shard_count':N,'created_by':U,'created_at':T},('manifest_schema_version','merkle_schema_version','case_shard_count'))
add('ChangesetItem',{'object_id':U,'change_type':enum('ADDED','DELETED','MODIFIED','MOVED','MOVED_AND_MODIFIED'),'before_state':nullable(ref('ObjectState')),'after_state':nullable(ref('ObjectState'))})
add('ChangesetDetail',{'id':U,'dataset_id':U,'commit_id':U,'changeset_schema_version':{'const':'1.0'},'changeset_digest':D,'changeset_object_id':U,'parent_commit_id':nullable(U),'parent_manifest_digest':nullable(D),'author_id':U,'authored_at':T,'message':STR,'restored_from_commit_id':nullable(U),'restored_from_manifest_digest':nullable(D),'item_count':N,'items':arr(ref('ChangesetItem')),'next_cursor':nullable(STR),'has_more':{'type':'boolean'}})
add('DiffItem',{'object_id':U,'change_type':CHANGE,'before_state':nullable(ref('ObjectState')),'after_state':nullable(ref('ObjectState'))})
add('CommitDiff',{'dataset_id':U,'commit_id':U,'against_commit_id':U,'manifest_digest':D,'against_manifest_digest':D,'items':arr(ref('DiffItem')),'next_cursor':nullable(STR),'has_more':{'type':'boolean'}})
add('BranchCreate',{'source_ref_id':U,'base_commit_id':U,'name':{'type':'string','minLength':1,'maxLength':128,'pattern':r'\S'},'purpose':{'type':'string','pattern':r'\S'},'expected_source_head':nullable(U),'expected_source_lock_version':nullable(N)},('expected_source_head','expected_source_lock_version'))
add('BranchArchive',{'expected_ref_lock_version':N})
add('DatasetRef',{'id':U,'dataset_id':U,'name':STR,'kind':enum('MAIN','WORK'),'state':enum('ACTIVE','ARCHIVED'),'fork_commit_id':nullable(U),'fork_manifest_digest':nullable(D),'origin_ref_id':nullable(U),'origin_head_commit_id':nullable(U),'origin_ref_lock_version':nullable(N),'purpose':STR,'target_commit_id':nullable(U),'lock_version':N,'created_by':U,'created_at':T,'updated_by':U,'updated_at':T,'archived_by':nullable(U),'archived_at':nullable(T)})
add('ExportCreate',{'object_ids':{'type':'array','uniqueItems':True,'items':U},'expected_manifest_digest':D})
add('ExportJob',{'id':U,'dataset_id':U,'commit_id':U,'manifest_digest':D,'object_ids':arr(U),'subset_manifest_digest':D,'status':enum('PENDING','RUNNING','COMPLETED','FAILED'),'download_url':nullable(URL),'expires_at':nullable(T),'poll_url':URL,'error':nullable(ref('Error'))})
add('VerifyRequest',{'verification_scope':{**enum('FULL','EVIDENCE_REPLAY'),'default':'FULL'},'expected_manifest_digest':D,'evidence_bundle_digest_expected':nullable(D),'trust_basis':enum('CHAIN_ANCHOR','LOCAL_SNAPSHOT')},('verification_scope','evidence_bundle_digest_expected'))
add('VerificationJob',{'verification_id':U,'dataset_id':U,'commit_id':U,'poll_url':URL})
vprops={'id':U,'commit_id':U,'verification_scope':enum('FULL','EVIDENCE_REPLAY'),'trust_basis':enum('CHAIN_ANCHOR','LOCAL_SNAPSHOT'),'evidence_bundle_object_id':nullable(U),'evidence_availability':enum('AVAILABLE','MISSING','UNREACHABLE','ACCESS_DENIED','NOT_CHECKED'),'changeset_replay_status':enum('PASS','MISMATCH','NOT_RUN'),'status':enum('RUNNING','PASS','FILE_MISMATCH','MANIFEST_MISMATCH','CHANGESET_MISMATCH','EVIDENCE_MISMATCH','MERKLE_MISMATCH','CHAIN_MISMATCH','INCOMPLETE','ERROR'),'started_at':T,'completed_at':nullable(T),'report_object_id':nullable(U),'evidence_issues':arr(ref('EvidenceIssue'))}
for digest in ['manifest_digest','changeset_digest','merkle_root','commitment_digest','evidence_bundle_digest']:
    for side in ['expected','actual']: vprops[digest+'_'+side] = D if side=='expected' and digest in ['manifest_digest','merkle_root'] else nullable(D)
add('EvidenceIssue',{'commit_id':U,'component':enum('MANIFEST','CHANGESET','BUNDLE','FILE','CHAIN'),'object_digest':nullable(D),'reason':enum('MISSING','UNREACHABLE','ACCESS_DENIED','MISMATCH','INVALID_SCHEMA'),'message':STR})
add('VerificationRecord',vprops)
# 展示和受权取件信息不参与冻结协议字节，字段可选以兼容旧客户端。
S['DatasetCommitDetail']['properties']['creator_display_name']=STR
S['DatasetCommitDetail']['properties']['has_release']={'type':'boolean','description':'仅在历史列表中提供，表示读取时是否有 RELEASED 记录。'}
S['VerificationRecord']['properties'].update(report_download_url=nullable(URL),report_expires_at=nullable(T))
S['VerificationRecord']['allOf']=[{'if':{'properties':{'completed_at':{'type':'string'}}},'then':{'properties':{'report_object_id':U,'status':enum('PASS','FILE_MISMATCH','MANIFEST_MISMATCH','CHANGESET_MISMATCH','EVIDENCE_MISMATCH','MERKLE_MISMATCH','CHAIN_MISMATCH','INCOMPLETE','ERROR')}},'else':{'properties':{'status':{'const':'RUNNING'},'report_object_id':{'type':'null'}}}}]
add('EvidenceNode',{'commit_id':U,'manifest_digest':D,'changeset_digest':D,'parent_commit_id':nullable(U),'parent_manifest_digest':nullable(D)})
add('BundleDescriptor',{'evidence_bundle_schema_version':{'const':'1.0'},'canonicalization_scheme':{'const':'RFC8785-JCS'},'dataset_id':U,'dataset_commit_id':U,'manifest_digest':D,'nodes':arr(ref('EvidenceNode'))})
add('DownloadObject',{'sha256':D,'size_bytes':N,'download_url':URL,'expires_at':T})
add('EvidenceBundle',{'evidence_bundle_object_id':U,'evidence_bundle_digest':D,'descriptor':ref('BundleDescriptor'),'objects':arr(ref('DownloadObject')),'bundle_download_url':URL,'expires_at':T})
add('EvidenceBuildJob',{'id':U,'dataset_id':U,'commit_id':U,'expected_manifest_digest':D,'status':enum('PENDING','RUNNING','COMPLETED','FAILED'),'evidence_bundle_digest':nullable(D),'evidence_verification_id':nullable(U),'poll_url':URL,'error':nullable(ref('Error'))})
add('ReleaseCreate',{'release_note':nullable(STR)},('release_note',))
ANCHOR_STATUS=nullable(enum('PENDING','SUBMITTED','CONFIRMED','RECONCILE_FAILED','ABANDONED'))
releasecommon={'dataset_commit_id':U,'manifest_digest':D,'merkle_root':D,'commitment_digest':nullable(D),'publisher_address':ADDR,'published_by_user_id':U,'tx_hash':nullable(TX),'anchor_status':ANCHOR_STATUS}
add('ReleaseRequest',{'release_request_id':U,**releasecommon,'status':enum('PENDING','RUNNING','RETRYABLE','CONFIRMED','FAILED','RECONCILE_FAILED','ABANDONED'),'poll_url':URL,'release_note':nullable(STR),'error_code':nullable(STR),'created_at':T,'updated_at':T})
add('ReleaseRecord',{'id':U,'release_request_id':U,**releasecommon,'chain_anchor_id':nullable(U),'status':enum('PENDING','VERIFYING','READY_TO_ANCHOR','ANCHORING','RETRYABLE','RELEASED','FAILED','RECONCILE_FAILED','ABANDONED'),'published_at':nullable(T)})
add('AbandonRelease',{'reason':{'type':'string','minLength':1},'expected_status':enum('READY_TO_ANCHOR','ANCHORING','RETRYABLE'),'operator_notes':nullable(STR)},('operator_notes',))
S['AbandonRelease']['description']='授权运维/审核者提交放弃原因与预期发布状态；服务端负责关闭签名器栅栏、汇总签名器本地/数据库/链上全部尝试并独立核验，自行组装落盘不可变放弃证据对象后原子推进三表为 ABANDONED。'
add('ChainTransaction',{'id':U,'chain_anchor_id':U,'network_id':STR,'tx_hash':nullable(TX),'receipt_status':enum('PREPARED','SUBMITTED','CONFIRMED','REVERTED','UNKNOWN'),'block_number':nullable(N),'block_hash':nullable(TX),'prepared_at':T,'submitted_at':nullable(T),'confirmed_at':nullable(T),'error_message':nullable(STR)})
S['ChainTransaction']['allOf']=[
    {'if':{'properties':{'receipt_status':{'const':'PREPARED'}}},'then':{'properties':{'submitted_at':{'type':'null'}}}},
    {'if':{'properties':{'receipt_status':enum('SUBMITTED','CONFIRMED','REVERTED','UNKNOWN')}},'then':{'properties':{'tx_hash':TX,'submitted_at':T}}},
]
add('ExperimentCreate',{'name':{'type':'string','minLength':1},'purpose':STR})
add('Experiment',{'id':U,'name':STR,'purpose':STR,'owner_id':U,'created_at':T})
add('ExperimentInputCreate',{'dataset_id':U,'dataset_commit_id':U,'expected_manifest_digest':D,'expected_evidence_bundle_digest':nullable(D),'object_ids':{'type':'array','items':U,'uniqueItems':True},'preprocess_config_digest':D,'code_commit_id':{'type':'string','minLength':1},'require_chain_anchor':{'type':'boolean','default':False}},('expected_evidence_bundle_digest','require_chain_anchor'))
add('ExperimentInput',{'id':U,'experiment_id':U,'dataset_id':U,'dataset_commit_id':U,'changeset_id':U,'changeset_digest':D,'dataset_manifest_digest':D,'dataset_merkle_root':D,'release_commitment_digest':nullable(D),'evidence_bundle_object_id':U,'evidence_bundle_digest':D,'evidence_verification_id':U,'case_list':arr(STR),'object_list':arr(U),'subset_manifest_digest':D,'preprocess_config_digest':D,'code_commit_id':STR})
add('ExperimentRunCreate',{'experiment_input_id':U,'code_repository':URL,'code_commit_id':STR,'parameters':{'type':'object','additionalProperties':ref('JsonValue')},'environment':{'type':'object','additionalProperties':STR},'container_image_digest':D,'started_at':nullable(T),'completed_at':nullable(T),'status':enum('PENDING','RUNNING','SUCCEEDED','FAILED')})
add('ExperimentRun',{'id':U,'experiment_id':U,**S['ExperimentRunCreate']['properties'],'parameters_digest':D})
add('ArtifactRegistration',{'file_object_id':U,'artifact_type':STR})
add('ExperimentArtifact',{'id':U,'run_id':U,'created_at':T,**S['ArtifactRegistration']['properties']})
metrics={'type':'object','additionalProperties':True}
add('RunResult',{'status':enum('RUNNING','SUCCEEDED','FAILED'),'started_at':T,'completed_at':nullable(T),'metrics_json':metrics,'error_code':nullable(STR)})
for field, field_type in [('metrics_json',metrics),('error_code',nullable(STR)),('artifacts',arr(ref('ExperimentArtifact')))]:
    S['ExperimentRun']['properties'][field]=field_type
    S['ExperimentRun']['required'].append(field)
for model in ('ExperimentRunCreate','ExperimentRun','RunResult'):
    S[model]['allOf']=[
        {'if':{'properties':{'status':{'const':'PENDING'}}},'then':{'properties':{'started_at':{'type':'null'}}},'else':{'properties':{'started_at':T}}},
        {'if':{'properties':{'status':enum('PENDING','RUNNING')}},'then':{'properties':{'completed_at':{'type':'null'}}},'else':{'properties':{'completed_at':T}}}]
add('UserProfile',{'id':U,'display_name':STR,'platform_role':enum('RESEARCHER','DATA_STEWARD','REVIEWER','SYS_ADMIN')})
add('MemberGrant',{'user_id':U,'role':enum('EDITOR','REVIEWER','VIEWER')})
add('DatasetMember',{'user_id':U,'role':enum('OWNER','EDITOR','REVIEWER','VIEWER'),'created_at':T})
add('SubjectCreate',{'deidentification_profile':STR})
add('Subject',{'id':U,'subject_code':STR,'deidentification_profile':STR})
add('AuditEvent',{'id':U,'action':STR,'resource_type':STR,'resource_id':U,'created_at':T})
add('IndexItem',{'index_type':enum('OBJECT_HISTORY','CASE_HISTORY','STATS','DIFF','MERKLE_TREE'),'index_digest':D,'payload_digest':D,'payload_download_url':URL,'expires_at':T})
# D-090: Clinical-Sparse Mount, Merkle Inclusion Proofs, Split Leakage Guard, Subject Blast Radius & Redaction
add('ClinicalViewFilter',{'case_ids':arr(STR),'roles':arr(state['role']),'formats':arr(state['format']),'modalities':arr(STR),'split_tag':STR,'exclude_quarantined':{'type':'boolean','default':True}},('case_ids','roles','formats','modalities','split_tag','exclude_quarantined'))
S['ClinicalViewFilter']['properties']['object_ids']={**arr(U),'uniqueItems':True,'description':'与其他筛选条件取交集。省略时不限对象，显式空数组返回空子集。'}
add('ClinicalViewRequest',{'expected_manifest_digest':D,'filters':ref('ClinicalViewFilter'),'include_download_urls':{'type':'boolean','default':False}},('filters','include_download_urls'))
S['ClinicalViewRequest']['description']='基于固定 Commit 与 expected_manifest_digest 解析临床语义稀疏视图（供 Proof-Carrying DataLoader / 虚拟挂载 / mvm-cache-daemon 懒加载与实时 SHA-256 校验）。过滤项放 POST Body 避免病例列表进入 URL 日志；不匹配摘要返回 409 MANIFEST_MISMATCH。'
add('ClinicalViewEntry',{'object_id':U,'case_id':STR,'role':state['role'],'format':state['format'],'relative_path':STR,'sha256':D,'size_bytes':N,'leaf_hash':nullable(D),'content_status':enum('READY','QUARANTINED'),'download_url':nullable(URL),'expires_at':nullable(T)})
S['ClinicalViewEntry']['properties'].update(metadata_digest=D,semantic_metadata_digest=nullable(D))
add('ClinicalViewManifest',{'dataset_id':U,'commit_id':U,'manifest_digest':D,'merkle_root':D,'subset_manifest_digest':D,'matched_object_count':N,'excluded_quarantined_count':N,'total_unique_bytes':N,'entries':arr(ref('ClinicalViewEntry')),'next_cursor':nullable(STR),'has_more':{'type':'boolean'}})
add('CaseShardRef',{'case_id':STR,'entry_count':N,'case_manifest_digest':D,'case_merkle_root':D,'download_url':nullable(URL),'expires_at':nullable(T)},('download_url','expires_at'))
S['CaseShardRef']['description']='Manifest v4 / Merkle v2 的病例分片承诺引用（D-091）；前 4 个核心字段组成上层树叶子输入（SHA256(0x03 || JCS(case_shard_ref))），download_url/expires_at 仅为在线响应元数据不参与摘要。'
add('CaseShardPage',{'dataset_id':U,'commit_id':U,'manifest_digest':D,'manifest_schema_version':enum('4.0','3.0'),'merkle_schema_version':enum('2.0','1.0'),'total_entry_count':N,'items':arr(ref('CaseShardRef')),'next_cursor':nullable(STR),'has_more':{'type':'boolean'}})
add('MerkleProofStep',{'position':enum('LEFT','RIGHT'),'hash':D})
add('MerkleInclusionProof',{'object_id':U,'case_id':STR,'leaf_index':N,'case_leaf_count':N,'leaf_hash':D,'entry':ref('ManifestEntry'),'case_siblings':arr(ref('MerkleProofStep')),'case_shard_ref':ref('CaseShardRef'),'shard_index':N,'case_shard_count':N,'shard_leaf_hash':D,'dataset_siblings':arr(ref('MerkleProofStep')),'siblings':arr(ref('MerkleProofStep'))},('case_leaf_count','case_siblings','case_shard_ref','shard_index','case_shard_count','shard_leaf_hash','dataset_siblings','siblings'))
add('MerkleProofBundle',{'dataset_id':U,'commit_id':U,'manifest_digest':D,'merkle_root':D,'merkle_schema_version':enum('2.0','1.0'),'leaf_count':N,'case_shard_count':N,'tree_height':N,'proofs':arr(ref('MerkleInclusionProof')),'next_cursor':nullable(STR),'has_more':{'type':'boolean'}},('case_shard_count',))
S['MerkleProofBundle']['description']='支持现行 Merkle v2 两级病例分片包含证明（下层 case_siblings 验证 case_merkle_root + 上层 0x03 域分离 dataset_siblings 验证链上 merkle_root，100K 规模单叶总计约 544 B；整病例抽检仅需 CaseShard v1 原文 + ~224 B 上层兄弟节点），同时向下兼容 Merkle v1 扁平证明（siblings）。'
add('SplitPartitionSpec',{'name':{'type':'string','minLength':1,'maxLength':64},'object_ids':{'type':'array','minItems':1,'uniqueItems':True,'items':U}})
add('SplitGuardRequest',{'commit_id':U,'expected_manifest_digest':D,'splits':{'type':'array','minItems':2,'maxItems':16,'items':ref('SplitPartitionSpec')},'enforce_pixel_disjoint':{'type':'boolean','default':True}},('enforce_pixel_disjoint',))
S['SplitGuardRequest']['description']='在固定 Commit 上执行训练/验证/测试划分防泄露门禁：校验跨划分零病例重叠（subject/case_id 互斥）及零物理影像像素重合（sha256 互斥），通过时输出各划分冻结 Subset Manifest v1 摘要，违规可阻断并返回 409 SUBJECT_SPLIT_LEAKAGE。'
add('SplitPartitionDigest',{'name':STR,'object_count':N,'case_count':N,'subset_manifest_digest':D})
add('SplitLeakageConflict',{'kind':enum('SUBJECT_OVERLAP','PIXEL_SHA256_OVERLAP'),'key':STR,'splits':arr(STR),'object_ids':arr(U)})
add('SplitGuardReport',{'dataset_id':U,'commit_id':U,'manifest_digest':D,'passed':{'type':'boolean'},'partitions':arr(ref('SplitPartitionDigest')),'conflicts':arr(ref('SplitLeakageConflict'))})
add('BlastRadiusCommit',{'commit_id':U,'commit_number':N,'manifest_digest':D,'object_count':N,'released':{'type':'boolean'},'release_commitment_digest':nullable(D)})
add('BlastRadiusRef',{'ref_id':U,'name':STR,'kind':enum('MAIN','WORK'),'head_contains_subject':{'type':'boolean'}})
add('BlastRadiusExperiment',{'experiment_id':U,'experiment_input_id':U,'dataset_commit_id':U,'subset_manifest_digest':D,'run_ids':arr(U),'artifact_count':N})
add('SubjectBlastRadius',{'dataset_id':U,'subject_id':U,'case_id':STR,'affected_commits':arr(ref('BlastRadiusCommit')),'affected_refs':arr(ref('BlastRadiusRef')),'affected_experiments':arr(ref('BlastRadiusExperiment')),'next_cursor':nullable(STR),'has_more':{'type':'boolean'}})
S['SubjectBlastRadius']['description']='沿 CASE_HISTORY 派生索引与 experiment_inputs/runs 血缘图反向追踪指定病例的污染/撤回爆炸半径（仅返回调用方授权范围内记录）。'
add('RedactionWorkspaceRequest',{'target_ref_id':U,'expected_ref_target':nullable(U),'expected_ref_lock_version':N,'reason':enum('ETHICS_WITHDRAWAL','PHI_CONTAMINATION','CORRUPTED_ANNOTATION','OTHER'),'operator_notes':nullable(STR),'mark_files_for_gc_review':{'type':'boolean','default':False}},('operator_notes','mark_files_for_gc_review'))
S['RedactionWorkspaceRequest']['description']='面向病例伦理撤回或脏数据清理的一键合规工作区创建：在目标 Ref 当前头部原子新建工作区，自动填入该病例全部对象的 DELETED 变更（source_layer=curation）并写不可变 SUBJECT_REDACTION_INITIATED 审计，供复核后提交新 Commit 驱动模型重训/Unlearning；历史链上锚点保持不可篡改审计留痕。'
add('RedactionWorkspaceResponse',{'workspace':ref('Workspace'),'removed_object_count':N,'affected_commit_count':N,'affected_experiment_count':N})
add('ExperimentDetail',{**S['Experiment']['properties'],'inputs':arr(ref('ExperimentInput')),'runs':arr(ref('ExperimentRun'))})
for n,item in [('DatasetPage','Dataset'),('ObjectPage','ManifestEntry'),('DatasetRefPage','DatasetRef'),('MemberPage','DatasetMember'),('SubjectPage','Subject'),('CommitPage','DatasetCommitDetail'),('WorkspacePage','Workspace'),('WorkspaceChangePage','WorkspaceChange'),('VerificationPage','VerificationRecord'),('ExperimentPage','Experiment'),('AuditPage','AuditEvent'),('IndexPage','IndexItem')]:
    props={'items':arr(ref(item)),'next_cursor':nullable(STR),'has_more':{'type':'boolean'}}
    if n=='ObjectPage':props.update(commit_id=U,manifest_digest=D)
    add(n,props)

parameters={'Limit':{'name':'limit','in':'query','schema':{'type':'integer','minimum':1,'maximum':200,'default':50}},'Cursor':{'name':'cursor','in':'query','schema':{'type':'string','maxLength':2048}},'IdempotencyKey':{'name':'Idempotency-Key','in':'header','required':True,'schema':{'type':'string','minLength':1,'maxLength':128}}}
paths={}
def op(path, method, name, out, status=200, body=None, query=None, paged=False, description='', mime='application/json', extra=None):
    import re
    ps=[{'name':p,'in':'path','required':True,'schema':D if p=='evidence_bundle_digest' else TX if p=='tx_hash' else U} for p in re.findall(r'{(.*?)}',path)]
    if method in ('post','patch','delete'):ps.append({'$ref':'#/components/parameters/IdempotencyKey'})
    if paged:ps += [{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/Cursor'}]
    for key, schema, required in query or []:ps.append({'name':key,'in':'query','required':required,'schema':schema})
    responses={str(status):{'description':'成功；资源身份固定，状态含义见契约','content':{'application/json':{'schema':ref(out)}}}}
    for code in (401,403,404,409,422,500,503):responses[str(code)]={'$ref':'#/components/responses/Error'+str(code)}
    for code,typ in (extra or {}).items():responses[str(code)]={'description':'异步构建中；轮询 poll_url，完成后以原幂等键重试登记','content':{'application/json':{'schema':ref(typ)}}}
    operation={'operationId':name,'summary':name,'description':description or '身份与权限在每次请求重新验证。','parameters':ps,'responses':responses}
    if body:operation['requestBody']={'required':True,'content':{mime:{'schema':ref(body)}}}
    paths.setdefault(path,{})[method]=operation

op('/datasets','post','createDataset','Dataset',201,'DatasetCreate')
op('/datasets','get','listDatasets','DatasetPage',paged=True)
op('/datasets/{dataset_id}','get','getDataset','Dataset')
op('/datasets/{dataset_id}','patch','updateDataset','Dataset',200,'DatasetUpdate',description='仅数据集 OWNER 可编辑名称/描述或归档为 ARCHIVED；须携带 Idempotency-Key。')
op('/datasets/{dataset_id}/objects','post','uploadObject','ObjectUpload',201,'ObjectUploadRequest',mime='multipart/form-data',description='服务端生成UUIDv7。完整读回、摘要和脱敏校验后原子绑定 dataset_file_objects 并返回READY；上传不会自动加入Workspace。metadata_snapshot表单字段编码为application/json。')
op('/datasets/{dataset_id}/objects:batch-register','post','batchRegisterObjects','ObjectBatchRegisterResponse',201,'ObjectBatchRegisterRequest',description='基于 preflight 命中的本数据集已授权 READY file_object_id 批量免传字节注册新逻辑对象（上限 1000 项，服务端生成 UUIDv7 并复核语义与归属；未绑定返回 422 FILE_NOT_IN_DATASET，已隔离返回 409 FILE_QUARANTINED）。')
op('/datasets/{dataset_id}/files','post','uploadFile','FileUpload',201,'FileUploadRequest',mime='multipart/form-data',description='仅上传物理文件字节并执行格式检测、DICOM/NIfTI 语义提取与脱敏校验，通过后原子绑定 dataset_file_objects 并返回 READY，用于修订既有 object_id 而不创建孤立 data_objects。semantic_metadata 表单字段编码为 application/json。')
op('/datasets/{dataset_id}/files/preflight','post','preflightDatasetFiles','FilePreflightResponse',200,'FilePreflightRequest',description='数据集作用域秒传预检（只读核对，不产生写副作用；须具备该数据集上传权限并携带 Idempotency-Key）。仅查询当前数据集 dataset_file_objects 与本数据集历史 Commit 成员中的 READY 文件，严禁探测全局 file_objects 或泄露他方数据集文件存在性。')
op('/datasets/{dataset_id}/workspaces','post','createWorkspace','Workspace',201,'WorkspaceCreate',description='target_ref_id固定工作区所属分支；未提供时使用main。省略base_commit_id时在同一事务绑定当前头。显式null要求空头，UUID要求精确匹配，冲突返回409 REF_MOVED。')
op('/workspaces/{workspace_id}','get','getWorkspace','Workspace')
op('/workspaces/{workspace_id}/changes','get','listWorkspaceChanges','WorkspaceChangePage',paged=True,query=[
    ('actor_kind',inline_schema(ACTOR_KIND),False),('source_layer',inline_schema(LAYER_FILTER),False),('object_id',inline_schema(U),False),
    ('expected_workspace_lock_version',inline_schema(N),False)],
    description='分页读取当前净变更。筛选条件取交集，游标绑定修订、筛选及响应格式。指定修订已过期时返回 409 WORKSPACE_MOVED。显式请求 workspace-review 格式可取得匹配总数和当前页各对象的暂存修订，不含完整元数据。')
review_item=obj({'id':U,'object_id':U,'case_id':STR,'relative_path':STR,'change_type':CHANGE,
    'change_revision':N,'actor_kind':ACTOR_KIND,'source_layer':STR,'staged_change_revision':nullable(N)})
review_page=obj({'workspace_id':U,'workspace_lock_version':N,'total_count':N,
    'items':arr(review_item),'next_cursor':nullable(STR),'has_more':{'type':'boolean'}})
paths['/workspaces/{workspace_id}/changes']['get']['responses']['200']['content']['application/vnd.medprovenance.workspace-review+json']={'schema':inline_schema(review_page)}
op('/workspaces/{workspace_id}/changes','post','recordChange','WorkspaceChange',201,'ChangeRequest',description='记录单个工作区对象净变化；after_state.sha256 必须为 READY 且已通过 dataset_file_objects 绑定至当前数据集或存在于当前数据集历史 Commit 成员中，未绑定返回 422 FILE_NOT_IN_DATASET，已隔离返回 409 FILE_QUARANTINED（无权访问返回 403 FORBIDDEN）。')
op('/workspaces/{workspace_id}/changes:batch','post','recordChangesBatch','BatchChangeResponse',200,'BatchChangeRequest',description='批量记录工作区对象净变化（单批 1–1000 项，单事务校验并推进一次 workspace_lock_version，供 100K 规模批量导入使用；任一项未绑定/隔离或存在重复 object_id 整体回滚）。')
op('/workspaces/{workspace_id}/staging','get','getStagingIndex','StagingIndex',paged=True,
    query=[('expected_workspace_lock_version',inline_schema(N),False)],
    description='默认返回完整暂存索引及其 staging_digest。显式请求 workspace-review 时须提供预览的 expected_workspace_lock_version，按页只返回已撤销净变更但仍选中暂存的冻结修订。分页参数仅用于审阅格式。修订过期返回 409 WORKSPACE_MOVED。')
retained_page=obj({'workspace_id':U,'workspace_lock_version':N,
    'items':arr(obj({'object_id':U,'case_id':STR,'relative_path':STR,'source_change_revision':N})),
    'next_cursor':nullable(STR),'has_more':{'type':'boolean'}})
paths['/workspaces/{workspace_id}/staging']['get']['responses']['200']['content']['application/vnd.medprovenance.workspace-review+json']={'schema':inline_schema(retained_page)}
op('/workspaces/{workspace_id}/staging','post','stageChanges','StagingIndex',200,'StageRequest',description='将指定 object_ids（最多 1000 项）或全部变更（stage_all=true）固定加入 Staging Index。')
op('/workspaces/{workspace_id}/staging:unstage-batch','post','unstageChangesBatch','StagingIndex',200,'UnstageBatchRequest',description='批量取消指定 object_ids（最多 1000 项）或全部已暂存项（unstage_all=true），保留工作区未提交编辑。')
for route in ('staging','staging:unstage-batch'):
    operation=paths['/workspaces/{workspace_id}/'+route]['post']
    operation['description']+='可按 change_filter 选择净变更组。显式请求 staging-receipt 格式仅返回工作区、修订、摘要与暂存总数。'
    operation['responses']['200']['content']['application/vnd.medprovenance.staging-receipt+json']={'schema':inline_schema(obj({
        'workspace_id':U,'workspace_lock_version':N,'staging_digest':D,'selected_object_count':N}))}
op('/workspaces/{workspace_id}/staging/preview','get','previewStaging','StagingPreview')
review_preview=obj({'preview':ref('StagingPreview'),'retained_count':N,'samples':arr(obj({
    'object_id':U,'case_id':STR,'relative_path':STR}))})
paths['/workspaces/{workspace_id}/staging/preview']['get']['responses']['200']['content']['application/vnd.medprovenance.workspace-review+json']={'schema':inline_schema(review_preview)}
op('/workspaces/{workspace_id}/commit','post','createCommit','CommitRequest',202,'CommitCreate')
op('/commit-requests/{request_id}','get','getCommitRequest','CommitRequest')
op('/workspaces/{workspace_id}/refresh','post','refreshWorkspace','Workspace',200,'RefreshRequest')
op('/workspaces/{workspace_id}/close','post','closeWorkspace','Workspace',200,'WorkspaceCloseRequest',description='关闭不再使用的 OPEN 工作区；须匹配 expected_workspace_lock_version，COMMITTING 时返回 409 WORKSPACE_BUSY，已 CLOSED 使用新幂等键返回 409 INVALID_STATE_TRANSITION。')
op('/workspaces/{workspace_id}/staging/{object_id}','delete','unstageObject','StagingIndex',query=[('expected_workspace_lock_version',N,True)])
op('/datasets/{dataset_id}/commits/{commit_id}/objects','get','listCommitObjects','ObjectPage',paged=True)
op('/datasets/{dataset_id}/commits/{commit_id}/exports','post','createExport','ExportJob',202,'ExportCreate')
op('/exports/{export_id}','get','getExport','ExportJob')
op('/datasets/{dataset_id}/commits/{commit_id}','get','getCommit','DatasetCommitDetail')
op('/datasets/{dataset_id}/commits/{commit_id}/changeset','get','getCommitChangeset','ChangesetDetail',paged=True,description='按 object_id 升序分页返回该 Commit 的冻结 Changeset 元数据与变更项。')
op('/datasets/{dataset_id}/commits/{commit_id}/diff','get','diffCommit','CommitDiff',query=[('against',U,True)],paged=True)
op('/datasets/{dataset_id}/commits/{commit_id}/restore','post','restoreCommit','Workspace',201,'RestoreRequest')
op('/datasets/{dataset_id}/refs','get','listRefs','DatasetRefPage',paged=True,description='返回稳定Ref身份、分支基点、头部和归档状态；列表结果不能替代固定Commit作为实验输入。')
op('/datasets/{dataset_id}/branches','post','createBranch','DatasetRef',201,'BranchCreate',description='固定source_ref_id与base_commit_id创建用途分支；首次创建返回201，幂等重放返回同一Ref。')
op('/datasets/{dataset_id}/branches','get','listBranches','DatasetRefPage',paged=True,query=[('name',STR,False),('purpose',STR,False),('state',enum('ACTIVE','ARCHIVED'),False)],description='按名称和状态分页返回用途分支。')
op('/datasets/{dataset_id}/branches/{ref_id}/archive','post','archiveBranch','DatasetRef',200,'BranchArchive',description='仅WORK分支可归档；要求expected_ref_lock_version匹配。归档不删除历史、发布或实验依赖。')
op('/datasets/{dataset_id}/commits/{commit_id}/verify','post','verifyCommit','VerificationJob',202,'VerifyRequest')
op('/datasets/{dataset_id}/commits/{commit_id}/verifications','get','listCommitVerifications','VerificationPage',paged=True,description='分页返回该 Commit 的完整性验证记录列表（按 started_at DESC, id DESC）。')
op('/verification/{verification_id}','get','getVerification','VerificationRecord')
op('/datasets/{dataset_id}/commits/{commit_id}/evidence','get','resolveEvidence','EvidenceBundle',query=[('expected_manifest_digest',D,True)],extra={202:'EvidenceBuildJob'})
op('/datasets/{dataset_id}/commits/{commit_id}/evidence/{evidence_bundle_digest}','get','getEvidence','EvidenceBundle')
op('/evidence-jobs/{job_id}','get','getEvidenceJob','EvidenceBuildJob')
op('/datasets/{dataset_id}/commits/{commit_id}/release','post','releaseCommit','ReleaseRequest',202,'ReleaseCreate',description='发起链上 Release。受理前及 Release 工作流核验阶段均须确认目标 Commit 全部引用物理文件 content_status=READY（未被异步深度质检或人工隔离为 QUARANTINED，否则返回 409 FILE_QUARANTINED 或锚定前 FAILED）。')
op('/datasets/{dataset_id}/commits/{commit_id}/release','get','getRelease','ReleaseRecord',description='返回当前非FAILED记录；没有时返回最近FAILED历史；没有任何记录为404。ABANDONED 与 RECONCILE_FAILED 均占用非FAILED唯一槽。')
op('/release-requests/{release_request_id}','get','getReleaseRequest','ReleaseRequest')
op('/release-requests/{release_request_id}/abandon','post','abandonRelease','ReleaseRequest',200,'AbandonRelease',description='仅授权运维/审核者；提交放弃原因与预期状态后，服务端关闭签名器栅栏并汇总本地/数据库/链上全部尝试独立核验，自行组装落盘不可变放弃证据对象。证明全部已签名/广播交易不可能再落链且无已确认锚定，才原子置Request/Record/Anchor为ABANDONED。仅RPC超时不能放弃。')
op('/chain/transactions/{tx_hash}','get','getChainTransaction','ChainTransaction')
op('/experiments','get','listExperiments','ExperimentPage',paged=True,description='分页返回当前认证用户有权访问的实验列表。')
op('/experiments','post','createExperiment','Experiment',201,'ExperimentCreate')
op('/experiments/{experiment_id}/inputs','post','registerExperimentInput','ExperimentInput',201,'ExperimentInputCreate',extra={202:'EvidenceBuildJob'},description='服务端构建包并执行本次完整重放验证，产生evidence_verification_id；客户端不能指定旧PASS跳过核验。202时不写输入占位且不固化202幂等结果。包就绪后以原键同载荷重试，最终原子登记；显式空object_ids代表空子集。')
op('/experiments/{experiment_id}/runs','post','createExperimentRun','ExperimentRun',201,'ExperimentRunCreate')
op('/experiments/{experiment_id}','get','getExperiment','ExperimentDetail')
# Authentication uses the institution's identity provider. All resource queries require a bearer token.
add('AuthConfiguration',{'issuer':URL,'client_id':STR,'audience':STR})
op('/auth/configuration','get','getAuthConfiguration','AuthConfiguration',description='返回部署固定的机构身份提供方和公共客户端配置。Web 使用授权码及 PKCE 登录，API 校验签发方、受众、有效期和本地用户状态。')
paths['/auth/configuration']['get']['security']=[]
add('ViewerSource',{'commit_id':U,'object_id':U,'sha256':D,'format':state['format'],'content_url':URL,'expires_at':T})
S['ViewerSource']['properties'].update(thumbnail_url=nullable(URL),modality=nullable(STR),
    dicom_json_url=nullable(URL),report_outline=nullable(STR),annotation_targets=nullable(arr(ref('AnnotationTarget'))),
    frame_count=nullable(N),study_uid=nullable(STR),series_uid=nullable(STR),
    qc_status=enum('NOT_REQUIRED','PENDING','PASS','REVIEW','QUARANTINED'),
    overlay_alignment=enum('NOT_APPLICABLE','MATCH','REVIEW'),
    rendering=enum('DICOM_VOLUME','DICOM_2D','NIFTI_VOLUME','REPORT','MASK','OTHER'))
op('/datasets/{dataset_id}/commits/{commit_id}/objects/{object_id}/viewer','get','resolveViewer','ViewerSource',description='固定快照内定位成员后返回带权限检查的浏览代理 URL，详见影像接入契约。')
op('/users/me','get','getCurrentUser','UserProfile')
op('/datasets/{dataset_id}/members','get','listMembers','MemberPage',paged=True,description='数据集 OWNER 查看权限清单。')
op('/datasets/{dataset_id}/members','post','grantMember','DatasetMember',200,'MemberGrant',description='仅 OWNER 可新增或调整普通成员，事务记录授权审计，禁止覆盖 OWNER。')
op('/datasets/{dataset_id}/members/{user_id}','delete','revokeMember','DatasetMember',description='仅 OWNER 可撤销普通成员，返回撤销前记录并审计。')
op('/datasets/{dataset_id}/subjects','post','createSubject','Subject',201,'SubjectCreate',description='授权导入者登记病例。服务端生成去标识病例码并原子写入 subjects 与 dataset_subjects 归属。')
op('/datasets/{dataset_id}/subjects','get','listSubjects','SubjectPage',paged=True,description='仅列出该数据集获准使用的去标识病例。')
op('/datasets/{dataset_id}/workspaces','get','listWorkspaces','WorkspacePage',paged=True,description='当前用户在数据集内有权编辑的工作区。')
op('/datasets/{dataset_id}/commits','get','listHistory','CommitPage',query=[('ref_id',U,True)],paged=True,description='首屏固定目标头。沿单父路径向根分页，后续游标绑定该头和 ref_id。')
op('/datasets/{dataset_id}/audit-events','get','listAudit','AuditPage',paged=True,description='仅有该数据集审计权限者，隐藏载荷和患者信息。')
op('/datasets/{dataset_id}/commits/{commit_id}/indexes','get','listIndexes','IndexPage',query=[('index_type',S['IndexItem']['properties']['index_type'],False)],paged=True,description='只列该 Commit 来源摘要匹配的 READY 索引（含 OBJECT_HISTORY/CASE_HISTORY/DIFF/STATS/MERKLE_TREE）；取载荷再次鉴权。')
op('/datasets/{dataset_id}/commits/{commit_id}/views:resolve','post','resolveClinicalView','ClinicalViewManifest',200,'ClinicalViewRequest',paged=True,description='解析固定 Commit 的临床语义稀疏视图（按病例/模态/角色/划分过滤并默认剔除 QUARANTINED），返回冻结 Subset Manifest v1 摘要与分页成员清单（可选授权短链），供 Proof-Carrying DataLoader / 虚拟挂载与三层零信任缓存使用。')
op('/datasets/{dataset_id}/commits/{commit_id}/proofs/merkle','get','getMerkleInclusionProof','MerkleProofBundle',query=[('expected_manifest_digest',D,True),('object_id',U,False),('case_id',STR,False)],paged=True,description='导出单对象或病例级包含证明（现行 Merkle v2 为下层 case_siblings + 上层 0x03 dataset_siblings 两级证明，100K 单叶约 544 B；向下兼容 Merkle v1），供审稿人/离线核验器在不下载全库的前提下对照链上 merkleRoot 核验。')
op('/datasets/{dataset_id}/commits/{commit_id}/shards','get','listCommitCaseShards','CaseShardPage',query=[('expected_manifest_digest',D,True),('case_id',STR,False),('include_download_urls',{'type':'boolean','default':False},False)],paged=True,description='分页读取 Manifest v4 固定 Commit 的病例分片承诺列表（100K ProstateX 111 病例顶层仅约 25 KB）及可选 CaseShard v1 短期授权下载链接，支持病例级稀疏挂载、结构共享增量同步与离线单病例核验。')
op('/datasets/{dataset_id}/splits:validate','post','validateDatasetSplit','SplitGuardReport',200,'SplitGuardRequest',description='在固定 Commit 上执行训练/验证/测试防泄露门禁，核验跨划分零病例重叠及零物理影像 SHA-256 重合；违规返回冲突明细或 409 SUBJECT_SPLIT_LEAKAGE，通过时返回各划分冻结 Subset Manifest v1 摘要。')
op('/datasets/{dataset_id}/subjects/{subject_id}/blast-radius','get','getSubjectBlastRadius','SubjectBlastRadius',paged=True,description='沿 CASE_HISTORY 派生索引与实验血缘图反向追踪指定去标识病例在数据集内的污染/撤回爆炸半径（受影响 Commit、Ref 头部、链上 Release 与 ExperimentRun）。')
op('/datasets/{dataset_id}/subjects/{subject_id}/redaction-workspace','post','createRedactionWorkspace','RedactionWorkspaceResponse',201,'RedactionWorkspaceRequest',description='为伦理撤回或脏病例一键创建合规清理工作区：锁定目标 Ref 当前头，预填该病例全部对象的 DELETED 变更（source_layer=curation）并记录 SUBJECT_REDACTION_INITIATED 审计，提交后生成干净新 Commit 供重训/Machine Unlearning。')
op('/experiments/{experiment_id}/runs/{run_id}/result','post','recordRunResult','ExperimentRun',200,'RunResult',description='实验所有者提交运行结果。锁定 run，核对所属实验、时间顺序与合法状态，终态冻结，同键可重放。')
op('/experiments/{experiment_id}/runs/{run_id}/artifacts','post','registerArtifact','ExperimentArtifact',201,'ArtifactRegistration',description='验证实验所有权及文件访问权、READY 和摘要。按 run 与 file_object 去重，同文件异类型返回409。')
paths['/datasets/{dataset_id}/objects']['post']['requestBody']['content']['multipart/form-data']['encoding']={'metadata_snapshot':{'contentType':'application/json'}}
paths['/datasets/{dataset_id}/files']['post']['requestBody']['content']['multipart/form-data']['encoding']={'semantic_metadata':{'contentType':'application/json'}}
spec={'openapi':'3.1.0','info':{'title':'医学影像可信版本平台 API 契约','version':'1.0.0','description':'实现前契约，不代表服务已上线。冻结协议唯一来源为03；本文不改协议字节。游标为服务端认证的不透明令牌，绑定用户/过滤/固定Commit与摘要/排序和末项；无效、错用或过期返回422 VALIDATION_ERROR。集合默认(created_at DESC,id DESC)，快照、changeset及diff按object_id ASC，变更列表读取固定快照。limit默认50，最大200。所有写请求（POST/PATCH/DELETE）必须携带Idempotency-Key，并通过通用idempotency_records表或专用请求表（commit_requests/branch_requests/release_requests/export_jobs）在同一数据库事务中原子持久化；范围为认证用户+方法+规范路径（专用请求表另按03数据集+用户范围），同键异载荷返回409 IDEMPOTENCY_KEY_REUSED，先查幂等再校验已变化的版本。响应分页不提供不稳定total。所有响应禁止携带患者标识或存储凭据。'},'servers':[{'url':'/api/v1'}],'security':[{'BearerAuth':[]}],'paths':paths,'components':{'schemas':S,'parameters':parameters,'securitySchemes':{'BearerAuth':{'type':'http','scheme':'bearer'}},'responses':{}}}
for code,label in [(401,'未认证'),(403,'无数据集权限'),(404,'不存在或不可见'),(409,'冲突'),(422,'参数或规范错误'),(500,'内部错误，使用request_id关联脱敏日志'),(503,'依赖暂时不可用')]:
    spec['components']['responses']['Error'+str(code)]={'description':label+'；业务码映射见errors.md','content':{'application/json':{'schema':ref('Error')}}}
spec['components']['responses']['Error503']['headers']={'Retry-After':{'description':'重试等待秒数','schema':{'type':'integer','minimum':1}}}
OUT.write_text(yaml.safe_dump(spec,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8',newline='\n')
print(f'{len(paths)} paths, {sum(len(v) for v in paths.values())} operations, {len(S)} schemas -> {OUT.name}')
