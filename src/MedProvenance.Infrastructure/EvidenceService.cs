using System.Net;
using System.Text.Json;
using Amazon.S3;
using MedProvenance.Application;
using MedProvenance.Application.Abstractions;
using MedProvenance.Domain;
using MedProvenance.Diagnostics;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record BundleJob(Guid Id, Guid DatasetId, Guid CommitId, string ExpectedManifestDigest,
    string Status, string? EvidenceBundleDigest, Guid? EvidenceVerificationId, string PollUrl, string? ErrorCode)
{
    public object View() => new
    {
        Id,
        DatasetId,
        CommitId,
        ExpectedManifestDigest,
        Status,
        EvidenceBundleDigest,
        EvidenceVerificationId,
        PollUrl,
        error = ErrorCode == null ? null : new { code = ErrorCode, message = "证据包构建失败。", request_id = Id }
    };
}
public sealed record EvidenceSource(Guid ObjectId, string Digest);
public sealed record VerifiedBundle(BundleDescriptor Descriptor, FileRow Source, ReplayResult Replay);
public sealed record VerifyInput(string ExpectedManifestDigest, string TrustBasis, string VerificationScope = "FULL",
    string? EvidenceBundleDigestExpected = null);
public sealed record VerifyJob(Guid VerificationId, Guid DatasetId, Guid CommitId, string PollUrl);

public sealed class EvidenceService(PlatformSession db, ContentStore store, History history, IObjectStoragePort objects)
{
    public Task<EvidenceSource?> FindAsync(Guid commit) => db.OneAsync<EvidenceSource>("""
        SELECT evidence_bundle_object_id AS object_id,evidence_bundle_digest AS digest
        FROM evidence_build_jobs WHERE commit_id=@commit AND status='COMPLETED'
        UNION ALL
        SELECT evidence_bundle_object_id,evidence_bundle_digest_actual FROM verification_records
        WHERE commit_id=@commit AND status='PASS' LIMIT 1
        """, new { commit });

    public async Task<BundleJob> JobAsync(Guid id)
    {
        var job = await db.OneAsync<BundleJob>("""
            SELECT id,dataset_id,commit_id,expected_manifest_digest,status,evidence_bundle_digest,
                evidence_verification_id,'/api/v1/evidence-jobs/'||id::text AS poll_url,error_code
            FROM evidence_build_jobs WHERE id=@id
            """, new { id }) ?? throw Errors.Hidden();
        await db.RequireDatasetAsync(job.DatasetId);
        return job;
    }

    public async Task<BundleJob> QueueAsync(CommitInfo detail)
    {
        var jobId = Guid.CreateVersion7();
        var id = await db.OneAsync<Guid?>("""
            INSERT INTO evidence_build_jobs(id,dataset_id,commit_id,expected_manifest_digest,
                requested_by_user_id,status,workflow_id,created_at,updated_at)
            VALUES (@jobId,@datasetId,@id,@manifestDigest,@actor,'PENDING',@workflow,now(),now())
            ON CONFLICT DO NOTHING RETURNING id
            """, new { jobId, detail.DatasetId, detail.Id, detail.ManifestDigest, actor = db.User.Id, workflow = $"evidence/{jobId:D}" });
        id ??= await db.RequiredAsync<Guid>("""
            SELECT id FROM evidence_build_jobs WHERE commit_id=@id AND expected_manifest_digest=@manifestDigest
            ORDER BY created_at DESC LIMIT 1
            """, new { detail.Id, detail.ManifestDigest });
        return await JobAsync(id.Value);
    }

    public async Task<Stream> OpenAsync(string digest)
    {
        var result = PrivateSpool.Create();
        try
        {
            var file = await store.ByDigestAsync(digest);
            if (file.ContentStatus == "PURGED") throw new FileNotFoundException();
            if (file.ContentStatus != "READY") throw new UnauthorizedAccessException();
            await objects.CopyAsync(file.Blob, result, db.Cancellation);
            result.Position = 0;
            return result;
        }
        catch (Exception e)
        {
            await result.DisposeAsync();
            switch (e)
            {
                case AmazonS3Exception { StatusCode: HttpStatusCode.NotFound }:
                case InvalidOperationException:
                    throw new FileNotFoundException();
                case AmazonS3Exception { StatusCode: HttpStatusCode.Forbidden }:
                    throw new UnauthorizedAccessException();
                case AmazonS3Exception:
                    throw new HttpRequestException("存储暂不可达。");
                default: throw;
            }
        }
    }

