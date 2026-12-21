import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import { Card, EmptyState, ErrorBox, Loading, MetricCard, SourceLinks, Timestamp } from "../components/ui";

interface EvidenceRow {
  evidence_id: string;
  provider: string;
  source_url: string;
  endpoint: string;
  retrieved_at?: string | null;
  http_status?: number | null;
  content_sha256?: string;
  byte_size?: number;
  stored_path?: string;
  verification_status?: string;
  missing_fields?: string[];
  notes?: string[];
}

export function Evidence() {
  const { investigationId } = useParams();
  const [body, setBody] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [verifying, setVerifying] = useState(false);
  const [verifyResult, setVerifyResult] = useState<string | null>(null);

  useEffect(() => {
    if (!investigationId) return;
    let cancelled = false;
    api
      .evidence(investigationId)
      .then((result) => {
        if (!cancelled) setBody(result);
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

  const records = (body?.evidence as EvidenceRow[]) ?? [];
  const integrity = (body?.integrity as { status: string; verified_count?: number; evidence_count?: number }) ?? {};
  const coverage = (body?.coverage as { summary?: string; notes?: string[] }) ?? {};

  async function reverify() {
    if (!investigationId) return;
    setVerifying(true);
    setVerifyResult(null);
    try {
      await api.verifyEvidence(investigationId);
      const fresh = await api.evidence(investigationId);
      setBody(fresh);
      setVerifyResult(
        `Re-verification finished: all retained evidence records were re-hashed locally.`,
      );
    } catch (exc) {
      setVerifyResult(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setVerifying(false);
    }
  }

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>Evidence Center</h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Retained response metadata with SHA-256 integrity checks. Verification is
          entirely local: it proves the retained bytes still match the hashes recorded at
          collection time — it never calls a provider.
        </p>
      </header>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <MetricCard label="Integrity" value={integrity.status ?? "—"} />
        <MetricCard label="Evidence records" value={integrity.evidence_count ?? records.length} />
        <MetricCard label="Verified" value={integrity.verified_count ?? "—"} />
        <MetricCard label="Coverage" value={<span className="text-sm">{coverage.summary ?? "—"}</span>} />
      </div>

      <Card title="Local re-verification">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <button
            type="button"
            onClick={reverify}
            disabled={verifying}
            className="rounded-md px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
            style={{ background: "var(--color-accent)" }}
          >
            {verifying ? "Re-verifying…" : "Re-verify stored evidence (local SHA-256)"}
          </button>
          <span className="text-xs" style={{ color: "var(--color-muted)" }}>
            Re-hashes retained files and re-checks references on this machine. Never
            modifies evidence bytes, hashes or timestamps.
          </span>
        </div>
        {verifyResult && (
          <div className="mt-3 rounded-md border px-3 py-2 text-sm"
            style={{ borderColor: "var(--color-line)", background: "var(--color-canvas)", color: "var(--color-body)" }}>
            {verifyResult}
          </div>
        )}
      </Card>

      {records.length === 0 ? (
        <EmptyState title="No evidence records stored" />
      ) : (
        <Card title="Evidence records" subtitle="One row per captured provider response.">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>
                <th className="py-1.5 pr-2 font-semibold">Evidence</th>
                <th className="py-1.5 pr-2 font-semibold">Provider</th>
                <th className="py-1.5 pr-2 font-semibold">Retrieved</th>
                <th className="py-1.5 pr-2 font-semibold">Size</th>
                <th className="py-1.5 pr-2 font-semibold">SHA-256</th>
                <th className="py-1.5 font-semibold">Source</th>
              </tr>
            </thead>
            <tbody>
              {records.map((record) => (
                <tr key={record.evidence_id} className="border-t align-top" style={{ borderColor: "var(--color-line)" }}>
                  <td className="py-1.5 pr-2">
                    <div className="font-mono text-xs">{record.evidence_id}</div>
                    <div className="text-[11px]" style={{ color: "var(--color-subtle)" }}>
                      {record.endpoint} · HTTP {record.http_status ?? "—"}
                    </div>
                  </td>
                  <td className="py-1.5 pr-2 font-mono text-xs">{record.provider}</td>
                  <td className="py-1.5 pr-2 text-xs"><Timestamp value={record.retrieved_at} /></td>
                  <td className="py-1.5 pr-2 text-xs">{record.byte_size ?? "—"} B</td>
                  <td className="py-1.5 pr-2">
                    <span className="font-mono text-[11px]" title={record.content_sha256}>
                      {(record.content_sha256 ?? "—").slice(0, 16)}…
                    </span>
                  </td>
                  <td className="py-1.5">
                    <SourceLinks urls={[record.source_url].filter(Boolean)} limit={1} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {coverage.notes && coverage.notes.length > 0 && (
        <Card title="Coverage limitations">
          <ul className="list-inside list-disc text-sm" style={{ color: "var(--color-body)" }}>
            {coverage.notes.map((note) => (
              <li key={note} className="py-0.5">{note}</li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
