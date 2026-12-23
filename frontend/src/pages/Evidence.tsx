import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import { Card, EmptyState, ErrorBox, Loading, MetricCard, PrimaryButton, SectionTitle, SourceLinks, Timestamp } from "../components/ui";
import { EvidenceStatus, type CheckedRecord } from "../components/EvidenceStatus";

interface EvidenceRow extends CheckedRecord {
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
  request_metadata?: Record<string, unknown>;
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
        "Local checks finished. Review individual results below.",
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
          Local checks compare retained files with recorded hashes. Stored capture labels, HTTP results and source provenance are separate.
        </p>
      </header>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <MetricCard label="Integrity" value={integrity.status ?? "—"} />
        <MetricCard label="Evidence records" value={integrity.evidence_count ?? records.length} />
        <MetricCard label="Passed record checks" value={integrity.verified_count ?? "—"} />
        <MetricCard label="Coverage" value={<span className="text-sm">{coverage.summary ?? "—"}</span>} />
      </div>

      <SectionTitle label="Local Re-verification" sub="never calls a provider" />
      <Card>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <PrimaryButton onClick={reverify} disabled={verifying}>
            {verifying ? "Re-verifying…" : "Re-verify stored evidence (local SHA-256)"}
          </PrimaryButton>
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
        <>
          <SectionTitle label="Evidence Records" sub={`${records.length} retained records`} />
          <Card>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>
                <th className="py-1.5 pr-2 font-semibold">Evidence</th>
                <th className="py-1.5 pr-2 font-semibold">Provider</th>
                <th className="py-1.5 pr-2 font-semibold">Retrieved</th>
                <th className="py-1.5 pr-2 font-semibold">Size</th>
                <th className="py-1.5 pr-2 font-semibold">SHA-256</th>
                <th className="py-1.5 pr-2 font-semibold">Source</th>
                <th className="py-1.5 font-semibold">File</th>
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
                    <Link className="tf-evidence-link" to={"../explorer?section=normalized.evidence&record="+encodeURIComponent(record.evidence_id)}>Inspect evidence</Link>
                    <details><summary>Integrity · {record.current_verification?.integrity ?? "NOT_CHECKED"} · Stored · {record.verification_status ?? "Unknown"}</summary>
                      <EvidenceStatus record={record}/>
                    </details>
                    {record.request_metadata?.restricted ? (
                      <div className="mt-0.5 text-[11px] font-semibold" style={{ color: "var(--color-warn-ink)" }}>
                        Restricted · {String(record.request_metadata.dataset ?? "follow-direction details")}
                      </div>
                    ) : null}
                  </td>
                  <td className="py-1.5 pr-2 font-mono text-xs">{record.provider}</td>
                  <td className="py-1.5 pr-2 text-xs"><Timestamp value={record.retrieved_at} /></td>
                  <td className="py-1.5 pr-2 text-xs">{record.byte_size ?? "—"} B</td>
                  <td className="py-1.5 pr-2">
                    <span className="font-mono text-[11px]" title={record.content_sha256}>
                      {(record.content_sha256 ?? "—").slice(0, 16)}…
                    </span>
                  </td>
                  <td className="py-1.5 pr-2">
                    <SourceLinks urls={[record.source_url].filter(Boolean)} limit={1} />
                  </td>
                  <td className="py-1.5">
                    {record.request_metadata?.import_source_sha256 ? (
                      <Link to={"../explorer?section=" + (record.request_metadata.dataset === "source_artifact" ? "original" :
                        record.request_metadata.dataset === "posts" ? "normalized.posts" : "raw." + record.request_metadata.dataset)}>
                        Review in Explorer
                      </Link>
                    ) : record.request_metadata?.restricted ? (
                      <span className="text-xs" style={{ color: "var(--color-muted)" }}>
                        Authorization required
                      </span>
                    ) : (
                      <a
                        className="underline"
                        href={api.evidenceFileUrl(investigationId ?? "", record.evidence_id)}
                        download
                      >
                        Download
                      </a>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </Card>
        </>
      )}

      {coverage.notes && coverage.notes.length > 0 && (
        <>
          <SectionTitle label="Coverage Limitations" />
          <Card>
          <ul className="list-inside list-disc text-sm" style={{ color: "var(--color-body)" }}>
            {coverage.notes.map((note) => (
              <li key={note} className="py-0.5">{note}</li>
            ))}
          </ul>
          </Card>
        </>
      )}
    </div>
  );
}
