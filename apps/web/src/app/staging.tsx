"use client";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { operations } from "@/lib/api-schema";
import { api, pages, ServiceError, short, waitFor, type Commit, type Dataset, type Models, type Ref } from "@/lib/portal";
import { Button, Copy, Heading, Icon, Modal, Pairs, Status, Tag } from "./components";

const reviewType = "application/vnd.medprovenance.workspace-review+json";
const receiptType = "application/vnd.medprovenance.staging-receipt+json";
const pageSize = 50;
type Page = operations["listWorkspaceChanges"]["responses"][200]["content"][typeof reviewType];
type Receipt = operations["stageChanges"]["responses"][200]["content"][typeof receiptType];
type Actor = Page["items"][number]["actor_kind"];
type Bucket = Models["AnomalyBucket"];
type ReviewPreview = operations["previewStaging"]["responses"][200]["content"][typeof reviewType];
type RetainedPage = operations["getStagingIndex"]["responses"][200]["content"][typeof reviewType];
type Inspection = ReviewPreview & { w: Models["Workspace"] };
type Props = {
  dataset: Dataset;
  branches: Ref[];
  commits: Commit[];
  show: (message: string) => void;
  start?: string;
  refresh: () => void;
  onCommit: (id: string, ref: string) => void;
};
const issues: Record<Bucket["category"], string> = {
  QUARANTINED_FILE: "质检已隔离文件",
  PHI_RISK: "影像中存在身份信息风险",
  SPATIAL_GEOMETRY_DRIFT: "影像与标注的空间信息需要复核",
  CROSS_CASE_DUPLICATE_PIXEL: "不同病例引用了相同文件内容",
  SUBJECT_SPLIT_LEAKAGE: "训练、验证或测试划分存在重叠",
  ANNOTATION_TARGET_STALE: "标注目标已变更或缺失",
};

export function Staging(props: Props) {
  const { dataset, start } = props;
  const [workspace, setWorkspace] = useState(start ?? "");
  const [lookup, find] = useState("");
  const [opening, open] = useState(false);
  const records = useQuery({
    queryKey: ["workspaces", dataset.id],
    queryFn: ({ signal }) => pages<Models["Workspace"]>("/datasets/" + dataset.id + "/workspaces", signal),
  });
  const selected = workspace || records.data?.[0]?.id;
  const review = useQuery({
    queryKey: ["preview", dataset.id, selected],
    enabled: !!selected,
    queryFn: async ({ signal }): Promise<Inspection> => {
      const path = "/workspaces/" + selected;
      const w = await api<Models["Workspace"]>(path, { signal });
      if (w.dataset_id !== dataset.id) throw new Error("工作区不属于当前数据集。");
      const { preview, samples, retained_count } = await api<ReviewPreview>(path + "/staging/preview", { signal, accept: reviewType });
      if (preview.workspace_id !== w.id || preview.workspace_lock_version !== w.lock_version)
        throw new Error("工作区已变化，请刷新后复核。");
      return { w, preview, samples, retained_count };
    },
  });
  const data = review.data;
  const own = records.data?.some(x => x.id === selected) ?? false;
  const reload = () => { void records.refetch(); if (selected) void review.refetch(); };
  return <>
    <Heading title="暂存审阅" description={dataset.name + " · 工作区变更"}>
      <select className="workspace-select" aria-label="选择工作区" value={selected ?? ""} onChange={e => setWorkspace(e.target.value)}>
        {!records.data?.length && !selected && <option value="">无可编辑工作区</option>}
        {!own && selected && <option value={selected}>{short(selected)} · 共享工作区</option>}
        {records.data?.map(w => <option value={w.id} key={w.id}>
          {short(w.id)} · 修订 {w.lock_version}
        </option>)}
      </select>
      <Button icon="folder" onClick={() => open(true)}>打开工作区</Button>
      <Button icon="refresh" onClick={reload} disabled={review.isFetching}>刷新</Button>
    </Heading>
    {opening && <Modal title="打开共享工作区" close={() => open(false)} actions={<>
      <Button onClick={() => open(false)}>取消</Button>
      <Button className="primary" type="submit" form="open-workspace"
        disabled={!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(lookup.trim())}>打开</Button>
    </>}>
      <form id="open-workspace" onSubmit={e => {
        e.preventDefault();
        setWorkspace(lookup.trim().toLowerCase());
        open(false);
        find("");
      }}>
        <label className="field">工作区 ID<input required pattern="[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"
          placeholder="输入当前数据集的工作区 ID" value={lookup} onChange={e => find(e.target.value.trim())}/></label>
      </form>
    </Modal>}
    {records.error || review.error ? <Status error={records.error || review.error} again={reload}/> : !selected ?
      <Status>{records.isLoading ? "正在读取工作区…" : "暂无工作区。可从桌面工作台登记影像，或打开他人共享的工作区。"}</Status> :
      !data ? <Status>正在核对工作区修订和暂存摘要…</Status> :
      <Review key={[data.w.id, data.w.lock_version, data.preview.staging_digest].join("/")}
        {...props} {...data} own={own} reload={reload}/>}
  </>;
}

