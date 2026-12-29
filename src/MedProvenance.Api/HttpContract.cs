using System.Security.Cryptography;
using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Protocol;
using Microsoft.AspNetCore.DataProtection;
using Npgsql;

namespace MedProvenance.Api;

internal static class HttpContract
{
    public static WriteKey Key(this HttpRequest request)
    {
        var key = request.Headers["Idempotency-Key"];
        if (key.Count == 0 || string.IsNullOrWhiteSpace(key[0]))
            throw new MedProvenanceException(ErrorCodes.IdempotencyKeyRequired, 422, "请提供 Idempotency-Key。");
        if (key.Count != 1 || key[0]!.Length > 128) throw Errors.Invalid();
        return new(request.Method, request.Path.Value!.TrimEnd('/').ToLowerInvariant(), key[0]!);
    }

    public static async Task<IResult> PageAsync<T>(HttpContext context, PlatformSession db,
        Func<Position?, int, Task<List<T>>> query, Func<T, Position> position, string filters = "",
        Func<T, object>? project = null, Func<List<T>, string?, bool, IResult>? respond = null)
    {
        var q = context.Request.Query;
        int limit = 50;
        if (q.TryGetValue("limit", out var requested) && (!int.TryParse(requested, out limit) || limit is < 1 or > 200))
            throw Errors.Invalid();
        var protector = context.RequestServices.GetRequiredService<IDataProtectionProvider>()
            .CreateProtector("MedProvenance.Page.v1", db.User.Id.ToString(), context.Request.Path.Value!, filters)
            .ToTimeLimitedDataProtector();
        Position? after = null;
        if (q.TryGetValue("cursor", out var token))
        {
            if (token.Count != 1 || token[0]!.Length is 0 or > 2048) throw Errors.Invalid();
            try { after = JsonSerializer.Deserialize<Position>(protector.Unprotect(token[0]!)) ?? throw Errors.Invalid(); }
            catch (Exception ex) when (ex is CryptographicException or FormatException or JsonException)
            {
                throw Errors.Invalid("分页凭据失效，请重新查询。");
            }
        }
        var rows = await query(after, limit + 1);
        var more = rows.Count > limit;
        if (more) rows.RemoveAt(limit);
        var next = more ? protector.Protect(JsonSerializer.Serialize(position(rows[^1])), TimeSpan.FromMinutes(15)) : null;
        if (respond != null) return respond(rows, next, more);
        if (project != null) return Results.Ok(new Page<object>(rows.Select(project).ToArray(), next, more));
        return Results.Ok(new Page<T>(rows, next, more));
    }

    public static Task ErrorAsync(HttpContext ctx, int status, string code, string message, object? details = null)
    {
        ctx.Response.StatusCode = status;
        if (status == 503) ctx.Response.Headers.RetryAfter = "3";
        var requestId = ctx.RequestServices.GetRequiredService<PlatformSession>().RequestId;
        return details is null
            ? ctx.Response.WriteAsJsonAsync(new { code, message, request_id = requestId })
            : ctx.Response.WriteAsJsonAsync(new { code, message, request_id = requestId, details });
    }

    public static async Task HandleAsync(HttpContext ctx, RequestDelegate next)
    {
        ctx.Response.Headers.CacheControl = "no-store";
        try { await next(ctx); }
        catch (OperationCanceledException) when (ctx.RequestAborted.IsCancellationRequested) { }
        catch (Exception ex) when (!ctx.Response.HasStarted)
        {
            var error = ex switch
            {
                MedProvenanceException original => original,
                EvidenceException or FileNotFoundException or UnauthorizedAccessException =>
                    new MedProvenanceException(ErrorCodes.EvidenceUnavailable, 503, "证据对象暂时不可用。"),
                ProtocolException p when ErrorCodes.All.Contains(p.Code) =>
                    new MedProvenanceException(p.Code, p.Code == ErrorCodes.PathConflict ? 409 : 422, "协议校验未通过。"),
                BadHttpRequestException or JsonException or InvalidDataException or ProtocolException
                    or EndOfStreamException or OverflowException => Errors.Invalid(),
                PostgresException { SqlState: "23505" } => Errors.Conflict(ErrorCodes.ObjectConflict),
                PostgresException { SqlState: "22021" or "22P05" or "22001" or "22003" } => Errors.Invalid(),
                NpgsqlException { IsTransient: true } or TimeoutException or HttpRequestException
                    or Amazon.Runtime.AmazonServiceException => new MedProvenanceException(
                        ErrorCodes.DependencyUnavailable, 503, "依赖服务暂不可用。"),
                _ => new MedProvenanceException(ErrorCodes.InternalError, 500, "内部错误，请用请求标识查询。")
            };
            if (error.HttpStatusCode >= 500)
            {
                var logger = ctx.RequestServices.GetRequiredService<ILogger<PlatformSession>>();
                logger.LogError("请求 {RequestId} 失败，类型 {FailureType}，数据库状态 {SqlState}",
                    ctx.RequestServices.GetRequiredService<PlatformSession>().RequestId,
                    ex.GetType().Name, (ex as PostgresException)?.SqlState);
                if (error.Code == ErrorCodes.InternalError &&
                    ctx.RequestServices.GetRequiredService<IHostEnvironment>().IsEnvironment("Test"))
                {
                    // 隔离验收只保留静态代码位置，不输出异常正文、文件路径、请求参数或对象标识。
                    var frames = new System.Diagnostics.StackTrace(ex, true).GetFrames()
                        .Select(f => (Type: f.GetMethod()?.DeclaringType, Line: f.GetFileLineNumber()))
                        .Where(f => f.Type?.Namespace?.StartsWith("MedProvenance.", StringComparison.Ordinal) == true)
                        .Take(12).Select(f => $"{f.Type!.Name}@{f.Line}");
                    logger.LogError("隔离验收调用位置 {FailureFrames}", string.Join(" > ", frames));
                }
            }
            await ErrorAsync(ctx, error.HttpStatusCode, error.Code, error.Message, error.Details);
        }
    }
}
