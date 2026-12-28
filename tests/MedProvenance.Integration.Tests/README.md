# 使用独立环境验证业务 API

在仓库根目录按[环境准备](../../README.md#81-开工前基线与实施顺序)安装依赖并启动 Docker Desktop。首次运行准备 MinIO 镜像，再构建 API 和执行验收。

```powershell
docker compose -f infra/docker/docker-compose.dev.yml build minio
dotnet build src/MedProvenance.Api -c Release
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a1.py
```

[测试环境](./live_stack.py)创建独有的 Compose 项目和空卷，使用随机本地端口与测试凭据。建库账号应用 [42 表基线](../../docs/contracts/greenfield-baseline.sql)，写入四个开发身份。Kestrel 使用受限运行角色和 MinIO 应用凭据。身份映射由本地用户表决定，JWT 中的角色不参与授权。每次运行在结束时清理自己的进程和临时卷，保留用户已有环境。

[首轮验收](./run_a1.py)覆盖授权码与 PKCE、令牌拒绝、本地账号停用、数据集创建与隔离、并发重试、审计写入失败时的回滚、分页、重启与真实依赖中断。脚本会触发一次预期的 PostgreSQL `P0001` 错误和两次就绪告警。以最后一行 `A1 PASS` 及进程退出码 0 判断是否通过。

手动运行 API 时使用 ASP.NET Core 的分层配置环境变量。请从进程外注入密钥，勿将真实配置写入仓库。

| 设置 | 用途 |
|---|---|
| `Database__ConnectionString` | Npgsql 连接串，登录账号须继承 `mvm_runtime`，且无建表或清空业务表权限 |
| `Storage__Endpoint`、`Storage__DatasetsBucket`、`Storage__StagingBucket` | S3 兼容地址、已开启版本控制的正式桶、独立暂存桶 |
| `Storage__AccessKey`、`Storage__SecretKey` | 受限应用账号，正式桶额外需要只读 `s3:GetBucketVersioning`。已有开发栈可重跑 `minio-init` 更新策略 |
| `Oidc__Issuer`、`Oidc__ClientId`、`Oidc__Audience` | 签发方、公共客户端和受众。仅在 Development 或 Test 环境允许回环 HTTP 认证。用户表须预先绑定签发方与主体 |

`/healthz` 检查进程，`/readyz` 检查数据库权限与表、正式桶版本控制、暂存桶访问。认证配置在 `GET /api/v1/auth/configuration` 公开。其余业务操作要求访问令牌。创建数据集需提供 `Idempotency-Key`。客户端遇到超时应保留原请求和键。
