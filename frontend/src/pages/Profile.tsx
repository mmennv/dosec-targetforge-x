import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import { Card, EmptyState, ErrorBox, KV, Loading, Timestamp } from "../components/ui";

interface AccountRow {
  account_id?: string | null;
  username?: string | null;
  display_name?: string | null;
  bio?: string | null;
  created_at?: string;
  location?: string;
  website?: string;
  profile_image_url?: string;
  banner_url?: string;
  verified?: boolean | null;
  protected?: boolean | null;
  provider?: string | null;
  collected_at?: string | null;
  source_url?: string | null;
  evidence_id?: string | null;
  metrics?: Record<string, number>;
  missing_fields?: string[];
}

export function Profile() {
  const { investigationId } = useParams();
  const [body, setBody] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!investigationId) return;
    let cancelled = false;
    api
      .profiles(investigationId)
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
  const accounts = (body?.accounts as AccountRow[]) ?? [];

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>Unified Account Profile</h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Account records collected for this investigation with source provenance and
          historical metric snapshots. Conflicting observations are shown separately —
          nothing is silently overwritten.
        </p>
      </header>
      {body?.report_status === "IMPORTED" && <div className="tf-links">
        <Link to="../explorer?section=data.profile">All original profile fields</Link>
        <Link to="../explorer?section=data.about">Extended About</Link>
        <Link to="../explorer?section=reported_totals">Reported totals vs collected samples</Link>
      </div>}
      {((body?.about as Record<string, unknown>[]) ?? []).map(info => (
        <Card key={String(info.id)} title="About this account" subtitle="Provider observations for this account ID">
          {Object.entries(info).filter(([, value]) => value != null).map(([key, value]) =>
            <KV key={key} label={key.replaceAll("_", " ")}>
              {typeof value === "object" ? JSON.stringify(value) : String(value)}
            </KV>)}
        </Card>
      ))}
      {accounts.length === 0 ? (
        <EmptyState title="No account records stored" note="This investigation stored no account data." />
      ) : (
        accounts.map((account, index) => {
          const metrics = (account.metrics as Record<string, number>) ?? {};
          const missing = (account.missing_fields as string[]) ?? [];
          return (
            <Card
              key={String(account.account_id ?? index)}
              title={
                <span className="flex flex-wrap items-center gap-2">
                  <span>@{String(account.username ?? "—")}</span>
                  {account.verified && (
                    <span className="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                      style={{ background: "var(--color-info)", color: "var(--color-info-ink)" }}>
                      verified
                    </span>
                  )}
                  {account.protected && (
                    <span className="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                      style={{ background: "var(--color-warn)", color: "var(--color-warn-ink)" }}>
                      protected
                    </span>
                  )}
                </span>
              }
              subtitle={String(account.display_name ?? "")}
            >
              <dl className="grid grid-cols-1 gap-x-6 md:grid-cols-2">
                <KV label="Numeric account ID">{String(account.account_id ?? "not collected")}</KV>
                <KV label="Provider">{String(account.provider ?? "—")}</KV>
                <KV label="Collected"><Timestamp value={String(account.collected_at ?? "")} /></KV>
                <KV label="Profile URL">{String(account.source_url ?? "—")}</KV>
                <KV label="Created"><Timestamp value={account.created_at ?? ""}/></KV>
                <KV label="Location">{account.location ?? "—"}</KV>
                <KV label="Website">{account.website ?? "—"}</KV>
                <KV label="Profile picture URL">{account.profile_image_url ?? "—"}</KV>
                <KV label="Banner URL">{account.banner_url ?? "—"}</KV>
                <KV label="Bio">{String(account.bio ?? "—")}</KV>
                <KV label="Evidence record">
                  <span className="font-mono text-xs">{String(account.evidence_id ?? "—")}</span>
                </KV>
              </dl>
              <p className="mt-3 text-xs">Profile-reported statistics at collection time · external images are not fetched offline</p>
              <div className="mt-2 grid grid-cols-2 gap-2 md:grid-cols-4">
                {Object.entries(metrics).map(([key, value]) => (
                  <div key={key} className="rounded-md px-3 py-2"
                    style={{ background: "var(--color-canvas)" }}>
                    <div className="text-[11px] font-semibold uppercase tracking-wide"
                      style={{ color: "var(--color-subtle)" }}>
                      {key.replaceAll("_", " ")}
                    </div>
                    <div className="text-lg font-semibold" style={{ color: "var(--color-ink)" }}>
                      {value}
                    </div>
                  </div>
                ))}
              </div>
              {missing.length > 0 && (
                <p className="mt-2 text-xs" style={{ color: "var(--color-muted)" }}>
                  Missing fields (never fabricated): {missing.join(", ")}
                </p>
              )}
            </Card>
          );
        })
      )}
    </div>
  );
}
