import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, formatUtc } from "../api/client";
import type { CreditsLedger, InvestigationSummary, ProviderHealth } from "../api/types";
import { Card, EmptyState, ErrorBox, Loading, MetricCard, StatusPill } from "../components/ui";

export function Dashboard() {
  const [investigations, setInvestigations] = useState<InvestigationSummary[]>([]);
  const [ledger, setLedger] = useState<CreditsLedger | null>(null);
  const [health, setHealth] = useState<ProviderHealth[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api.listInvestigations().then((r) => r.investigations),
      api.credits().catch(() => null),
      api.capabilities().then((r) => r.health).catch(() => []),
    ])
      .then(([inv, led, hl]) => {
        if (cancelled) return;
        setInvestigations(inv);
        setLedger(led);
        setHealth(hl);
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
  if (error) return <ErrorBox error={`Failed to load the dashboard: ${error}`} />;

  const storedAccounts = investigations.reduce(
    (total, inv) => total + (inv.records_collected?.accounts ?? 0),
    0,
  );
  const verifiedEvidence = investigations.filter(
    (inv) => inv.evidence_integrity === "VERIFIED",
  ).length;

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>
          Overview
        </h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Stored investigations, verified evidence and provider availability — read from
          retained records only. Nothing on this page contacts a provider or refreshes a
          credit balance.
        </p>
      </header>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <MetricCard label="Investigations" value={investigations.length} />
        <MetricCard label="Stored accounts" value={storedAccounts} />
        <MetricCard label="Evidence-verified" value={`${verifiedEvidence}/${investigations.length}`} />
        <MetricCard
          label="Last known credits"
          value={ledger?.last_observation?.credits_remaining ?? "—"}
          hint={
            ledger?.last_observation
              ? `Recorded ${formatUtc(ledger.last_observation.retrieved_at)} from ${ledger.last_observation.provider}`
              : "No recorded credit observation in retained evidence."
          }
        />
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <Card
          title="Recent investigations"
          subtitle="Stored SQLite rows and their report status — no live refresh."
          className="lg:col-span-2"
        >
          {investigations.length === 0 ? (
            <EmptyState
              title="No investigations stored yet"
              note="Open a stored investigation from the sidebar or start from New Investigation."
            />
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-[11px] uppercase tracking-wide"
                  style={{ color: "var(--color-subtle)" }}>
                  <th className="py-1.5 pr-2 font-semibold">Target</th>
                  <th className="py-1.5 pr-2 font-semibold">Status</th>
                  <th className="py-1.5 pr-2 font-semibold">Provider</th>
                  <th className="py-1.5 pr-2 font-semibold">Records</th>
                  <th className="py-1.5 pr-2 font-semibold">Evidence</th>
                  <th className="py-1.5 font-semibold">Created</th>
                </tr>
              </thead>
              <tbody>
                {investigations.map((inv) => (
                  <tr key={inv.investigation_id} className="border-t"
                    style={{ borderColor: "var(--color-line)" }}>
                    <td className="py-1.5 pr-2">
                      <Link
                        to={`/investigations/${inv.investigation_id}/detail`}
                        className="font-medium"
                      >
                        @{inv.target_username}
                      </Link>
                    </td>
                    <td className="py-1.5 pr-2"><StatusPill status={inv.status} /></td>
                    <td className="py-1.5 pr-2 font-mono text-xs">{inv.provider}</td>
                    <td className="py-1.5 pr-2 text-xs" style={{ color: "var(--color-muted)" }}>
                      {inv.records_collected
                        ? `${inv.records_collected.posts} posts · ${inv.records_collected.evidence} evidence`
                        : "—"}
                    </td>
                    <td className="py-1.5 pr-2">
                      <StatusPill status={inv.evidence_integrity ?? "—"} />
                    </td>
                    <td className="py-1.5 text-xs" style={{ color: "var(--color-muted)" }}>
                      {formatUtc(inv.created_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>

        <div className="flex flex-col gap-5">
          <Card
            title="Provider availability"
            subtitle="Capability status as declared by each registered provider."
          >
            {health.length === 0 ? (
              <EmptyState title="No providers registered" />
            ) : (
              <ul className="flex flex-col gap-2">
                {health.map((provider) => (
                  <li key={provider.provider_id} className="text-sm">
                    <div className="flex items-center gap-2">
                      <StatusPill status={provider.status} />
                      <span className="font-mono text-xs">{provider.provider_id}</span>
                    </div>
                    <p className="mt-1 text-xs" style={{ color: "var(--color-muted)" }}>
                      {provider.detail}
                    </p>
                  </li>
                ))}
              </ul>
            )}
            <Link to="/providers" className="mt-2 inline-block text-xs font-medium">
              Provider Management →
            </Link>
          </Card>

          <Card title="Recorded credits" subtitle="Read from retained evidence only.">
            {ledger?.last_observation ? (
              <div className="text-sm">
                <div className="text-2xl font-bold" style={{ color: "var(--color-ink)" }}>
                  {ledger.last_observation.credits_remaining}
                </div>
                <div className="mt-1 text-xs" style={{ color: "var(--color-muted)" }}>
                  remaining · observed {formatUtc(ledger.last_observation.retrieved_at)} via{" "}
                  {ledger.last_observation.provider} · verified historical consumption{" "}
                  {ledger.total_verified_charged ?? "—"}
                </div>
              </div>
            ) : (
              <p className="text-sm" style={{ color: "var(--color-muted)" }}>
                No recorded credit observation.
              </p>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
