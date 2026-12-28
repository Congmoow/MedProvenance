# 项目数据集

本目录用于存放项目开发联调、双端演示、跨语言语义一致性测试与论文实验所使用的公开脱敏医学影像子集。数据文件默认不纳入 Git 版本控制（见 `.gitignore`），仅保留本说明与导入约定。

## 数据集来源

前六项为参考数据集，另保留 PROSTATEx 用于十万文件规模实验。表中列出原始发布页和实际获取途径。DICOM 子集取自 [NCI Imaging Data Commons（IDC）](https://portal.imaging.datacommons.cancer.gov/) v26，表内的 IDC 标识对应本地 `SOURCE_MANIFEST.json` 的 `collection_id`。

| 数据集与原始发布页 | 引用标识 | 本地目录 | 实际获取途径 |
|---|---|---|---|
| [LUNG-PET-CT-DX](https://www.cancerimagingarchive.net/collection/lung-pet-ct-dx/) | [10.7937/TCIA.2020.NNC2-0461](https://doi.org/10.7937/TCIA.2020.NNC2-0461) | `lung-pet-ct-dx-subset/` | IDC `lung_pet_ct_dx` |
| [HCC-TACE-Seg 多模态肝癌数据](https://www.cancerimagingarchive.net/collection/hcc-tace-seg/) | [10.7937/TCIA.5FNA-0924](https://doi.org/10.7937/TCIA.5FNA-0924) | `hcc-tace-seg-subset/` | IDC `hcc_tace_seg` |
| [CT-ORG](https://www.cancerimagingarchive.net/collection/ct-org/) | [10.7937/tcia.2019.tt7f4v7o](https://doi.org/10.7937/tcia.2019.tt7f4v7o) | `ct-org-subset/` | NIfTI 来自 [MedOtter/ct-org 镜像](https://huggingface.co/datasets/MedOtter/ct-org)，说明文件来自 TCIA |
| [ReMIND](https://www.cancerimagingarchive.net/collection/remind/) | [10.7937/3RAG-D070](https://doi.org/10.7937/3RAG-D070) | `remind-subset/` | IDC `remind` |
| [LIDC-IDRI](https://www.cancerimagingarchive.net/collection/lidc-idri/) | [10.7937/K9/TCIA.2015.LO9QL9SX](https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX) | `lidc-idri-subset/`、`lidc-idri-smoke/` | IDC `lidc_idri` |
| [BraTS 2021 挑战赛](https://www.med.upenn.edu/cbica/brats2021/) | [Synapse syn25829067](https://www.synapse.org/Synapse:syn25829067/wiki/610863) | `brats-subset/` | 从 [Su700/Brats2021 镜像](https://huggingface.co/datasets/Su700/Brats2021) 的 `BraTS2021_Training_Data.tar` 流式选取训练病例 |
| [PROSTATEx](https://www.cancerimagingarchive.net/collection/prostatex/)（补充） | [10.7937/K9TCIA.2017.MURS5CL](https://doi.org/10.7937/K9TCIA.2017.MURS5CL) | `prostatex-subset/` | IDC `prostatex` |

**引用衍生标注时需核对具体序列。** 部分 DICOM SEG、SR 来自独立发布的衍生成果，引用时按本地清单 `series_metadata` 中的 `source_DOI` 和 `license_short_name` 核对。例如 HCC 的 9 份 SEG 中，2 份来自原集合，7 份来自 `10.5281/zenodo.8345959`。本地清单随数据保存，不提交到 Git。

BraTS 的 NIBIB 旧地址 `https://www.nibib.nih.gov/research-funding/brain-tumor-segmentation-brats` 在 2026-12-27 核对时返回 404。上表采用与本地版本相符的挑战赛和 Synapse 页面。

## 子集容量与选取依据

按整个 `datasets/` 目录的文件字节数合计，预算为 **10 GB（10,000,000,000 字节）**。2026-12-27 实测约 **7.25 GB（6.75 GiB）**，剩余约 **2.75 GB**。此口径包含辅助文件、冒烟副本、8 份来源清单、汇总和说明文件。平台导入后的对象存储、数据库和缓存另计。

| 范围 | 病例数 | 影像及标注文件数 | 含辅助文件的大小，不含来源清单 |
|---|---:|---:|---:|
| 六个参考子集 | 25 | 4,202 | 2.07 GiB |
| PROSTATEx 补充子集 | 111 | 100,633 | 4.59 GiB |
| 七个主子集合计 | 136 | 104,835 | 6.66 GiB |

**建议保留当前规模。** 六个参考子集覆盖多模态 DICOM、SEG/SR、三维 NIfTI 与掩码配对。后续遇到缺失的测试场景时，优先按完整病例补充，并保留关联标注。

- PROSTATEx 按平均实例大小从小到大优先选取完整病例，支撑 1K、10K、100K 文件实验。该抽样偏向小文件，吞吐结果应与 CT 大切片对照，不能据此推断临床代表性。
- 冒烟集与 LIDC-IDRI 主子集重复，仅用于跨库隔离测试，不重复计入病例数，也不跨训练和测试划分使用。

在仓库根目录运行以下 PowerShell 命令可复核容量。

```powershell
$bytes = (Get-ChildItem -LiteralPath ./datasets -File -Recurse -Force -ErrorAction Stop | Measure-Object -Property Length -Sum).Sum
'{0:N2} GB / 10 GB，剩余 {1:N2} GB' -f ($bytes / 1e9), ((1e10 - $bytes) / 1e9)
```

## 1. 当前已拉取子集清单

依据本目录 `SUBSETS_SUMMARY.json` 及全量头解析核对，当前已就绪 **7 个主子集 + 1 个冒烟子集**（7 个主子集共 **136 病例、104,835 个影像/标注文件、约 6.66 GiB、12 个辅助文件、0 解析错误**；另保留 `lidc-idri-smoke/` 作跨数据集去重基线）：

| 子集目录 | 病例数 | 影像/标注文件 | 辅助文件 | 体积 | 实测模态 / 格式 | 主要用途与许可 |
|---|---:|---:|---:|---:|---|---|
| `lidc-idri-smoke/` | 1 | 77 `.dcm` | 无 | 33.3 MiB | CT(65)、SEG(6)、SR(6) | Stage 1A 冒烟闭环；77 文件与 `lidc-idri-subset` `LIDC-IDRI-0957` 100% SHA-256 重合，用于验证跨数据集零泄露 `preflight` 与底层物理去重（CC BY 3.0） |
| `lidc-idri-subset/` | 3 | 323 `.dcm` | CSV/XLS/XLSX/XML ZIP | 169.3 MiB | CT(261)、SEG(30)、SR(30)、CR(1)、DX(1) | DICOM 肺结节多模态、显式 SOP 引用 SEG 绑定、SR→`metadata` 映射与 OHIF 浏览（CC BY 3.0） |
| `hcc-tace-seg-subset/` | 2 | 699 `.dcm` | XLSX | 378.0 MiB | CT(690)、SEG(9，45–244 帧) | 多帧 DICOM-SEG 肝肿瘤分割绑定与 3D MPR 展示（CC BY 4.0） |
| `remind-subset/` | 2 | 975 `.dcm` | XLSX | 375.4 MiB | MR(964)、US(6，55–140 帧)、SEG(5，10–318 帧) | 神经外科多模态；无前导零 `DS` 小数规范化、零 SOP 引用 `SEG`（`FrameOfReferenceUID` 辅助匹配）、多帧 US 播放与 `PyDeface-NiftyReg` 脱敏样本（CC BY 4.0） |
| `lung-pet-ct-dx-subset/` | 2 | 2,143 `.dcm` | XLSX/XML ZIP | 922.7 MiB | CT(1,454，含 468 张 RGB SC)、PT(680)、SEG(2)、SR(7) | 1K+ 真实批量导入、`preflight` 1000 项自动分片、198 字符长路径测试、RGB SC 渲染与 Python 高优先级像素 OCR 扫描（CC BY 4.0） |
| `ct-org-subset/` | 6 | 12 `.nii.gz` | `ctorg_README.txt` | 179.6 MiB | 6 卷 3D CT + 6 份多器官 Mask（NIfTI-1 LE，单文件最大 60.51 MiB） | 大单文件流式上传（≥512 MiB）、NIfTI `qform_code=0/1/2` 与 `-0.0` 归零规范化、NiiVue 预览及 1 对 1 掩码绑定（CC BY 3.0） |
| `brats-subset/` | 10 | 50 `.nii.gz` | 无 | 93.6 MiB | 10 例 × (`flair`/`t1`/`t1ce`/`t2` + `seg`)（NIfTI-1 LE） | 1 对 4 多模态标注绑定、`-0.0` / `sform_code=0` / `uint16` seg 跨语言黄金样本与 Stage 4 MONAI 加工（本地按非商业科研并保留署名处理，见下文） |
| `prostatex-subset/` | 111 | 100,633 `.dcm` | CSV + 2 份病灶 ZIP | 4,702.2 MiB | MR(100,402)、SEG(120)、SR(111)（全为 `1.2.840.10008.1.2.1`，均值 ~47.8 KiB/文件，100% 唯一 SHA-256，最长路径 194 字符） | 100% 真实人类临床 `1K / 10K / 100K` 规模轴主实验、冷读吞吐与科学计数法 `IOP`（如 `2.003351e-010`）跨语言黄金样本数据集（IDC v26 `prostatex`，CC BY 3.0 / CC BY 4.0；120 份衍生 SEG 缺失顶层 `PatientIdentityRemoved` 标签，其余 100,513 份均为 `YES`；已清理拉取阶段残留的 256 个 `s5cmd` 临时碎片） |

## 2. 接入与使用约束（D-088 / D-089）

所有子集导入平台时必须严格遵守 [影像接入契约 §6](../docs/contracts/imaging-ingest-contract.md#6-基于真实医学影像子集的接入与跨语言提取细则d-088)：

1. **模态与 `role` 映射**：`CT/MR/PT/CR/DX/US`（含 Secondary Capture）→ `image`；`SEG` 与 NIfTI 掩码 → `annotation`；`SR` → `metadata`；`.xlsx/.xls/.txt/.xml/.zip` → `format="OTHER"`。
2. **非标准清单、临时碎片与全库 ZIP**：早期 4 份 IDC 拉取生成的 `SOURCE_MANIFEST.json` 含非标准 JSON `NaN`（`prostatex-subset/SOURCE_MANIFEST.json` 已按严格 RFC 8259 生成、不含 `NaN`），外部拉取清单不得未经清洗直接写入 `metadata_snapshot`；本地目录扫描须过滤下载临时后缀（如 `*.dcm[0-9]+`、`*.part`、`*.tmp`）并拒绝 0 字节残缺文件；`LIDC-XML-only.zip`、`Lung-PET-CT-Dx-Annotations-XML-Files-rev12222020.zip`（含 31,562 个全库 XML）及 `ProstateX-*LesionInformation*.zip` 默认整包归档为 `role="metadata", format="OTHER"`，严禁无病例过滤展开灌库。
3. **规模实验衔接**：本目录 7 个主子集合计 **104,835 个真实影像/标注文件（6.66 GiB）**，其中 `prostatex-subset` 单集即提供 **100,633 个 100% 唯一真实 DICOM**，可直接全真实支撑 `N_t = 1K / 10K / 100K` 三档规模轴与冷读实验，并与 `~540 KiB` CT 切片子集形成真实跨 `B` 对照；需注意 `prostatex-subset` 中 120 份衍生 `SEG` 缺失 `PatientIdentityRemoved` 顶层字段，且导入 MinIO 跑 100K 实验时建议将对象存储数据卷置于空闲空间充裕的 `D:` 盘（并将数据目录加入 Windows Defender 排除项）。
4. **按实际来源记录许可与署名。** `brats-subset` 的本地来源清单记录为 `CC BY-NC-SA 4.0`，项目保留非商业科研使用和署名限制。[TCIA 的 BraTS 2021 发布页](https://www.cancerimagingarchive.net/analysis-result/rsna-asnr-miccai-brats-2021/) 对其挑战数据列出 `CC BY 4.0`。本地样本来自镜像，分发前需核对所用训练包的适用条款。其余集合按实际来源保留 `CC BY 3.0` 或 `CC BY 4.0` 及署名信息。
5. **检查影像与标注的空间配对。** 本地包含 TCIA 提示存在掩码与 CT 尺寸差异的 `HCC_001` 序列，保留用于配对异常测试。CT-ORG 的 6 对影像与掩码在各自病例内尺寸和仿射矩阵一致，但病例间有 LAS、RAS 两种轴方向，各 3 例。跨病例处理时按头信息核对方向，避免统一翻转。
