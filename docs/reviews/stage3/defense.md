# 答辩复演与工程验收

从[独立检出](../../11-research-deployment-and-reproduction.md)按步骤复演。以下截图来自合成体模、隔离业务库和本机验证者。截图中的身份、编号与交易只属于当次测试。真实影像单独运行[大工作区检查](portal-review.md)，不生成可分享截图。

## 1. 从导入到固定版本

1. 运行[桌面批次检查](../../../tests/MedProvenance.Integration.Tests/run_desktop.py)。1,001 个合成文件拆成 1,000 和 1 两个批次，只形成一个物理文件。检查取消后重试及工作区暂存。
2. 在[联合演示](../../../tests/MedProvenance.Integration.Tests/run_web.py)中，从桌面读取与门户相同的 Dataset、Ref、Commit 和 Manifest。主分支包含三个快照，另一条 WORK 分支从 V1 派生。选择 V3 后从快照详情检查版本标识。选择空库后不得保留上一个数据集的快照。
3. 在[独立审阅演示](../../../tests/MedProvenance.Integration.Tests/run_review.py)中，107 条变更分三页。折叠时不请求明细。按来源筛选、跨页选择、定位异常和整组暂存后，确认旧游标、旧修订和已编辑对象都不能替换原候选。

![合成数据集的版本血缘与固定快照](demo/overview.png)

![审阅页按候选汇总异常，明细保持折叠](demo/review-collapsed.png)

## 2. 两个快照、一条受权序列

[双版本检查](../../../apps/web/tests/portal.mjs)选用 SOP Instance UID 相同、像素不同的两版合成图。左侧 V1 和右侧 V3 分别取件，验证两幅解码图的像素不同。切换窗宽窗位、缩放和对齐标注，检查错误的叠加目标不会显示。OHIF 二维双视口和 NiiVue 三维体数据均实际绘制。另见[390 像素宽的深色界面](demo/mobile-2.png)。

![右侧固定快照含一次可见的合成像素改动](demo/inspector.png)

[多层 CT 检查](../../../tests/MedProvenance.Integration.Tests/run_volume.py)从几何参数生成同病例的两个序列。第一序列有 24 张切片，层距 2，第二序列有一张与其首层像素相同的对照。验证每个索引条目的位置和实际摘要，第二序列未混入。审核员在查看器布局菜单分别切换多平面重建和三维四窗。[浏览器检查](../../../apps/web/tests/volume.mjs)核对 24 份授权原文、三个灰阶切面和一个彩色体绘制画布。

首次诊断发现，每 3.5 秒的质检轮询签发新链接，替换 iframe 的地址后会把三窗恢复为单窗。修正后，授权仍有效且版本、对象、摘要均相同时保持原链接。两次轮询之后依旧只有一次序列索引加载。实际撤销审核员权限后，查看器卸载，旧成员地址被拒绝。另有[短时票据检查](../../../tests/MedProvenance.Integration.Tests/run_viewer.py)验证切片凭据与原索引共同到期，重新授权后可以重新取件。

![审核员在同一条受权 CT 序列上查看三平面和体绘制](demo/ct-3d.png)

## 3. 发布与证据缺失

[四验证者演示](../../../experiments/stage3/defense.py)在新建网络运行十步验收。导入、部分暂存、V1、发布、篡改检测、V2、恢复、RPC 超时、Worker 重启及重复发布均达到预期终态。随后额外模拟祖先证据缺失。桌面导出后关闭本轮服务，使用带外固定的信任材料复核。

| 离线场景 | 核验范围 | 结果 |
|---|---|---|
| 目标文件和历史材料齐备 | FULL | PASS |
| 改变当前文件的一个字节 | FULL | FILE_MISMATCH |
| 文件改变后仅核对协议原文 | EVIDENCE_REPLAY | PASS |
| 移除祖先清单 | EVIDENCE_REPLAY | INCOMPLETE |

独立[故障复核](../../../experiments/stage3/evidence_controls.py)在同次演示中另外创建四节点网络。合约代码或锚点查询返回空结果时，FULL 报告保留历史重放 PASS 和链不可达，实验登记返回 503。恢复后同一幂等键只冻结一个输入。该检查验证了已知的空响应处理路径，不能由此认定[曾经中断的登记](e4b-proof-and-withdrawal.md)具有相同原因。

