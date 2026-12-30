# Python 数据集 SDK

安装 `packages/sdk-python` 后即可导入 `medprovenance_sdk`。本地 `ProofCarryingDataset` 从调用者提供的固定清单中读取成员，每次只打开一次文件，核验后返回相同的字节。调用者负责提供可信的版本和摘要，本地文件读取不访问身份服务。线上按需取件与本地离线读取有不同的权限边界。

## 选择校验实现

默认使用 Python 标准库，支持 Windows 长路径。可用 `MVM_HASH_ENGINE=native` 与 `MVM_HASH_LIBRARY` 的本地绝对路径启用 [Rust 动态库](../../crates/hash-engine/README.md)。`auto` 允许在没有库时回退。原生调用通过 [ctypes](./src/medprovenance_sdk/native.py) 完成。

```python
from pathlib import Path
from medprovenance_sdk import configured_engine, sha256_file

path = Path(input_path)
actual = sha256_file(path)
if actual != expected_sha256:
    raise ValueError("文件与固定成员不符")
engine = configured_engine()
if engine is not None:
    timing = engine.hash_file(path)
    print(timing.size, timing.io_ns, timing.hash_ns)
```

示例中的 `input_path` 和 `expected_sha256` 分别由受信工作目录和固定清单提供。仅测量文件摘要时可直接调用 `hash_file`。可传入 `threading.Event` 作为第二个参数请求取消。跨语言向量、句柄生命周期和长路径回归由[测试](./tests/test_native.py)覆盖。

## 从固定实验取件

`AuthorizedDataset` 在初始化时分页读取清单，重算六字段的 Subset Manifest v1 摘要。索引访问时再核对包含证明和文件。通过受信实验档案提供 `frozen`（实验输入）和独立核对过的 `pin`。以下代码展示调用边界，令牌从外部供应，不写入代码或清单。

```python
from medprovenance_sdk import AuthorizedDataset, SnapshotPin

def open_inputs(api_url, cache_url, get_token, frozen, verified_commit):
    pin = SnapshotPin(
        verified_commit["dataset_id"], verified_commit["id"],
        verified_commit["manifest_digest"], verified_commit["merkle_root"],
    )
    return AuthorizedDataset.from_experiment(
        api_url, get_token, frozen, pin=pin, cache_url=cache_url, proof_mode="case"
    )
```

- `api_url` 以 `/api/v1/` 结尾，远程必须使用 HTTPS。`get_token` 在每次请求前返回当前短期访问令牌。`cache_url` 指向[本机缓存](../../src/MedProvenance.CacheDaemon/README.md)，传入 `None` 也可直接走 API 授权代理。
- `items[i]` 返回只读成员与校验后的字节，`items.read(i)` 另返回本次取件统计。proof_bytes 统计证明和分片定位的 JSON 响应体，sibling_bytes 仅计其中的兄弟摘要，不能相加。shard_bytes 与 file_bytes 分列，未计 TLS 和 HTTP 头。
- `proof_mode="object"` 按对象核对，`"case"` 同时取得原始病例分片并重算全部条目和下层根。进程内只复用已核对的成员证明，每次取件仍申请授权并复算文件摘要。凭据失效、拒绝、对象不可见、隔离、摘要不符或服务失败时抛出异常。
- 首次探索可直接构造 `AuthorizedDataset(api_url, get_token, pin, filters=...)`，此时的子集由筛选结果决定。要验证选择范围完整性，应提供登记时的 `expected_subset_digest` 或使用 `from_experiment`。Merkle 路径只证明成员属于固定根，不证明筛选结果无遗漏。
- 端到端用例见 [run_sdk.py](../../tests/MedProvenance.Integration.Tests/run_sdk.py)。

## 提交已审阅的工作区

[提交协调器](./src/medprovenance_sdk/submission.py)只提交调用方明确指定的工作区。先通过 API 读取工作区与暂存预览，向使用者展示基准、目标分支、变更内容和摘要。将确认过的修订和摘要固定到 `StagedCommit`。以下函数接收已经审阅并保存的记录，`operation_id` 是调用方在首次确认时生成并持久化的非空 UUID。

```python
from medprovenance_sdk import StagedCommit, submit_staged

def submit_reviewed(api_url, get_token, approved, *, allow_refresh=False):
    plans = [
        StagedCommit(
            operation_id=row["operation_id"],
            dataset_id=row["dataset_id"],
            target_ref_id=row["target_ref_id"],
            workspace_id=row["workspace_id"],
            lock_version=row["workspace_lock_version"],
            staging_digest=row["staging_digest"],
            message=row["message"],
        )
        for row in approved
    ]
    return submit_staged(
        api_url, get_token, plans, refresh_disjoint=allow_refresh, workers=4
    )
```

在一次调用中，同一数据集和目标 Ref 按输入顺序处理，其他分支可并发，回执顺序和请求列表一致。每项使用独立的操作编号和工作区。令牌提供函数应能安全地供多个线程调用。排队仅协调当前调用，其他主机仍可能推进分支。最终是否成功由服务器执行条件更新后确定。

- 默认不刷新。只有授权重新核对无冲突编辑时才传 `refresh_disjoint=True`。仅遇到 `REF_MOVED` 才可以刷新普通工作区，最多五次，每次核对新修订与原暂存摘要。遇到对象冲突、标注失效、重复路径或恢复工作区，交还使用者处理。
- 连接中断时最多用原键和原载荷补发一次。刷新后针对新修订生成新键。每个工作区单独计算等待预算，在下一次请求前检查期限；已经到达服务端的操作可能仍在继续。
- `COMMITTED` 包含已核对的 Commit 身份。`STAGING_CHANGED`、`WORKSPACE_MOVED` 和 `PREVIEW_REJECTED` 要求重新审阅。`RESPONSE_UNCONFIRMED` 表示客户端尚无法确认结果，若已取得 `request_id`，通过 `GET /commit-requests/{request_id}` 查询原任务。未取得编号时先核对工作区及历史，避免盲目生成新操作。
- `ACCESS_DENIED`、`INVALID_RESPONSE` 或未确认结果会使同一 Ref 的后续项返回 `NOT_STARTED`。其他分支仍独立运行。不要将业务拒绝结果计为已提交。

[真实接口对照](../../tests/MedProvenance.Integration.Tests/run_submission.py)还验证了重叠编辑会保留原工作区、未获授权的系统管理员无法提交。
