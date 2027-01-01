# 影像导入、授权和版本浏览

浏览器通过机构身份提供方的授权码及 PKCE 获取凭据。部署固定 issuer、audience 和算法，API 将已验证的 `(oidc_issuer, oidc_subject)` 绑定活动本地用户（`users` 表承载 `platform_role`：`RESEARCHER`/`DATA_STEWARD`/`REVIEWER`/`SYS_ADMIN` 及唯一 OIDC 身份绑定）。平台管理角色与数据集角色同时参与授权，撤权后旧游标、Viewer URL 和任务查询重新检查访问资格；`SYS_ADMIN` 不自动获得数据集业务数据读写权限。数据集 OWNER 管理普通成员，OWNER 转移另行设计。认证事件使用身份提供方受保护审计记录关联本地用户。在 `dev`/`test` 环境下使用仓库内轻量 OIDC Mock（`infra/oidc-mock/`，提供 Discovery/JWKS/本地签发）模拟机构 IdP 完成完整令牌与 `platform_role` 校验链路；该 Mock 强绑定 `MVM_ENV=dev|test`，生产环境拒绝启动。

数据管理员或具备导入权限的成员可创建去标识病例。服务端生成唯一 `subject_code`，在同一事务中写入 `subjects` 与 `dataset_subjects(dataset_id, subject_id, registered_by, created_at)` 归属表，并追加 `SUBJECT_REGISTERED` 审计行留痕。后续病例列表查询、对象上传和关联鉴权直接查询 `dataset_subjects` 主键关系（不再扫描 `audit_events` JSONB）以及已授权数据集内可追溯的历史成员关系。旧病例首轮导入前由管理员显式登记至 `dataset_subjects`。仅凭另一个数据集中的 subject UUID 无法获得使用权。数据集审计查询由服务按资源归属解析并裁剪输出。

