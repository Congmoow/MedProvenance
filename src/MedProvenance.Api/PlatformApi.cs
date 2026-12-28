using System.Text.Json;
using System.Text.Json.Serialization;
using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Infrastructure;
using MedProvenance.Infrastructure.Options;
using Microsoft.AspNetCore.Authentication.JwtBearer;
using Microsoft.IdentityModel.Tokens;

namespace MedProvenance.Api;

internal static class PlatformApi
{
    public static void AddPlatformApi(this WebApplicationBuilder builder)
    {
        Dapper.DefaultTypeMap.MatchNamesWithUnderscores = true;
        builder.Services.AddScoped<PlatformSession>();
        builder.Services.AddScoped<Datasets>();
        builder.Services.AddScoped<Collaboration>();
        builder.Services.AddScoped<ContentStore>();
        builder.Services.AddScoped<Imports>();
        builder.Services.AddScoped<Workspaces>();
        builder.Services.AddScoped<CommitRequests>();
        builder.Services.AddScoped<History>();
        builder.Services.AddScoped<Branches>();
        builder.Services.AddScoped<Downloads>();
        builder.Services.AddScoped<Viewer>();
        builder.Services.AddScoped<ClinicalViews>();
        bool isTest = builder.Environment.IsEnvironment("Test") || builder.Environment.IsDevelopment();
        var approved = builder.Configuration.GetSection("Imports:ApprovedTestReports").Get<string[]>() ?? [];
        builder.Services.AddSingleton(new ImportPolicy(isTest, approved.ToHashSet(StringComparer.Ordinal)));
        builder.Services.AddDataProtection();
        builder.Services.Configure<RouteHandlerOptions>(o => o.ThrowOnBadRequest = true);
        builder.Services.ConfigureHttpJsonOptions(o =>
        {
            o.SerializerOptions.PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower;
            o.SerializerOptions.PropertyNameCaseInsensitive = false;
            o.SerializerOptions.AllowDuplicateProperties = false;
            o.SerializerOptions.UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow;
            o.SerializerOptions.NumberHandling = JsonNumberHandling.Strict;
            o.SerializerOptions.RespectRequiredConstructorParameters = true;
            o.SerializerOptions.RespectNullableAnnotations = true;
        });
        var oidc = builder.Configuration.GetSection(OidcOptions.SectionName).Get<OidcOptions>() ?? new();
        builder.Services.AddSingleton(oidc);
        builder.Services.AddAuthentication(JwtBearerDefaults.AuthenticationScheme).AddJwtBearer(options =>
        {
            options.Audience = oidc.Audience;
            var issuer = new Uri(oidc.Issuer);
            var localTest = builder.Environment.IsDevelopment() || builder.Environment.IsEnvironment("Test");
            options.RequireHttpsMetadata = !(localTest && issuer.IsLoopback);
            // 未配置受信签发方时保留健康检查，禁止从非测试环境的 HTTP 地址获取签名密钥。
            if (issuer.Scheme == Uri.UriSchemeHttps || (!options.RequireHttpsMetadata && issuer.Scheme == Uri.UriSchemeHttp))
                options.Authority = oidc.Issuer;
            options.MapInboundClaims = false;
            options.IncludeErrorDetails = false;
            options.TokenValidationParameters = new TokenValidationParameters
            {
                ValidateIssuerSigningKey = true,
                ValidateIssuer = true,
                ValidIssuer = oidc.Issuer,
                ValidateAudience = true,
                ValidAudience = oidc.Audience,
                ValidateLifetime = true,
                RequireSignedTokens = true,
                ClockSkew = TimeSpan.Zero,
                ValidAlgorithms = [SecurityAlgorithms.RsaSha256],
            };
            options.Events = new JwtBearerEvents
            {
                OnTokenValidated = context =>
                {
                    var principal = context.Principal!;
                    var use = principal.FindFirst("token_use")?.Value;
                    if (principal.FindFirst("iss")?.Value != oidc.Issuer
                        || string.IsNullOrWhiteSpace(principal.FindFirst("sub")?.Value)
                        || (use != null && use != "access"))
                        context.Fail("无效访问令牌。");
                    return Task.CompletedTask;
                },
                OnChallenge = context =>
                {
                    context.HandleResponse();
                    context.Response.Headers.WWWAuthenticate = "Bearer";
                    return HttpContract.ErrorAsync(context.HttpContext, 401, ErrorCodes.Unauthenticated, "请重新登录。");
                }
            };
        });
        builder.Services.AddAuthorization();
    }

