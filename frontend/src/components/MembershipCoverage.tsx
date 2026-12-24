import { Card, MetricCard, StatusPill } from "./ui";

export interface MemberCounts {
  parsed: number;
  normalized: number;
  protected: number;
  unknown_privacy: number;
  name_candidates: number;
  appearances: number;
  reported_total: number | null;
  coverage: "partial" | "empty";
}

export interface MembershipSummary {
  datasets: Record<string, MemberCounts>;
  unique_accounts: number;
  observations: number;
  directed_edges: number;
  incoming: number;
  outgoing: number;
}

export function MembershipCoverage({ summary }: { summary: MembershipSummary }) {
  return <Card title="Imported follow network" subtitle="Restricted member details · Counts from retained pages only">
    <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
      <MetricCard label="Unique members" value={summary.unique_accounts} hint={summary.observations+" raw appearances"}/>
      <MetricCard label="Directed follows" value={summary.directed_edges} />
      <MetricCard label="Incoming" value={summary.incoming} />
      <MetricCard label="Outgoing" value={summary.outgoing} />
    </div>
    <div className="overflow-x-auto">
      <table className="mt-2 w-full text-left text-sm">
        <thead><tr>{["List","Parsed rows","Normalized members","Profile total","Coverage"].map(label =>
          <th key={label} className="py-2 pr-4 font-medium">{label}</th>)}</tr></thead>
        <tbody>{Object.entries(summary.datasets).map(([key, group]) =>
          <tr key={key} className="border-t" style={{borderColor:"var(--color-line)"}}>
            <th scope="row" className="py-2 pr-4 font-normal capitalize">{key.replaceAll("_"," ")}</th>
            <td>{group.parsed}</td><td>{group.normalized}</td><td>{group.reported_total ?? "Not reported"}</td>
            <td><StatusPill status={group.coverage}/></td>
          </tr>)}</tbody>
      </table>
    </div>
    <p className="mt-3 text-xs" style={{color:"var(--color-muted)"}}>
      Lists can overlap. Each ordered pair counts once. Verified followers count as incoming.
      An unobserved follow remains unknown.
    </p>
  </Card>;
}