function Issue({ bucket, samples, locate }: {
  bucket: Bucket; samples: ReviewPreview["samples"]; locate: (id: string) => void;
}) {
  const [expanded, expand] = useState(true);
  const [more, showMore] = useState(false);
  const blocked = bucket.severity === "BLOCKING";
  const tone = blocked ? "red" : "amber";
  const ids = bucket.sample_object_ids;
  return <article className="panel anomaly">
    <button type="button" className="anomaly-head" aria-expanded={expanded} onClick={() => expand(!expanded)}>
      <span className={"anomaly-icon " + tone}><Icon name={blocked ? "shield-exclamation" : "alert-triangle"}/></span>
      <span className="anomaly-name">{issues[bucket.category]}<Tag tone={tone}>{bucket.severity}</Tag></span>
      <code>{bucket.category}</code><Icon name={expanded ? "chevron-down" : "chevron-right"}/>
    </button>
    {expanded && <div className="reasons">
      <p>共 <b>{bucket.count.toLocaleString()}</b> 个对象
        {bucket.count > ids.length && "，列出其中 " + ids.length + " 个样本"}</p>
      {ids.slice(0, more ? ids.length : 3).map(id => {
        const file = samples.find(row => row.object_id === id);
        return <div key={id} className="review-sample">
          <span><b title={file?.case_id}>{file ? short(file.case_id, 9, 5) : short(id)}</b>
            {file && " · " + file.relative_path}</span>
          <Button className="small" icon="file-search" title={id}
            aria-label={"定位对象 " + (file?.relative_path ?? id)} onClick={() => locate(id)}>定位</Button>
        </div>;
      })}
      {ids.length > 3 && <Button className="small quiet review-more" aria-expanded={more}
        onClick={() => showMore(!more)}>{more ? "收起样本" : "展开其余 " + (ids.length - 3) + " 个样本"}</Button>}
    </div>}
  </article>;
}

