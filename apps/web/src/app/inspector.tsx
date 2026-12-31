"use client";
import Image from "next/image";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, pages, short, type Models, type Scope, type Commit } from "@/lib/portal";
import { Button, Copy, Heading, Icon, Status, Tag } from "./components";

type Viewer=Models["ViewerSource"];
type Entry=Models["ManifestEntry"];
type Mode="slice"|"volume"|"ohif";

function Volume({viewer,entry}:{viewer:Viewer;entry:Entry}) {
  const ref=useRef<HTMLCanvasElement>(null);
  const [problem,set]=useState(false);
  useEffect(()=>{
    let disposed=false;
    let cleanup:(()=>void)|undefined;
    const open=async()=>{
      const {Niivue}=await import("@niivue/niivue");
      if(disposed||!ref.current)return;
      const nv=new Niivue({show3Dcrosshair:true,backColor:[0,0,0,1]});
      cleanup=()=>nv.cleanup();
      await nv.attachToCanvas(ref.current);
      if(disposed)return;
      await nv.loadVolumes([{url:new URL(viewer.content_url,location.origin).href,
        name:entry.relative_path.split("/").pop()||"image.nii"}]);
      if(!disposed)nv.setSliceType(4);
    };
    open().catch(()=>{if(!disposed)set(true);});
    return ()=>{disposed=true;cleanup?.();};
  },[viewer.content_url,entry.relative_path]);
  return problem?<div className="screen-note">无法载入三维视图，请检查 WebGL 和临时授权。</div>:
    <canvas ref={ref} aria-label="NiiVue 三维体数据"/>;
}

const renewBeforeMs = 5000;

function retainViewerLinks(previous: Viewer | undefined, current: Viewer): Viewer {
  // 质检轮询仍检查访问权。相同对象的有效链接保持不变，防止重置切面、相机和缩放。
  if (!previous || previous.commit_id !== current.commit_id ||
      previous.object_id !== current.object_id || previous.sha256 !== current.sha256 ||
      previous.rendering !== current.rendering || previous.format !== current.format ||
      !!previous.dicom_json_url !== !!current.dicom_json_url ||
      !!previous.thumbnail_url !== !!current.thumbnail_url) return current;
  const until = Date.parse(previous.expires_at);
  if (!(until > Date.now() + renewBeforeMs && until <= Date.parse(current.expires_at))) return current;
  return {
    ...current,
    content_url: previous.content_url,
    dicom_json_url: previous.dicom_json_url,
    thumbnail_url: previous.thumbnail_url,
    expires_at: previous.expires_at,
  };
}

function useViewer(commit: Commit | undefined, entry?: Entry) {
  return useQuery<Viewer>({
    queryKey: ["viewer", commit?.dataset_id, commit?.id, entry?.object_id, entry?.sha256],
    enabled: !!commit && !!entry,
    gcTime: 0,
    staleTime: 120000,
    refetchInterval: query => {
      const image = query.state.data;
      if (!image || query.state.error) return false;
      const renew = Math.max(1000, Date.parse(image.expires_at) - Date.now() - renewBeforeMs);
      return Math.min(image.qc_status === "PENDING" ? 3500 : 60000, renew);
    },
    queryFn: async ({ signal, client, queryKey }) => {
      if (!commit || !entry) throw new Error("请先选择固定版本中的对象。");
      const current = await api<Viewer>(
        "/datasets/" + commit.dataset_id + "/commits/" + commit.id + "/objects/" + entry.object_id + "/viewer",
        { signal },
      );
      if (current.commit_id !== commit.id || current.object_id !== entry.object_id ||
          current.sha256 !== entry.sha256 || current.qc_status === "QUARANTINED" ||
          !(Date.parse(current.expires_at) > Date.now())) {
        throw new Error("当前影像与授权快照不符或已不可用，请重新核对。");
      }
      const previous = client.getQueryState<Viewer>(queryKey);
      return retainViewerLinks(previous?.error ? undefined : previous?.data, current);
    },
  });
}

