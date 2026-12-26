import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { MemberAvatar, MemberSummary, useMemberPreviews } from "./MemberDetails";
import { MemberNames } from "./MemberNames";
import type { MemberCounts } from "../components/MembershipCoverage";
import { EvidenceStatus } from "../components/EvidenceStatus";
import { EvidenceOrigin, PostMedia } from "../components/Media";
import { parseSource, exact } from "../api/json";
import { api } from "../api/client";
import { ErrorBox, Loading } from "../components/ui";
import "./explorer.css";

export interface Section {
  key: string;
  group: string;
  status: string;
  count: number | null;
  unit: string;
  sample_size?: number | null;
  raw_membership_counts?: MemberCounts;
  reported_total?: number | null;
  access?: {
    request?: {receipt: string; at: string; request_export: boolean} | null;
    request_id?: string | null;
    decision_id?: string | null;
    stage: "request" | "documents" | "operator_verification" | "verified";
    required_fields: string[];
    names_only_decision_fields?: string[];
    basis_requirement?: string;
    inspect: boolean;
    inspect_indexed?: boolean;
    inspect_names?: boolean;
    names_basis?: "offline_pilot";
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
  if (s.raw_membership_counts && s.key.startsWith("data.")) return s.raw_membership_counts.normalized+" indexed";
  return s.count == null ? (s.status === "unavailable" ? "—" : "{ }") :
    String(s.count) + (s.unit === "pages" ? (s.count === 1 ? " page" : " pages") : "");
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

export function Review({ section, id }: { section: Section; id: string }) {
  const access = section.access!;
  const [receipt, setReceipt] = useState(access.request);
  const [pending, setPending] = useState(false);
  const [includeExport, setIncludeExport] = useState(access.inspect);
  const [error, setError] = useState("");
  const direction = access.scope.dataset;
  const isRaw = section.key.startsWith("raw.");
  const sample = section.sample_size;
  const stage = access.inspect ? "View approved" : access.stage === "operator_verification" ?
    "Operator check pending" : receipt ? "Awaiting documents" : "Restricted";
  const alreadyRequested = receipt && receipt.request_export === includeExport &&
    (!access.inspect || receipt.receipt !== access.request_id) &&
    !access.missing.some(reason => reason.includes("expired"));
  async function send() {
    setPending(true);
    setError("");
    try {
      setReceipt(await api.requestReview(id, direction, includeExport));
    } catch {
      setError("Could not record the request. Check the isolated storage and offline setting.");
    } finally { setPending(false); }
  }
  return <>
    <div role="navigation" className="tf-links" aria-label="Relationship lists">
      {["followers","following","verified_followers"].map(name =>
        <Link key={name} aria-current={direction === name && !isRaw ? "page" : undefined}
          to={"?section=data." + name}>{title("data." + name)}</Link>)}
    </div>
    <div className="tf-sample">
      <div><small>{section.raw_membership_counts ? "Normalized members" : "Stored sample"}</small>
        <strong>{section.raw_membership_counts?.normalized ?? sample ?? "—"}</strong></div>
      <div><small>Profile-reported total</small><strong>{section.reported_total ?? "Not reported"}</strong></div>
      <div><small>Inspection</small><strong>{stage}</strong></div>
      <div><small>Copy & download</small><strong>{access.export ? "Approved" : "Restricted"}</strong></div>
    </div>
    {section.raw_membership_counts && <p className="tf-caption">
      Raw appearances · {section.raw_membership_counts.appearances} · Original parsed rows · {sample ?? "—"} · Coverage · {section.raw_membership_counts.coverage}.
      {access.inspect_indexed ? " Reviewed fields across retained pages." :
        " Viewing the parsed sample does not grant access to all indexed profiles."}
    </p>}
    <p className="tf-caption">Snapshot only · {direction === "following" ? "@" + access.scope.target + " → member" :
      "member → @" + access.scope.target}. Each list is a sample. Membership may overlap.</p>
    {isRaw && !access.inspect && section.raw_membership_counts && <div className="tf-links">
      <Link to={"?section=data." + direction}>Names only</Link>
      <small>{access.names_basis === "offline_pilot" ? "Local names only" : access.inspect_names ? "Names approved" :
        "A names-only review covers retained membership links for non-protected accounts. Full source access stays separate."}</small>
    </div>}
    {access.inspect && <div className="tf-links">
      <Link to={"?section=" + (isRaw ? "data." : "raw.") + direction}>{isRaw ? "Member table" : "Response page summary"}</Link>
      <small>Access expires {access.expires_at}</small>
    </div>}
    <details key={String(access.inspect)} open={!access.inspect} className={access.inspect ? "tf-approved" : "tf-review"}>
      <summary>{access.inspect ? "Review receipt and export options" : "Restricted member records"}</summary>
      {!access.inspect && <ol className="tf-review-steps" aria-label="Local inspection review">
        <li data-complete={!!receipt}>1 · {receipt ? "Request recorded" : "Request review"}</li>
        <li data-complete={access.stage==="operator_verification"}>2 · {access.stage==="operator_verification" ? "Documents matched" : "Document viewing rights"}</li>
        <li>3 · Operator verification</li>
      </ol>}
      {!access.inspect && <p>{access.stage === "operator_verification"
        ? "A trusted operator must independently check the documented decision before you can view members."
        : receipt ? "Send the request file to the responsible reviewer. It contains the scope and receipt only. No member details are included."
        : "Request a review of this stored sample. No member records will be shared."}</p>}
      {!access.inspect && access.basis_requirement && <p>{access.basis_requirement}</p>}
      <ul>{access.missing.filter(reason => !(receipt && reason.startsWith("Request local review")))
        .map(reason => <li key={reason}>{reason}</li>)}</ul>
      {receipt && <div className="tf-receipt">
        <p role="status">{receipt.receipt === access.request_id ? "Verified receipt" : "Local request"} · {receipt.request_export ? "View and export" : "View only"}</p>
        <code>{receipt.receipt}</code><small>{receipt.at}</small>
        <div className="tf-tools">
          <a className="tf-action" download href={api.reviewRequestUrl(id,direction,receipt.receipt)}>Download review request ↓</a>
        </div>
      </div>}
      <details>
        <summary>Review scope and required documentation</summary>
        <Tree value={access.scope} />
        {access.names_only_decision_fields && <p>Names only · {access.names_only_decision_fields.join(", ")}.
          Full inspection and export stay denied.</p>}
        <p>Full inspection · {access.required_fields.join(", ")}</p>
        {section.raw_membership_counts && <p>For all indexed profiles, the decision must also
          cover membership and account fields across every retained page (inspect_indexed).
          Downloads remain limited to the separately approved parsed sample.</p>}
        <p>The reviewer must confirm local viewing rights for this exact source and list.
          The decision needs a reviewer, document reference, start and expiry with time zones,
          and a decision for the requested use. Collection permission alone cannot open these records.</p>
        <p>For names only, the operator can point TARGETFORGE_DATASET_REVIEWS to the local policy directory.
          Each investigation needs its own directions.json and decisions.json. Any configured global scope still applies.</p>
        <p>Full inspection uses the separate TARGETFORGE_NETWORK_AUTHORIZATION and TARGETFORGE_DATASET_REVIEWS files.
          Restart the backend after changing paths. Local review never permits new collection.</p>
        {receipt && <>
          <p>Check these documents from the project directory in the same offline environment.
            This check does not grant access.</p>
          <pre>.venv/bin/python -m targetforge_x.imports.dataset_review --check {receipt.receipt}</pre>
          <p>After independent verification in the operator terminal, use Recheck permissions.</p>
        </>}
      </details>
      {error && <p role="alert">{error}</p>}
      <div className="tf-tools">
        {!access.export && <>
          {!access.inspect && <label><input type="checkbox" checked={includeExport}
            onChange={e => setIncludeExport(e.target.checked)} /> Request export too</label>}
          <button disabled={pending || !!alreadyRequested} onClick={send}>
            {pending ? "Recording…" : alreadyRequested ? "Request recorded" :
              access.inspect ? "Request export review" : "Request local review"}
          </button>
        </>}
        <button onClick={() => window.location.reload()}>Recheck permissions</button>
      </div>
    </details>
  </>;
}

function describe(value: unknown, index: number, member: boolean) {
  const x = (value ?? {}) as Row;
  const user = (x.user ?? {}) as Row;
  const pid = x.post_id ?? x.id_str ?? x.id ?? x.tweet_id ?? x.source_post_id;
  return {
    index, value, pid: String(member ? "" : pid ?? ""),
    memberId: String(x.id_str ?? x.id ?? x.account_id ?? "—"),
    handle: String(x.username ?? x.screen_name ?? "—"),
    display: String(x.displayname ?? x.display_name ?? x.name ?? "—"),
    bio: String(x.rawDescription ?? x.description ?? x.bio ?? "—"),
    location: String(x.location ?? "—"),
    created: String(x.created ?? x.created_at ?? ""),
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

export function Records({ payload, section, menu, id }: { payload: unknown; section: Section; menu: Catalog; id: string }) {
  const [params] = useSearchParams();
  const record = params.get("record");
  const [query, setQuery] = useState(params.get("q") ?? "");
  const [kind, setKind] = useState(params.get("kind") ?? "");
  const requestedRow = Number(params.get("row") ?? 0);
  const [selected, setSelected] = useState(Array.isArray(payload) && Number.isInteger(requestedRow)
    && requestedRow >= 0 && requestedRow < payload.length ? requestedRow : 0);
  const member = !!section.access && section.key.startsWith("data.");
  const previews = useMemberPreviews(id, section);
  const columns = member ? ["index", "handle", "display", "memberId", "bio", "location", "created"] as const :
    ["index", "author", "text", "id", "kind", "date"] as const;
  const headings = member ? ["#", "Username", "Name", "Account ID", "Biography", "Location", "Created"] :
    ["#", "Account / source", "Content", "Identifier", "Category", "Date"];
  const [sort, setSort] = useState<(typeof columns)[number]>("index");
  const [ascending, setAscending] = useState(true);
  const [page, setPage] = useState(Math.floor(Math.max(0,selected)/12) || 0);
  const [notice, setNotice] = useState("");
  const [view, setView] = useState("Fields");
  const multi = Array.isArray(payload);
  const indexed = member && section.access?.inspect_indexed;
  const canExport = !section.access || section.access.export;
  const rows = useMemo(() => (Array.isArray(payload) ? payload : [payload]).map((item, index) =>
    describe(item, index, member)), [payload, member]);
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const order = new Intl.Collator(undefined, {numeric:true});
    return rows.filter(row => (!record || row.id === record) && (!kind || row.kind === kind) &&
      (!needle || exact(row.value).toLowerCase().includes(needle)))
      .sort((a,b) => order.compare(String(a[sort]), String(b[sort])) * (ascending ? 1 : -1));
  }, [rows, query, kind, sort, ascending, record]);
  const visible = filtered.slice(page*12, (page+1)*12);
  if (section.access && !section.access.inspect) return null;
  const current = visible.find(row => row.index === selected) ?? visible[0];
  const memberships = !section.access && current && menu.memberships[current.pid];
  const options = [...new Set(rows.map(row => row.kind).filter(Boolean))].sort();
  const reset = () => { setPage(0); setSelected(-1); setNotice(""); };
  const isPost = section.key.startsWith("data.") && !!memberships;
  return <>
    {member && <p className="tf-caption" role="status">
      {indexed ? "Reviewed indexed profiles" : "Reviewed parsed sample"} · {rows.length} visible
      {section.raw_membership_counts && <> · {section.raw_membership_counts.normalized - rows.length} withheld or outside scope</>}
    </p>}
    {member && previews.controls}
    <div className="tf-tools">
      {record && <Link to={"?section=" + section.key}>Show all records ×</Link>}
      {multi && <>
        <input type="search" aria-label="Search all fields" placeholder={member ? "Search username, ID, name or bio…" : "Search all fields…"} value={query}
          onChange={e => {setQuery(e.target.value); reset();}} />
        {!!options.length && <select aria-label="Filter category" value={kind} onChange={e => {setKind(e.target.value); reset();}}>
          <option value="">All categories</option>
          {options.map(key => <option key={key} value={key}>{key}</option>)}
        </select>}
        <small>{filtered.length} of {rows.length} {section.unit}</small>
      </>}
      {canExport && <a className="tf-action" download href={api.sourceUrl(id, section.key, true)}>{indexed ? "Download reviewed parsed sample ↓" : "Download dataset JSON ↓"}</a>}
    </div>
    {multi && !!visible.length && <div className={member ? "tf-scroll tf-members" : "tf-scroll"}>
      <table><thead><tr>{columns.map((key,i) =>
        <th key={key} aria-sort={sort === key ? (ascending ? "ascending" : "descending") : "none"}><button onClick={() => {setSort(key); setAscending(sort === key ? !ascending : true); reset();}}>
          {headings[i]}{sort === key ? ascending ? " ↑" : " ↓" : ""}
        </button></th>)}</tr></thead>
        <tbody>{visible.map(row => <tr key={row.index} aria-selected={row.index === current?.index}
          onClick={() => {setSelected(row.index);setNotice("");}}>
          <td><button aria-label={"Open record " + (row.index+1)}>{row.index+1}</button></td>
          {columns.slice(1).map(key => <td key={key} dir="auto" title={String(row[key])}
            className={key === "memberId" || key === "id" ? "font-mono" : undefined}>
            {member && key === "handle" ? <span className="tf-member-handle">
              <MemberAvatar key={previews.urls?.[row.index] ?? "offline"} row={row.value as Row} src={previews.urls?.[row.index]} />
              <span>{row.handle === "—" ? "—" : "@"+row.handle}</span>
            </span> : key === "date" || key === "created" ? row[key].slice(0,10) || "—" : row[key] || "—"}
          </td>)}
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
          <h3>{member ? current.handle + " · " + current.memberId : multi ? "Record " + (current.index+1) : title(section.key)}</h3>
          {["Fields", "JSON"].map(tab => <button key={tab} aria-pressed={view === tab} onClick={() => setView(tab)}>{tab}</button>)}
          {canExport && !indexed && <button onClick={async () => {
            try {
              if (section.access) {
                const res = await fetch(api.sourceUrl(id,section.key,true), {cache:"no-store"});
                if (!res.ok || res.headers.get("X-Review-Decision") !== section.access.decision_id) throw new Error("Permission denied");
              }
              await navigator.clipboard.writeText(exact(current.value));
              setNotice("Copied");
            } catch { setNotice("Check permissions and clipboard access"); }
          }}>Copy record JSON</button>}
          <small role="status">{notice}</small>
        </div>
        {section.key === "normalized.evidence" && <>
          <EvidenceStatus record={current.value as Row}/>
          {params.get("media") && <EvidenceOrigin mediaKey={params.get("media")!} eid={current.id}/>}
        </>}
        {member && <>
          <MemberSummary key={previews.urls?.[current.index] ?? "offline"} row={current.value as Row} src={previews.urls?.[current.index]} />
          <p className="tf-caption">Visible row {current.index+1} · Reviewed fields only · Sensitive fields and nested lists are withheld.</p>
        </>}
        {!member && current.text && <p dir="auto" className="whitespace-pre-wrap py-2">{current.text}</p>}
        {(isPost || section.key === "normalized.posts" || section.key === "normalized.media") &&
          <PostMedia key={current.pid} postId={current.pid}/>}
        {memberships && <div className="tf-links">
          <small>Source appearances · {memberships.length}</small>
          {memberships.map(([name, n]) => <Link key={name+n} to={"?section=data."+name+"&row="+n}>{name} [{n}]</Link>)}
          {isPost && <Link to={"?section=normalized.posts&record="+current.pid}>Normalized post</Link>}
        </div>}
        {section.key === "normalized.analytics" && <Statistics value={current.value as Row} />}
        {view === "Fields" ? member ?
          <details className="tf-member-fields"><summary>Account fields and source references</summary>
            <Tree value={current.value} />
          </details> : <Tree value={current.value} /> : <pre>{exact(current.value)}</pre>}
      </article>}
  </>;
}

function Content({ id, section, menu }: {id: string; section: Section; menu: Catalog}) {
  const [data,setData] = useState<unknown>();
  const [error,setError] = useState("");
  const closed = ["restricted","unavailable"].includes(section.status) ||
    (!!section.access && !section.access.inspect);
  useEffect(() => {
    if (closed) return;
    const abort = new AbortController();
    const expiry = section.access?.expires_at;
    const timer = expiry ? window.setTimeout(() => window.location.reload(),
      Math.min(2147483647,Math.max(0,Date.parse(expiry)-Date.now()))) : undefined;
    fetch(api.sourceUrl(id,section.key), {cache:"no-store", signal:abort.signal})
      .then(async response => {
        if (!response.ok || (section.access && (!section.access.decision_id ||
            response.headers.get("X-Review-Decision") !== section.access.decision_id))) {
          throw new Error("Cannot open section. Recheck evidence and permissions.");
        }
        const value = parseSource(await response.text());
        if (!abort.signal.aborted) setData(value);
      }).catch(e => { if (!abort.signal.aborted) setError(e.message); });
    async function recheck() {
      try {
        const next = (await api.catalog(id)).sections.find(s => s.key === section.key);
        if (next?.access?.inspect && (!next.access.inspect_indexed || next.raw_membership_counts) &&
            next.access.decision_id === section.access?.decision_id &&
            next.access.export === section.access?.export) return;
      } catch { /* Remove stale member details if the server cannot verify access. */ }
      if (!abort.signal.aborted) {
        abort.abort();
        setData(undefined);
        setError("Access changed. Recheck permissions before opening this list again.");
      }
    }
    const interval = section.access?.inspect ? window.setInterval(recheck, 15000) : undefined;
    if (section.access?.inspect) window.addEventListener("focus", recheck);
    return () => {
      abort.abort();
      clearTimeout(timer);
      clearInterval(interval);
      window.removeEventListener("focus", recheck);
    };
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
      <Records key={section.access?.decision_id} id={id} section={section} payload={data} menu={menu} />)}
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
  const names = active?.access && active.raw_membership_counts && active.key.startsWith("data.")
    && (active.access.names_basis === "offline_pilot" || !active.access.inspect);
  return <div className="tf-explorer">
    <div className="tf-heading">
      <div><small>@{menu.target} · Investigation integrity · {menu.integrity}</small><h1>All Collected Data</h1></div>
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
              <span>{title(s.key)}{s.status === "restricted" && !(s.access?.inspect_names && s.raw_membership_counts && s.key.startsWith("data.")) && <small> · restricted</small>}</span><b>{label(s)}</b>
            </Link>)}
          </div>;
        })}
      </nav>
      {names ? <MemberNames key={id + ":" + active.key} section={active} id={id} /> :
        active ? <Content key={params.toString()} id={id} section={active} menu={menu}/> :
        <p>Section unavailable here. Choose a dataset from this investigation.</p>}
    </div>
  </div>;
}