type Filter = { actor?: Actor; layer?: string; object?: string };
function Review({ dataset, branches, commits, w, preview, samples, retained_count: retainedCount, own, show, refresh, onCommit, reload }:
  Props & Inspection & { own: boolean; reload: () => void }) {
  const cache = useQueryClient();
  const [filter, setFilter] = useState<Filter>({});
  const [expanded, expand] = useState(false);
  const [cursors, setCursors] = useState<string[]>([]);
  const [checked, check] = useState<Set<string>>(new Set());
  const [whole, selectGroup] = useState(false);
  const [posting, dialog] = useState(false);
  const [message, describe] = useState("");
  const detail = useRef<HTMLButtonElement>(null);
  const pending = useRef<{digest: string; message: string; key: string} | null>(null);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  const path = "/workspaces/" + w.id;
  const { actor, layer, object } = filter;
  const cursor = cursors.at(-1);
  const canSubmit = own && w.status === "OPEN" && dataset.status === "ACTIVE";
  const canWrite = canSubmit && !w.restored_from_commit_id;
  const target = branches.find(r => r.id === w.target_ref_id)?.name;
  const base = commits.find(c => c.id === w.base_commit_id)?.label;
  const summary = preview.semantic_triage;
  const total = summary?.by_layer.reduce((n, item) => n + item.change_count, 0);
  const layers = summary?.by_layer.map(row => row.source_layer) ?? [];
  const anomalies = summary?.anomaly_buckets ?? [];
  const [showRetained, setShowRetained] = useState(true);
  const [retainedCursors, setRetainedCursors] = useState<string[]>([]);
  const retainedCursor = retainedCursors.at(-1);
  const retained = useQuery({
    queryKey: ["retained", dataset.id, w.id, w.lock_version, preview.staging_digest, retainedCursor ?? null],
    enabled: retainedCount > 0 && showRetained,
    gcTime: 0,
    queryFn: async ({ signal }) => {
      const query = new URLSearchParams({
        limit: String(pageSize), expected_workspace_lock_version: String(w.lock_version),
      });
      if (retainedCursor) query.set("cursor", retainedCursor);
      const result = await api<RetainedPage>(path + "/staging?" + query, { signal, accept: reviewType });
      if (result.workspace_id !== w.id || result.workspace_lock_version !== w.lock_version || !result.items.length)
        throw new Error("暂存修订已变化，请刷新后重新核对。");
      return result;
    },
  });
  const blocked = anomalies.filter(b => b.severity === "BLOCKING").length;
  const page = useQuery({
    queryKey: ["review-page", dataset.id, w.id, w.lock_version, filter, cursor ?? null],
    enabled: expanded,
    gcTime: 0,
    queryFn: async ({ signal }) => {
      const query = new URLSearchParams({
        limit: String(pageSize), expected_workspace_lock_version: String(w.lock_version),
      });
      if (cursor) query.set("cursor", cursor);
      if (actor) query.set("actor_kind", actor);
      if (layer) query.set("source_layer", layer);
      if (object) query.set("object_id", object);
      const value = await api<Page>(path + "/changes?" + query, { signal, accept: reviewType });
      if (value.workspace_id !== w.id || value.workspace_lock_version !== w.lock_version)
        throw new Error("当前页的工作区修订已经变化，请刷新后复核。");
      return value;
    },
  });
  const matched = page.data?.total_count ?? (!actor && !layer && !object ? total : undefined);
  const rows = page.data?.items ?? [];
  const selected = whole ? (matched ?? 0) : checked.size;
  const allSelected = selected > 0 && selected === matched;
  function clearSelection() { selectGroup(false); check(new Set()); }
  function choose(next: Filter) {
    clearSelection(); setCursors([]); setFilter(next);
  }
  function locate(id: string) {
    choose({ object: id });
    expand(true);
    detail.current?.focus();
    detail.current?.scrollIntoView({ block: "center" });
  }
  function toggle(id: string) {
    const next = whole ? new Set(rows.map(row => row.object_id)) : new Set(checked);
    if (next.has(id)) next.delete(id); else next.add(id);
    selectGroup(false);
    check(next);
  }
  function toggleGroup() {
    if (allSelected) return clearSelection();
    if (object) { check(new Set([object])); return; }
    check(new Set());
    selectGroup(true);
  }

  const commit = useMutation({
    mutationFn: async () => {
      if (!preview.valid || !canSubmit) throw new Error("工作区暂时不能提交。");
      const digest = preview.staging_digest;
      if (!pending.current || pending.current.digest !== digest || pending.current.message !== message)
        pending.current = { digest, message, key: crypto.randomUUID() };
      const controller = new AbortController();
      active.current = controller;
      const job = await api<Models["CommitRequest"]>(path + "/commit", {
        key: pending.current.key, signal: controller.signal,
        body: { expected_workspace_lock_version: w.lock_version, message },
      });
      const saved = await waitFor<Models["CommitRequest"]>(job.poll_url, ["PENDING","PREPARING","READY"], controller.signal);
      if (saved.status !== "COMMITTED" || !saved.commit_id) {
        pending.current = null;
        throw new Error("提交未完成 · " + (saved.error_code ?? saved.status));
      }
      return { id: saved.commit_id, ref: saved.target_ref_id };
    },
    onSuccess: async ({ id, ref }) => {
      show("新快照已生成。");
      await cache.invalidateQueries({ queryKey: ["refs"] });
      refresh(); onCommit(id, ref);
    },
  });

  const update = useMutation({
    mutationFn: async (action: "stage" | "undo" | "layer" | { unstage: string }) => {
      const single = typeof action === "object";
      if (!canWrite || (!single && action !== "layer" && !selected)) throw new Error("请先选择可更新的对象。");
      const route = path + (single || action === "undo" ? "/staging:unstage-batch" : "/staging");
      const group = actor || layer ? { actor_kind: actor, source_layer: layer } : { all_changes: true };
      const selectedIds = [...checked];
      // 单独取消冻结项始终使用对象 ID，不受净变更筛选和整组选中状态影响。
      const batches = single ? [{ object_ids: [action.unstage] }] : action === "layer" || whole
        ? [{ change_filter: group }]
        : Array.from({ length: Math.ceil(checked.size / 1000) }, (_, i) => ({
            object_ids: selectedIds.slice(i * 1000, i * 1000 + 1000),
          }));
      let version = w.lock_version;
      for (const batch of batches) {
        const result = await api<Receipt>(route, { accept: receiptType,
          body: { expected_workspace_lock_version: version, ...batch } });
        if (result.workspace_id !== w.id || result.workspace_lock_version !== version + 1)
          throw new Error("工作区已发生其他修改，请刷新核对实际暂存内容。");
        version = result.workspace_lock_version;
      }
    },
    onSuccess: () => { clearSelection(); show("工作区已更新。"); reload(); },
  });
  // 游标过期时工作区修订可能没有变化。回到第一页重新领取游标，保留当前筛选范围。
  function retryPage(frozen: boolean) {
    const query = frozen ? retained : page;
    reload();
    if ((frozen ? retainedCursor : cursor) && query.error instanceof ServiceError && query.error.status === 422) {
      if (frozen) setRetainedCursors([]);
      else setCursors([]);
    } else {
      void query.refetch();
    }
  }
  const disabled = update.isPending || commit.isPending || !!page.error || !!retained.error;
  const toggleOpen = () => expand(!expanded);

  return <>
    <section className="panel allocation">
      <div className="allocation-line">
        <strong>工作区汇总</strong>
        <span>全部变更 <b>{total?.toLocaleString() ?? "—"}</b></span>
        <span>已暂存 <b>{preview.selected_object_count.toLocaleString()}</b></span>
        <span>预计成员 <b>{preview.result_entry_count.toLocaleString()}</b></span>
        <span className="review-context">
          <Icon name="git-branch" size={16}/>目标 <code title={w.target_ref_id}>{target || short(w.target_ref_id)}</code>
          · 基准 {w.base_commit_id ? <code title={w.base_commit_id}>{base || short(w.base_commit_id)}</code> : "首次提交"}
          · 修订 {w.lock_version} <Copy value={w.id}/>
        </span>
      </div>
      <div className="review-triage">
        {summary ? <>
          <span>候选快照 · {summary.subject_count.toLocaleString()} 例</span>
          <Tag tone="green" icon="circle-check">自动通过 {summary.auto_clean_count.toLocaleString()} 份</Tag>
          <Tag tone={summary.review_required_count ? "amber" : "slate"} icon="file-search">
            待复核 {summary.review_required_count.toLocaleString()} 份</Tag>
        </> : <span>暂无候选快照质检汇总</span>}
        <small>筛选只影响下方明细和选择范围。</small>
      </div>
    </section>
    {retainedCount > 0 && <section className="panel retained" aria-label="仅在暂存区">
      <button type="button" className="retained-title" aria-expanded={showRetained} aria-controls="retained-items"
        onClick={() => setShowRetained(!showRetained)}>
        <Icon name={showRetained ? "chevron-down" : "chevron-right"}/>
        <strong>仅在暂存区</strong><Tag tone="amber">{retainedCount.toLocaleString()} 项</Tag>
      </button>
      <p>这些变更已在工作区撤销，仍会按暂存时的内容提交。下方筛选不影响这些修订。</p>
      <div id="retained-items" hidden={!showRetained}>
        {retained.error ? <Status error={retained.error} again={() => retryPage(true)}/> :
          !retained.data ? <Status>正在读取暂存修订…</Status> : <>
            <ul>{retained.data.items.map(item => <li key={item.object_id}>
              <div><strong>{item.relative_path}</strong>
                <small>{item.case_id} · 冻结修订 {item.source_change_revision}</small></div>
              {canWrite && <Button disabled={disabled} aria-label={"取消暂存 " + item.relative_path}
                onClick={() => update.mutate({ unstage: item.object_id })}>取消暂存</Button>}
            </li>)}</ul>
            {retainedCount > pageSize && <div className="page-row">
              <span aria-live="polite">第 {retainedCursors.length + 1} 页，共 {Math.ceil(retainedCount / pageSize)} 页</span>
              <Button disabled={!retainedCursors.length || disabled}
                onClick={() => setRetainedCursors(retainedCursors.slice(0, -1))}>上一页</Button>
              <Button disabled={!retained.data.next_cursor || disabled} onClick={() => {
                const next = retained.data?.next_cursor;
                if (next) setRetainedCursors([...retainedCursors, next]);
              }}>下一页</Button>
            </div>}
          </>}
      </div>
    </section>}
    <section className="panel filters review-filters">
      <div><b>变更来源</b>
        <div className="segments" role="group" aria-label="变更来源">
          {([undefined, "HUMAN", "QC_WORKER", "AI_AGENT"] as const).map(value =>
            <Button key={value ?? "all"} aria-pressed={actor === value}
              onClick={() => choose({ actor: value, layer })}>{value ?? "全部"}</Button>)}
        </div>
      </div>
      <div><b>逻辑层</b>
        {layers.length <= 4 && layers.every(value => value.length <= 18) ?
          <div className="segments" role="group" aria-label="逻辑层">
            <Button aria-pressed={!layer} onClick={() => choose({ actor })}>全部层</Button>
            {layers.map(value => <Button key={value} aria-pressed={layer === value}
              onClick={() => choose({ actor, layer: value })}>{value}</Button>)}
          </div> :
          <select aria-label="逻辑层" value={layer ?? ""} onChange={e => choose({ actor, layer: e.target.value || undefined })}>
            <option value="">全部层</option>
            {layers.map(value => <option key={value}>{value}</option>)}
          </select>}
        {canWrite && !!layer && !actor &&
          <Button disabled={disabled} onClick={() => update.mutate("layer")}>暂存整层</Button>}
      </div>
    </section>
    {preview.conflicts.map(issue => <div className="notice red" key={issue.code}><Icon name="alert-circle"/>
      <div><strong>{issue.code}</strong><p>{issue.message}</p></div></div>)}
    {!!anomalies.length && <>
      <Heading small title="异常分组">
        {!!blocked && <Tag tone="red">{blocked} 项阻断</Tag>}
        {anomalies.length > blocked && <Tag tone="amber">{anomalies.length - blocked} 项警告</Tag>}
      </Heading>
      <div className="issue-stack">{anomalies.map(bucket =>
        <Issue key={bucket.category + bucket.severity} bucket={bucket} samples={samples} locate={locate}/>)}</div>
    </>}

    {object && <div className="notice teal">
      <Icon name="file-search"/><span>正在定位异常对象 <Copy value={object}/></span>
      <Button onClick={() => choose({})}>返回全部变更</Button>
    </div>}
    <section className={"panel review-changes" + (summary?.review_required_count === 0 && !blocked ? " clean" : "")}>
      <div className="clean-top">
        <button type="button" ref={detail} aria-label={expanded ? "折叠明细" : "展开明细"}
          aria-expanded={expanded} aria-controls="review-table" onClick={toggleOpen}>
          <Icon name={expanded ? "chevron-down" : "chevron-right"}/>
          {summary?.review_required_count === 0 && !blocked && <Icon name="circle-check-filled"/>}
          <strong>{object ? "对象定位" : "变更明细"}</strong>
          <span>{matched !== undefined ? matched.toLocaleString() + " 份" : "按筛选条件查看"}</span>
          <small>{expanded ? "折叠明细" : "展开明细"}</small>
        </button>
        {canWrite && <div className="actions">
          {expanded && (page.data?.total_count ?? 0) > pageSize && !whole &&
            <Button disabled={disabled} onClick={() => check(new Set([...checked, ...rows.map(row => row.object_id)]))}>
              选择本页</Button>}
          <Button icon="checks" aria-pressed={allSelected} disabled={disabled || matched === 0}
            onClick={() => {
              if (matched === undefined) { expand(true); return; }
              toggleGroup();
            }}>{allSelected ? "取消选择" : matched === undefined ? "查看本组" : "选择本组"}</Button>
        </div>}
      </div>
      <div id="review-table" hidden={!expanded} className="stage-rows">
        {expanded && (page.error ? <Status error={page.error} again={() => retryPage(false)}/> :
          !page.data ? <Status>正在读取当前页…</Status> :
          !rows.length ? <Status>{object ? "该对象不在当前净变更中，可能来自基础版本。" : "当前筛选没有变更。"}</Status> : <>
          {whole && page.data.total_count > pageSize && <p className="review-hint">
            已选中符合条件的全部 {selected.toLocaleString()} 份变更。如需逐项勾选，请先取消整组选择。
          </p>}
          <div key={cursor ?? "first"} className="table-scroll bounded" tabIndex={0} role="region" aria-label="变更明细表">
            <table><thead><tr><th>病例与对象</th><th>变化</th><th>来源层</th><th>状态</th></tr></thead>
              <tbody>{rows.map(item => <tr key={item.id} className={whole || checked.has(item.object_id) ? "chosen" : ""}>
                <td><label className="row"><input type="checkbox"
                  disabled={!canWrite || disabled || (whole && page.data.total_count > pageSize)}
                  checked={whole || checked.has(item.object_id)} onChange={() => toggle(item.object_id)}/>
                  <span><small>{item.case_id}</small>{item.relative_path}</span>
                </label></td>
                <td><Tag tone={item.change_type === "DELETED" ? "red" : "teal"}>{item.change_type}</Tag></td>
                <td><span>{item.source_layer}</span><small>{item.actor_kind}</small></td>
                <td>{item.staged_change_revision === null ? <Tag icon="clock">未暂存</Tag> :
                  item.staged_change_revision === item.change_revision ? <Tag tone="green" icon="check">已暂存</Tag> :
                  <Tag tone="amber" icon="refresh-alert">暂存后已修改</Tag>}</td>
              </tr>)}</tbody>
            </table>
          </div>
          {page.data.total_count > pageSize && <div className="page-row">
            <span aria-live="polite">第 {cursors.length + 1} 页，共 {Math.ceil(page.data.total_count / pageSize)} 页</span>
            <Button disabled={!cursors.length} icon="chevron-left" onClick={() => setCursors(cursors.slice(0, -1))}>上一页</Button>
            <Button disabled={!page.data.next_cursor} onClick={() => {
              const next = page.data?.next_cursor;
              if (next) setCursors([...cursors, next]);
            }}>下一页<Icon name="chevron-right"/></Button>
          </div>}
        </>)}
      </div>
    </section>
    <div className="panel controls review-actions">
      <Tag tone={preview.valid ? "green" : "red"} icon={preview.valid ? "circle-check" : "ban"}>{preview.valid ? "预览通过" : "暂不可提交"}</Tag>
      <span className="review-digest">暂存摘要 <Copy value={preview.staging_digest}/></span>
      {canWrite ? <div className="actions">
        {selected > 0 && !allSelected && <Button onClick={clearSelection}>清空选择</Button>}
        <Button disabled={!selected || disabled} onClick={() => update.mutate("undo")}>取消暂存</Button>
        <Button icon="check" disabled={!selected || disabled}
          onClick={() => update.mutate("stage")}>暂存所选 ({selected})</Button>
      </div> : !canSubmit && <Tag>只读审阅</Tag>}
      {canSubmit && <Button className="primary" icon="git-commit" disabled={!preview.valid || disabled}
        onClick={() => { commit.reset(); dialog(true); }}>提交暂存内容</Button>}
    </div>
    <p className="review-hint"><Icon name="shield-check" size={16}/>
      提交只包含已暂存的修订。通过预览不代表影像已完成深度质检。</p>
    {posting && <Modal title="复核新版本" close={() => { if (!commit.isPending) dialog(false); }} actions={<>
      <Button disabled={commit.isPending} onClick={() => dialog(false)}>返回</Button>
      <Button className="primary" disabled={commit.isPending || !message.trim()} onClick={() => commit.mutate()}>
        {commit.isPending ? "提交中…" : "确认提交"}</Button></>}>
      <Pairs rows={[["目标分支", <span key="ref">{target} <Copy value={w.target_ref_id}/></span>],
        ["工作区基准", w.base_commit_id ? <span key="base">{base} <Copy value={w.base_commit_id}/></span> : "首次提交"],
        ["冻结修订", w.lock_version],
        ["已暂存对象", preview.selected_object_count], ["删除对象", preview.deleted], ["新版本成员", preview.result_entry_count]]}/>
      {retainedCount > 0 && <div className="notice amber">
        <Icon name="alert-triangle"/>本次将提交 {retainedCount.toLocaleString()} 项已在工作区撤销的暂存修订。
      </div>}
      {!!summary?.review_required_count && <div className="notice amber">
        <Icon name="file-search"/>候选快照有 {summary.review_required_count.toLocaleString()} 份对象待复核。
      </div>}
      {selected > 0 && <Status>本地勾选不会自动暂存，请核对已暂存对象数。</Status>}
      <label className="field">提交说明<textarea value={message} readOnly={commit.isPending}
        onChange={e => describe(e.target.value)}/></label>
      {commit.error && <Status error={commit.error} again={refresh}/>}
    </Modal>}
    {update.error && <Status error={update.error} again={reload}/>}
  </>;
}
