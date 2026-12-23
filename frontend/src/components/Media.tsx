import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { EvidenceStatus, type CheckedRecord } from "./EvidenceStatus";
import { api } from "../api/client";
import { exact, parseSource } from "../api/json";
import "./media.css";

type Post = {id: string; stored: boolean; created_at: string | null; author: string | null; text: string | null};
interface Observation {
  path: string; post_id: string | null; evidence_id: string; relationship: string;
  context_post_id?: string; account_id?: string; username?: string;
}
export interface Asset {
  key: string; media_id: string | null; kind: string; status: string; stored: boolean;
  original_url: string | null; thumbnail_url: string | null; preview: string | null;
  playback: string[]; posts: Post[]; evidence_ids: string[];
  metadata: unknown[]; observations: Observation[];
}
interface Gallery {
  investigation_id: string; integrity: string; source_sha256: string | null;
  evidence: Record<string, CheckedRecord>; source_evidence_id?: string;
  counts: Record<string, number>; relationships: number; items: Asset[];
}
type Result = "Loaded" | "Unavailable";
interface MediaState {
  id: string; gallery?: Gallery; error: string; online: boolean;
  enable: (on: boolean) => void; results: Record<string,Result>;
  mark: (key: string, value: Result) => void; request: (value: boolean) => void;
}
export const MediaContext = createContext<MediaState | null>(null);