    public static RouteGroupBuilder MapPlatformApi(this WebApplication app)
    {
        app.MapGet("/api/v1/auth/configuration", (OidcOptions oidc) =>
            Results.Ok(new { oidc.Issuer, oidc.ClientId, oidc.Audience })).WithName("getAuthConfiguration");
        var api = app.MapGroup("/api/v1").RequireAuthorization();
        api.AddEndpointFilter(async (context, next) =>
        {
            var http = context.HttpContext;
            var db = http.RequestServices.GetRequiredService<PlatformSession>();
            await db.IdentifyAsync(http.User.FindFirst("iss")!.Value, http.User.FindFirst("sub")!.Value, http.RequestAborted);
            return await next(context);
        });
        api.MapGet("/users/me", async (PlatformSession db) =>
        {
            await db.AuditAsync("IDENTITY_CHECKED", "USER", db.User.Id);
            return Results.Ok(db.User);
        }).WithName("getCurrentUser");
        api.MapPost("/datasets", async (CreateDataset input, Datasets datasets, HttpRequest request) =>
            Results.Json(await datasets.CreateAsync(request.Key(), input), statusCode: 201)).WithName("createDataset");
        api.MapGet("/datasets", (Datasets datasets, PlatformSession db, HttpContext http) =>
            HttpContract.PageAsync<Dataset>(http, db, datasets.ListAsync, d => new(d.CreatedAt, d.Id)))
            .WithName("listDatasets");
        api.MapGet("/datasets/{id:guid}", async (Guid id, Datasets datasets) =>
            Results.Ok(await datasets.GetAsync(id))).WithName("getDataset");
        api.MapGet("/datasets/{id:guid}/refs", (Guid id, Datasets datasets, PlatformSession db, HttpContext http) =>
            HttpContract.PageAsync<DatasetRef>(http, db, (p, n) => datasets.RefsAsync(id, p, n), r => new(r.CreatedAt, r.Id)))
            .WithName("listRefs");
        api.MapImports();
        api.MapCollaboration();
        api.MapWorkspaces();
        api.MapCommits();
        api.MapEvidence();
        api.MapExperiments();
        api.MapWithdrawals();
        api.MapGet("/datasets/{dataset:guid}/commits/{id:guid}/shards", (Guid dataset, Guid id,
            string expected_manifest_digest, string? case_id, bool? include_download_urls, HttpContext ctx, ClinicalViews views) =>
            views.ShardsAsync(dataset, id, expected_manifest_digest, case_id, include_download_urls ?? false, ctx))
            .WithName("listCommitCaseShards");
        api.MapGet("/datasets/{dataset:guid}/commits/{id:guid}/proofs/merkle", (Guid dataset, Guid id,
            string expected_manifest_digest, Guid? object_id, string? case_id, HttpContext ctx, ClinicalViews views) =>
            views.ProofsAsync(dataset, id, expected_manifest_digest, object_id, case_id, ctx))
            .WithName("getMerkleInclusionProof");
        api.MapPost("/datasets/{dataset:guid}/commits/{id:guid}/views:resolve", (Guid dataset, Guid id,
            ClinicalInput input, HttpContext ctx, ClinicalViews views) =>
            views.ResolveAsync(dataset, id, input, ctx)).WithName("resolveClinicalView");
        api.MapPost("/datasets/{dataset:guid}/splits:validate", (Guid dataset, SplitInput input,
            HttpRequest req, ClinicalViews views) =>
            views.ValidateSplitAsync(dataset, input, req.Key())).WithName("validateDatasetSplit");
        api.MapPost("/datasets/{dataset:guid}/commits/{id:guid}/release", async (Guid dataset, Guid id,
            ReleaseInput input, Releases service, HttpRequest req) =>
            Results.Json(await service.SubmitAsync(dataset, id, input, req.Key()), statusCode: 202)).WithName("releaseCommit");
        api.MapGet("/datasets/{dataset:guid}/commits/{id:guid}/release", async (Guid dataset, Guid id, Releases service) =>
            Results.Ok(await service.ByCommitAsync(dataset, id))).WithName("getRelease");
        api.MapGet("/release-requests/{id:guid}", async (Guid id, Releases service) =>
            Results.Ok(await service.GetAsync(id))).WithName("getReleaseRequest");
        api.MapPost("/release-requests/{id:guid}/abandon", async (Guid id, AbandonInput input,
            Abandonment service, HttpRequest req) =>
            Results.Ok(await service.RequestAsync(id, input, req.Key()))).WithName("abandonRelease");
        api.MapGet("/chain/transactions/{hash}", async (string hash, Releases service) =>
            Results.Ok(await service.TransactionAsync(hash))).WithName("getChainTransaction");
        api.MapPost("/datasets/{dataset:guid}/branches", async (Guid dataset, BranchInput input, Branches service,
            HttpRequest req) => Results.Json(await service.CreateAsync(dataset, input, req.Key()), statusCode: 201))
            .WithName("createBranch");
        api.MapGet("/datasets/{dataset:guid}/branches", (Guid dataset, string? name, string? purpose, string? state,
            Branches service, PlatformSession db, HttpContext http) => HttpContract.PageAsync<DatasetRef>(http, db,
                (p, n) => service.ListAsync(dataset, p, n, name, purpose, state), r => new(r.CreatedAt, r.Id),
                ContractJson.Encode(new { name, purpose, state }))).WithName("listBranches");
        api.MapPost("/datasets/{dataset:guid}/branches/{id:guid}/archive", async (Guid dataset, Guid id,
            ArchiveInput input, Branches service, HttpRequest req) =>
                Results.Ok(await service.ArchiveAsync(dataset, id, input, req.Key()))).WithName("archiveBranch");
        api.MapPost("/datasets/{dataset:guid}/commits/{id:guid}/restore", async (Guid dataset, Guid id,
            RestoreInput input, Branches service, HttpRequest req) =>
                Results.Json(await service.RestoreAsync(dataset, id, input, req.Key()), statusCode: 201)).WithName("restoreCommit");
        api.MapPost("/workspaces/{id:guid}/refresh", async (Guid id, RefreshInput input, Branches service, HttpRequest req) =>
            Results.Ok(await service.RefreshAsync(id, input, req.Key()))).WithName("refreshWorkspace");
        return api;
    }
}
