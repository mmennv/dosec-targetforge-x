import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { Section } from "./Explorer";

type Name = { name: string | null; username: string | null };
const lists = [
  ["followers", "Followers"],
  ["following", "Following"],
  ["verified_followers", "Verified followers"],
];

export function filterNames(rows: Name[], query: string) {
  const term = query.trim().toLowerCase();
  return rows.filter(row => !term || (row.name ?? "").toLowerCase().includes(term)
    || (row.username && ("@" + row.username).toLowerCase().includes(term)));
}

export function NameTable({ rows }: { rows: Name[] }) {
  const [query, setQuery] = useState("");
  const filtered = filterNames(rows, query);
  return <>
    <div className="tf-tools">
      <input type="search" autoComplete="off" aria-label="Search name or username"
        placeholder="Search name or @username" value={query} onChange={e => setQuery(e.target.value)} />
      <small role="status">{filtered.length} of {rows.length} members</small>
    </div>
    <div className="tf-scroll">
      <table className="tf-names" aria-label="Member names">
        <thead><tr><th>Name</th><th>@Username</th></tr></thead>
        <tbody>{filtered.map((row, index) => <tr key={index}>
          <td><bdi>{row.name || "—"}</bdi></td>
          <td><bdi dir="ltr">{row.username ? "@" + row.username : "—"}</bdi></td>
        </tr>)}</tbody>
      </table>
      {!filtered.length && <p className="p-3">No matching members.</p>}
    </div>
  </>;
}

export function MemberNames({ id, section }: { id: string; section: Section }) {
  const access = section.access!;
  const direction = access.scope.dataset;
  const count = section.raw_membership_counts!;
  const [rows, setRows] = useState<Name[]>();
  const [error, setError] = useState("");
  const candidates = count.name_candidates;
  const pilot = access.names_basis === "offline_pilot";
  const approved = Number.isInteger(candidates) && candidates >= 0 && candidates <= count.normalized
    && access.inspect_names && (pilot || Boolean(access.decision_id && access.expires_at));
  useEffect(() => {
    if (!approved) return;
    const abort = new AbortController();
    const expiry = pilot ? Infinity : Date.parse(access.expires_at ?? "");
    function clear() {
      abort.abort();
      setRows(undefined);
      setError("Names unavailable. Recheck permissions and source integrity.");
    }
    if ((!pilot && !Number.isFinite(expiry)) || expiry <= Date.now()) return clear();
    fetch("/api/v1/investigations/" + encodeURIComponent(id) + "/explorer/names/" +
      encodeURIComponent(direction), { cache: "no-store", mode: "same-origin", redirect: "error", signal: abort.signal })
      .then(async res => {
        if (!res.ok) throw new Error();
        const names = await res.json();
        if (!Array.isArray(names) || names.length !== candidates || Date.now() >= expiry ||
          !names.every(row => row && typeof row.name === "string" && typeof row.username === "string" &&
            Object.keys(row).length === 2)) throw new Error();
        if (!abort.signal.aborted) setRows(names);
      }).catch(() => { if (!abort.signal.aborted) clear(); });
    async function recheck() {
      if (abort.signal.aborted) return;
      try {
        const next = (await api.catalog(id)).sections.find(s => s.key === section.key);
        if (next?.access?.inspect_names && next.access.names_basis === access.names_basis &&
          (pilot || next.access.decision_id === access.decision_id) &&
          next.raw_membership_counts?.normalized === count.normalized &&
          next.raw_membership_counts.name_candidates === candidates && Date.now() < expiry) return;
      } catch { /* Fail closed when a review cannot be revalidated. */ }
      if (!abort.signal.aborted) clear();
    }
    const timer = pilot ? undefined : window.setTimeout(clear, Math.min(2147483647, expiry - Date.now()));
    const interval = window.setInterval(recheck, 15000);
    window.addEventListener("focus", recheck);
    window.addEventListener("pagehide", clear);
    return () => {
      abort.abort();
      clearTimeout(timer);
      clearInterval(interval);
      window.removeEventListener("focus", recheck);
      window.removeEventListener("pagehide", clear);
    };
  }, [approved, pilot, access.names_basis, access.expires_at, access.decision_id, id, direction, count.normalized, candidates, section.key]);
  return <div className="tf-content">
    <small>Local inspection · Names only{pilot && " · Offline pilot"}</small>
    <h2>{lists.find(([key]) => key === direction)?.[1]}</h2>
    <div role="navigation" className="tf-links" aria-label="Relationship lists">
      {lists.map(([key, label]) => <Link key={key} aria-current={direction === key ? "page" : undefined}
        to={"?section=data." + key}>{label}</Link>)}
    </div>
    <div className="tf-sample">
      <div><small>Indexed members</small><strong>{count.normalized}</strong></div>
      <div><small>Profile-reported total</small><strong>{count.reported_total ?? "Not reported"}</strong></div>
      <div><small>Restricted records</small><strong>{count.normalized - (rows?.length ?? 0)}</strong></div>
      <div><small>Visible records</small><strong>{rows?.length ?? 0}</strong></div>
    </div>
    <p className="tf-caption">Eligible for local viewing · {approved && !error ? (rows?.length ?? "Checking") : 0}</p>
    <p className="tf-caption">Coverage · {count.coverage} · Protected · {count.protected ?? "Unknown"} · Unknown privacy · {count.unknown_privacy ?? "Unknown"}
      {Number.isInteger(candidates) && <> · Other exclusions · {count.normalized - candidates - count.protected - count.unknown_privacy}</>}
    </p>
    {!approved && <div className="tf-review">
      <h3>Names restricted</h3>
      <p>Account details restricted · Full local inspection must cover the profile fields
        and membership across the retained pages. Names-only access cannot open profiles.</p>
      <p>{candidates == null ? "Cannot verify the public-only filter." :
        "Records passing the local filter · " + candidates + ". Display requires a documented basis for using the names together with their follow direction on this source."}</p>
      <p>{access.stage === "operator_verification"
        ? "A matching decision needs independent verification before local viewing."
        : "The source terms or an applicable data-use permission must cover private research use of the retained follow links. Profile totals alone cannot establish this."}
        {" "}Protected and unknown accounts stay excluded.</p>
      {access.request && <p>Review receipt · <code>{access.request.receipt}</code></p>}
      {access.inspect ? <p>The existing source review does not grant indexed names access.</p> :
        <ul>{access.missing.filter(m => !m.startsWith("Copy and download")).map(m => <li key={m}>{m}</li>)}</ul>}
      <Link className="tf-action" to={"?section=raw." + direction}>Review requirements</Link>
    </div>}
    {approved && !error && (rows ? <NameTable rows={rows} /> : <p role="status">Checking local access…</p>)}
    {error && <p role="alert">{error}</p>}
    {(!approved || error) && <div className="tf-tools">
      <button onClick={() => window.location.reload()}>Recheck permissions</button>
    </div>}
  </div>;
}
