using System.Text;
using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Protocol;
using Microsoft.AspNetCore.Http.Features;
using Microsoft.AspNetCore.WebUtilities;
using Microsoft.Net.Http.Headers;

namespace MedProvenance.Api;

internal static class ImportApi
{
    private const long MaxFile = 512L * 1024 * 1024;
    private const int MaxFields = 1024 * 1024;

    public static void MapImports(this RouteGroupBuilder api)
    {
        var datasets = api.MapGroup("/datasets/{id:guid}");
        datasets.MapPost("/subjects", async (Guid id, NewSubject input, Imports imports, HttpRequest req) =>
            Results.Json(await imports.CreateSubjectAsync(id, input, req.Key()), statusCode: 201)).WithName("createSubject");
        datasets.MapGet("/subjects", (Guid id, Imports imports, PlatformSession db, HttpContext http) =>
            HttpContract.PageAsync<SubjectRow>(http, db, (p, n) => imports.SubjectsAsync(id, p, n), s => new(s.CreatedAt, s.Id)))
            .WithName("listSubjects");
        datasets.MapPost("/files/preflight", async (Guid id, Preflight input, Imports imports, HttpRequest req) =>
        {
            _ = req.Key();
            return Results.Ok(await imports.PreflightAsync(id, input));
        }).WithName("preflightDatasetFiles");
        datasets.MapPost("/objects:batch-register", async (Guid id, RegisterBatch input, Imports imports, HttpRequest req) =>
            Results.Json(await imports.RegisterAsync(id, input, req.Key()), statusCode: 201)).WithName("batchRegisterObjects");
        datasets.MapPost("/files", (Guid id, Imports imports, HttpContext ctx) => Upload(id, imports, ctx, false))
            .WithName("uploadFile");
        datasets.MapPost("/objects", (Guid id, Imports imports, HttpContext ctx) => Upload(id, imports, ctx, true))
            .WithName("uploadObject");
    }

    private static async Task<IResult> Upload(Guid id, Imports imports, HttpContext ctx, bool logical)
    {
        var request = ctx.Request;
        var key = request.Key();
        await imports.RequireUploadAsync(id);
        if (ctx.Features.Get<IHttpMaxRequestBodySizeFeature>() is { IsReadOnly: false } size)
            size.MaxRequestBodySize = MaxFile + 2 * MaxFields;
        if (!MediaTypeHeaderValue.TryParse(request.ContentType, out var media)
            || !media.MediaType.Equals("multipart/form-data", StringComparison.OrdinalIgnoreCase)) throw Errors.Invalid();
        var boundary = HeaderUtilities.RemoveQuotes(media.Boundary).Value;
        if (string.IsNullOrEmpty(boundary) || boundary.Length > 128) throw Errors.Invalid();
        var reader = new MultipartReader(boundary, request.Body) { BodyLengthLimit = MaxFile };
        var fields = new Dictionary<string, string>(StringComparer.Ordinal);
        var left = MaxFields;
        var ct = ctx.RequestAborted;
        await using var file = PrivateSpool.Create();
        var hasFile = false;
        while (await reader.ReadNextSectionAsync(ct) is { } part)
        {
            if (!ContentDispositionHeaderValue.TryParse(part.ContentDisposition, out var disposition)
                || !disposition.DispositionType.Equals("form-data", StringComparison.OrdinalIgnoreCase))
                throw Errors.Invalid();
            var name = HeaderUtilities.RemoveQuotes(disposition.Name).Value;
            if (name == "file")
            {
                if (hasFile) throw Errors.Invalid();
                hasFile = true;
                await part.Body.CopyToAsync(file, 65536, ct);
                if (file.Length is 0 or > MaxFile) throw Errors.Invalid();
                continue;
            }
            if (name == null || fields.ContainsKey(name) ||
                (logical ? name is not ("format" or "subject_id" or "object_type" or "stable_key" or "relative_path" or "role" or "metadata_snapshot")
                         : name is not ("format" or "semantic_metadata"))) throw Errors.Invalid();
            using var bytes = new MemoryStream();
            var chunk = new byte[8192];
            int n;
            while ((n = await part.Body.ReadAsync(chunk, ct)) > 0)
            {
                left -= n;
                if (left < 0) throw Errors.Invalid();
                bytes.Write(chunk, 0, n);
            }
            fields[name] = Encoding.UTF8.GetString(bytes.GetBuffer(), 0, (int)bytes.Length);
        }
        if (!hasFile) throw Errors.Invalid();
        string Get(string name) => fields.GetValueOrDefault(name) ?? throw Errors.Invalid();
        JsonElement? JsonField(string name) => fields.TryGetValue(name, out var value)
            ? CanonicalJson.Decode<JsonElement>(value) : null;
        ObjectDescriptor? descriptor = null;
        if (logical)
        {
            if (!Guid.TryParseExact(Get("subject_id"), "D", out var subject)) throw Errors.Invalid();
            descriptor = new(subject, Get("object_type"), Get("stable_key"), Get("relative_path"), Get("role"),
                JsonField("metadata_snapshot"));
        }
        var result = await imports.UploadAsync(id, file, fields.GetValueOrDefault("format"),
            JsonField("semantic_metadata"), descriptor, key);
        return Results.Json(result, statusCode: 201);
    }
}
