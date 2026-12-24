import { useState } from "react";
import { api } from "../api/client";
import { PreviewSwitch, PublicImage } from "../components/Media";
import type { Section } from "./Explorer";

type Member = Record<string, unknown>;
type PreviewState = {decision: string; urls: (string | null)[]};

export function useMemberPreviews(id: string, section: Section) {
  const [data, setData] = useState<PreviewState>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const access = section.access;
  const decision = access?.decision_id;
  const urls = access?.inspect && decision && data?.decision === decision ? data.urls : undefined;

  async function enable(on: boolean) {
    setData(undefined);
    setError("");
    if (!on || !decision || !access?.inspect || busy) return;
    setBusy(true);
    try {
      const result = await api.memberPreviews(id, section.key);
      if (result.decision_id !== decision || !access.expires_at ||
          !(Date.parse(access.expires_at) > Date.now())) throw Error();
      setData({decision, urls:result.avatars});
    } catch {
      setError("Previews unavailable. Recheck inspection permission.");
    } finally { setBusy(false); }
  }
  return {urls, controls: <div className="tf-photo-controls">
    <PreviewSwitch online={!!urls} enable={enable} busy={busy} scope="this list"/>
    {error && <p role="alert">{error}</p>}
    {urls && <small>{urls.filter(Boolean).length} eligible profile images · Protected and unsupported images stay hidden.</small>}
  </div>};
}

export function MemberAvatar({row, src, large=false}: {
  row: Member; src?: string | null; large?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  const name = String(row.displayname || row.username || "Account");
  const eligible = row.protected === false && !row.placeholder_author;
  const state = !eligible ? "Preview restricted" : src === undefined ? "Offline" :
    failed || !src ? "Image unavailable" : "Profile image";
  return <span className={"tf-avatar"+(large?" tf-avatar-large":"")} title={state}>
    {src && !failed && eligible ?
      <PublicImage src={src} alt={name+" profile"} report={result => setFailed(result==="Unavailable")}/> :
      <span aria-label={state}>{Array.from(name.trim())[0]?.toUpperCase() || "—"}</span>}
  </span>;
}

const metrics = [
  ["followersCount","Followers"],["friendsCount","Following"],["statusesCount","Posts"],
  ["mediaCount","Media"],["favouritesCount","Likes"],["listedCount","Listed"],
];

export function MemberSummary({row,src}: {row: Member; src?: string | null}) {
  const flags = [
    row.protected === true && "Protected",
    row.verified === true && "Verified flag",
    row.blue === true && "Blue flag",
  ].filter(Boolean);
  const counts = metrics.filter(([field]) => ["number","bigint"].includes(typeof row[field]));
  const handle = row.username || row.screen_name;
  const name = row.displayname || row.display_name || row.name;
  return <div className="tf-member-detail">
    <div className="tf-identity">
      <MemberAvatar row={row} src={src} large />
      <div>
        <strong dir="auto">{String(name || "Name unavailable")}</strong>
        <div>{handle ? "@"+String(handle) : "Username unavailable"}
          {flags.map(flag => <span className="tf-flag" key={String(flag)}>{flag}</span>)}
        </div>
      </div>
    </div>
    <p dir="auto">{String(row.rawDescription || row.description || row.bio || "No biography recorded")}</p>
    <small>{String(row.location || "Location unavailable")} · Created {String(row.created || row.created_at || "—")}</small>
    <dl className="tf-member-metrics" aria-label="Account details">
      {([["id_str","Account ID"],["protected","Protected"],["verified","Verified"],["blue","Blue"]]).map(([key,label]) =>
        <div key={key}><dt>{label}</dt><dd>{String(row[key] ?? "Unknown")}</dd></div>)}
    </dl>
    {typeof row.url === "string" && <p className="tf-caption break-all">{row.url}</p>}
    {counts.length > 0 && <dl className="tf-member-metrics" aria-label="Member profile metrics">
      {counts.map(([field,label]) => <div key={field}><dt>{label}</dt><dd>{String(row[field])}</dd></div>)}
    </dl>}
  </div>;
}