export function MediaProvider({ id, children }: {id: string; children: ReactNode}) {
  const {pathname} = useLocation();
  const [requested, request] = useState(false);
  const [gallery, setGallery] = useState<Gallery>();
  const [error, setError] = useState("");
  const [online, setOnline] = useState(false);
  const [results, setResults] = useState<Record<string, Result>>({});
  useEffect(() => {
    if (!requested) return;
    setError("");
    setGallery(undefined);
    const controller = new AbortController();
    async function load() {
      const response = await fetch(api.mediaUrl(id), {cache:"no-store", signal:controller.signal});
      if (!response.ok) throw Error(response.status === 409 ? "Evidence verification failed." :
        response.status === 403 ? "Media access restricted." : "Gallery unavailable.");
      const data = parseSource(await response.text()) as Gallery;
      if (data.investigation_id !== id) throw Error("Investigation mismatch.");
      if (!controller.signal.aborted) setGallery(data);
    }
    load().catch(e => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [requested, id, pathname]);

  return <MediaContext.Provider value={{id, gallery, error, online, request, results,
    enable: on => { setOnline(on); setResults({}); },
    mark: (key, result) => setResults(prev => prev[key] === result ? prev : {...prev,[key]:result}),
  }}>{children}</MediaContext.Provider>;
}

export function useMedia() {
  const state = useContext(MediaContext)!;
  const request = state.request;
  useEffect(() => { request(true); }, [request]);
  return state;
}

export function MediaSwitch() {
  const {online, enable} = useMedia();
  return <PreviewSwitch online={online} enable={enable}/>;
}

export function PreviewSwitch({online, enable, scope="this investigation", busy=false}: {
  online: boolean; enable: (value: boolean) => void; scope?: string; busy?: boolean;
}) {
  return <div className="mg-switch">
    <button type="button" disabled={busy} aria-pressed={online} onClick={() => enable(!online)}>
      {busy ? "Checking permission…" : online ? "Switch to offline" : "Load public previews"}
    </button>
    <span><b>{online ? "Public previews enabled" : "Offline · metadata only"}</b>
      {" · "}Loading media sends your IP to the public CDN for {scope}. No files are archived.</span>
  </div>;
}

export const kinds: Record<string,string> = {photo:"Photo",video:"Video",animated_gif:"GIF",
  avatar:"Avatar",banner:"Banner",card:"Link thumbnail",unknown:"Other"};
export const isAttachment = (x: Asset) => !["avatar","banner","card"].includes(x.kind);
export function dateText(post?: Post) {
  return post?.created_at ? new Date(post.created_at).toLocaleDateString(undefined,
    {month:"short",day:"numeric",year:"numeric",timeZone:"UTC"}) : "No post date";
}

export function PublicImage({src, alt, report}: {src: string; alt: string; report: (value: Result) => void}) {
  return <img src={src} alt={alt} referrerPolicy="no-referrer" crossOrigin="anonymous"
    onLoad={e => report(e.currentTarget.naturalWidth > 0 ? "Loaded" : "Unavailable")}
    onError={() => report("Unavailable")} />;
}

function Preview({item}: {item: Asset}) {
  const {online, mark, results} = useMedia();
  const result = results[item.key];
  const src = online && item.status === "unchecked" && item.preview;
  const state = item.status !== "unchecked" ? item.status.replaceAll("_"," ") :
    !online ? "Offline" : !src ? "No thumbnail" : result ?? "Loading…";
  return <span className="mg-preview">
    {src && result !== "Unavailable" && <PublicImage src={src} alt={kinds[item.kind]}
      report={value => mark(item.key,value)} />}
    {state !== "Loaded" && <span className="mg-state">
      <svg width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
        <rect x="2" y="3" width="20" height="18" rx="3"/><circle cx="8" cy="9" r="2"/>
        <path d="M3 18l5-5 3 3 5-6 6 7"/>
      </svg>{state}</span>}
  </span>;
}

function Playback({item}: {item: Asset}) {
  const [variant,setVariant] = useState(0);
  const [state,setState] = useState("Not tested");
  if (item.status !== "unchecked" || !item.playback.length) return null;
  return <div>
    <label>MP4 source <select value={variant} onChange={e => {setVariant(Number(e.target.value));setState("Not tested");}}>
      {item.playback.map((url,i) => <option key={url} value={i}>Variant {i+1}</option>)}
    </select></label> · {state}
    <video key={variant} controls playsInline preload="none" crossOrigin="anonymous"
      src={item.playback[variant]} loop={item.kind==="animated_gif"}
      onPlaying={() => setState("Playing")} onPause={() => setState("Paused")}
      onError={() => setState("Playback unavailable")} />
  </div>;
}

function sourceLink(item: Asset, pid: string, base: string) {
  const path = item.observations.find(row => row.post_id === pid && row.path.startsWith("raw."))?.path;
  const section = path?.match(/^(raw\.(?:tweets|replies_authored|search|referenced_tweets))(?:\[(\d+)\])?/);
  if (!section) return <b>Source post {pid}</b>;
  return <Link to={base+"/explorer?section="+section[1]+"&row="+(section[2] || 0)+"&q="+encodeURIComponent(pid)}>
    Source post {pid} · raw only ↗
  </Link>;
}

function SourceMatch({row}: {row: Observation}) {
  return <>
    <p>{row.username && "@"+row.username+" · "}{row.account_id && "Account "+row.account_id+" · "}
      {row.context_post_id && "In post "+row.context_post_id+" · "}
      {row.post_id && "Post "+row.post_id+" · "}
      {row.relationship === "normalized_post_reference" ? "Derived record path" : "Source JSON path"}</p>
    <code>{row.path}</code>
  </>;
}

function SourceMatches({item,eid}: {item:Asset; eid:string}) {
  const rows = item.observations.filter(row => row.evidence_id===eid);
  if (!rows.length) return <p>No matching source path recorded.</p>;
  const first = rows[0];
  return <>
    <p>{first.relationship==="normalized_post_reference" ?
      "The stored post references this media. The evidence supports the post record." :
      first.relationship==="import_field" ? "The imported JSON contains this media field." :
      "This retained response section contains the media field at the path below."}</p>
    <SourceMatch row={first}/>
    {rows.length>1 && <details><summary>All {rows.length} matching source paths</summary>
      <ol>{rows.map((row,n)=><li key={n}><SourceMatch row={row}/></li>)}</ol></details>}
  </>;
}

export function EvidenceOrigin({mediaKey,eid}: {mediaKey:string; eid:string}) {
  const {gallery,error,id}=useMedia();
  const item=gallery?.items.find(x=>x.key===mediaKey && x.evidence_ids.includes(eid));
  if (!item) return <p>{error || (gallery ? "This media item has no matching link to this evidence." : "Checking media source…")}</p>;
  return <aside className="tf-support">
    <Link to={"/investigations/"+id+"/media?item="+encodeURIComponent(item.key)}>
      ← Back to {kinds[item.kind]} · {item.media_id || item.key}
    </Link>
    <SourceMatches item={item} eid={eid}/>
    <p>Retained metadata only. The remote file itself was not hashed.</p>
    {item.original_url && <p>Media URL · <code>{item.original_url}</code></p>}
    {gallery?.source_evidence_id && <small>Import anchor · {gallery.source_evidence_id} · {gallery.source_sha256}</small>}
  </aside>;
}

export function MediaDialog({item, close}: {item?: Asset; close: () => void}) {
  const ref = useRef<HTMLDialogElement>(null);
  const {id,gallery,error,online} = useMedia();
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  const base = "/investigations/" + id;
  return <dialog ref={ref} aria-label="Media details" className="mg-modal"
    onCancel={e => { e.preventDefault(); close(); }}>
    <header><strong>{item ? kinds[item.kind]+" · "+(item.media_id || "No media ID") : "Media details"}</strong>
      <button type="button" onClick={close}>Close</button></header>
    {!item ? <p>{error || (gallery ? "No verified media record matches this selection." : "Verifying evidence…")}</p> :
      <div className="mg-detail">
        <MediaSwitch />
        <Preview item={item} />
        {online && <Playback item={item} />}
        <div>
          <p>Original URL · {item.original_url || "Unavailable"}</p>
          <p>Thumbnail URL · {item.thumbnail_url || "No separate thumbnail"}</p>
          <p>MP4 sources · {item.playback.length}</p>
          <p>Local file · No verified attachment</p>
          <Link to={base+"/media?item="+encodeURIComponent(item.key)}>Open gallery permalink ↗</Link>
        </div>
        {item.posts.map(post => <article key={post.id}>
          {post.stored ? <Link to={base+"/explorer?section=normalized.posts&record="+encodeURIComponent(post.id)}>Post {post.id} ↗</Link>
            : sourceLink(item,post.id,base)}
          {post.author && " · @"+post.author} · {post.created_at ?? "No publication time"}
          {post.text && <p dir="auto">{post.text}</p>}
        </article>)}
        <section><b>Supporting evidence · {item.evidence_ids.length} records</b>
          <p>Checks cover retained records. Remote media files have not been hashed.</p>
          {item.evidence_ids.map(eid => <div key={eid} className="tf-support">
            <EvidenceStatus compact record={gallery?.evidence?.[eid] ?? {}}/>
            <SourceMatches item={item} eid={eid}/>
            <Link className="block mt-2" to={base+"/explorer?section=normalized.evidence&record="+encodeURIComponent(eid)+"&media="+encodeURIComponent(item.key)}>Inspect {eid} ↗</Link>
          </div>)}
          {gallery?.source_sha256 && <p>Source SHA-256 · {gallery.source_sha256}</p>}
        </section>
        <details><summary>Source paths ({item.observations.length})</summary><pre>{exact(item.observations)}</pre></details>
        <details><summary>Original metadata JSON · safe fields</summary><pre>{exact(item.metadata)}</pre></details>
      </div>}
  </dialog>;
}

export function MediaCard({item, open}: {item: Asset; open: () => void}) {
  const post = item.posts[0];
  return <button type="button" className="mg-card" onClick={open}>
    <Preview item={item} />
    <span className="mg-caption"><span><b>{kinds[item.kind]}</b>
      <small>{item.stored ? "Normalized" : "Source only"}</small></span>
      <span className="font-mono text-xs">{item.media_id || item.original_url?.split("/").pop() || "No ID"}</span>
      {post && <span>{post.author ? "@"+post.author : "Post "+post.id} · {dateText(post)}</span>}
      {post?.text && <span className="line-clamp-2" dir="auto">{post.text}</span>}
    </span>
  </button>;
}

export function PostMedia({postId}: {postId: string}) {
  const {gallery,error} = useMedia();
  const [key,select] = useState("");
  if (!gallery) return <small>{error || "Checking media…"}</small>;
  const items = gallery.items.filter(x => x.posts.some(post => post.id === postId));
  if (!items.length) return null;
  return <div className="mg-strip">
    {items.map(x => <button type="button" key={x.key} onClick={() => select(x.key)}>
      <Preview item={x}/>{kinds[x.kind]} · Details
    </button>)}
    {key && <MediaDialog item={items.find(x => x.key===key)} close={() => select("")}/>}
  </div>;
}

export function GraphMedia({mediaId, close}: {mediaId: string; close: () => void}) {
  const {gallery} = useMedia();
  const matches = gallery?.items.filter(x => isAttachment(x) && x.media_id === mediaId);
  return <MediaDialog item={matches?.length === 1 ? matches[0] : undefined} close={close}/>;
}
