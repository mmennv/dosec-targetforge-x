import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type {
  InvestigationOutcome,
  Preflight,
  ProviderCapabilityReport,
} from "../api/types";
import { Card, EmptyState, ErrorBox, StatusPill } from "../components/ui";

const STEPS = [
  { num: 1, label: "Enter target", detail: "Type a public @handle or x.com profile URL. Normalization happens on the backend locally only." },
  { num: 2, label: "Review normalized scope", detail: "Confirm the normalized handle, canonical profile URL, maximum posts and scope notes. No network call is made." },
  { num: 3, label: "Review provider & cost", detail: "Check provider status and the estimate — shown only when reliable, otherwise explicitly unavailable." },
  { num: 4, label: "Open stored or deliberately start live", detail: "Reopening stored results is always local. A new live collection requires explicit confirmation and is blocked without a permitted provider." },
];

export function NewInvestigation() {
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [limit, setLimit] = useState(10);
  const [scope, setScope] = useState("");
  const [providerId, setProviderId] = useState<string>("");
  const [capabilities, setCapabilities] = useState<ProviderCapabilityReport[]>([]);
  const [preflight, setPreflight] = useState<Preflight | null>(null);
  const [preflightError, setPreflightError] = useState<string | null>(null);
  const [preflightLoading, setPreflightLoading] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [outcome, setOutcome] = useState<InvestigationOutcome | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const requestRef = useRef(0);

  useEffect(() => {
    api.capabilities()
      .then((body) => setCapabilities(body.providers))
      .catch(() => setCapabilities([]));
  }, []);

  const normalizedInput = username.trim();
  useEffect(() => {
    const value = normalizedInput;
    const id = ++requestRef.current;
    if (!value || value.length < 2) {
      setPreflight(null);
      setPreflightError(null);
      setPreflightLoading(false);
      return;
    }
    setPreflightLoading(true);
    const timer = window.setTimeout(() => {
      api
        .preflight({ username: value, limit, provider_id: providerId || undefined })
        .then((result) => {
          if (requestRef.current !== id) return;
          setPreflight(result);
          setPreflightError(null);
        })
        .catch((exc: Error) => {
          if (requestRef.current !== id) return;
          setPreflight(null);
          setPreflightError(exc.message);
        })
        .finally(() => {
          if (requestRef.current === id) setPreflightLoading(false);
        });
    }, 350);
    return () => window.clearTimeout(timer);
  }, [normalizedInput, limit, providerId]);

  const normalized = preflight?.normalization;
  const reusable = preflight?.same_username_reopen_available === true;

  async function startCollection() {
    setSubmitting(true);
    setSubmitError(null);
    setOutcome(null);
    try {
      const result = await api.createInvestigation({
        username: normalizedInput,
        limit,
        scope: scope.trim() || undefined,
        target_url: normalized?.canonical_profile_url,
        provider_id: providerId || undefined,
      });
      setOutcome(result);
      const investigationId = result.investigation?.investigation_id;
      if (investigationId) {
        navigate(`/investigations/${investigationId}/detail`);
      }
    } catch (exc) {
      setSubmitError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setSubmitting(false);
    }
  }

  const canStart = Boolean(normalized?.normalized_username) && !preflightError && !submitting;

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>New Investigation</h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Validate a public X handle, review the permitted scope and provider status, then
          explicitly choose to open stored results or start a new live collection.
        </p>
      </header>

      <div className="grid grid-cols-1 gap-2 md:grid-cols-4">
        {STEPS.map((step) => (
          <div key={step.num} className="rounded-xl border p-3"
            style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}>
            <span
              className="inline-flex h-6 w-6 items-center justify-center rounded-full text-xs font-bold"
              style={{ background: "var(--color-info-bg)", color: "var(--color-info)" }}
            >
              {step.num}
            </span>
            <div className="mt-1 text-sm font-semibold" style={{ color: "var(--color-ink)" }}>
              {step.label}
            </div>
            <div className="mt-0.5 text-xs" style={{ color: "var(--color-muted)" }}>{step.detail}</div>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card title="1 · Enter target and scope">
          <label className="mb-1 block text-xs font-semibold" style={{ color: "var(--color-body)" }}>
            Public X username or profile URL
          </label>
          <input
            type="text"
            value={username}
            onChange={(event) => {
              setUsername(event.target.value);
              setConfirmed(false);
              setOutcome(null);
              setSubmitError(null);
            }}
            placeholder="@WHO or https://x.com/WHO"
            className="w-full rounded-md border px-3 py-2 text-sm"
            style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
            aria-label="Public X username or profile URL"
          />
          <div className="mt-3 grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-semibold" style={{ color: "var(--color-body)" }}>
                Maximum posts
              </label>
              <input
                type="number"
                min={1}
                max={100}
                value={limit}
                onChange={(event) => setLimit(Number(event.target.value))}
                className="w-full rounded-md border px-3 py-2 text-sm"
                style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold" style={{ color: "var(--color-body)" }}>
                Provider
              </label>
              <select
                value={providerId}
                onChange={(event) => setProviderId(event.target.value)}
                className="w-full rounded-md border px-2 py-2 text-sm"
                style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
              >
                <option value="">Auto — first permitted provider</option>
                {capabilities.map((cap) => (
                  <option key={cap.provider_id} value={cap.provider_id}>
                    {cap.provider_id} — {cap.status}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <label className="mb-1 mt-3 block text-xs font-semibold" style={{ color: "var(--color-body)" }}>
            Scope notes (optional)
          </label>
          <textarea
            value={scope}
            onChange={(event) => setScope(event.target.value)}
            rows={3}
            placeholder="Purpose and analyst context (defensive / academic). Stored with the investigation."
            className="w-full rounded-md border px-3 py-2 text-sm"
            style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
          />
        </Card>

        <Card title="2 · Review normalized scope">
          {preflightLoading && <div className="text-sm" style={{ color: "var(--color-muted)" }}>Validating locally…</div>}
          {preflightError && <ErrorBox error={preflightError} />}
          {!preflightLoading && !preflight && !preflightError && (
            <EmptyState
              title="Enter a handle to review scope"
              note="Normalization is performed locally by the backend; no provider request is made while typing."
            />
          )}
          {preflight && (
            <dl>
              <div className="py-1.5">
                <dt className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>Normalized handle</dt>
                <dd className="text-sm font-medium" style={{ color: "var(--color-ink)" }}>@{normalized?.normalized_username}</dd>
              </div>
              <div className="py-1.5">
                <dt className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>Canonical profile URL</dt>
                <dd className="break-all text-sm">{normalized?.canonical_profile_url}</dd>
              </div>
              <div className="py-1.5">
                <dt className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>Cost estimate</dt>
                <dd className="text-sm">{preflight.estimate?.label ?? "—"}</dd>
              </div>
              <div className="py-1.5">
                <dt className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>Recorded balance</dt>
                <dd className="text-sm">
                  {preflight.last_known_balance?.credits_remaining ?? "—"} credits
                  (historical — never refreshed online)
                </dd>
              </div>
              {reusable && (
                <div className="mt-2 rounded-md border px-3 py-2 text-xs"
                  style={{ borderColor: "var(--color-info-bg)", background: "var(--color-info-bg)",
                           color: "var(--color-info)" }}>
                  Stored results already exist for this handle. Reopen them from the
                  sidebar — always local, zero credits.
                </div>
              )}
            </dl>
          )}
        </Card>
      </div>

      <Card title="4 · Open stored or deliberately start live">
        <div className="rounded-md border px-3 py-2 text-xs"
          style={{ borderColor: "var(--color-line)", background: "var(--color-canvas)",
                   color: "var(--color-muted)" }}>
          A new live collection may consume provider credits and is subject to backend
          guards: bounded request counts, per-username duplicate cooldown and an explicit
          permitted provider. Without a permitted live provider the request is honestly
          recorded as BLOCKED — it never fabricates data.
        </div>
        <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center">
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => {
                setConfirmed(event.target.checked);
                setOutcome(null);
                setSubmitError(null);
              }}
              disabled={!canStart}
            />
            I deliberately start a new live collection for @{normalized?.normalized_username ?? "…"}
            with maximum {limit} posts
          </label>
          <button
            type="button"
            onClick={startCollection}
            disabled={!canStart || !confirmed || submitting}
            className="rounded-md px-4 py-2 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
            style={{ background: "var(--color-accent)" }}
          >
            {submitting ? "Starting…" : "Start live investigation"}
          </button>
        </div>
        {submitError && <div className="mt-3"><ErrorBox error={submitError} /></div>}
        {outcome && !submitError && (
          <div className="mt-3 rounded-md border px-3 py-2 text-sm"
            style={{ borderColor: "var(--color-ok-bg)", background: "var(--color-ok-bg)", color: "var(--color-ok)" }}>
            <div className="flex items-center gap-2">
              <StatusPill status={outcome.investigation?.status ?? "—"} />
              <span>
                Investigation {outcome.investigation?.investigation_id} finished with status{" "}
                {outcome.investigation?.status}.
              </span>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
