"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { api, type Models, type Scope } from "@/lib/portal";
import { checkProof } from "@/lib/proofs";
import { Button, Copy, Icon, Status } from "./components";

type FileIssue = {
  object_id: string;
  issue_code: string;
  expected_sha256: string;
  actual_sha256: string | null;
};

type Report = {
  verification_id: string;
  status: string;
  manifest: string | null;
  files: FileIssue[];
};

export type ProofTarget = { caseId: string; objectId: string; path: string };

export async function readReport(result: Models["VerificationRecord"], scope: Scope, signal: AbortSignal) {
  if (!result.report_download_url || result.commit_id !== scope.commit.id ||
      result.manifest_digest_expected !== scope.commit.manifest_digest) {
    throw new Error("报告与当前版本不一致。");
  }
  const report = await api<Report>(result.report_download_url, {signal});
  if (report.verification_id !== result.id || report.status !== result.status ||
      report.manifest !== result.manifest_digest_actual || !Array.isArray(report.files)) {
    throw new Error("报告与核验记录不一致，请重新获取。");
  }
  const hash = /^[a-f0-9]{64}$/;
  if ((result.status === "FILE_MISMATCH" && !report.files.length) ||
      report.files.some(row => !row || typeof row.object_id !== "string" ||
        typeof row.issue_code !== "string" || !hash.test(row.expected_sha256) ||
        (row.actual_sha256 === null ? row.issue_code === "FILE_MISMATCH" : !hash.test(row.actual_sha256)))) {
    throw new Error("报告缺少有效的文件差异记录。");
  }
  return report;
}

async function locate(scope: Scope, issue: FileIssue) {
  const {commit, prefix} = scope;
  const search = new URLSearchParams({
    object_id: issue.object_id, expected_manifest_digest: commit.manifest_digest,
  });
  const bundle = await api<Models["MerkleProofBundle"]>(prefix+"/proofs/merkle?"+search);
  const proof = bundle.proofs[0];
  if (!proof || bundle.proofs.length !== 1 || bundle.commit_id !== commit.id ||
      bundle.manifest_digest !== commit.manifest_digest || proof.object_id !== issue.object_id ||
      proof.entry.sha256 !== issue.expected_sha256) {
    throw new Error("文件差异和固定版本的证明不匹配。");
  }
  await checkProof(proof, scope.release?.status === "RELEASED" ? scope.release.merkle_root : commit.merkle_root);
  return {caseId: proof.case_id, objectId: proof.object_id, path: proof.entry.relative_path};
}

export function FileDifferences({rows, scope, select}: {
  rows: FileIssue[];
  scope: Scope;
  select: (target: ProofTarget) => void;
}) {
  const [index, setIndex] = useState(0);
  const issue = rows[index];
  const lookup = useMutation({mutationFn: (row: FileIssue) => locate(scope, row), onSuccess: select});
  function move(by: number) {
    lookup.reset();
    setIndex(index+by);
  }
  const changed = issue.issue_code === "FILE_MISMATCH";
  return <section className="panel mismatch" aria-label="文件差异">
    <div className="mismatch-head">
      <div role="status">
        <Icon name="alert-circle" size={22}/>
        <strong>{changed ? "文件内容不一致" : "文件读取未完成"}</strong>
        <span>{issue.issue_code}</span>
      </div>
      {rows.length > 1 && <div>
        <Button icon="chevron-left" className="small" disabled={!index || lookup.isPending}
          aria-label="上一项差异" onClick={()=>move(-1)}/>
        <span>{index+1} / {rows.length}</span>
        <Button icon="chevron-right" className="small" disabled={index+1===rows.length || lookup.isPending}
          aria-label="下一项差异" onClick={()=>move(1)}/>
      </div>}
      <Button icon="target" className="small" disabled={lookup.isPending} onClick={()=>lookup.mutate(issue)}>
        {lookup.isPending ? "正在定位…" : "定位到抽检图"}
      </Button>
    </div>
    <div className="bad-path">
      {lookup.data && <code>{lookup.data.path} · </code>}对象 <Copy value={issue.object_id}/>
    </div>
    <div className="byte-pair">
      <span>冻结 SHA-256　<Copy value={issue.expected_sha256}/></span>
      <span>实测 SHA-256　{issue.actual_sha256 ? <Copy value={issue.actual_sha256}/> : "未取得原文"}</span>
    </div>
    {lookup.error && <Status error={lookup.error}/>}
  </section>;
}
