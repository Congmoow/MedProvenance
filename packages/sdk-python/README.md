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
