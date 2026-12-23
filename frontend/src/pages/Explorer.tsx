import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { ErrorBox, Loading } from "../components/ui";
import "./explorer.css";

export interface Section {
  key: string;
  group: string;
  status: string;
  count: number | null;
  unit: string;
  access?: {
    inspect: boolean;
    export: boolean;
    expires_at?: string;
    missing: string[];
    scope: { dataset: string; source_sha256: string; target: string };
  };
}

export interface Catalog {
  source: { filename: string; sha256: string; evidence_id: string; collected_at: string } | null;
  target: string;
  integrity: string;
  normalized: number;
  appearances: number;
  unique: number;
  memberships: Record<string, [string, number][]>;
  sections: Section[];
}

type Row = Record<string, unknown>;
const title = (key: string) => ({
  "data.replies_authored": "Authored replies · source",
  "data.mentions_received": "Mentions received",
  "data.own_tweets": "Own tweets",
  "normalized.replies": "Replies by direction",
  "normalized.mentions": "Mentions by direction",
  "normalized.posts": "Distinct posts",
  "original": "Original JSON",
  "raw": "Raw overview",
} as Record<string,string>)[key] ?? key.split(".").pop()!.replaceAll("_", " ").replace(/^./, s => s.toUpperCase());

function label(s: Section) {
  return s.count == null ? (s.status === "unavailable" ? "—" : "{ }") :
    String(s.count) + (s.unit === "pages" ? (s.count === 1 ? " page" : " pages") : "");
}

// Keep long numeric identifiers exact even on engines without JSON.parse source context.
export function parseSource(text: string): unknown {
  const safe = text.replace(/"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g, token =>
    /^-?\d{16,}$/.test(token) && !Number.isSafeInteger(Number(token)) ? '{"#tfInteger":"' + token + '"}' : token);
  return JSON.parse(safe, (_, value) =>
    value && typeof value === "object" && Object.keys(value).length === 1 &&
      typeof value["#tfInteger"] === "string" && /^-?\d+$/.test(value["#tfInteger"])
      ? BigInt(value["#tfInteger"]) : value);
}

function exact(value: unknown, pad = ""): string {
  if (typeof value === "bigint") return String(value);
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  const array = Array.isArray(value);
  const child = pad + "  ";
  const lines = Object.entries(value).map(([key, v]) =>
    child + (array ? "" : JSON.stringify(key) + ": ") + exact(v, child));
  return (array ? "[" : "{") + (lines.length ? "\n" + lines.join(",\n") + "\n" + pad : "") + (array ? "]" : "}");
}

function Branch({ name, value }: { name: string; value: unknown }) {
  const [open, setOpen] = useState(false);
  if (typeof value !== "object" || value === null) {
    return <div className="tf-field"><dt>{name}</dt><dd dir="auto">{value === "" ? '""' : String(value)}</dd></div>;
  }
  const count = Object.keys(value).length;
  return <details onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>{name} <small>{Array.isArray(value) ? "[" + count + "]" : "{ " + count + " }"}</small></summary>
    {open && <Tree value={value} />}
  </details>;
}

export function Tree({ value }: { value: unknown }) {
  return <dl className="tf-tree">
    {typeof value === "object" && value !== null ?
      Object.entries(value).map(([k,v]) => <Branch key={k} name={k} value={v} />) :
      <Branch name="Value" value={value} />}
  </dl>;
}

function Review({ section, id }: { section: Section; id: string }) {
  const [message, setMessage] = useState("");
  const access = section.access!;
  return <div className="tf-review">
    <h3>{access.inspect ? "Reviewed sample" : "Restricted member records"}</h3>
    <p>{section.count} {section.unit} retained · @{access.scope.target} · {access.scope.dataset}. A stored sample does not establish a complete list.</p>
    {access.missing.map(reason => <p key={reason}>{reason}</p>)}
    <p>Review covers this snapshot only. It never permits collection. An operator must verify the document and record the decision outside this dashboard.</p>
    {!access.export && <button disabled={!!message} onClick={async () => {
      setMessage("Recording…");
      try {
        const event = await api.requestReview(id, access.scope.dataset);
        setMessage("Local request recorded · " + event.receipt + " · Share this receipt with the reviewer. No approval granted.");
      } catch { setMessage("Review request could not be saved. Check offline storage."); }
    }}>Request local review</button>}
    <button onClick={() => window.location.reload()}>Recheck permissions</button>
    {message && <p role="status">{message}</p>}
  </div>;
}

