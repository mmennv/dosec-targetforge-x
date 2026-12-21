import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import type { Report } from "../api/types";
import { Card, EmptyState, ErrorBox, KV, Loading, MetricCard, StatusPill, Timestamp } from "../components/ui";

export function InvestigationDetail() {
  const { investigationId } = useParams();
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!investigationId) return;
    let cancelled = false;
    setLoading(true);
    api
      .report(investigationId)
      .then((body) => {
        if (!cancelled) setReport(body);
      })
      .catch((exc: Error) => {
        if (!cancelled) setError(exc.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [investigationId]);

  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  if (!report) return <EmptyState title="No stored report for this investigation" />;

  const investigation = report.investigation as Record<string, unknown>;
  const collection = report.collection as Record<string, unknown>;
  const records = collection.records_collected as
    | Record<string, number>
    | undefined;
  const integrity = report.evidence_integrity;
  const limitations = (report.limitations as string[]) ?? [];
  const target = String(investigation.target_username ?? "—");

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>
          Investigation · @{target}
        </h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          {investigationId} · {String(investigation.provider ?? "—")}
        </p>
      </header>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <MetricCard label="Status" value={<StatusPill status={report.report_status} />} />
        <MetricCard label="Evidence integrity" value={<StatusPill status={integrity.status} />} />
        <MetricCard label="Accounts" value={records?.accounts ?? 0} />
        <MetricCard label="Posts" value={records?.posts ?? 0} />
        <MetricCard label="Interactions" value={records?.interactions ?? 0} />
        <MetricCard label="Evidence records" value={records?.evidence ?? 0} />
        <MetricCard label="Complete for scope" value={report.is_complete ? "Yes" : "No"} />
        <MetricCard
          label="Target URL"
          value={<span className="text-sm">{String(investigation.target_url ?? "—")}</span>}
        />
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card title="Stored metadata">
          <dl>
            <KV label="Created"><Timestamp value={String(investigation.created_at ?? "")} /></KV>
            <KV label="Completed"><Timestamp value={String(investigation.completed_at ?? "")} /></KV>
            <KV label="Requested limit">{String(investigation.requested_limit ?? "—")}</KV>
            <KV label="Provider">{String(investigation.provider ?? "—")}</KV>
            <KV label="Status">{String(investigation.status ?? "—")}</KV>
          </dl>
        </Card>
        <Card
          title="Collection runs"
          subtitle="Per-run status and recorded error conditions, exactly as stored."
        >
          {(() => {
            const runs = (collection.runs as Record<string, unknown>[]) ?? [];
            if (runs.length === 0) {
              return <EmptyState title="No collection runs recorded" />;
            }
            return (
              <ul className="flex flex-col gap-2 text-sm">
                {runs.map((run, index) => (
                  <li key={String(run.run_id ?? index)} className="flex items-center gap-2">
                    <StatusPill status={String(run.status ?? "—")} />
                    <span className="text-xs" style={{ color: "var(--color-muted)" }}>
                      {String(run.run_id ?? "")} · {String(run.provider ?? "")} ·{" "}
                      {String(run.error_code ?? "no error code")}
                    </span>
                  </li>
                ))}
              </ul>
            );
          })()}
        </Card>
      </div>

      <Card title="Known limitations" subtitle="Stored with the investigation — never removed.">
        {limitations.length === 0 ? (
          <p className="text-sm" style={{ color: "var(--color-muted)" }}>
            No limitations recorded.
          </p>
        ) : (
          <ul className="list-inside list-disc text-sm" style={{ color: "var(--color-body)" }}>
            {limitations.map((limitation) => (
              <li key={limitation} className="py-0.5">{limitation}</li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
