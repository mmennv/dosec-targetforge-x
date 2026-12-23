import { MediaProvider } from "./Media";
import { NavLink, Outlet, useParams } from "react-router-dom";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { CreditsLedger, InvestigationSummary } from "../api/types";
import { StatusPill } from "./ui";

const NAV = [
  { to: "/", label: "Dashboard", end: true },
  { to: "/new", label: "New Investigation" },
  { to: "/providers", label: "Provider Management" },
];

const INVESTIGATION_NAV = [
  { path: "detail", label: "Overview" },
  { path: "explorer", label: "All Collected Data" },
  { path: "profile", label: "Unified Profile" },
  { path: "posts", label: "Posts Explorer" },
  { path: "media", label: "Media Gallery" },
  { path: "conversations", label: "Replies & Conversations" },
  { path: "network", label: "Network Intelligence" },
  { path: "evidence", label: "Evidence Center" },
  { path: "reports", label: "Reports & JSON" },
];

export function Layout() {
  const { investigationId } = useParams();
  const [investigations, setInvestigations] = useState<InvestigationSummary[]>([]);
  const [ledger, setLedger] = useState<CreditsLedger | null>(null);
  const [providers, setProviders] = useState<
    { provider_id: string; status: string }[]
  >([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api.listInvestigations().then((r) => r.investigations),
      api.credits().catch(() => null),
      api.capabilities().then((r) => r.health.map((h) => ({
        provider_id: h.provider_id,
        status: h.status,
      }))).catch(() => []),
    ])
      .then(([inv, led, prov]) => {
        if (cancelled) return;
        setInvestigations(inv);
        setLedger(led);
        setProviders(prov);
      })
      .catch((exc: Error) => {
        if (!cancelled) setError(exc.message);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="flex h-full" style={{ background: "var(--color-canvas)" }}>
      <aside className="hidden h-full w-60 shrink-0 md:flex flex-col gap-1 overflow-y-auto px-3 py-4"
        style={{ background: "var(--color-sidebar)", color: "var(--color-sidebar-ink)" }}>
        <div className="px-2 pb-3">
          <div className="text-lg font-extrabold leading-none tracking-tight"
            style={{ color: "#ffffff" }}>
            DO<span style={{ color: "var(--color-coral)" }}>SEC</span>
          </div>
          <div className="mt-1 text-sm font-bold uppercase tracking-widest"
            style={{ color: "var(--color-sidebar-muted)" }}>
            TargetForge
          </div>
          <div className="mt-1 text-[11px]" style={{ color: "var(--color-sidebar-muted)" }}>
            X OSINT · evidence-backed · offline-first
          </div>
        </div>
        <nav className="flex flex-col gap-0.5">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                `rounded-md px-2 py-1.5 text-sm ${
                  isActive ? "font-semibold" : "hover:text-white"
                }`
              }
              style={({ isActive }) => ({
                background: isActive ? "var(--color-accent)" : undefined,
                color: isActive ? "var(--color-accent-ink)" : "var(--color-sidebar-muted)",
              })}
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
        {investigations.length > 0 && (
          <>
            <div className="mt-4 px-2 text-[11px] font-semibold uppercase tracking-wide"
              style={{ color: "var(--color-sidebar-muted)" }}>
              Stored investigations
            </div>
            <nav className="flex flex-col gap-0.5">
              {investigations.map((inv) => {
                const active = inv.investigation_id === investigationId;
                return (
                  <NavLink
                    key={inv.investigation_id}
                    to={`/investigations/${inv.investigation_id}/detail`}
                    className="truncate rounded-md px-2 py-1 text-sm"
                    style={{
                      background: active ? "var(--color-select)" : undefined,
                      color: active ? "var(--color-select-ink)" : "var(--color-sidebar-muted)",
                    }}
                    title={`${inv.target_username} · ${inv.status}`}
                  >
                    <span className="font-medium"
                      style={{ color: active ? "var(--color-select-ink)" : "var(--color-sidebar-ink)" }}>
                      @{inv.target_username}
                    </span>{" "}
                    <span className="text-xs" style={{ color: "var(--color-sidebar-muted)" }}>
                      {inv.status}
                    </span>
                  </NavLink>
                );
              })}
            </nav>
          </>
        )}
        <div className="mt-auto px-2 pt-4 text-[11px]" style={{ color: "var(--color-sidebar-muted)" }}>
          <div className="font-semibold" style={{ color: "var(--color-sidebar-ink)" }}>Recorded credits</div>
          {ledger?.last_observation ? (
            <div>
              {ledger.last_observation.credits_remaining} remaining ·{" "}
              {new Date(ledger.last_observation.retrieved_at).toISOString().slice(0, 10)}
              <br />
              historical snapshot — never refreshed online
            </div>
          ) : (
            <div>No recorded credit observation.</div>
          )}
          {providers.length > 0 && (
            <div className="mt-3 flex flex-col gap-1">
              {providers.map((p) => (
                <div key={p.provider_id} className="flex items-center gap-1.5">
                  <StatusPill status={p.status} />
                  <span className="truncate font-mono text-[10px]">{p.provider_id}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </aside>

      <main className="flex h-full min-w-0 flex-1 flex-col">
        <NavLink to="/" className="p-2 md:hidden">← Dashboard</NavLink>
        {investigationId && (
          <div className="flex shrink-0 flex-wrap items-center gap-1 border-b px-4 py-2"
            style={{ borderColor: "var(--color-line)", background: "var(--color-canvas-deep)" }}>
            {INVESTIGATION_NAV.map((item) => (
              <NavLink
                key={item.path}
                to={`/investigations/${investigationId}/${item.path}`}
                className={({ isActive }) =>
                  `whitespace-nowrap rounded-md px-2.5 py-1 text-sm ${
                    isActive ? "font-semibold" : ""
                  }`
                }
                style={({ isActive }) => ({
                  background: isActive ? "var(--color-accent)" : undefined,
                  color: isActive ? "var(--color-accent-ink)" : "var(--color-muted)",
                })}
              >
                {item.label}
              </NavLink>
            ))}
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
          {error && (
            <div className="mb-4 rounded-lg px-4 py-3 text-sm"
              style={{ background: "var(--color-bad)", color: "var(--color-bad-ink)" }}>
              Backend unavailable or returned an error: {error}
            </div>
          )}
          {investigationId ? <MediaProvider key={investigationId} id={investigationId}>
            <Outlet />
          </MediaProvider> : <Outlet />}
        </div>
      </main>
    </div>
  );
}
