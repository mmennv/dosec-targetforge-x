import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type {
  InvestigationOutcome,
  Preflight,
  ProviderCapabilityReport,
} from "../api/types";
import {
  Card,
  Chip,
  EmptyState,
  ErrorBox,
  KV,
  PrimaryButton,
  SectionTitle,
  SelectChip,
  StatusPill,
} from "../components/ui";

const DEPTH_TIERS = [
  { label: "Light", limit: 5, detail: "5 per dataset" },
  { label: "Medium", limit: 10, detail: "10 per dataset" },
];

const COLLECTION_DATASETS = [
  { name: "profile", label: "Profile", detail: "Public handle and numeric ID from a fresh lookup." },
  { name: "posts", label: "Posts", detail: "Timeline posts and reposts with a matching author ID." },
  { name: "replies", label: "Replies", detail: "Authored replies only. Requires an explicit reply reference." },
  { name: "followers", label: "Followers", detail: "Member IDs and available names. Requires scoped review." },
  { name: "following", label: "Following", detail: "Member IDs and available names. Requires scoped review." },
  { name: "mentions", label: "Mentions", detail: "Outgoing mentions in authored content only." },
  { name: "media", label: "Media", detail: "Unavailable on xfetch /2." },
] as const;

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
      .then((body) => {
        setCapabilities(body.providers);
        if (body.providers.some(item => item.provider_id === "xfetch-api-v1")) {
          setProviderId("xfetch-api-v1");
        }
      })
      .catch(() => setCapabilities([]));
  }, []);

  const normalizedInput = username.trim();
  useEffect(() => {
    setConfirmed(false);
    const value = normalizedInput;
    const id = ++requestRef.current;
    if (!value || !Number.isInteger(limit) || limit < 5 || limit > 10) {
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
    if (!canStart || !confirmed) return;
    setConfirmed(false);
    setSubmitting(true);
    setSubmitError(null);
    setOutcome(null);
    try {
      const result = await api.createInvestigation({
        username: normalizedInput,
        limit,
        idempotency_key: crypto.randomUUID(),
        dataset_limits: Object.fromEntries(COLLECTION_DATASETS.map(({ name }) =>
          [name, name === "profile" ? 1 : limit])),
        scope: scope.trim() || undefined,
        target_url: normalized?.canonical_profile_url,
        provider_id: providerId || "xfetch-api-v1",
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

  const validLimit = Number.isInteger(limit) && limit >= 5 && limit <= 10;
  const boundedTimeline = preflight?.collection_plan?.search_mode === "disabled" &&
    preflight.estimate.maximum_credits === limit + 2;
  const canStart = Boolean(normalized?.normalized_username) && validLimit && boundedTimeline &&
    !preflightError && !submitting && !preflightLoading && preflight?.live_start_possible === true &&
    preflight.provider_id === "xfetch-api-v1" && (!providerId || providerId === "xfetch-api-v1");

  return (
    <div className="flex flex-col gap-4">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>New Investigation</h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Validate a public X handle, review the permitted scope and provider status, then
          explicitly choose to open stored results or start a new live collection.
        </p>
      </header>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
        <div className="flex flex-col gap-5 xl:col-span-2">
          <div>
            <SectionTitle label="Profile Investigation" sub="normalized locally — no network call while typing" />
            <Card>
              <label className="mb-1 block text-xs font-semibold uppercase tracking-wide"
                style={{ color: "var(--color-muted)" }}>
                X Profile URL or Handle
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
                className="w-full rounded-md px-3 py-2 text-sm"
                style={{ background: "var(--color-card-alt)", color: "var(--color-body)" }}
                aria-label="X profile URL or handle"
              />
            </Card>
          </div>

          <div>
            <SectionTitle label="Dataset Limits" sub="one profile and up to ten items per dataset" />
            <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
              {DEPTH_TIERS.map((tier) => (
                <SelectChip
                  key={tier.limit}
                  label={tier.label}
                  detail={tier.detail}
                  active={limit === tier.limit}
                  onClick={() => setLimit(tier.limit)}
                />
              ))}
            </div>
            <div className="mt-2 flex items-center gap-2 text-xs" style={{ color: "var(--color-muted)" }}>
              Timeline max_results
              <input
                type="number"
                min={5}
                max={10}
                value={limit}
                onChange={(event) => setLimit(Number(event.target.value))}
                className="w-20 rounded-md px-2 py-1"
                style={{ background: "var(--color-card-alt)", color: "var(--color-body)" }}
              />
              (5–10)
            </div>
            <Card className="mt-3">
              <div className="flex flex-col gap-1.5">
                {COLLECTION_DATASETS.map((dataset) => (
                  <div key={dataset.name}
                    className="flex flex-wrap items-baseline justify-between gap-2 rounded-md px-3 py-2"
                    style={{ background: "var(--color-card-alt)" }}>
                    <div className="min-w-0">
                      <span className="text-xs font-semibold" style={{ color: "var(--color-body)" }}>
                        {dataset.label}
                      </span>
                      <span className="ml-2 text-xs" style={{ color: "var(--color-muted)" }}>
                        {dataset.detail}
                      </span>
                    </div>
                    <span className="font-mono text-xs" style={{ color: "var(--color-accent)" }}>
                      max {dataset.name === "profile" ? 1 : validLimit ? limit : "—"}
                    </span>
                  </div>
                ))}
              </div>
              <p className="mt-2 text-xs" style={{ color: "var(--color-muted)" }}>
                One fresh profile and one bounded /2 timeline page. No separate reply, media or audience requests.
                Incoming mentions and received replies are outside this sample.
              </p>
            </Card>
          </div>

          <div>
            <SectionTitle label="Modules" sub="real provider capabilities — declared, never assumed" />
            <Card>
              {capabilities.length === 0 ? (
                <EmptyState title="No providers registered" />
              ) : (
                <div className="flex flex-col gap-2">
                  {capabilities.map((provider) => (
                    <div key={provider.provider_id}
                      className="rounded-md p-3"
                      style={{ background: "var(--color-card-alt)" }}>
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusPill status={provider.status} />
                        <span className="font-mono text-xs" style={{ color: "var(--color-body)" }}>
                          {provider.provider_id}
                        </span>
                        <span className="text-xs" style={{ color: "var(--color-subtle)" }}>
                          {provider.display_name}
                        </span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {provider.capabilities.map((cap) => (
                          <span key={cap.name}
                            className="rounded-full px-2 py-0.5 text-[11px] font-medium"
                            style={{
                              background: cap.supported
                                ? "var(--color-select)"
                                : "var(--color-canvas-deep)",
                              color: cap.supported
                                ? "var(--color-select-ink)"
                                : "var(--color-subtle)",
                            }}>
                            {cap.name}
                            {cap.permitted ? "" : " · not permitted"}
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </div>

          <div>
            <SectionTitle label="Provider & Scope" sub="optional notes stored with the investigation" />
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-semibold uppercase tracking-wide"
                  style={{ color: "var(--color-muted)" }}>
                  Provider
                </label>
                <select
                  value={providerId}
                  onChange={(event) => setProviderId(event.target.value)}
                  className="w-full rounded-md px-2 py-2 text-sm"
                  style={{ background: "var(--color-card-alt)", color: "var(--color-body)" }}
                >
                  <option value="">Auto — xfetch</option>
                  {capabilities.map((cap) => (
                    <option key={cap.provider_id} value={cap.provider_id}>
                      {cap.provider_id} — {cap.status}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold uppercase tracking-wide"
                  style={{ color: "var(--color-muted)" }}>
                  Scope notes
                </label>
                <textarea
                  value={scope}
                  onChange={(event) => setScope(event.target.value)}
                  rows={2}
                  placeholder="Purpose and analyst context (defensive / academic)."
                  className="w-full rounded-md px-3 py-2 text-sm"
                  style={{ background: "var(--color-card-alt)", color: "var(--color-body)" }}
                />
              </div>
            </div>
          </div>

          <Card>
            <div className="rounded-md px-3 py-2 text-xs"
              style={{ background: "var(--color-canvas-deep)", color: "var(--color-muted)" }}>
              Collection uses xfetch credits. Each run needs a fresh confirmation.
              Duplicate submissions are blocked. Missing credentials disable the start button.
            </div>
            <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center">
              <label className="flex items-center gap-2 text-sm" style={{ color: "var(--color-body)" }}>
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
                I deliberately start a new live collection for @{normalized?.normalized_username ?? "…"}{" "}
                with up to {limit} items per dataset (public records only)
              </label>
              <PrimaryButton onClick={startCollection} disabled={!canStart || !confirmed || submitting}>
                {submitting ? "Starting…" : "Start Investigation"}
              </PrimaryButton>
            </div>
            {submitError && <div className="mt-3"><ErrorBox error={submitError} /></div>}
            {outcome && !submitError && (
              <div className="mt-3 rounded-md px-3 py-2 text-sm"
                style={{ background: "var(--color-ok)", color: "var(--color-ok-ink)" }}>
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

        <div className="flex flex-col gap-5">
          <div>
            <SectionTitle label="Normalized Scope" sub="review before starting" />
            <Card>
              {preflightLoading && (
                <div className="text-sm" style={{ color: "var(--color-muted)" }}>
                  Validating locally…
                </div>
              )}
              {preflightError && <ErrorBox error={preflightError} />}
              {!preflightLoading && !preflight && !preflightError && (
                <EmptyState
                  title="Enter a handle to review scope"
                  note="Normalization is performed locally by the backend; no provider request is made while typing."
                />
              )}
              {preflight && (
                <dl>
                  <KV label="Normalized handle">@{normalized?.normalized_username}</KV>
                  <KV label="Canonical profile URL">
                    <span className="break-all">{normalized?.canonical_profile_url}</span>
                  </KV>
                  <KV label="Timeline budget">
                    {boundedTimeline
                      ? `${preflight.estimate.maximum_credits} credits maximum including profile · budget ${preflight.collection_plan?.timeline_credit_budget}`
                      : "No verified timeline ceiling from the backend"}
                  </KV>
                  {!canStart && !submitting && !preflightLoading && (
                    <KV label="Live collection">
                      {!capabilities.some(c => c.provider_id === "xfetch-api-v1")
                        ? "Unavailable — XFETCH_API_KEY is missing on the backend."
                        : preflight.collection_plan?.timeline_blocker ??
                          (boundedTimeline ? "Unavailable — check permissions and local limits."
                            : "Restart FastAPI with the bounded /2 timeline provider.")}
                    </KV>
                  )}
                  <KV label="Recorded balance">
                    {preflight.last_known_balance?.credits_remaining ?? "—"} credits
                    (historical — never refreshed online)
                  </KV>
                </dl>
              )}
              {reusable && (
                <div className="mt-2 rounded-md px-3 py-2 text-xs"
                  style={{ background: "var(--color-select)", color: "var(--color-select-ink)" }}>
                  Stored results already exist for this handle. Reopen them from the
                  sidebar — always local, zero credits.
                </div>
              )}
            </Card>
          </div>

          <div>
            <SectionTitle label="Provider Filters" sub="quick status toggle" />
            <div className="flex flex-wrap gap-1.5">
              {capabilities.map((cap) => (
                <Chip
                  key={cap.provider_id}
                  label={`${cap.provider_id} · ${cap.status}`}
                  active={providerId === cap.provider_id}
                  onClick={() =>
                    setProviderId((current) => (current === cap.provider_id ? "" : cap.provider_id))
                  }
                />
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
