import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, formatUtc } from "../api/client";
import { Card, EmptyState, ErrorBox, Loading, SectionTitle } from "../components/ui";

interface Artifact {
  file_name: string;
  relative_path: string;
  format?: string;
  byte_size?: number;
  modified_at?: string;
  sha256?: string;
  report_version?: string;
  generated_at?: string;
  corrections_applied?: boolean;
}

export function Reports() {
  const { investigationId } = useParams();
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!investigationId) return;
    let cancelled = false;
    api
      .reports(investigationId)
      .then((result) => {
        if (!cancelled) setArtifacts((result.artifacts as unknown as Artifact[]) ?? []);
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

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>Reports</h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Existing generated report versions, listed read-only. Downloading a file never
          regenerates it and never overwrites historical versions.
        </p>
      </header>

      {artifacts.length === 0 ? (
        <EmptyState
          title="No generated report artifacts"
          note="Generate exports from the backend (or the fallback dashboard) to populate this list."
        />
      ) : (
        <>
          <SectionTitle label="Generated Report Artifacts" sub={`${artifacts.length} stored version(s) — read-only`} />
          <Card>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>
                <th className="py-1.5 pr-2 font-semibold">File</th>
                <th className="py-1.5 pr-2 font-semibold">Format</th>
                <th className="py-1.5 pr-2 font-semibold">Version</th>
                <th className="py-1.5 pr-2 font-semibold">Size</th>
                <th className="py-1.5 pr-2 font-semibold">Modified</th>
                <th className="py-1.5 font-semibold">Download</th>
              </tr>
            </thead>
            <tbody>
              {artifacts.map((artifact) => (
                <tr key={artifact.relative_path} className="border-t" style={{ borderColor: "var(--color-line)" }}>
                  <td className="py-1.5 pr-2 font-mono text-xs">{artifact.file_name}</td>
                  <td className="py-1.5 pr-2 text-xs uppercase">{artifact.format ?? "—"}</td>
                  <td className="py-1.5 pr-2 text-xs">{artifact.report_version ?? "—"}</td>
                  <td className="py-1.5 pr-2 text-xs">
                    {artifact.byte_size !== undefined ? `${artifact.byte_size} B` : "—"}
                  </td>
                  <td className="py-1.5 pr-2 text-xs">{formatUtc(artifact.modified_at)}</td>
                  <td className="py-1.5">
                    <a
                      href={api.reportFileUrl(investigationId ?? "", artifact.relative_path)}
                      className="rounded-md px-2 py-1 text-xs font-semibold"
                      style={{ background: "var(--color-accent)", color: "var(--color-accent-ink)" }}
                      download
                    >
                      Download
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </Card>
        </>
      )}
    </div>
  );
}
