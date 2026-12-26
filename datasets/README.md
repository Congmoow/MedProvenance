# 项目数据集

本目录用于存放项目开发联调、双端演示、跨语言语义一致性测试与论文实验所使用的公开脱敏医学影像子集。数据文件默认不纳入 Git 版本控制（见 `.gitignore`），仅保留本说明与导入约定。

## 1. 当前已拉取子集清单

依据本目录 `SUBSETS_SUMMARY.json` 及全量头解析核对，当前已就绪 **7 个主子集 + 1 个冒烟子集**（7 个主子集共 **136 病例、104,835 个影像/标注文件、约 6.66 GiB、12 个辅助文件、0 解析错误**；另保留 `lidc-idri-smoke/` 作跨数据集去重基线）：

| 子集目录 | 病例数 | 影像/标注文件 | 辅助文件 | 体积 | 实测模态 / 格式 | 主要用途与许可 |
|---|---:|---:|---:|---:|---|---|
| `lidc-idri-smoke/` | 1 | 77 `.dcm` | `SOURCE_MANIFEST.json` | 33.3 MiB | CT(65)、SEG(6)、SR(6) | Stage 1A 冒烟闭环；77 文件与 `lidc-idri-subset` `LIDC-IDRI-0957` 100% SHA-256 重合，用于验证跨数据集零泄露 `preflight` 与底层物理去重（CC BY 3.0） |
| `lidc-idri-subset/` | 3 | 323 `.dcm` | CSV/XLS/XLSX/XML ZIP | 169.3 MiB | CT(261)、SEG(30)、SR(30)、CR(1)、DX(1) | DICOM 肺结节多模态、显式 SOP 引用 SEG 绑定、SR→`metadata` 映射与 OHIF 浏览（CC BY 3.0） |
| `hcc-tace-seg-subset/` | 2 | 699 `.dcm` | XLSX | 378.0 MiB | CT(690)、SEG(9，45–244 帧) | 多帧 DICOM-SEG 肝肿瘤分割绑定与 3D MPR 展示（CC BY 4.0） |
| `remind-subset/` | 2 | 975 `.dcm` | XLSX | 375.4 MiB | MR(964)、US(6，55–140 帧)、SEG(5，10–318 帧) | 神经外科多模态；无前导零 `DS` 小数规范化、零 SOP 引用 `SEG`（`FrameOfReferenceUID` 辅助匹配）、多帧 US 播放与 `PyDeface-NiftyReg` 脱敏样本（CC BY 4.0） |
| `lung-pet-ct-dx-subset/` | 2 | 2,143 `.dcm` | XLSX/XML ZIP | 922.7 MiB | CT(1,454，含 468 张 RGB SC)、PT(680)、SEG(2)、SR(7) | 1K+ 真实批量导入、`preflight` 1000 项自动分片、198 字符长路径测试、RGB SC 渲染与 Python 高优先级像素 OCR 扫描（CC BY 4.0） |
| `ct-org-subset/` | 6 | 12 `.nii.gz` | `ctorg_README.txt` | 179.6 MiB | 6 卷 3D CT + 6 份多器官 Mask（NIfTI-1 LE，单文件最大 60.51 MiB） | 大单文件流式上传（≥512 MiB）、NIfTI `qform_code=0/1/2` 与 `-0.0` 归零规范化、NiiVue 预览及 1 对 1 掩码绑定（CC BY 3.0） |
| `brats-subset/` | 10 | 50 `.nii.gz` | `SOURCE_MANIFEST.json` | 93.6 MiB | 10 例 × (`flair`/`t1`/`t1ce`/`t2` + `seg`)（NIfTI-1 LE） | 1 对 4 多模态标注绑定、`-0.0` / `sform_code=0` / `uint16` seg 跨语言黄金样本与 Stage 4 MONAI 加工（BraTS / CC BY-NC-SA 4.0，仅限非商业科研并保留署名） |
| `prostatex-subset/` | 111 | 100,633 `.dcm` | CSV + 2 份病灶 ZIP | 4,702.2 MiB | MR(100,402)、SEG(120)、SR(111)（全为 `1.2.840.10008.1.2.1`，均值 ~47.8 KiB/文件，100% 唯一 SHA-256，最长路径 194 字符） | 100% 真实人类临床 `1K / 10K / 100K` 规模轴主实验、冷读吞吐与科学计数法 `IOP`（如 `2.003351e-010`）跨语言黄金样本数据集（IDC v26 `prostatex`，CC BY 3.0 / CC BY 4.0；120 份衍生 SEG 缺失顶层 `PatientIdentityRemoved` 标签，其余 100,513 份均为 `YES`；已清理拉取阶段残留的 256 个 `s5cmd` 临时碎片） |

## 2. 接入与使用约束（D-088 / D-089）

所有子集导入平台时必须严格遵守 [影像接入契约 §6](../docs/contracts/imaging-ingest-contract.md#6-基于真实医学影像子集的接入与跨语言提取细则d-088)：

1. **模态与 `role` 映射**：`CT/MR/PT/CR/DX/US`（含 Secondary Capture）→ `image`；`SEG` 与 NIfTI 掩码 → `annotation`；`SR` → `metadata`；`.xlsx/.xls/.txt/.xml/.zip` → `format="OTHER"`。
2. **非标准清单、临时碎片与全库 ZIP**：早期 4 份 IDC 拉取生成的 `SOURCE_MANIFEST.json` 含非标准 JSON `NaN`（`prostatex-subset/SOURCE_MANIFEST.json` 已按严格 RFC 8259 生成、不含 `NaN`），外部拉取清单不得未经清洗直接写入 `metadata_snapshot`；本地目录扫描须过滤下载临时后缀（如 `*.dcm[0-9]+`、`*.part`、`*.tmp`）并拒绝 0 字节残缺文件；`LIDC-XML-only.zip`、`Lung-PET-CT-Dx-Annotations-XML-Files-rev12222020.zip`（含 31,562 个全库 XML）及 `ProstateX-*LesionInformation*.zip` 默认整包归档为 `role="metadata", format="OTHER"`，严禁无病例过滤展开灌库。
3. **规模实验衔接**：本目录 7 个主子集合计 **104,835 个真实影像/标注文件（6.66 GiB）**，其中 `prostatex-subset` 单集即提供 **100,633 个 100% 唯一真实 DICOM**，可直接全真实支撑 `N_t = 1K / 10K / 100K` 三档规模轴与冷读实验，并与 `~540 KiB` CT 切片子集形成真实跨 `B` 对照；需注意 `prostatex-subset` 中 120 份衍生 `SEG` 缺失 `PatientIdentityRemoved` 顶层字段，且导入 MinIO 跑 100K 实验时建议将对象存储数据卷置于空闲空间充裕的 `D:` 盘（并将数据目录加入 Windows Defender 排除项）。
4. **许可合规**：`brats-subset` 为 `CC BY-NC-SA 4.0`，论文、演示与分发记录必须保留上游署名与非商业科研边界说明；`prostatex-subset` 与其余 TCIA/IDC 集合均遵循 `CC BY 3.0 / CC BY 4.0`。
