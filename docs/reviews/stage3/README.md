# Stage 3 实验与复核索引

[部署与复演手册](../../11-research-deployment-and-reproduction.md)说明怎样在独立检出准备服务、复算统计和执行验收。[研究设计](../../04-research-design-and-open-questions.md)说明要回答的问题。[研究结果与讨论](../../12-research-results-and-discussion.md)给出论文结论及其边界。具体数字以本目录的原始记录与复算表为准。

[答辩复演与工程验收](defense.md)汇总六个门户视图、桌面与影像检查、空响应与撤权回归、关停服务后的离线结果，以及四验证者和监控画面。截图只使用合成输入。

## 从研究问题到记录

| 问题 | 阅读顺序 | 可复算材料 |
|---|---|---|
| 文件复用能省多少存储，历史索引何时值得复用 | [E1、E1a、E1c 版本和病例分片](e1-versions.md) | [136 组版本记录](raw/versions.jsonl) · [快照](tables/versions.csv) · [历史](tables/history.csv) · [定位](tables/lookups.csv) |
| 多个工作区为何在没有对象重叠时也要重试 | [E1b 分支与提交竞争](e1b-contention.md) | [188 组逐请求记录](raw/competition.jsonl) · [吞吐、锁和写入](tables/contention.csv) |
| 相同成员数为什么产生不同的数据库写入量 | [路径、元数据和文件大小](e1b-widths.md) | [35 组单因素记录](raw/widths.jsonl) · [分项字节与耗时](tables/widths.csv) |
| 树的局部更新是否等于整次提交加速 | [E1d 树与条目缓存](e1d-cache.md) | [扁平对照](raw/l0.jsonl) · [UUIDv7 到达顺序](raw/id-order.jsonl) · [耗时](tables/l0.csv) · [路径频数](tables/uuid.csv) · [加权耗时](tables/uuid-workload.csv) |
| 只需一个子集时，何时能读到第一张切片 | [E1e 授权读取和解码](e1e-sparse.md) | [合成记录](raw/e1e.jsonl) · [真实选集统计](raw/real-read.jsonl) · [缓存路径](tables/cache.csv) · [导出与读取](tables/real.csv) |
| 十万条变更是否一次加载，跨组病例能否被拦截 | [生产门户与单病例取件](portal-review.md) | [本地 MR 复演](raw/large-review.jsonl) |
| 变更如何归类，标注失效如何处理 | [E2 分类与恢复](e2-restore.md) | [恢复记录](raw/e2.jsonl) · [逐轮结果](tables/diff.csv) · [误报与漏报](tables/classification.csv) |
| 文件打开、读取和计算分别耗时多少 | [E3 跨语言摘要](e3-hashing.md) | [原定批次](raw/e3.jsonl) · [补测](raw/sensitivity.jsonl) · [分组耗时](tables/hashes.csv) |
| 故障后会不会重复发布，如何区分缺证与不一致 | [E4 发布与恢复](e4-publication.md) | [发布批次](raw/e4.jsonl) · [独立对照](raw/evidence-controls.jsonl) · [工作流](tables/workflow.csv) · [故障分类](tables/faults.csv) |
| 历史变长后首次登记需要等多久 | [E4 在线历史](e4-online.md) | [41 个检查点](raw/online.jsonl) · [九组汇总](tables/online.csv) · [205 段计时](tables/online-stages.csv) |
| 部分证明究竟传了多少字节，撤回后还能否复核 | [E4b 抽检与撤回](e4b-proof-and-withdrawal.md) | [原始记录](raw/e4b.jsonl) · [证明](tables/proofs.csv) · [取包](tables/bundles.csv) · [反查](tables/withdrawal.csv) |

[拟合表](tables/fits.csv)共 314 行，记录规模、分母、波动与残差。[操作表](tables/operations.csv)单列 E1e、E4 和 E4b 的调用次数、失败数与平均耗时，包含演示故障所产生的预期失败。阶段指标存在嵌套，不将调用总时间视作用户等待时间。