function Film({commit,entry,base=false,mode,scale,frame,windowing,overlay,loading,failed}:{
  commit:Commit;entry?:Entry;base?:boolean;mode:Mode;scale:number;frame:number;windowing:string;overlay?:Viewer;
  loading:boolean;failed:boolean;
}) {
  const viewer=useViewer(commit,entry);
  const img=viewer.data;
  const side=base?"left":"right";
  const token=img?.dicom_json_url?.split("/").pop();
  const src=img?.thumbnail_url?img.thumbnail_url+"?frame="+Math.min(frame,Math.max(0,(img.frame_count??1)-1))+windowing:"";
  const mask=overlay?.overlay_alignment==="MATCH"&&overlay.annotation_targets?.length===1&&
    overlay.annotation_targets[0].object_id===entry?.object_id&&overlay.annotation_targets[0].file_sha256===entry?.sha256&&
    overlay.frame_count===img?.frame_count&&overlay.thumbnail_url?overlay.thumbnail_url+"?frame="+frame:null;
  return <section>
    <div className="film-head"><span className={"film-version "+side}>{commit.label}</span><b>{base?"基准版本":"固定快照"}</b>
      <Copy value={commit.id} compact/><span className="film-author">{commit.creator_display_name||short(commit.created_by)}</span></div>
    <div className="screen">
      {failed?<div className="screen-note">无法读取病例分片</div>:loading?<div className="screen-note">正在读取病例分片…</div>:
        !entry?<div className="screen-note">该版本不含此对象</div>:viewer.error?<div className="screen-note">
        <Status error={viewer.error} again={()=>void viewer.refetch()}/></div>:!img?<div className="screen-note">授权读取中…</div>:
        img.report_outline?<pre className="report-outline">{img.report_outline}</pre>:
        mode==="volume"&&img.format==="NIfTI"?<Volume key={img.content_url} viewer={img} entry={entry}/>:
        mode==="ohif"&&token?<iframe className="ohif" title={commit.label+" OHIF"} src={"/viewer/dicomjson?url="+encodeURIComponent(location.origin+"/ohif-study/"+token)}/>:
        !src?<div className="screen-note">无可显示的像素帧</div>:<>
          <div className="image-plane" style={{transform:"scale("+scale+")"}}>
            <Image unoptimized alt={entry.relative_path} src={src} fill/>
            {mask&&<Image unoptimized alt="已核对的分割掩码" className="overlay-mask" src={mask} fill/>}
          </div>
          <span className="film-tl">{short(entry.case_id,12,5)}<br/>{img.modality||img.format}</span>
          <span className="film-tr">{img.frame_count??1} 帧<br/>{scale*100}%</span>
          <span className="film-bl">{short(img.sha256)}</span>
        </>}
    </div>
  </section>;
}

function useCase(s:Scope,commit:Commit|undefined,id?:string){
  const shard=useQuery({queryKey:["shard",commit?.id,id],enabled:!!id&&!!commit,
    queryFn:({signal})=>api<Models["CaseShardPage"]>("/datasets/"+s.dataset.id+"/commits/"+commit!.id+
      "/shards?include_download_urls=true&case_id="+encodeURIComponent(id!)+"&expected_manifest_digest="+commit!.manifest_digest,{signal})});
  const url=shard.data?.items[0]?.download_url;
  const detail=useQuery({queryKey:["case",commit?.manifest_digest,id],enabled:!!url,
    queryFn:({signal})=>api<{entries:Entry[]}>(url!,{signal})});
  return {entries:detail.data?.entries??[],error:shard.error||detail.error,
    pending:shard.isLoading||!!url&&detail.isPending};
}

