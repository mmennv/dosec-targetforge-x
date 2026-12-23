import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { isAttachment, kinds, MediaCard, MediaDialog, MediaSwitch, useMedia, type Asset } from "../components/Media";

const groups = {post: "Post media", avatar: "Profile images", banner: "Banners", card: "Link thumbnails"};
const groupOf = (x: Asset) => isAttachment(x) ? "post" : x.kind;
const date = (x: Asset) => x.posts[0]?.created_at ? Date.parse(x.posts[0].created_at) : 0;

export function MediaGallery() {
  const {gallery:g, id, error, results, online} = useMedia();
  const [params,setParams] = useSearchParams();
  const [search,query] = useState("");
  const [type,filter] = useState("");
  const [order,sort] = useState("Newest");
  if (!g) return <p role="status">{error || "Verifying evidence and indexing media…"}</p>;
  const key = params.get("item");
  const selected = g.items.find(x => x.key === key);
  const group = selected ? groupOf(selected) : params.get("group") || "post";
  const needle = search.trim().toLowerCase();
  const attachments = g.items.filter(isAttachment);
  const items = g.items.filter(x => groupOf(x)===group && (!type || group!=="post" || x.kind===type) &&
    (!needle || [x.media_id,x.original_url,x.thumbnail_url,...x.evidence_ids,...x.posts.flatMap(p => [p.id,p.author,p.text])]
      .join(" ").toLowerCase().includes(needle)))
    .sort((a,b) => order==="Identifier" ? a.key.localeCompare(b.key) :
      order==="Type" ? a.kind.localeCompare(b.kind) : (date(b)-date(a))*(order==="Newest"?1:-1));
  const loaded = items.filter(x => results[x.key]==="Loaded").length;
  const failed = items.filter(x => results[x.key]==="Unavailable").length;
  return <section className="mg">
    <header><div>
      <h1 className="text-2xl font-semibold text-ink">Media Gallery</h1>
      <p>Investigation integrity · {g.integrity} · {g.items.length} unique items · {g.relationships} graph relationships</p>
    </div><a href={api.mediaUrl(id,true)} download>Export safe metadata JSON ↓</a></header>
    <div className="mg-summary">
      <div><strong>{attachments.length}</strong>Post attachments</div>
      <div><strong>{g.counts.photo || 0}</strong>Photos</div>
      <div><strong>{g.counts.video || 0}</strong>Videos</div>
      <div><strong>{g.counts.animated_gif || 0}</strong>GIFs</div>
      <div><strong>{attachments.filter(x=>!x.stored).length}</strong>Source only</div>
    </div>
    <MediaSwitch />
    <div className="mg-actions">{Object.entries(groups).map(([value,name]) =>
      <button key={value} aria-pressed={group===value} onClick={() => {
        query("");filter("");setParams({group:value});
      }}>{name} · {g.items.filter(x => groupOf(x)===value).length}</button>)}</div>
    <div className="mg-tools">
      <input type="search" value={search} onChange={e => query(e.target.value)}
        aria-label="Search media" placeholder="Search post text, author, ID or URL…"/>
      {group==="post" && <select aria-label="Media type" value={type} onChange={e => filter(e.target.value)}>
        <option value="">All types</option>
        {["photo","video","animated_gif","unknown"].map(k => <option key={k} value={k}>{kinds[k]} ({g.counts[k]||0})</option>)}
      </select>}
      <select aria-label="Sort media" value={order} onChange={e => sort(e.target.value)}>
        {["Newest","Oldest","Identifier","Type"].map(value => <option key={value}>{value}</option>)}
      </select>
    </div>
    <p role="status">{items.length} shown · {online ? loaded+" loaded · "+failed+" unavailable · "+
      (items.filter(x=>x.preview).length-loaded-failed)+" pending" : "No external previews requested in offline mode"}
      {" · "}{items.filter(x=>!x.preview).length} without preview</p>
    {!items.length && <p>No matching media in this view.</p>}
    <div className="mg-grid">{items.map(x => <MediaCard key={x.key} item={x} open={() => setParams({group,item:x.key})}/>)}</div>
    {key && <MediaDialog key={key} item={selected} close={() => setParams({group},{replace:true})}/>}
  </section>;
}