## 中断和重试

[中断摘录](raw/failures.jsonl)从各驱动的独立日志提取 4 条允许公开的记录。预期拒绝与进程提前退出分开计数。没有留下完整尝试行的情况另在报告中说明。

| 所在环节 | 已知事实与处理 |
|---|---|
| 混合选集试跑 | 试跑因 TypeError 中断。正式组使用已核对过的选集，试跑不进入统计 |
| 真实 MR 导入 | 首次正式运行遇到连接错误。改为复用回环连接并保持原始幂等键，重启该批次，见 [E1e](e1e-sparse.md) |
| 四节点恢复 | 第五轮恢复原文后的 FULL 返回 INCOMPLETE，随后单独重跑。原日志未保存故障组件，不倒推具体原因，见 [E4](e4-publication.md) |
| 关联输入冻结 | 一次登记返回 HTTP 500。原参数重跑成功，独立空结果回归单列，见 [E4b](e4b-proof-and-withdrawal.md) |
| 其他情况 | [E2](e2-restore.md) 记录临时端口错误。[在线历史](e4-online.md)记录中断后的前缀重建、磁盘预检与续跑。这些情况没有补造失败行或测量时间 |

## 读数原则

1. **先确定要数什么。** 成员是一条已绑定对象身份的版本记录。多个成员可引用同一份物理文件。各轮的成员数、病例数、唯一文件数和实际读取次数不能互换。B 使用字节，MiB 为 2²⁰ B，GiB 为 2³⁰ B。子集容量上限按十进制 10,000,000,000 B 判断。
2. **区分输入。** E3 的 PROSTATEx 100K 按整组排序选择文件，含 MR、SEG 和 SR。E1e 的真实 MR 组只选 MR。前者总计 4,900,441,944 B，后者为 4,867,961,998 B。两者病例数都是 111，选集摘要不同。合成负载在多个规模下复用物理文件。具体来源和使用条件见[数据集清单](../../../datasets/README.md)。
3. **检查信任依据。** 本地快照可用于核对已固定版本的内容，独立发布验证还要核对本轮部署、交易与事件。包含证明只回答指定成员是否属于目标根。历史重放还要求整条父链的协议原文。FULL 额外检查目标快照的实际文件。四节点网络在同一机器上运行。
4. **确定统计单位。** 多轮计时先按相应表格的分组键分层，再按最近秩取分位数。只有 5 次观测的 p95 恰为最大值。一个快照上连续验证 5 个病例与独立重建 5 个快照的解释不同。单次边界观测与额外诊断从常规拟合中分离。
5. **先看失败记录。** 报告对运行中断、预期拒绝和正常完成分别计数。出现技术故障后，恢复同一方案尚未完成的组，保留已通过的记录。提前失败的批次未获得完整指标，不为缺失字段补零。

## 复核路径

[主计划](../../../experiments/stage3/plan.json)给出规模、变化比例、重复次数、随机种子和附加尝试上限。各项补测另有固定参数，见[试验说明](../../../experiments/stage3/README.md)。[字段与覆盖检查](../../../experiments/stage3/records.py)先核对允许的字段、枚举、计划摘要和结果一致性，再用[制表脚本](../../../experiments/stage3/tables.py)、[拟合脚本](../../../experiments/stage3/models.py)和[绘图脚本](../../../experiments/stage3/figures.py)生成报告。记录中的 `revision` 是测量开始时的源码提交，`utc` 是该行写入时间。各组使用的实现提交可能不同，复算时保留原值。

公开记录只含脱敏统计和复核所需的整组标识。实体文件、清单、下载凭据、进程日志和生成的链状态留在测量环境。用于展示的门户和监控截图只采集合成输入。用户可从本目录的记录重新制表，无需取得医学文件。
