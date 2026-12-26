# 跨语言、影像与端到端验证

## 三语言与属性用例

```powershell
python -I -B -X utf8 docs/contracts/validation/run_cross_language.py --report docs/reviews/cross-language-new-run.json
python -I -B -X utf8 docs/contracts/validation/test_protocol_properties.py
```

要求Python、Node、Cargo及可用链接器。当前Windows安装了GNU Rust和MinGW，但MSVC无C++链接组件，MinGW又不能正确处理本工作区中文输出路径，因此本轮使用以下**进程内配置**，不修改用户全局工具链：

```powershell
$env:RUSTUP_TOOLCHAIN='stable-x86_64-pc-windows-gnu'
$env:CARGO_TARGET_DIR=Join-Path $env:TEMP 'mvm-contracts-rust-20261111'
python -I -B -X utf8 docs/contracts/validation/run_cross_language.py --report docs/reviews/cross-language-new-run.json
```

当前163项涵盖archive-v3 Manifest/Changeset/Commitment/Subset规范字节和摘要、UTF-16排序、100次键乱序、安全整数边界、浮点/指数表示/重复JSON键/孤立代理项拒绝、重复object_id、空树/奇数节点，以及l0-v1十二组before/after根。三语言均独立实现受限JCS/哈希/Merkle全量计算；这不等于通用RFC8785浮点实现，也不等于Rust增量缓存、业务重放状态机或PyO3/Rayon吞吐验证。七组Python域属性测试另覆盖缺/多字段、变化顺序、元数据乱序和非法路径。

固定seed=20261111。现有向量期望值只读，不重生成。需要扩展模糊测试时保存失败seed和最小输入；属性样本通过不构成对所有Unicode/JSON输入的形式证明。

## 可控影像

```powershell
.venv/Scripts/python.exe -I -B -X utf8 docs/contracts/validation/generate_imaging.py --output docs/contracts/validation/generated-new --count 2 --side 16 --seed 20261111
```

输出每索引一个未压缩DICOM Secondary Capture SOP Instance和一个NIfTI-1文件；显式传输语法、小端uint16像素、确定性SOP UID、固定空间信息与合成患者标签。保存后用pydicom/nibabel读回像素一致性；inventory包含文件摘要、大小、种子与依赖版本。仅用于实验，不宣称临床兼容认证或已通过完整DICOM IOD validator。输出目录必须不存在，避免覆盖。固定依赖/seed时字节应复现，正式实验另测1K/10K/100K。

## 端到端与故障适配器

实施前可单独验证恢复请求。以下第一条命令使用真实驱动的字段构造和目标选择逻辑校验 OpenAPI，第二条输出十步流程及 `NOT_RUN`。第七步在服务可用后分别恢复 main 和 WORK，并对 WORK 的过期预期值核对 409。

```powershell
.venv/Scripts/python.exe -I -B -X utf8 docs/contracts/validation/test_e2e_restore_contract.py -v
python -I -B -X utf8 docs/contracts/validation/e2e_acceptance.py --describe
python -I -B -X utf8 docs/contracts/validation/e2e_acceptance.py --base-url http://127.0.0.1:8000/api/v1 --images docs/contracts/validation/generated-new --fault-hook <测试部署适配器.py> --report docs/reviews/e2e-live.json
```

MVM_TEST_TOKEN由测试环境提供，不写命令参数或报告。驱动默认在新测试数据集中登记合成病例。可选 --subject-id 须已获该数据集使用授权。脚本创建新的测试Dataset并保留证据，不删业务数据。--describe输出NOT_RUN，列出十步和预期；没有服务和钩子不能产生PASS。

故障适配器通过命令行`--action`和stdin JSON接收明确测试资源，stdout仅返回JSON `{observed:true,...}`，非零退出即失败；不得输出token/私钥。需要实现：

| action | 作用与可验证输出 |
|---|---|
| tamper_file / restore_file | 只针对stdin的测试file_object_id保存原字节并注入/恢复一个字节变化；禁止更改Manifest、冻结摘要或其他文件 |
| rpc_timeout_on / rpc_timeout_off | 对当前专用Worker RPC连接注入/撤销超时；不能停用户共享链 |
| await_rpc_timeout_observed | 观测该release_request_id确实发生RPC超时后返回observed，不能只sleep或伪报 |
| worker_stop / worker_start | 仅控制专用测试Worker，幂等停止/启动并观测完成 |
| count_version_anchored | 从固定链/合约事件查询dataset+commit，返回observed及count；期望恰好1 |

适配器依赖未来部署的对象存储、代理和Worker进程，所以本轮未编造具体容器名或服务控制命令。脚本已定义HTTP操作及断言，故障环境接好后直接执行。错误报告不应把网络失败当作篡改检测成功。故障注入finally尽力复原；适配器自身失败时需测试环境运维确认恢复。