function describe(value: unknown, index: number) {
  const x = (value ?? {}) as Row;
  const user = (x.user ?? {}) as Row;
  const pid = x.post_id ?? x.id_str ?? x.id ?? x.tweet_id ?? x.source_post_id;
  return {
    index, value, pid: String(pid ?? ""),
    id: String(x.interaction_id ?? pid ?? x.account_id ?? x.evidence_id ?? index + 1),
    author: String(x.author_username ?? user.username ?? x.username ?? x.source_entity ?? x.endpoint ?? "—"),
    text: String(x.rawContent ?? x.text ?? x.displayname ?? x.display_name ?? x.reason ?? x.target_entity ?? x.type ?? x.source_url ?? ""),
    date: String(x.date ?? x.created_at ?? x.published_at ?? x.retrieved_at ?? ""),
    kind: String(x.direction ?? x.relationship_type ?? (x.post_classification as Row)?.kind ?? x.lang ?? ""),
  };
}

function Statistics({ value }: {value: Row}) {
  const counts = (value.activity_summary ?? {}) as Row;
  const total = Number(counts.total_posts);
  if (!total) return null;
  return <div className="tf-bars">{[
    ["posts_that_are_replies", "Replies", "reply"], ["posts_that_quote", "Quotes", "quote"],
    ["posts_that_are_reposts", "Reposts", "repost"],
  ].map(([key, name, kind]) => typeof counts[key] === "number" &&
    <Link key={key} to={"?section=normalized.posts&kind=" + kind}>
      {name}<meter value={Number(counts[key])} max={total} />{String(counts[key])} / {total}
    </Link>)}</div>;
}

