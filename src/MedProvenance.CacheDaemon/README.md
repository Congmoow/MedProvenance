# 本机与实验室只读缓存

同一服务有两个角色。默认的 `edge` 仅监听本机，为客户端向业务 API 换取当前对象的授权短链。可选的 `lab` 是受限的只读内容寻址服务。第三层始终经授权代理取回中心对象存储的不可变版本。缓存组件不接触 MinIO 密钥、签名私钥或数据库。

## 启动

先按[双端说明](../../apps/web/README.md)启动独立演示及其 API。在另一个 PowerShell 7 会话从仓库根目录执行下列命令，按提示提供演示 API 地址和专用目录。缓存进程与客户端应分别使用受控的操作系统身份。只授予服务账号访问缓存及其临时目录的权限，避免把目录放进同步盘或仓库。

```powershell
$env:MVM_API_URL = Read-Host 'API 地址（含 /api/v1/）'
$env:MVM_CACHE_DIRECTORY = Read-Host '本机缓存专用目录的绝对路径'
$env:MVM_CACHE_MODE = 'edge'
dotnet run --no-launch-profile -c Release --project src/MedProvenance.CacheDaemon
```

开发模式默认回环端口为 8096。按[哈希核说明](../../crates/hash-engine/README.md)设置 `MVM_HASH_ENGINE` 与 `MVM_HASH_LIBRARY` 可改为原生增量校验。

| 设置 | 约束 |
|---|---|
| `MVM_CACHE_LISTEN` | 完整监听源地址，edge 仅允许回环。lab 默认在回环端口 8097。跨主机部署需配置 Kestrel HTTPS 和受限网络。 |
| `MVM_CACHE_DIRECTORY` | edge 写入经过核对的 `<sha256>.blob`，lab 只读取预置内容，拒绝重解析点。两者分别配置独立目录。 |
| `MVM_CACHE_LAN_URL` | edge 可选的实验室服务根地址。未设置时跳过该层。 |
| `MVM_CACHE_LAN_TOKEN` | lab 及使用它的 edge 通过本地凭据管理分别注入同一独立随机服务令牌。至少 32 个字母、数字、下划线或连字符。禁止在脚本、客户端或仓库保存真实值。 |

lab 不向普通客户端开放。为它配置只读文件系统、目录和受信 TLS，启动前把经过批准的内容按摘要文件名预置到专用目录。系统不自动发布、清除或跨机构共享任何原始数据。需另行部署磁盘配额、保留期限及删除审批策略。本机验证使用两个独立的回环 HTTP 进程，未测跨主机时延。

## 本机接口

`POST /cache/v1/read` 接收机构访问令牌以及数据集、固定快照和预期成员信息。请求体包含 `dataset_id`、`commit_id`、`manifest_digest`、`merkle_root`、`object_id`、`sha256`、`size_bytes`，均来自已冻结的快照。服务不接受客户端指定的下载 URL 或文件路径。

1. 每次请求先通过 `views:resolve` 按 `object_ids` 获取单一成员，核对快照、根、文件状态、大小和摘要。拒绝过期令牌、已撤权成员与隔离文件。不存在离线跳过授权的模式。
2. 每层均核对实际长度和 SHA-256。小于等于 4 MiB 的结果使用内存，大文件通过独占临时文件分块读取，成功后交付同一份字节。命中时也需要完整校验。
3. 只读层损坏会触发告警和回源。成功后通过同目录临时文件原子替换本机缓存。源不可取且缓存不可信时只返回错误。若旧数据已由用户另存，撤销平台权限无法收回其外部副本。
4. 响应头 `X-MVM-Cache` 指明 LOCAL、LAN 或 ORIGIN，`X-MVM-Alerts` 记录本次异常层数及回填异常。所有响应禁用公共缓存。健康探针 `GET /healthz` 只说明进程及引擎状态。

[缓存集成测试](../../tests/MedProvenance.Integration.Tests/run_c3.py)覆盖多身份、损坏与回源、源站停止、重复并发请求及大文件。完整回归见 [Stage 2 脚本](../../infra/scripts/stage2-check.ps1)。
