import { useEffect, useState } from "react";
import { api, formatUtc } from "../api/client";
import type { ProviderCapabilityReport } from "../api/types";
import { Card, EmptyState, ErrorBox, Loading, SectionTitle, StatusPill } from "../components/ui";

function CapabilityRow({
  report,
}: {
  report: ProviderCapabilityReport;
}) {
  return (
    <>
      <SectionTitle label="Provider" sub={`${report.provider_id} — ${report.display_name}`} />
      <Card>
      <div className="mb-3 flex items-center gap-2">
        <StatusPill status={report.status} />
        <span className="font-mono text-sm">{report.provider_id}</span>
      </div>
      <div className="mb-3 flex flex-wrap gap-2">
        {report.notes.map((note) => (
          <span key={note} className="rounded-md px-2 py-1 text-[11px]"
            style={{ background: "var(--color-canvas)", color: "var(--color-muted)" }}>
            {note}
          </span>
        ))}
      </div>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-[11px] uppercase tracking-wide"
            style={{ color: "var(--color-subtle)" }}>
            <th className="py-1.5 pr-2 font-semibold">Capability</th>
            <th className="py-1.5 pr-2 font-semibold">Supported</th>
            <th className="py-1.5 pr-2 font-semibold">Permitted</th>
            <th className="py-1.5 pr-2 font-semibold">Zero cost</th>
            <th className="py-1.5 font-semibold">Status / reason</th>
          </tr>
        </thead>
        <tbody>
          {report.capabilities.map((cap) => (
            <tr key={cap.name} className="border-t" style={{ borderColor: "var(--color-line)" }}>
              <td className="py-1.5 pr-2 font-medium">{cap.name}</td>
              <td className="py-1.5 pr-2">{cap.supported ? "✓" : "✗"}</td>
              <td className="py-1.5 pr-2">{cap.permitted ? "✓" : "✗"}</td>
              <td className="py-1.5 pr-2">{cap.zero_cost ? "✓" : "✗"}</td>
              <td className="py-1.5 text-xs" style={{ color: "var(--color-muted)" }}>
                {cap.reason}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {report.limitations.length > 0 && (
        <div className="mt-3 rounded-md border px-3 py-2 text-xs"
          style={{ borderColor: "var(--color-warn)", background: "var(--color-warn)",
                   color: "var(--color-warn-ink)" }}>
          {report.limitations.map((limitation) => (
            <p key={limitation} className="mb-1 last:mb-0">{limitation}</p>
          ))}
        </div>
      )}
      <div className="mt-2 text-[11px]" style={{ color: "var(--color-subtle)" }}>
        Checked {formatUtc(report.checked_at)} · source kind: {report.source_kind}
      </div>
      </Card>
    </>
  );
}

export function ProviderManagement() {
  const [reports, setReports] = useState<ProviderCapabilityReport[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    api
      .capabilities()
      .then((body) => {
        if (!cancelled) setReports(body.providers);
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
  }, []);

  if (loading) return <Loading />;
  if (error) return <ErrorBox error={`Failed to load provider status: ${error}`} />;

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>
          Provider Management
        </h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Live capability and authorization status per provider. A capability is usable
          only when supported, permitted, documented and zero-cost — and even then
          collections stay bounded, explicit and evidence-backed.
        </p>
      </header>
      {reports.length === 0 ? (
        <EmptyState title="No providers registered" />
      ) : (
        reports.map((report) => (
          <CapabilityRow key={report.provider_id} report={report} />
        ))
      )}
    </div>
  );
}