function Records({ payload, section, menu, id }: { payload: unknown; section: Section; menu: Catalog; id: string }) {
  const [params] = useSearchParams();
  const record = params.get("record");
  const [query, setQuery] = useState(params.get("q") ?? "");
  const [kind, setKind] = useState(params.get("kind") ?? "");
  const requestedRow = Number(params.get("row") ?? 0);
  const [selected, setSelected] = useState(Array.isArray(payload) && Number.isInteger(requestedRow)
    && requestedRow >= 0 && requestedRow < payload.length ? requestedRow : 0);
  const [sort, setSort] = useState<"index" | "author" | "id" | "date" | "kind" | "text">("index");
  const [ascending, setAscending] = useState(true);
  const [page, setPage] = useState(Math.floor(Math.max(0,selected)/12) || 0);
  const [notice, setNotice] = useState("");
  const [view, setView] = useState("Fields");
  const multi = Array.isArray(payload);
  const canExport = !section.access || section.access.export;
  const rows = useMemo(() => (Array.isArray(payload) ? payload : [payload]).map(describe), [payload]);
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const order = new Intl.Collator(undefined, {numeric:true});
    return rows.filter(row => (!record || row.id === record) && (!kind || row.kind === kind) &&
      (!needle || exact(row.value).toLowerCase().includes(needle)))
      .sort((a,b) => order.compare(String(a[sort]), String(b[sort])) * (ascending ? 1 : -1));
  }, [rows, query, kind, sort, ascending, record]);
  const visible = filtered.slice(page*12, (page+1)*12);
  const current = visible.find(row => row.index === selected) ?? visible[0];
  const memberships = current && menu.memberships[current.pid];
  const options = [...new Set(rows.map(row => row.kind).filter(Boolean))].sort();
  const reset = () => { setPage(0); setSelected(-1); setNotice(""); };
  const columns = ["index","author","text","id","kind","date"] as const;
  const isPost = section.key.startsWith("data.") && !!memberships;
  return <>
    <div className="tf-tools">
      {record && <Link to={"?section=" + section.key}>Show all records ×</Link>}
      {multi && <>
        <input type="search" aria-label="Search all fields" placeholder="Search all fields…" value={query}
          onChange={e => {setQuery(e.target.value); reset();}} />
        {!!options.length && <select aria-label="Filter category" value={kind} onChange={e => {setKind(e.target.value); reset();}}>
          <option value="">All categories</option>
          {options.map(key => <option key={key} value={key}>{key}</option>)}
        </select>}
        <small>{filtered.length} of {rows.length} {section.unit}</small>
      </>}
      {canExport && <a className="tf-action" download href={api.sourceUrl(id, section.key, true)}>Download dataset JSON ↓</a>}
    </div>
    {multi && !!visible.length && <div className="tf-scroll">
      <table><thead><tr>{columns.map((key,i) =>
        <th key={key}><button onClick={() => {setSort(key); setAscending(sort === key ? !ascending : true); reset();}}>
          {["#","Account / source","Content","Identifier","Category","Date"][i]}{sort === key ? ascending ? " ↑" : " ↓" : ""}
        </button></th>)}</tr></thead>
        <tbody>{visible.map(row => <tr key={row.index} aria-selected={row.index === current?.index}
          onClick={() => {setSelected(row.index);setNotice("");}}>
          <td><button aria-label={"Open record " + (row.index+1)}>{row.index+1}</button></td>
          <td>{row.author}</td><td dir="auto">{row.text || "—"}</td><td className="font-mono">{row.id}</td>
          <td>{row.kind}</td><td>{row.date.slice(0,10)}</td>
        </tr>)}</tbody>
      </table>
    </div>}
    {filtered.length > 12 && <div className="tf-tools">
      <button disabled={!page} onClick={() => setPage(page-1)}>Previous</button>
      <span>Page {page+1} / {Math.ceil(filtered.length/12)}</span>
      <button disabled={(page+1)*12 >= filtered.length} onClick={() => setPage(page+1)}>Next</button>
    </div>}
    {!current ? <p className="p-5">{!rows.length ? "Empty section · no records returned." : "No matching records."}</p> :
      <article className="tf-record" key={current.index}>
        <div className="tf-tools">
          <h3>{multi ? "Record " + (current.index+1) : title(section.key)}</h3>
          {["Fields", "JSON"].map(tab => <button key={tab} aria-pressed={view === tab} onClick={() => setView(tab)}>{tab}</button>)}
          {canExport && <button onClick={async () => {
            try {
              if (section.access) {
                const res = await fetch(api.sourceUrl(id,section.key,true), {cache:"no-store"});
                if (!res.ok) throw new Error("Permission denied");
              }
              await navigator.clipboard.writeText(exact(current.value));
              setNotice("Copied");
            } catch { setNotice("Check permissions and clipboard access"); }
          }}>Copy record JSON</button>}
          <small role="status">{notice}</small>
        </div>
        {current.text && <p dir="auto" className="whitespace-pre-wrap py-2">{current.text}</p>}
        {memberships && <div className="tf-links">
          <small>Source appearances · {memberships.length}</small>
          {memberships.map(([name, n]) => <Link key={name+n} to={"?section=data."+name+"&row="+n}>{name} [{n}]</Link>)}
          {isPost && <Link to={"?section=normalized.posts&record="+current.pid}>Normalized post</Link>}
        </div>}
        {section.key === "normalized.analytics" && <Statistics value={current.value as Row} />}
        {view === "Fields" ? <Tree value={current.value} /> : <pre>{exact(current.value)}</pre>}
      </article>}
  </>;
}