export function Inspector({scope:s}:{scope:Scope}) {
  const [against,compare]=useState(s.commit.parent_commit_id??s.commits.find(c=>c.id!==s.commit.id)?.id??"");
  const [caseId,selectCase]=useState("");
  const [file,choose]=useState("");
  const [frame,slide]=useState(0);
  const [zoom,setZoom]=useState(1);
  const [preset,windowing]=useState("");
  const [mode,change]=useState<Mode>("slice");
  const [solo,focus]=useState(false);
  const [mask,toggle]=useState("");
  const [cursors,flip]=useState<string[]>([]);
  const cursor=cursors.at(-1);
  const base=s.commits.find(c=>c.id===against);
  const cases=useQuery({queryKey:["all-cases",s.commit.id],queryFn:({signal})=>pages<Models["CaseShardRef"]>(
      s.prefix+"/shards?expected_manifest_digest="+s.commit.manifest_digest,signal)});
  const selected=caseId||cases.data?.[0]?.case_id;
  const fixed=useCase(s,s.commit,selected);
  const old=useCase(s,base,selected);
  const entry=file?fixed.entries.find(e=>e.object_id===file):fixed.entries.find(e=>e.role==="image")??fixed.entries[0];
  const image=useViewer(s.commit,entry);
  const overlay=useViewer(s.commit,fixed.entries.find(e=>e.object_id===mask));
  const selectedId=file||entry?.object_id;
  const baseline=old.entries.find(e=>e.object_id===selectedId);
  const rows=useQuery({queryKey:["diff",s.commit.id,against,cursor],enabled:!!against,
    queryFn:({signal})=>api<Models["CommitDiff"]>(s.prefix+"/diff?limit=200&against="+against+
      (cursor?"&cursor="+encodeURIComponent(cursor):""),{signal})});
  const changes=rows.data?.items.filter(x=>x.change_type!=="UNCHANGED")??[];
  const delta=changes.find(x=>x.object_id===selectedId);
  const before=delta?.before_state?.metadata_snapshot.semantic??{};
  const after=delta?.after_state?.metadata_snapshot.semantic??{};
  const tags=Array.from(new Set([...Object.keys(before),...Object.keys(after)])).filter(k=>JSON.stringify(before[k])!==JSON.stringify(after[k]));
  const frames=image.data?.frame_count||1;
  const images=fixed.entries.filter(x=>x.role==="image");
  const byFile=frames===1&&entry?.role==="image"&&images.length>1;
  const index=byFile?images.findIndex(i=>i.object_id===entry?.object_id):frame;
  const length=byFile?images.length:frames;
  function selectFrame(value:number) {
    const bounded=Math.min(Math.max(0,value),length-1);
    if(byFile)choose(images[bounded].object_id);else slide(bounded);
  }
  function load(id:string) {choose(id);slide(0);change("slice");toggle("");}
  return <>
    <div className="viewer-heading">
      <div className="row"><h1>影像对比</h1>
        <select aria-label="选择病例" value={selected||""} onChange={e=>{selectCase(e.target.value);load("");}}>
          {cases.data?.map(c=><option value={c.case_id} key={c.case_id}>{short(c.case_id,12,5)}</option>)}</select>
        <span className="restriction"><Icon name="lock" size={15}/> 受限代理访问</span>
      </div><span className="research">研究级浏览 · 非临床诊断</span>
    </div>
    {cases.error||old.error||fixed.error?<Status error={cases.error||old.error||fixed.error} again={s.refresh}/>:null}
    <section className={"instrument "+(mode==="slice"?"":"full-mode")}>
      <div className="tools">
        <div className="segments" role="group" aria-label="影像显示方式">
          <Button icon="photo" aria-pressed={mode==="slice"} onClick={()=>change("slice")}>切片</Button>
          {image.data?.dicom_json_url&&<Button icon="scan" aria-pressed={mode==="ohif"} onClick={()=>change("ohif")}>
            {image.data.rendering==="DICOM_VOLUME"?"OHIF MPR":"OHIF 2D"}</Button>}
          {image.data?.format==="NIfTI"&&<Button icon="cube" aria-pressed={mode==="volume"} onClick={()=>change("volume")}>NiiVue 3D</Button>}
        </div>
        {mode==="slice"&&<select aria-label="窗宽窗位" value={preset} onChange={e=>windowing(e.target.value)}>
          <option value="">自动调窗</option><option value="&width=400&center=40">软组织 400 / 40</option>
          <option value="&width=1500&center=-600">肺窗 1500 / -600</option>
          <option value="&width=2000&center=500">骨窗 2000 / 500</option></select>}
        {mode==="slice"&&fixed.entries.some(e=>e.role==="annotation")&&<select aria-label="选择标注叠加" value={mask} onChange={e=>toggle(e.target.value)}>
          <option value="">关闭掩码</option>{fixed.entries.filter(e=>e.role==="annotation").map(e=>
            <option value={e.object_id} key={e.object_id}>{e.relative_path}</option>)}</select>}
        <div className="view-actions">
          {mode==="slice"&&<div className="tool-box">
            <Button className="quiet icon-btn" icon="zoom-out" aria-label="缩小" disabled={zoom<=.5} onClick={()=>setZoom(Math.max(.5,zoom-.25))}/>
            <code>{zoom*100}%</code><Button className="quiet icon-btn" icon="zoom-in" aria-label="放大" disabled={zoom>=4} onClick={()=>setZoom(Math.min(4,zoom+.25))}/>
          </div>}
          {mode==="slice"&&<Button className="quiet icon-btn" icon="restore" aria-label="重置缩放和调窗"
            title="重置缩放和调窗" disabled={zoom===1&&!preset} onClick={()=>{setZoom(1);windowing("");}}/>}
          {base&&<Button icon={solo?"arrows-diff":"scan"} aria-pressed={solo} onClick={()=>focus(!solo)}>{solo?"双版对比":"仅看快照"}</Button>}
        </div>
      </div>
      <div className={"screens"+(!base||solo?" solo":"")}>
        {base&&!solo&&<Film commit={base} entry={baseline} base mode={mode} scale={zoom} frame={frame} windowing={preset}
          loading={cases.isPending||fixed.pending||old.pending} failed={!!(cases.error||old.error||fixed.error)}/>}
        <Film commit={s.commit} entry={entry} mode={mode} scale={zoom} frame={frame} windowing={preset} overlay={overlay.error?undefined:overlay.data}
          loading={cases.isPending||fixed.pending} failed={!!(cases.error||fixed.error)}/>
      </div>
      {mode==="slice"&&<div className="scrubber">
        <span className="sync"><Icon name="link" size={15}/>{byFile?"对象序列":"同步帧"}</span>
        <Button icon="chevron-left" aria-label={byFile?"上一个对象":"上一帧"} disabled={index<=0} className="quiet icon-btn" onClick={()=>selectFrame(index-1)}/>
        <input type="range" aria-label="滑动切片" disabled={length<=1} aria-valuetext={"第 "+(index+1)+" / "+length+(byFile?" 份":" 帧")} min="0" max={length-1} value={index} onChange={e=>selectFrame(Number(e.target.value))}
          style={{"--progress":(100*index/Math.max(1,length-1))+"%"} as CSSProperties}/>
        <Button icon="chevron-right" aria-label={byFile?"下一个对象":"下一帧"} disabled={index>=length-1} className="quiet icon-btn" onClick={()=>selectFrame(index+1)}/>
        <code>{byFile&&<span className="mobile-only">对象　</span>}{index+1} / {length}</code>
      </div>}
    </section>
    <div className="film-info">
      <select aria-label="选择对象" value={entry?.object_id||""} onChange={e=>load(e.target.value)}>
        {!entry&&<option value="">{file?"该对象仅存在于基准版本":"暂无影像"}</option>}
        {fixed.entries.map(e=><option key={e.object_id} value={e.object_id}>{e.relative_path}</option>)}</select>
      {entry&&<div className="row"><span>SHA-256</span><Copy value={entry.sha256}/></div>}
    </div>
    {image.data?.qc_status==="REVIEW"&&<Status>此对象的深度质检提示需要复核。请检查配准和来源。</Status>}
    {mask&&mode==="slice"&&(overlay.error?<Status error={overlay.error}/>:
      !overlay.data||overlay.data.qc_status==="PENDING"?<Status>正在核对标注和空间配准，暂不叠加。</Status>:
      (overlay.data.overlay_alignment!=="MATCH"||overlay.data.frame_count!==image.data?.frame_count||
      overlay.data.annotation_targets?.length!==1||overlay.data.annotation_targets[0].object_id!==entry?.object_id||
      overlay.data.annotation_targets[0].file_sha256!==entry?.sha256)?
      <Status>未确认唯一目标或空间配准存在疑问，暂不叠加。可单独查看标注对象。</Status>:
      <Tag tone="teal" icon="checks">目标与空间配准已核对</Tag>)}
    <div className="comparison-head"><h2>版本差异</h2>
      <select value={against} aria-label="选择基准版本" onChange={e=>{compare(e.target.value);flip([]);load("");}}>
        <option value="">无基准</option>{s.commits.filter(c=>c.id!==s.commit.id).map(c=>
          <option key={c.id} value={c.id}>{c.label} · 基准版本</option>)}</select>
      <Icon name="arrow-right"/><strong>固定快照 · {s.commit.label}</strong>
    </div>
    {rows.error?<Status error={rows.error} again={()=>void rows.refetch()}/>:
      rows.isLoading?<Status>正在读取版本差异…</Status>:
      <div className="diff-grid">
      <section className="panel"><Heading small title="字节级对象变更">
        {base&&<Tag>{cursor||rows.data?.has_more?"第 "+(cursors.length+1)+" 页 · ":""}{changes.length} 个对象</Tag>}
        {(cursor||rows.data?.has_more)&&<>
          <Button disabled={!cursor} onClick={()=>flip(cursors.slice(0,-1))}>上一页</Button>
          <Button disabled={!rows.data?.next_cursor} onClick={()=>flip([...cursors,rows.data!.next_cursor!])}>下一页</Button>
        </>}</Heading>
        <div className="table-scroll bounded"><table><thead><tr><th>类型</th><th>对象</th></tr></thead><tbody>
          {changes.map(x=><tr key={x.object_id} className={x.object_id===selectedId?"chosen":""}><td><Tag tone={x.change_type==="DELETED"?"red":"amber"}>{x.change_type}</Tag></td>
            <td><button className="link" aria-current={x.object_id===selectedId?true:undefined} onClick={()=>{selectCase((x.after_state||x.before_state)!.case_id);load(x.object_id);}}>
              {(x.after_state||x.before_state)?.relative_path}<Icon name="chevron-right" size={15}/></button></td></tr>)}
        </tbody></table>{!changes.length&&<p className="pad">{base?"本页没有对象差异。":"请选择对照快照。"}</p>}</div>
      </section>
      <section className="panel"><Heading small title="医学语义差异"/>
        <div className="table-scroll bounded"><table><thead><tr><th>属性</th><th>{base?.label||"基准"}</th><th>{s.commit.label}</th></tr></thead>
          <tbody>{tags.map(k=><tr key={k}><td>{k}</td><td>{JSON.stringify(before[k])}</td>
            <td className="changed">{JSON.stringify(after[k])}</td></tr>)}</tbody></table>
          {!tags.length&&<p className="pad">{!base?"请选择对照快照。":!delta&&(cursor||rows.data?.has_more)?
            "此页不包含所选对象的差异，请在变更列表中选择对象。":"当前对象未发现语义字段变化。"}</p>}</div>
      </section>
    </div>}
  </>;
}
