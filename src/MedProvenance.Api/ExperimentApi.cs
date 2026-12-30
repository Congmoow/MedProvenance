using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Infrastructure;

namespace MedProvenance.Api;

internal static class ExperimentApi
{
    public static void MapExperiments(this RouteGroupBuilder api)
    {
        api.MapGet("/experiments", (Experiments service, PlatformSession db, HttpContext ctx) =>
            HttpContract.PageAsync<Experiment>(ctx, db, service.ListAsync, x => new(x.CreatedAt, x.Id)))
            .WithName("listExperiments");
        api.MapPost("/experiments", async (NewExperiment input, Experiments service, HttpRequest request) =>
            Results.Json(await service.CreateAsync(input, request.Key()), statusCode: 201)).WithName("createExperiment");
        api.MapGet("/experiments/{experiment:guid}", (Guid experiment, Experiments service) =>
            service.DetailAsync(experiment)).WithName("getExperiment");
        api.MapPost("/experiments/{experiment:guid}/inputs", async (Guid experiment, InputRequest input, Experiments service,
            HttpRequest request) =>
        {
            var result = await service.RegisterAsync(experiment, input, request.Key());
            if (result.Job != null) return Results.Json(result.Job.View(), statusCode: 202);
            if (result.Failure == "INCOMPLETE") throw new MedProvenanceException(ErrorCodes.EvidenceUnavailable, 503,
                "本次无法取得完整证据，请检查核验报告。");
            if (result.Input == null) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            return Results.Json(result.Input, statusCode: 201);
        }).WithName("registerExperimentInput");
        api.MapPost("/experiments/{experiment:guid}/runs", async (Guid experiment, RunRequest input,
            Experiments service, HttpRequest request) =>
            Results.Json(await service.StartAsync(experiment, input, request.Key()), statusCode: 201))
            .WithName("createExperimentRun");
        api.MapPost("/experiments/{experiment:guid}/runs/{run:guid}/result", (Guid experiment, Guid run,
            RunResult input, Experiments service, HttpRequest request) => service.RecordAsync(experiment, run, input, request.Key()))
            .WithName("recordRunResult");
        api.MapPost("/experiments/{experiment:guid}/runs/{run:guid}/artifacts", async (Guid experiment, Guid run,
            ArtifactRequest input, Experiments service, HttpRequest request) =>
            Results.Json(await service.ArtifactAsync(experiment, run, input, request.Key()), statusCode: 201))
            .WithName("registerArtifact");
    }
}