    public async Task<BundleDescriptor> DescriptorAsync(CommitInfo commit)
    {
        var nodes = await db.ManyAsync<EvidenceNode>("""
            WITH RECURSIVE path AS (
                SELECT commit_id,manifest_digest,changeset_digest,parent_commit_id,parent_manifest_digest,0 AS level
                FROM manifests WHERE dataset_id=@datasetId AND commit_id=@id
                UNION ALL
                SELECT m.commit_id,m.manifest_digest,m.changeset_digest,m.parent_commit_id,m.parent_manifest_digest,p.level+1
                FROM path p JOIN manifests m ON m.commit_id=p.parent_commit_id WHERE m.dataset_id=@datasetId
            )
            SELECT commit_id,manifest_digest,changeset_digest,parent_commit_id,parent_manifest_digest
            FROM path ORDER BY level DESC
            """, new { commit.DatasetId, commit.Id });
        return new("1.0", ProtocolConstants.CanonicalizationScheme, commit.DatasetId, commit.Id,
            commit.ManifestDigest, nodes.ToArray());
    }

    public async Task<VerifiedBundle> LoadAsync(CommitInfo commit, EvidenceSource? source)
    {
        BundleDescriptor descriptor;
        FileRow file;
        if (source == null)
        {
            descriptor = await DescriptorAsync(commit);
            var blob = await store.PutJsonAsync(descriptor);
            file = await db.TransactionAsync(() => store.RegisterAsync(blob, "application/json"));
        }
        else
        {
            file = await store.InternalFileAsync(source.ObjectId);
            await using var stream = await OpenAsync(source.Digest);
            if (await ContentStore.DigestAsync(stream, db.Cancellation) != source.Digest || file.Sha256 != source.Digest)
                throw new EvidenceException("EVIDENCE_MISMATCH", new(commit.Id, "BUNDLE", source.Digest, "MISMATCH", "证据包摘要不符。"));
            descriptor = await JsonSerializer.DeserializeAsync<BundleDescriptor>(stream, CanonicalJson.Options, db.Cancellation)
                ?? throw new InvalidDataException("无效证据包。");
        }
        var replay = await PlatformTrace.Track(Operation.EvidenceReplay, () => Evidence.ReplayAsync(descriptor, commit.DatasetId, commit.Id, commit.ManifestDigest,
            OpenAsync, db.Cancellation));
        if (replay.Snapshot.Root != commit.MerkleRoot)
            throw new EvidenceException("MERKLE_MISMATCH", new(commit.Id, "MANIFEST", commit.ManifestDigest, "MISMATCH", "版本根不符。"));
        return new(descriptor, file, replay);
    }

    public async Task BuildAsync(Guid id)
    {
        var owner = await db.RequiredAsync<Guid>("SELECT requested_by_user_id FROM evidence_build_jobs WHERE id=@id", new { id });
        await db.BindJobOwnerAsync(owner);
        try
        {
            var job = await JobAsync(id);
            if (job.Status is "COMPLETED" or "FAILED") return;
            await db.ExecuteAsync("""
                UPDATE evidence_build_jobs SET status='RUNNING',updated_at=now() WHERE id=@id AND status='PENDING'
                """, new { id });
            var detail = await history.ReadAsync(job.DatasetId, job.CommitId);
            if (detail.ManifestDigest != job.ExpectedManifestDigest) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            var bundle = await LoadAsync(detail, await FindAsync(detail.Id));
            await db.ExecuteAsync("""
                UPDATE evidence_build_jobs SET status='COMPLETED',evidence_bundle_object_id=@fileObjectId,
                    evidence_bundle_digest=@sha256,updated_at=now() WHERE id=@id AND status='RUNNING'
                """, new { id, bundle.Source.FileObjectId, bundle.Source.Sha256 });
        }
        catch (Exception e) when (e is EvidenceException or MedProvenanceException or FileNotFoundException
            or UnauthorizedAccessException or InvalidDataException)
        {
            await db.ExecuteAsync("""
                UPDATE evidence_build_jobs SET status='FAILED',error_code='EVIDENCE_UNAVAILABLE',updated_at=now()
                WHERE id=@id AND status IN ('PENDING','RUNNING')
                """, new { id });
        }
    }
}