function Content({ id, section, menu }: {id: string; section: Section; menu: Catalog}) {
  const [data,setData] = useState<unknown>();
  const [error,setError] = useState("");
  const closed = ["restricted","unavailable"].includes(section.status);
  useEffect(() => {
    if (closed) return;
    const abort = new AbortController();
    const expiry = section.access?.expires_at;
    const timer = expiry ? window.setTimeout(() => window.location.reload(),
      Math.min(2147483647,Math.max(0,Date.parse(expiry)-Date.now()))) : undefined;
    fetch(api.sourceUrl(id,section.key), {cache:"no-store", signal:abort.signal})
      .then(async response => {
        if (!response.ok) throw new Error("Cannot open section. Recheck evidence and permissions.");
        const value = parseSource(await response.text());
        if (!abort.signal.aborted) setData(value);
      }).catch(e => { if (!abort.signal.aborted) setError(e.message); });
    return () => { abort.abort(); clearTimeout(timer); };
  }, [id,section,closed]);
  const original = !section.key.startsWith("normalized.");
  return <div className="tf-content">
    <small>{section.group} / {section.key}</small>
    <h2>{title(section.key)}</h2>
    {original && menu.source && <p className="tf-caption">{menu.source.filename} · {menu.source.evidence_id} · {menu.source.collected_at}</p>}
    {["raw","original"].includes(section.key) && <p>Member lists have separate reviewed sections. Viewer state and sensitive fields are withheld.</p>}
    {section.key === "data.profile" && <div className="tf-links">
      <Link to="?section=data.about">About</Link>
      <Link to="?section=reported_totals">Profile totals vs collected</Link>
      <Link to="?section=raw.profile">Raw profile</Link>
    </div>}
    {section.key === "data.replies_authored" && <p>Original source grouping can include context. <Link to="?section=normalized.replies">Check direction by author ID →</Link></p>}
    {section.key === "normalized.analytics" && <p>Observed sample only. Counts describe retained posts and available metrics. Missing observations are unknown.</p>}
    {section.access && <Review section={section} id={id} />}
    {section.status === "unavailable" && <p>Unavailable in this investigation.</p>}
    {!closed && (error ? <ErrorBox error={error}/> : data === undefined ? <Loading /> :
      <Records id={id} section={section} payload={data} menu={menu} />)}
  </div>;
}

export function Explorer() {
  const {investigationId = ""} = useParams();
  return <Workspace key={investigationId} id={investigationId} />;
}

function Workspace({id}: {id: string}) {
  const [params] = useSearchParams();
  const [menu,setMenu] = useState<Catalog>();
  const [error,setError] = useState("");
  useEffect(() => {
    let active = true;
    api.catalog(id).then(body => {if(active) setMenu(body);}).catch(err => {if(active) setError(err.message);});
    return () => {active = false;};
  }, [id]);
  if (error) return <ErrorBox error={error}/>;
  if (!menu) return <Loading/>;
  const active = menu.sections.find(item => item.key === (params.get("section") || "normalized.posts"));
  return <div className="tf-explorer">
    <div className="tf-heading">
      <div><small>@{menu.target} · {menu.integrity}</small><h1>All Collected Data</h1></div>
      <div className="tf-links">
        {menu.source && <Link to="?section=original">{menu.appearances} appearances</Link>}
        <Link to="?section=normalized.posts">{menu.source ? menu.unique + " unique IDs · " : ""}{menu.normalized} normalized</Link>
        <Link to="?section=normalized.analytics">Analytics ↗</Link>
        <Link to={"../network"}>Graph ↗</Link>
      </div>
    </div>
    {menu.source ? <details className="tf-caption"><summary>Overlapping source sections · SHA-256 · {menu.source.sha256.slice(0,16)}…</summary>
      <p className="break-all">{menu.source.sha256}</p>
      The same post may appear in several sections. Source links use zero-based array indices. Only the source file has this checksum. Reviewed JSON downloads are filtered copies.
      <Link to="?section=provenance"> Inspect provenance</Link>
    </details> : <p className="tf-caption">Historical investigation · no aggregate source file. Showing verified normalized data.</p>}
    <div className="tf-work">
      <nav aria-label="Dataset navigation">
        {["Normalized","Collected","Source","Raw payloads"].map(group => {
          const items = menu.sections.filter(item => item.group === group);
          return items.length > 0 && <div key={group}>
            <h3>{group}</h3>
            {items.map(s => <Link key={s.key} to={"?section="+encodeURIComponent(s.key)}
              aria-current={active === s ? "page" : undefined} data-section={s.key}>
              <span>{title(s.key)}{s.status === "restricted" && <small> · restricted</small>}</span><b>{label(s)}</b>
            </Link>)}
          </div>;
        })}
      </nav>
      {active ? <Content key={params.toString()} id={id} section={active} menu={menu}/> :
        <p>Section unavailable here. Choose a dataset from this investigation.</p>}
    </div>
  </div>;
}