[授权 SDK 检查](../../../tests/MedProvenance.Integration.Tests/run_sdk.py)还验证固定实验、分支推进、单对象与整例证明，以及缓存命中时的撤权。单节点门户展示、四节点故障复演与正式时延实验分别创建测试环境。

## 4. 观测与复算

Grafana 在临时网络中通过 Prometheus 查询。[监控记录](raw/monitor.jsonl)保留镜像标识、操作名称和六个面板的序列数量。本轮业务调用次数、操作平均耗时、近五分钟 p95、失败比例、验证节点、被拒绝的观测行分别有 25、19、6、19、4、1 条时间序列。最后一项的序列数为 1，图中实际拒绝计数为 0。面板时间窗和直方图与论文的逐请求计时不同。

![独立环境的六个监控面板及四个在线节点](demo/monitor.png)

## 5. 校验范围

| 源码版本 | 核对范围 | 结果 |
|---|---|---|
| `8904e8d` | `stage0-check.ps1 -Strict -Full -NativePostgres` | 23 项检查通过，含 Web、契约、.NET、隔离原生 PostgreSQL、Python 19 项、Rust 14 项、Foundry 15 项、跨语言向量和恢复检查 |
| `6786171` | Web 生产构建、Rust 格式与 Clippy、Stage 3 构建脚本 | 解决方案 50 项、研究与 SDK 合计 46 项测试通过。Ruff、mypy、Compose 配置检查通过 |
| `73f3cdc` | 更新查看器后的 TypeScript、ESLint、生产构建和 `stage3-check.ps1 -NoBuild -Defense -Mirror` | 完成桌面、质检、审阅、两种查看器、四角色与六个页面、键盘和窄屏、故障恢复、离线核验及监控 |
| `86a9ef1` | 桌面配对修改后的 Release 解决方案和[掩码测试](../../../tests/MedProvenance.E2E.Tests/MaskPreviewTests.cs) | 32 项协议、18 项端到端测试和 12 项集成测试通过。端到端测试含新增的 12 项配对回归 |

首次还原因在线索引不可达产生 NU1900。改用独立的 HTTP 缓存和进程级 HTTP/1.1 连接后，主解决方案及三个实验项目均完成 NuGet 直接与间接依赖审计。另用同一来源的公告与已还原的 20 个项目、160 个包版本逐一比对，本次未命中。该结果只覆盖当时取得的公告。npm 安装时仍有 ESLint 9.39.5 弃用提示。

### 桌面标注的独立复核

[分割检查](../../../tests/imaging/run_masks.py)只从本地授权来源读取。每份 SEG 优先选择一个在子集中有唯一直接来源的帧。无此类帧时检查程序能否拒绝不明确的候选。对实际允许叠加的帧，使用 pydicom 独立解码，再和 C# 掩码的逐像素前景比对。每份文件最多检查一个来源候选，此表不能解释为全部分割帧的通过比例。

| 来源 | SEG 文件 | 无直接来源 | 仅有多重对应 | 可叠加且像素一致 | 保留复核 |
|---|---:|---:|---:|---:|---:|
| HCC-TACE-Seg | 9 | 0 | 2 | 0 | 9 |
| LIDC-IDRI | 30 | 0 | 0 | 24 | 6 |
| LUNG-PET-CT-DX | 2 | 0 | 0 | 0 | 2 |
| PROSTATEx | 120 | 0 | 7 | 54 | 66 |
| ReMIND | 5 | 5 | 0 | 0 | 5 |
| 合计 | 166 | 5 | 9 | 78 | 88 |

无直接来源和仅有多重对应均计入保留复核。其余待核对情形包括尺寸和位置差异。保留复核表示当前直叠条件不足，不据此判定原始标注有误。NIfTI 的单位与网格反例另用合成输入检查。[配对判据与依据](../../../tests/MedProvenance.Integration.Tests/README.md#本地标注叠加)不改变 D-091 冻结语义。全部界面与影像处理仅用于科研和工程验证。