1. **数据集作用域秒传预检（D-087）、批量对象注册（D-089）与流式上传**：批量导入前客户端可调用 `POST /datasets/{dataset_id}/files/preflight`（POST Body 提交最多 1000 项 `{sha256, size_bytes}`，须具备上传权限并携带 `Idempotency-Key`）；服务端**仅查询当前数据集的 `dataset_file_objects` 与本数据集历史 Commit 成员中的 `READY` 文件**，返回 `existing_in_dataset` 与 `missing_in_dataset`，**严禁查询全局 `file_objects` 或泄露其他数据集文件存在性**。对命中 `existing_in_dataset` 且需建立新逻辑对象（UUIDv7）的条目，可直接调用 `POST /datasets/{dataset_id}/objects:batch-register`（上限 1000 项，免传物理字节，服务端复核归属、`expected_sha256`、`READY` 状态与权威语义元数据）闭合秒传链路；仅对 `missing_in_dataset` 发起 multipart 上传：以流式读取、限大小及背压写私有 staging，按认证用户、数据集和幂等键绑定请求。新逻辑对象使用 `POST /datasets/{dataset_id}/objects`（`object_type` 支持 `CASE`/`IMAGE`/`ANNOTATION`/`METADATA`/`OTHER`），为既有 `object_id` 提交新文件修订使用 `POST /datasets/{dataset_id}/files`（仅上传物理文件、不新建孤立 `data_objects`）。两条路径在验收通过后均在同一事务中登记 `file_objects(READY)` 与 `dataset_file_objects(dataset_id, file_object_id, uploaded_by, created_at)`。批量导入为有界并发的独立文件，单项可重试。直传留作性能选项，须使用短期、限键及大小的 staging 授权，完成时固定对象版本并由服务读回，客户端无最终内容地址的写权限。
2. **两级影像提取、深度质检与隔离门禁（D-087 / D-089）**：第一级（同步热路径，`.NET 10` 主干内置，保 `201` 契约）对最终保存的字节读回并计算 SHA-256，检测真实格式，使用 `fo-dicom` 与轻量确定性 NIfTI-1/2 头解析器提取并规范化 03 定义的 DICOM/NIfTI 语义白名单，同时执行基础头字段脱敏检查。客户端可提交标注关系和允许的业务元数据；若提交格式或语义提示，服务独立重算并校对，不一致返回 422，客户端不能覆盖解析结果。若脱敏转换了文件须对最终字节重新执行全部检查。第二级（异步深度质检，不阻塞 `201`）经 Temporal `mvm-imaging-qc` 队列派发至独立 Python Worker，使用 `pydicom` 执行像素级烧录文字/PHI 风险扫描与复杂压缩传输语法校验，使用 `nibabel`/`SimpleITK` 执行 3D 体素维度与标注 Mask 仿射空间对齐校验（NIfTI 须按 `sform_code > 0` 优先、否则回退 `qform` 的有效仿射矩阵容差比对，避免对 `BraTS2021_00012_seg` 等 `sform_code=0, qform_code=1` 合法样本误报），质检报告与审计独立落盘。若异步质检检出高危 PHI 风险，将 `file_objects.content_status` 迁为 `QUARANTINED` 并追加不可变 `VERSION_ADVISORY_RECORDED` 审计，自动阻断后续任何工作区变更（`409 FILE_QUARANTINED`）、新 Commit（SQL 语句级触发器 `FILE_NOT_READY_FOR_COMMIT`）、新链上 Release（受理期 `409 FILE_QUARANTINED` / `LoadFrozenCommitActivity` 锚定前 `FAILED`）与新实验登记，不覆盖或删除已冻结历史快照。CI 必须用真实 DICOM/NIfTI 黄金样本校验 `.NET 10` 同步解析与 Python `pydicom`/`nibabel` 生成的 `semantic_metadata_digest` 100% 逐字节一致。随后调用 `POST /workspaces/{workspace_id}/changes` 或 `POST /workspaces/{workspace_id}/changes:batch`（100K 批量导入推荐，单批 1–1000 项）提交非空 `after_state` 时，服务端必须校验 `after_state.sha256` 对应的 `file_object` 处于 `READY` 状态且已通过 `dataset_file_objects` 绑定至当前数据集或存在于当前数据集的历史 Commit 成员中；未绑定返回 `422 FILE_NOT_IN_DATASET`，已隔离返回 `409 FILE_QUARANTINED`（无数据集权限返回 `403 FORBIDDEN`）。
3. 每次导入在 audit_events 追加 IMPORT_CHECK，按数据集、请求与内容摘要绑定 profile 名称、版本、适用模态、已执行项、未覆盖项、检查器版本、结论及复核人（如有）。仅保存检查项编号和结果。拒绝或待复核对象留在隔离区，验收通过才写入 `dataset_file_objects` 并向调用者暴露 READY 与完整 `ObjectState`/`FileUpload`。已有相同内容字节（全局 `file_objects` 去重命中）也必须重新执行本次数据集授权与脱敏检查策略，通过后才追加当前数据集的 `dataset_file_objects` 归属。使用合成头字段、像素文字和不支持的编码分别验证拒绝、转人工与范围说明。
4. 版本浏览先授权 dataset，再解析指定 Commit 的 object_id 得到固定 file_object_id 与 sha256。代理 URL 绑定用户、版本、摘要、有效期，每个请求重新鉴权并只允许当前快照的实例/帧/序列。Workspace 预览另绑定拥有者、工作区修订及候选摘要。NIfTI 可由代理读固定对象的授权字节范围。
5. Orthanc 作为可重建的内部投影。按版本与授权域隔离实例空间，或在标识碰撞时切换为读取该版本的原文件。缓存键含文件摘要，读回内容不一致即丢弃投影；OHIF 的查询、元数据、帧和缩略图均通过受限代理。禁止透传任意 Orthanc 路径。业务目录投影表 `studies`/`series`/`image_instances` 取消 `study_instance_uid`/`series_instance_uid`/`sop_instance_uid` 全局唯一约束（改用非唯一索引），并在 `image_instances` 上绑定 `file_object_id UNIQUE REFERENCES file_objects`，使相同 DICOM 标识但不同像素的多个合法版本得以并存，仍只作目录提示。验收构造相同 DICOM 标识、不同像素的两个合法版本，并轮换用户、撤权、交换 URL、同时读取，逐一核对字节和拒绝结果。Orthanc 的实例身份由多个 DICOM 标识组合得到，同标识默认保留首份实例。[Orthanc 官方说明](https://orthanc.uclouvain.be/book/faq/orthanc-ids.html)

## 6. 基于真实医学影像子集的接入与跨语言提取细则（D-088）

以下细则由 `datasets/` 实测 7 个公开医学影像子集（`lidc-idri-subset`、`hcc-tace-seg-subset`、`remind-subset`、`lung-pet-ct-dx-subset`、`ct-org-subset`、`brats-subset`、`prostatex-subset` 共 136 例、104,835 个影像/标注文件、6.66 GiB 及 12 个辅助文件）驱动固化，不改变冻结的 Manifest v3 / ObjectState v1 / 42 表协议结构：

### 6.1 DICOM 提取层级、模态→`role` 映射与三级标注目标解析

- **顶层 Tag 提取口径**：`03 §6.2` 冻结的 8 个 DICOM 语义键（`Modality`、`Rows`、`Columns`、`NumberOfFrames`、`PixelSpacing`、`SliceThickness`、`ImageOrientationPatient`、`ImagePositionPatient`）严格按**顶层 DICOM 数据集元素直接读取**，不递归展开多帧 `SharedFunctionalGroupsSequence` / `PerFrameFunctionalGroupsSequence`（缺失填 `null`）。多帧 `SEG` / `US` 的嵌套空间参数（如 `PixelMeasuresSequence`、`PlaneOrientationSequence`）按需保存在 `metadata_snapshot.technical`，保证 `.NET 10`（`fo-dicom`）与 Python（`pydicom`）提取语义摘要零歧义。
- **模态到协议 `role` 的唯一映射**：
  - `CT`、`MR`、`PT`、`CR`、`DX`、`US`（含 Secondary Capture）→ `role = "image"`；
  - `SEG`（DICOM Segmentation）及 NIfTI 3D 掩码（如 `labels-*.nii.gz`、`*_seg.nii.gz`）→ `role = "annotation"`；
  - `SR`（DICOM Structured Report，无像素且常同时引用 `CT` 切片与 `SEG` 实例）→ **`role = "metadata"`**（避免 `SR` 引用 `SEG` 触发 `03 §12.2` 的 `422 ANNOTATION_TARGET_MISSING` 校验失败；其 `format` 仍为 `"DICOM"` 并正常计算顶层 8 键语义摘要）。
- **三级 `annotation_targets` 展开策略**：
  1. **显式 SOP 引用自动展开**：读取 `ReferencedSOPInstanceUID`（仅保留同病例 `role="image"` 目标，适用于 LIDC-IDRI / HCC-TACE-Seg / Lung-PET-CT-Dx 的 `SEG`）；
  2. **同病例空间帧辅助匹配 + 人工/配置确认展开**：当 `SEG` 不含 `ReferencedSeriesSequence`/`ReferencedSOPInstanceUID`（如 ReMIND 的 5 个脑分割 `SEG`）时，依据同病例 `FrameOfReferenceUID` 与 `SeriesDescription` 给出候选图像序列并经用户确认展开为明确 `object_id` 列表；
  3. **病例内配对/多模态绑定规则**：支持 CT-ORG `labels-X → volume-X`（1 对 1）与 BraTS `*_seg → {flair, t1, t1ce, t2}`（**1 对多**绑定）；桌面端与 Web 端 UI 必须支持多目标 `annotation_targets` 数组选择。

### 6.2 跨语言十进制与 NIfTI 矩阵规范化算法

为确保 `.NET 10`（`fo-dicom` + NIfTI 头读取）与 Python（`pydicom` + `nibabel`）对同一真实文件计算出 **100% 逐字节相同**的 `semantic_metadata_digest`：

- **DICOM `DS`（Decimal String）**：使用精确十进制解析原始文本（禁止经二进制 `float` 往返引入误差；.NET 10 须先读原始字符串并以 `NumberStyles.Float` + `CultureInfo.InvariantCulture` 解析 `decimal`，确保兼容 `prostatex-subset` 中 94%+ MR 序列的 `ImageOrientationPatient` 科学计数法如 `2.003351e-010` → `"0.0000000002003351"`）：去首尾空白、补齐前导零（如 ReMIND 的 `.999999991141257` → `"0.999999991141257"`、`-.98995` → `"-0.98995"`）、将 `-0` 归零为 `"0"`、去除小数部分无意义尾零（`"1.000000"` → `"1"`、`"0.650"` → `"0.65"`）并禁用科学计数法。
- **NIfTI `datatype`、`voxel_sizes`、`qform_matrix`、`sform_matrix`**：
  - `datatype` 按 NIfTI-1/2 二进制头整数码映射为与 `archive-v3` 及 `numpy.dtype.name` 一致的规范小写字符串：`2 → "uint8"`、`4 → "int16"`、`8 → "int32"`、`16 → "float32"`、`64 → "float64"`、`256 → "int8"`、`512 → "uint16"`、`768 → "uint32"`、`1024 → "int64"`、`1280 → "uint64"`（其余标准码按 NIfTI 规范小写映射；原始整数码保留于 `metadata_snapshot.technical.datatype_code`）；
  - `qform_matrix` 由 `quatern_b/c/d`、`qoffset_x/y/z` 与 `pixdim[0..3]` 采用与 `nibabel` 一致的 IEEE-754 `float64` 四元数转旋转矩阵公式计算；`qform_code = 0` 时 `qform_matrix = null`，`sform_code = 0` 时 `sform_matrix = null`（覆盖 `ct-org` 中 `qform_code=0` 及 `brats` `BraTS2021_00012_seg` 中 `sform_code=0` 场景）；
  - 非空 `4×4` 矩阵必须序列化为 **16 元素一维行优先字符串数组**（与 `archive-v3` 冻结向量一致，禁止嵌套二维数组）；
  - 所有浮点值统一按 **6 位小数 half-to-even 量化**后去除小数尾零、将 IEEE-754 `-0.0` 归一为 `"0"`（覆盖 BraTS 50/50 及 CT-ORG 2/12 文件中的 `-0.0`）并禁用科学计数法。
  - *历史向量说明*：上述规范化算法仅约束运行时从真实 DICOM/NIfTI 文件的提取器输出，不修改历史合成 `archive-v3` 冻结向量中既有字面量（如 `"1.250"`、`"-64.0"`）。
- **跨语言黄金回归样本**：直接从 `remind-subset`（无前导零 `DS`、零 SOP 引用 `SEG`、多帧 `US`）、`prostatex-subset`（科学计数法 `IOP` 如 `2.003351e-010`、`QIICR` 缺失 PIR 的 `SEG`）、`ct-org-subset`（`qform_code=0/1/2`、非 `0/1` `scl_slope`）、`brats-subset`（`-0.0`、`sform_code=0`、`uint16` seg）及 `lidc-idri-subset`（`CT`/`CR`/`DX`/`SEG`/`SR`）抽取真实样片作为 CI 跨语言语义一致性用例。

### 6.3 具名去标识 Profile 与高危像素质检分流

- 同步入库第一级预置具名 Profile `tcia-idc-ps315-v1`：当 `PatientIdentityRemoved == "YES"` 且 `PatientID`/`PatientName` 符合受控去标识编码格式（如 `LIDC-IDRI-*`、`HCC_*`、`ReMIND-*`、`Lung_Dx-*`、`ProstateX-*`）、允许偏移日期且不含未脱敏高危头标签（`PatientBirthDate`、`InstitutionName`、`ReferringPhysicianName` 等）时放行同步入库并记录 `IMPORT_CHECK`；不得因伪标识 `PatientName`/`PatientID` 非空而一刀切误杀公开脱敏数据。针对上游 `dcmqi`（`Manufacturer="QIICR"`）二次封装的衍生 `Modality == "SEG"` 对象（实测 `prostatex` 120 份、`lidc-idri` 30 份、`hcc-tace-seg` 9 份、`lung-pet-ct-dx` 2 份原本均未写入可选 Type 3 标签 `(0012,0062) PatientIdentityRemoved`），当 `(0012,0062)` 缺失时，只要 `PatientID`/`PatientName` 符合受控去标识格式且不含高危 PHI 头标签即放行同步入库，并在 `IMPORT_CHECK` 中显式记录 `DERIVED_SEG_PIR_ABSENT_ALLOWED`。
- 异步第二级 `mvm-imaging-qc` Python Worker 自动将 `SOPClassUID == Secondary Capture`、`PhotometricInterpretation == "RGB"`（如 `Lung-PET-CT-Dx` 中 468 张 PET-CT 融合彩图）或缺失 `BurnedInAnnotation == "NO"` 的对象标记为高优先级像素级烧录文字 OCR 扫描任务。

### 6.4 双端渲染能力、大文件流式参数、长路径与辅助文件边界

- **双端影像渲染矩阵**：Avalonia 桌面端本地 2D 快检须完整覆盖 16-bit `MONOCHROME2`（CT/MR/PT/CR/DX 窗宽窗位）、8-bit `RGB`（SC 彩图）、1-bit `MONOCHROME2`（SEG 掩码叠加）、8-bit Multi-frame `MONOCHROME2`（ReMIND US 55–140 帧切片播放）、无像素 `SR`（结构化树视图）以及 NIfTI 切片快检（当 `scl_slope != 0` 时须按 `HU = raw * scl_slope + scl_inter` 线性还原像素值，覆盖 `ct-org-subset` 6/6 卷非 `0`/`1` 斜率）；Web 端 OHIF/Orthanc 序列目录按 `SOPClassUID` 区分可 3D MPR 重建序列（CT/MR/PT）与 2D SC/RGB 融合截图。
- **流式上传、预检分片与 100K 批量写入**：ASP.NET Core 10 Kestrel / `FormOptions` 单文件流式上传上限不得低于 **512 MiB**（覆盖实测 60.51 MiB `ct-org` NIfTI 及更大 3D 体积，严禁整文件缓冲进内存，同步 NIfTI 头解析仅经 `GZipStream` 流式读取前 540 字节即关闭）；Avalonia 桌面端按 `1000` 项自动分片调用 `POST /datasets/{id}/files/preflight`、`POST /datasets/{id}/objects:batch-register`（秒传命中新对象）与 `POST /workspaces/{id}/changes:batch`（100K 批量登记工作区变更，避免逐对象串行 CAS 瓶颈），并以有界并发（8–16 路）流式上传缺失文件。
- **Windows 长路径与下载临时文件过滤**：实测 `lung-pet-ct-dx-subset` 相对路径长达 198 字符，Avalonia 桌面端须启用 `longPathAware=true`，Rust `crates/hash-engine/` 已支持先词法规整 `.`/`..` 相对段再拼接 `\\?\` 长路径打开回退。桌面端本地目录扫描器须默认忽略常见下载工具临时后缀（如 `s5cmd` 断点碎片 `*.dcm[0-9]+`、`*.part`、`*.tmp`、`*.crdownload`）并在扫描阶段显式拦截 0 字节残缺影像文件。
- **辅助文件与非标准 JSON/全库 ZIP**：`.xlsx`/`.xls`/`.txt`/`.xml`/`.zip` 按内容魔数识别为 `format = "OTHER"`（`semantic_metadata_digest = null`）；早期外部拉取工具产生的含非标准 `NaN` 的 `SOURCE_MANIFEST.json` 严禁直接写入 `metadata_snapshot` 或作为 `format="JSON"`（须先清洗为 `null` 或按原始字节以 `format="OTHER"` 归档；`prostatex-subset/SOURCE_MANIFEST.json` 已按严格 RFC 8259 生成、不含 `NaN`）；包含全库标注的压缩包（如 `Lung-PET-CT-Dx-Annotations-XML-Files-rev12222020.zip` 含 31,562 个 XML、`LIDC-XML-only.zip` 及 `ProstateX-*LesionInformation*.zip`）默认整包归档为 `role="metadata", format="OTHER"`，仅在按当前数据集已登记病例过滤抽取后才允许将对应标注导入为 `role="annotation"`。

## 7. 固定版本影像的质检与浏览

- 压缩 NIfTI 同步验收只读取头部。异步 `nifti-qc-v2` 按偏移、全部维度和位深计算最小长度，分块读至文件结束并检查压缩尾部。解压后上限 2 GiB。三至七维的检查帧数为所有二维平面的数量。低维、超限、截断和无法解码的结果不能自动通过。
- 查看、暂存汇总、发布和实验登记在数据集和固定文件摘要范围内读取最新质检结论。旧 NIfTI 通过记录只可作历史参考。经授权重新上传相同内容可以触发复检，无需改写原审计或冻结快照。批量复检须另行安排。
- 掩码叠加要求固定目标、已知且相同的空间单位、三维网格与有效变换一致。米、毫米、微米之间不隐式换算。查看器独立读取目标和标注的原始文件头，空间单位不加入冻结语义字段。
- 通过文件修订接口上传的 DICOM 在绑定工作区对象时建立目录。查看器在已授权的同一版本、病例中核对 Study 与 Series 身份。缺少目录的历史修订仍从固定文件核验，目录本身不授予访问权限。
