import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { DatasetExportRow, DatasetSummary, ImportManifest, Report } from "../api/types";
import { Card, EmptyState, ErrorBox, KV, Loading, MetricCard, PrimaryButton, SecondaryButton, SectionTitle, StatusPill, Timestamp } from "../components/ui";

interface RunRow {
  run_id?: string;
  status?: string;
  provider?: string;
  error_code?: string | null;
}

export function InvestigationDetail() {
  const { investigationId } = useParams();
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionPending, setActionPending] = useState("");
  const [actionCancelled, setActionCancelled] = useState(false);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [manifest, setManifest] = useState<ImportManifest | null>(null);
  const [exports, setExports] = useState<DatasetExportRow[]>([]);
  const [restricted, setRestricted] = useState<string[]>([]);

  useEffect(() => {
    if (!investigationId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setReport(null);
    setActionPending("");
    setActionCancelled(false);
    setActionNotice(null);
    setActionError(null);
    setManifest(null);
    setExports([]);
    setRestricted([]);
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
    api.importManifest(investigationId)
      .then((body) => {
        if (!cancelled) setManifest(body);
      })
      .catch(() => {
        if (!cancelled) setManifest(null);
      });
    api.datasetExports(investigationId)
      .then((body) => {
        if (!cancelled) {
          setExports(body.datasets);
          setRestricted(body.restricted);
        }
      })
      .catch(() => {
        if (!cancelled) setExports([]);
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
  const records = (collection.records_collected as Record<string, number> | undefined) ?? {};
  const integrity = report.evidence_integrity;
  const limitations = (report.limitations as string[]) ?? [];
  const runs = (collection.runs as RunRow[]) ?? [];
  const datasets = (collection.datasets as DatasetSummary[] | undefined) ?? [];
  const requestedDatasets =
    (collection.datasets_requested as Record<string, number> | undefined) ?? {};
  const datasetLimits =
    (investigation.dataset_limits as Record<string, number> | undefined) ?? {};
  const target = String(investigation.target_username ?? "—");
  const status = report.report_status;
  const rawCounts = (manifest?.counts?.raw_datasets ?? {}) as Record<string, number>;
  const unique = (manifest?.counts?.unique_normalized ?? {}) as Record<string, number>;
  const datasetLimitText = Object.keys(datasetLimits).length > 0
    ? Object.entries(datasetLimits).map(([name, value]) => `${name} ${value}`).join(" · ")
    : "Legacy profile + posts only";
  const providerId = String(investigation.provider ?? "");
  const attribution = (report.source_attribution as {
    providers?: { provider_id?: string; status?: string }[];
    provider_health?: { provider_id?: string; status?: string }[];
  } | undefined) ?? {};
  const twscrapeStatus = [
    ...(attribution.provider_health ?? []),
    ...(attribution.providers ?? []),
  ].find((item) => item.provider_id === "twscrape" && item.status)?.status;
  const canResume = providerId === "twscrape" && !["IMPORTED", "FULL_LIVE_SUCCESS"].includes(status);
  const twscrapeUnavailable =
    canResume && twscrapeStatus !== undefined && !["AVAILABLE", "PARTIAL"].includes(twscrapeStatus);

  async function resumeCollection() {
    if (!investigationId || actionPending) return;
    const key = crypto.randomUUID();
    setActionPending(key);
    setActionCancelled(false);
    setActionError(null);
    setActionNotice(null);
    try {
      const outcome = await api.recollectInvestigation(investigationId, {
        provider_id: "twscrape",
        idempotency_key: key,
      });
      setActionNotice(
        `Collection finished: ${outcome.run.status}` +
        `${outcome.run.error_code ? ` · ${outcome.run.error_code}` : ""}.`,
      );
    } catch (exc) {
      setActionError((exc as Error).message);
    } finally {
      setActionPending("");
    }
    try {
      setReport(await api.report(investigationId));
    } catch (exc) {
      setActionError((exc as Error).message);
    }
  }

  async function cancelCollection() {
    if (!actionPending) return;
    try {
      const response = await api.cancelCollection(actionPending);
      if (response.cancel_requested) setActionCancelled(true);
      else setActionError("No matching active collection. Wait for the result or retry cancellation.");
    } catch (exc) {
      setActionError((exc as Error).message);
    }
  }

  const phases = [
    { label: "Scope stored", done: true, note: `@${target} · limit ${String(investigation.requested_limit ?? "—")}` },
    {
      label: status === "IMPORTED" ? "Offline import" : "Collection",
      done: status !== "BLOCKED",
      note: `provider ${String(investigation.provider ?? "—")} · ${status}`,
      running: status === "RUNNING",
    },
    { label: "Evidence integrity", done: integrity.status === "VERIFIED", note: integrity.status },
    { label: "Analysis", done: status === "FULL_LIVE_SUCCESS" || status === "IMPORTED", note: "content, corrections, conversations" },
    { label: "Relationship graph", done: status === "FULL_LIVE_SUCCESS" || status === "IMPORTED", note: `${report.graph.metadata.edge_count} edges recorded` },
    { label: "Findings", done: true, note: "classifications require analyst review" },
    { label: "Generated reports", done: true, note: "listed read-only on the Reports screen" },
  ];

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <header>
          <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>
            • Target Subject · {investigationId}
          </h1>
          <p className="text-sm" style={{ color: "var(--color-muted)" }}>
            @{target} · {String(investigation.provider ?? "—")}
          </p>
        </header>
        <div className="flex items-center gap-2">
          <Link className="rounded-md bg-select px-3 py-2 text-sm" to="../explorer">All Collected Data →</Link>
          <StatusPill status={status} />
          <StatusPill status={integrity.status} />
        </div>
      </div>

      {(canResume || actionNotice || actionError) && (
        <Card
          title="Resume collection"
          subtitle="Uses the verified durable checkpoint when present; otherwise starts a new bounded twscrape run. Same live guards apply."
        >
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {canResume && (
                <PrimaryButton disabled={!!actionPending || twscrapeUnavailable} onClick={resumeCollection}>
                  {actionPending ? "Resuming…" : "Resume collection"}
                </PrimaryButton>
              )}
              {actionPending && (
                <SecondaryButton disabled={actionCancelled} onClick={cancelCollection}>
                  {actionCancelled ? "Stopping after current operation…" : "Cancel collection"}
                </SecondaryButton>
              )}
              {twscrapeUnavailable && (
                <span className="text-xs" style={{ color: "var(--color-muted)" }}>
                  twscrape is {twscrapeStatus} on this server. Check operator approval and provider status before resuming.
                </span>
              )}
            </div>
            {actionNotice && (
              <p className="text-sm" style={{ color: "var(--color-body)" }}>{actionNotice}</p>
            )}
            {actionError && <ErrorBox error={actionError} />}
          </div>
        </Card>
      )}

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
        <div className="flex flex-col gap-5 xl:col-span-2">
          <div>
            <SectionTitle label="Pipeline Phases" sub="stored workflow state — never fabricated" />
            <Card>
              <ol className="flex flex-col gap-1.5">
                {phases.map((phase) => (
                  <li key={phase.label}
                    className="flex items-center gap-3 rounded-md px-3 py-2"
                    style={{
                      background: phase.done ? "var(--color-accent)" : "var(--color-card-alt)",
                    }}>
                    <span className="w-40 shrink-0 text-sm font-semibold"
                      style={{ color: phase.done ? "var(--color-accent-ink)" : "var(--color-muted)" }}>
                      {phase.label}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-xs"
                      style={{ color: phase.done ? "var(--color-accent-ink)" : "var(--color-subtle)" }}>
                      {phase.note}
                    </span>
                    <span className="text-xs"
                      style={{ color: phase.done ? "var(--color-accent-ink)" : "var(--color-subtle)" }}>
                      {phase.done ? "✓" : "·"}
                    </span>
                  </li>
                ))}
              </ol>
            </Card>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <MetricCard label="Accounts" value={records.accounts ?? 0} />
            <MetricCard label="Posts" value={records.posts ?? 0} />
            <MetricCard label="Interactions" value={records.interactions ?? 0} />
            <MetricCard label="Evidence records" value={records.evidence ?? 0} />
          </div>

          {manifest && (
            <Card>
              <SectionTitle label="Imported sample" sub="Original section sizes overlap. Profile totals describe the account at collection time." />
              <p className="mb-2 text-sm">
                {unique.posts} distinct posts · {unique.target_authored_posts} target-authored · {unique.posts - unique.target_authored_posts} other or unattributed
              </p>
              <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
                {Object.entries(rawCounts).map(([name, count]) => (
                  <div key={name} className="flex justify-between gap-2">
                    <dt><Link to={"../explorer?section=data." + name}>{name.replaceAll("_", " ")}</Link></dt>
                    <dd>{count}{restricted.includes(name) && " · members restricted"}</dd>
                  </div>
                ))}
              </dl>
            </Card>
          )}

          <div>
            <SectionTitle label="Collected Datasets" sub="Latest run · memberships overlap and cannot be added as unique records" />
            <Card>
              {datasets.length === 0 ? (
                <EmptyState
                  title="No verified dataset details available"
                  note="Check the latest run and evidence verification. Legacy investigations may only have profile and post records."
                />
              ) : (
                <div className="flex flex-col gap-2">
                  {datasets.map((dataset) => {
                    const requested = dataset.requested_limit
                      ?? requestedDatasets[dataset.dataset]
                      ?? "—";
                    const details = [
                      dataset.stop_reason ? `stop: ${dataset.stop_reason}` : null,
                      dataset.mode ? `mode: ${dataset.mode}` : null,
                      dataset.query ? `query: ${dataset.query}` : null,
                    ].filter(Boolean).join(" · ");
                    return (
                      <div key={dataset.dataset}
                        className="rounded-md px-3 py-2"
                        style={{ background: "var(--color-card-alt)" }}>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="min-w-28 text-xs font-semibold capitalize"
                            style={{ color: "var(--color-body)" }}>
                            {dataset.dataset.replaceAll("_", " ")}
                          </span>
                          <StatusPill status={dataset.status} />
                          <span className="ml-auto font-mono text-xs"
                            style={{ color: "var(--color-ink)" }}>
                            {status === "IMPORTED" ? (dataset.status === "restricted"
                              ? "Member details withheld" : (dataset.collected_count ?? 0) + " in imported sample")
                              : (dataset.collected_count ?? 0) + " collected / " + requested + " requested"}
                          </span>
                        </div>
                        {Boolean(dataset.items?.length) && (
                          <details className="mt-2 text-xs">
                            <summary className="cursor-pointer">Inspect records and evidence</summary>
                            {dataset.items?.map((item, index) => (
                              <dl key={index} className="my-2 border-t py-2">
                                {Object.entries(item).map(([field, value]) => (
                                  <div key={field} className="grid grid-cols-3 gap-2 py-0.5">
                                    <dt className="break-words">{field.replaceAll("_", " ")}</dt>
                                    <dd className="col-span-2 break-all" dir="auto">
                                      {field === "url" && typeof value === "string" && /^https?:\/\//.test(value)
                                        ? <a href={value} rel="noopener noreferrer" target="_blank">{value}</a>
                                        : value == null ? "Unknown" : typeof value === "object"
                                        ? JSON.stringify(value) : String(value)}
                                    </dd>
                                  </div>
                                ))}
                              </dl>
                            ))}
                          </details>
                        )}
                        {(details || dataset.error_message || dataset.error_code) && (
                          <div className="mt-1.5 text-xs" style={{ color: "var(--color-muted)" }}>
                            {details}
                            {dataset.error_code && (
                              <span className="ml-2 font-mono" style={{ color: "var(--color-warn-ink)" }}>
                                {dataset.error_code}
                              </span>
                            )}
                            {dataset.error_message && (
                              <div className="mt-0.5" style={{ color: "var(--color-subtle)" }}>
                                {dataset.error_message}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </Card>
          </div>

          <div>
            <SectionTitle label="Stored Metadata" />
            <Card>
              <dl className="grid grid-cols-1 gap-x-6 md:grid-cols-2">
                <KV label="Created"><Timestamp value={String(investigation.created_at ?? "")} /></KV>
                <KV label="Completed"><Timestamp value={String(investigation.completed_at ?? "")} /></KV>
                <KV label="Requested limit">{String(investigation.requested_limit ?? "—")}</KV>
                <KV label="Dataset limits">{datasetLimitText}</KV>
                <KV label="Provider">{String(investigation.provider ?? "—")}</KV>
                <KV label="Status">{String(investigation.status ?? "—")}</KV>
                <KV label="Complete for scope">{report.is_complete ? "Yes" : "No"}</KV>
              </dl>
            </Card>
          </div>

          <div>
            <SectionTitle label="Collection Runs" sub="exactly as stored" />
            <Card>
              {runs.length === 0 ? (
                <EmptyState title="No collection runs recorded" />
              ) : (
                <ul className="flex flex-col gap-2 text-sm">
                  {runs.map((run, index) => (
                    <li key={String(run.run_id ?? index)}
                      className="flex items-center gap-2 rounded-md px-3 py-1.5"
                      style={{ background: "var(--color-card-alt)" }}>
                      <StatusPill status={String(run.status ?? "—")} />
                      <span className="font-mono text-xs" style={{ color: "var(--color-body)" }}>
                        {String(run.run_id ?? "")}
                      </span>
                      <span className="text-xs" style={{ color: "var(--color-muted)" }}>
                        {String(run.provider ?? "")} · {String(run.error_code ?? "no error code")}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>

          <div>
            <SectionTitle label="Known Limitations" sub="stored with the investigation — never removed" />
            <Card>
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
        </div>

        <div className="flex flex-col gap-5">
          <div>
            <SectionTitle label="Stored records" sub="investigation totals" />
            <Card>
              <div className="flex flex-col gap-2">
                {[
                  ["Posts", records.posts ?? 0],
                  ["Interactions", records.interactions ?? 0],
                  ["Accounts", records.accounts ?? 0],
                  ["Evidence", records.evidence ?? 0],
                ].map(([label, value]) => (
                  <div key={label} className="flex items-baseline justify-between rounded-md px-3 py-2"
                    style={{ background: "var(--color-card-alt)" }}>
                    <span className="text-[11px] font-semibold uppercase tracking-wide"
                      style={{ color: "var(--color-muted)" }}>
                      {label}
                    </span>
                    <span className="text-2xl font-bold" style={{ color: "var(--color-ink)" }}>
                      {value}
                    </span>
                  </div>
                ))}
              </div>
            </Card>
          </div>
          <div>
            <SectionTitle label="Evidence Integrity" />
            <Card>
              <dl>
                <KV label="Status">{integrity.status}</KV>
                <KV label="Verified / total">
                  {integrity.verified_count ?? "—"} / {integrity.evidence_count ?? "—"}
                </KV>
              </dl>
            </Card>
          </div>
          <div>
            <SectionTitle label="Graph Snapshot" sub="metadata only" />
            <Card>
              <dl>
                <KV label="Nodes">{report.graph.metadata.node_count}</KV>
                <KV label="Edges">{report.graph.metadata.edge_count}</KV>
                <KV label="Edge verification">{report.graph.metadata.edge_verification ?? "—"}</KV>
                <KV label="Every edge has evidence">
                  {report.graph.metadata.every_edge_has_evidence ? "Yes" : "No"}
                </KV>
              </dl>
            </Card>
          </div>
          {manifest && (
            <div>
              <SectionTitle label="Imported Source" sub="offline twscrape aggregate import" />
              <Card>
                <dl>
                  <KV label="File">{manifest.source.filename}</KV>
                  <KV label="SHA-256">
                    <span className="font-mono text-[11px]" title={manifest.source.sha256}>
                      {manifest.source.sha256.slice(0, 16)}…
                    </span>
                  </KV>
                  <KV label="Imported"><Timestamp value={manifest.imported_at} /></KV>
                  <KV label="Collected"><Timestamp value={manifest.collection?.collected_at_utc ?? ""} /></KV>
                  <KV label="Provenance verified">
                    {manifest.verification?.provenance?.every((item) => item.verified) ? "Yes" : "Some mismatch"}
                  </KV>
                  <KV label="Evidence valid">
                    {manifest.verification?.evidence_all_valid ? "Yes" : "No"}
                  </KV>
                  <KV label="Warnings">{manifest.warnings?.length ?? 0}</KV>
                </dl>
              </Card>
            </div>
          )}
          <div>
            <SectionTitle label="Dataset Exports" sub="JSON · provenance and coverage included" />
            <Card>
              {exports.length === 0 ? (
                <p className="text-sm" style={{ color: "var(--color-muted)" }}>
                  No dataset exports available.
                </p>
              ) : (
                <ul className="flex flex-col gap-1 text-sm">
                  {exports.map((item) => (
                    <li key={item.name}>
                      <a className="underline" href={api.datasetExportUrl(investigationId ?? "", item.name)} download>
                        {item.name.replaceAll("_", " ")}.json
                      </a>
                      <span className="ml-2 text-xs" style={{ color: "var(--color-muted)" }}>
                        {item.byte_size} B
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {restricted.length > 0 && (
                <p className="mt-2 text-xs" style={{ color: "var(--color-warn-ink)" }}>
                  Restricted datasets ({restricted.join(", ")}) export only their restriction
                  status; the raw artifact stays retained server-side.
                </p>
              )}
            </Card>
          </div>
        </div>
      </div>
    </div>
  );
}
