import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { InvestigationOutcome, Preflight, TwscrapeImportResult } from "../api/types";
import { Card, ErrorBox, PrimaryButton, SecondaryButton, SectionTitle } from "../components/ui";

export function NewInvestigation() {
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [fallback, setFallback] = useState(false);
  const [configured, setConfigured] = useState(false);
  const [approved, setApproved] = useState(false);
  const [plan, setPlan] = useState<Preflight | null>(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState("");
  const [cancelled, setCancelled] = useState(false);
  const [result, setResult] = useState<InvestigationOutcome | null>(null);
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importSha, setImportSha] = useState("");
  const [importPending, setImportPending] = useState(false);
  const [importResult, setImportResult] = useState<TwscrapeImportResult | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const provider = fallback ? "xfetch-api-v1" : "twscrape";
  const limit = 10;
  const target = username.trim();

  function reset(paid: boolean) {
    setFallback(paid);
    setPlan(null);
    setResult(null);
    setError("");
    setApproved(false);
    setCancelled(false);
  }

  useEffect(() => {
    api.capabilities().then(({ providers }) =>
      setConfigured(providers.some(p => p.provider_id === "xfetch-api-v1"))
    ).catch(() => setConfigured(false));
  }, []);

  useEffect(() => {
    if (!target) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const next = await api.preflight({ username: target, provider_id: provider, limit });
        if (next.provider_policy !== "twscrape-first-v1" || next.provider_id !== provider) {
          throw new Error("Backend provider policy mismatch. Check the local API version.");
        }
        if (active) setPlan(next);
      } catch (e) {
        if (active) setError((e as Error).message);
      }
    }, 300);
    return () => { active = false; window.clearTimeout(timer); };
  }, [username, target, provider, limit]);

  const max = plan?.estimate.maximum_credits;
  const bounded = fallback ? max === limit + 2 && plan?.collection_plan?.search_mode === "disabled" : max === 0;
  const enabled = plan?.live_start_possible === true && bounded && (!fallback || approved) && !pending && !result;
  async function start() {
    if (!enabled) return;
    const key = crypto.randomUUID();
    setPending(key);
    setApproved(false);
    setCancelled(false);
    setError("");
    try {
      const outcome = await api.createInvestigation({
        username: target, limit, provider_id: provider, idempotency_key: key,
        approved_credits: fallback ? max ?? undefined : undefined,
      });
      if (outcome.run.status === "FULL_LIVE_SUCCESS") {
        navigate("/investigations/" + outcome.investigation.investigation_id + "/detail");
      } else {
        setResult(outcome);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending("");
    }
  }
  async function cancel() {
    try {
      const response = await api.cancelCollection(pending);
      if (response.cancel_requested) setCancelled(true);
      else setError("No matching active collection. Wait for the result or retry cancellation.");
    } catch (e) {
      setError((e as Error).message);
    }
  }
  async function runImport() {
    if (!importFile) return;
    setImportPending(true);
    setImportError(null);
    setImportResult(null);
    try {
      const outcome = await api.importTwscrape(importFile, importSha.trim() || undefined);
      setImportResult(outcome);
    } catch (e) {
      setImportError((e as Error).message);
    } finally {
      setImportPending(false);
    }
  }

  return (
    <div className="flex max-w-3xl flex-col gap-5 text-sm">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>New Investigation</h1>
        <p style={{ color: "var(--color-muted)" }}>Preview locally. Only starting a collection contacts the selected provider.</p>
      </header>
      <Card title="Public X username" subtitle="Collector access is managed on this server.">
        <input aria-label="Public X username" placeholder="@username" value={username} disabled={!!pending}
          className="w-full rounded-md px-3 py-2" autoComplete="off" style={{ background: "var(--color-card-alt)" }}
          onChange={event => { setUsername(event.target.value); reset(false); }} />
      </Card>
      <Card title={fallback ? "xfetch · Paid fallback" : "twscrape · Primary"}
        subtitle={fallback ? "A separate investigation. No merging with previous results." :
          "One page per approved source. Follow lists require a separate scoped review."}>
        <div className="flex flex-col items-start gap-3">
          {target && !error && !plan && <p>Checking local permissions…</p>}
          {plan && <>
            <p><strong>@{plan.normalization.normalized_username}</strong> · {plan.estimate.label}</p>
            <p>{plan.collection_plan?.note}</p>
            {!plan.live_start_possible && <ErrorBox error={plan.primary_blocker || plan.collection_plan?.timeline_blocker ||
              plan.limits?.errors?.join(" ") || "Collection unavailable. Check provider settings."} />}
            {fallback && bounded && plan.live_start_possible && !result && !pending &&
              <label className="flex gap-2">
                <input type="checkbox" checked={approved} onChange={e => setApproved(e.target.checked)} />
                Approve up to {max} credits for this profile and one /2 page.
              </label>}
          </>}
          {error && <ErrorBox error={error} />}
          {result && <div>
            <p>{result.run.status} · {result.run.error_code} {result.run.error_message}</p>
            <Link className="underline" to={"/investigations/" + result.investigation.investigation_id + "/detail"}>
              Inspect this run and its evidence
            </Link>
          </div>}
          <div className="flex flex-wrap gap-3">
            <PrimaryButton disabled={!enabled} onClick={start}>
              {pending ? "Collecting…" : fallback ? "Start paid collection" : "Start investigation"}
            </PrimaryButton>
            {pending && !fallback && <SecondaryButton disabled={cancelled} onClick={cancel}>
              {cancelled ? "Stopping after current operation…" : "Cancel collection"}
            </SecondaryButton>}
            {!pending && (configured || fallback) && <SecondaryButton onClick={() => reset(!fallback)}>
              {fallback ? "Back to twscrape" : "Review xfetch fallback"}
            </SecondaryButton>}
          </div>
          {!configured && !fallback && <p style={{ color: "var(--color-muted)" }}>xfetch fallback is not configured on this server.</p>}
        </div>
      </Card>
      {!!plan?.existing_investigations?.length && <>
        <SectionTitle label="Stored investigations" sub="Opening a record makes no provider request" />
        {plan.existing_investigations.map(row => (
          <Link key={String(row.investigation_id)} className="underline" to={"/investigations/" + row.investigation_id + "/detail"}>
            {String(row.investigation_id)} · {String(row.provider ?? "Unknown")} · {String(row.status)}
          </Link>
        ))}
      </>}

      <Card
        title="Import twscrape aggregate JSON"
        subtitle="Offline import into a new investigation. Never contacts a provider and never spends credits. Follow-direction details stay restricted without a scoped network review authorization."
      >
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-xs"
              style={{ borderColor: "var(--color-line)", background: "var(--color-card-alt)" }}>
              <input
                aria-label="twscrape aggregate JSON artifact"
                type="file"
                accept=".json,application/json"
                className="min-w-0 flex-1"
                onChange={(event) => {
                  setImportFile(event.target.files?.[0] ?? null);
                  setImportResult(null);
                  setImportError(null);
                }}
              />
            </label>
            <PrimaryButton disabled={!importFile || importPending} onClick={runImport}>
              {importPending ? "Importing…" : "Import artifact"}
            </PrimaryButton>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-xs" style={{ color: "var(--color-muted)" }}>
              <span className="shrink-0">Expected SHA-256</span>
              <input
                aria-label="Expected SHA-256"
                placeholder="optional · verified before import"
                value={importSha}
                onChange={(event) => setImportSha(event.target.value.trim())}
                className="w-72 rounded-md border px-2 py-1 font-mono text-xs"
                style={{ borderColor: "var(--color-line)", background: "var(--color-card-alt)" }}
              />
            </label>
          </div>
          {importError && <ErrorBox error={importError} />}
          {importResult && (
            <div className="rounded-md border px-3 py-2 text-xs"
              style={{ borderColor: "var(--color-line)", background: "var(--color-card-alt)" }}>
              <p>
                {importResult.idempotent_replay ? "Existing import replay:" : "Imported:"}{" "}
                <span className="font-mono">{importResult.investigation_id}</span> · {importResult.status}
              </p>
              {importResult.counts && (
                <p className="mt-1">
                  accounts {importResult.counts.accounts} · posts {importResult.counts.posts} ·
                  interactions {importResult.counts.interactions} · evidence {importResult.counts.evidence}
                </p>
              )}
              {!!importResult.restricted?.length && (
                <p className="mt-1" style={{ color: "var(--color-warn-ink)" }}>
                  Restricted datasets: {importResult.restricted.join(", ")}
                </p>
              )}
              {importResult.warnings?.map((warning) => (
                <p key={warning} className="mt-1" style={{ color: "var(--color-warn-ink)" }}>{warning}</p>
              ))}
              <Link className="mt-2 inline-block underline"
                to={"/investigations/" + importResult.investigation_id + "/detail"}>
                Open imported investigation
              </Link>
            </div>
          )}
          <p className="text-xs" style={{ color: "var(--color-muted)" }}>
            The source file stays untouched. Posts are deduplicated by X post ID, raw payload
            sections are retained as evidence with provenance SHA-256 checks, and an import
            manifest records every count, restriction and verification result.
          </p>
        </div>
      </Card>
    </div>
  );
}
