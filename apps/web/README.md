# Web 审阅与影像门户

正式前端位于 `apps/web`，布局、主题、色彩、图标和交互以 [web-portal 设计原型](../../design-prototypes/web-portal/README.md)及其[评审要求](../../design-prototypes/web-portal/design-qa.md)为基准。图标许可见 [NOTICE](./public/NOTICE.txt)。原型的演示数据、回执、用户与场景开关不会加载到门户。

## 前端工具链

使用 Node.js 24 LTS 和 npm，或使用 22.18 及以上的 22.x 版本。在 `apps/web` 目录运行 `npm ci --ignore-scripts --engine-strict --strict-peer-deps`，再依次运行 `npm run typecheck`、`npm run lint` 和 `npm run build`。不要求替换其他项目使用的全局 Node.js。ESLint 10 采用[扁平配置](./eslint.config.mjs)，分别加载 Next 核心性能规则、React、Hooks、TypeScript、导入及可访问性检查。新增样式规则不强制状态更新函数和引用名改用统一前后缀。检查出现警告时不能通过。

## 在本机体验

依照[集成测试说明](../../tests/MedProvenance.Integration.Tests/README.md)准备 .NET、Docker、Python 和 Web 依赖。在仓库根目录执行下列命令。

```powershell
.venv/Scripts/python.exe -I -B -X utf8 infra/scripts/demo.py --web --desktop --chain
```

浏览器打开终端给出的回环地址，点击「登录」。演示会创建一组独立的测试账号、合成体数据、分支、已登记实验和测试链。省略 `--desktop` 可只启动门户，省略 `--chain` 可演示不需要发布的环节。进程退出后演示资源会被清理。

## 六个视图

| 视图 | 操作及限制 |
|---|---|
| 数据集总览 | 选择数据集和分支后，地址栏记录具体 Commit。刷新保留该版本。可查看分片数量、清单和历史，按当前分支头创建恢复工作区。 |
| 暂存审阅 | 汇总与异常样本首先显示，明细展开时每页读取 50 条。来源与逻辑层筛选取交集。全工作区净变更与候选快照成员分开统计，提交前再次确认冻结修订和删除数量。 |
| 影像对比 | 两个版本按对象 ID 对齐，读取各自清单内的文件。支持切片、窗宽窗位、OHIF 和 NiiVue。完整查看器在窄容器内上下排列。掩码必须通过质检、绑定唯一目标并核对空间配准。多帧 DICOM SEG 暂不推断逐帧对应关系。 |
| 发布存证 | 服务端使用受控的机构签名器。门户不持有发布私钥。刷新可按固定版本查回发布请求，未取得交易时保留空状态。 |
| 完整性核验 | FULL 核对当前文件与历史证据。EVIDENCE_REPLAY 只重放证据。浏览器另可复核两层包含证明，当前页面取到的根以服务端记录为依据。独立离线判定还需带外固定的锚点。 |
| 合规与实验 | 从病例定位分支、存证、实际引用该病例的实验输入、运行及产物。登记输入时按所选病例冻结子集，等待构建后按原键重试。清理工作区需要单独复核并提交，历史锚点予以保留。 |

用户菜单提供浅色、深色和跟随系统三种主题，以及小号 12 px、标准 14 px、大号 16 px 三档正文字号。默认使用 14 px，旧版的 18 px 设置按 16 px 显示。浏览器本地只保存显示偏好。地址栏中的数据集、Ref 和 Commit 标识受服务器授权约束。

### 大工作区的审阅

“选择本页”会保留之前逐项勾选的对象。“选择本组”选择本次筛选命中的所有页，服务端在同一修订下应用筛选。切换筛选会清空勾选，不会改写暂存。跨页整组选择时，先取消整组选择才能逐项调整。只有明确执行“暂存所选”或“暂存整层”后，候选快照才会更新。

异常区按冻结候选显示样本，默认展示每类前三个，可展开全部可用样本。点击“定位”后按对象身份查找当前净变更。基础版本中的未改动对象可能没有当前变更。若工作区修订已经推进，请刷新后重新核对，再决定是否暂存。

## 连接已有开发环境

| 服务端环境变量 | 作用 |
|---|---|
| `MVM_WEB_ORIGIN` | 固定门户对外源地址，含协议和端口。在身份服务中登记相同源下的 `/auth/callback`。 |
| `MVM_API_URL` | ASP.NET Core 的 `/api/v1/` 根地址，开发默认值为 `http://127.0.0.1:8000/api/v1/`。 |
| `MVM_OHIF_URL` | 可信的 OHIF 静态服务根地址。开发 Compose 使用 `viewer` 配置，默认端口 18082。 |
| `MVM_WEB_DEV_USER` | 只供回环地址上的 dev/test 模拟签发方使用，例如 `steward-1`。 |

门户在服务端完成 OIDC 授权码与 PKCE 交换。访问令牌使用 HttpOnly Cookie，写请求检查来源。远程连接要求 HTTPS。应用后端签发限定用户、版本、对象与有效期的下载短链，每次取件再次检查访问权。不要对业务路径及带令牌的地址启用公共缓存、外部分析或完整 URL 日志。OHIF 容器只返回静态资源，不接收门户令牌。查看器短链默认有效 600 秒，API 的 `Viewer__LinkLifetimeSeconds` 可在 1 到 600 秒内缩短该时限。OHIF 索引签发的切片链接与索引同时到期。重新解析固定版本可获取新链接，撤销数据集权限会同时阻止已有链接取件。

对于可重建的 CT 序列，在影像对比中选择「OHIF MPR」，再从查看器工具栏的布局菜单选择「多平面重建」或「三维四窗」。质检状态刷新时，只要版本、对象和文件摘要仍匹配，且原链接仍在有效期内，保留当前切面与视角。临近到期时更新链接，授权请求失败时移除画面。[合成体模验收](./tests/volume.mjs)检查三平面和三维画布以及撤权后的清屏行为。

影像浏览仅用于研究。部署参考 [OHIF 容器部署说明](https://docs.ohif.org/deployment/docker/)和 [DICOM JSON 数据源](https://docs.ohif.org/configuration/datasources/dicom-json/)。开发栈按摘要固定 OHIF 3.12.0，采用其 [DICOM JSON 加载修复](https://ohif.org/release-notes/3p12/)。NIfTI 体绘制使用 [NiiVue](https://niivue.com/docs/api/niivue/classes/Niivue/)，浏览器需支持 WebGL 2。

## 开发与回归

以下命令在本目录执行。`npm run openapi:types` 从[契约](../../docs/contracts/openapi.yaml)重新生成类型，修改接口前先改[生成源](../../docs/contracts/build_openapi.py)。`npm run mock:api` 仅用于契约试读。

```powershell
npm ci --ignore-scripts --no-audit
npm run typecheck
npm run lint
npm run build
npx playwright install chromium
```

运行 `npm run dev` 连接已经启动的 API。完整跨端验收使用仓库根目录的 [stage1b-check.ps1](../../infra/scripts/stage1b-check.ps1)，由 [run_web.py](../../tests/MedProvenance.Integration.Tests/run_web.py)传入隔离地址和合成快照，驱动[浏览器用例](./tests/portal.mjs)。
