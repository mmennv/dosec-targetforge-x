// Thin fetch wrapper over the TargetForge FastAPI backend.
// No credentials are handled here; the backend performs all provider calls.

const BASE = import.meta.env.VITE_API_BASE ?? "";

export class ApiError extends Error {
  status: number;
  body: unknown;

  constructor(status: number, message: string, body: unknown) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

async function request<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...init?.headers },
    ...init,
  });
  if (!response.ok) {
    let body: unknown = null;
    try {
      body = await response.clone().json();
    } catch {
      body = await response.text().catch(() => null);
    }
    const detail =
      typeof body === "object" && body !== null && "detail" in body
        ? String((body as { detail: { message?: string } }).detail?.message ??
            (body as { detail: unknown }).detail)
        : `${response.status} ${response.statusText}`;
    throw new ApiError(response.status, detail, body);
  }
  return (await response.json()) as T;
}

export const api = {
  mediaUrl: (id: string, download = false) =>
    BASE + "/api/v1/investigations/" + encodeURIComponent(id) + "/media-gallery" + (download ? "?download=true" : ""),
  catalog: (id: string) => request<import("../pages/Explorer").Catalog>(
    "/api/v1/investigations/" + id + "/explorer", {cache: "no-store"}),
  sourceUrl: (id: string, section: string, download = false) =>
    BASE + "/api/v1/investigations/" + id + "/explorer/" + encodeURIComponent(section)
      + (download ? "?download=true" : ""),
  memberPreviews: (id: string, section: string) =>
    request<{decision_id: string; avatars: (string | null)[]}>(
      "/api/v1/investigations/" + encodeURIComponent(id) + "/explorer/" +
      encodeURIComponent(section) + "?previews=true", {cache:"no-store"}),
  reviewRequestUrl: (id: string, direction: string, receipt: string) =>
    BASE + "/api/v1/investigations/" + encodeURIComponent(id) + "/explorer/review/" +
      encodeURIComponent(direction) + "/" + encodeURIComponent(receipt),
  requestReview: (id: string, direction: string, requestExport: boolean) =>
    request<{receipt: string; at: string; request_export: boolean}>(
      "/api/v1/investigations/" + id + "/explorer/review/" + encodeURIComponent(direction)
        + "?request_export=" + requestExport,
      { method: "POST" }),
  health: () => request<Record<string, unknown>>("/health"),

  capabilities: () =>
    request<{
      providers: import("./types").ProviderCapabilityReport[];
      health: import("./types").ProviderHealth[];
    }>("/api/v1/capabilities").then(({ providers, health }) => ({
      providers: providers.filter(p => p.provider_id !== "x-live-blocked"),
      health: health.filter(p => p.provider_id !== "x-live-blocked"),
    })),
  credits: () =>
    request<import("./types").CreditsLedger>("/api/v1/credits"),

  listInvestigations: () =>
    request<{ investigations: import("./types").InvestigationSummary[] }>(
      "/api/v1/investigations",
    ),
  getInvestigation: (id: string) =>
    request<Record<string, unknown>>(`/api/v1/investigations/${id}`),
  report: (id: string) =>
    request<import("./types").Report>(`/api/v1/investigations/${id}/report`),
  profiles: (id: string) =>
    request<Record<string, unknown>>(`/api/v1/investigations/${id}/profiles`),
  posts: (id: string) =>
    request<Record<string, unknown>>(`/api/v1/investigations/${id}/posts`),
  analysis: (id: string) =>
    request<Record<string, unknown>>(`/api/v1/investigations/${id}/analysis`),
  findings: (id: string) =>
    request<Record<string, unknown>>(`/api/v1/investigations/${id}/findings`),
  graph: (id: string, mode: "corrected" | "original") =>
    request<import("./types").GraphDocument>(
      `/api/v1/investigations/${id}/graph?mode=${mode}`,
    ),
  graphComparison: (id: string) =>
    request<{
      corrected: import("./types").GraphDocument;
      original: import("./types").GraphDocument;
      corrections_applied: boolean;
    }>(`/api/v1/investigations/${id}/graph?mode=comparison`),
  conversations: (id: string) =>
    request<import("./types").ConversationBundle>(
      `/api/v1/investigations/${id}/conversations`,
    ),
  network: (id: string) =>
    request<Record<string, unknown>>(`/api/v1/investigations/${id}/network`),
  evidence: (id: string) =>
    request<Record<string, unknown>>(`/api/v1/investigations/${id}/evidence`),
  evidenceFileUrl: (id: string, evidenceId: string) =>
    `${BASE}/api/v1/investigations/${id}/evidence/${evidenceId}`,
  verifyEvidence: (id: string) =>
    request<Record<string, unknown>>(
      `/api/v1/investigations/${id}/evidence/verify`,
      { method: "POST" },
    ),
  reports: (id: string) =>
    request<{ artifacts: Record<string, unknown>[] }>(
      `/api/v1/investigations/${id}/reports`,
    ),
  reportFileUrl: (id: string, relativePath: string) =>
    `${BASE}/api/v1/investigations/${id}/reports/${encodeURIComponent(relativePath)}`,

  preflight: (params: {
    username: string;
    limit: number;
    provider_id?: string;
  }) => {
    const query = new URLSearchParams({
      username: params.username,
      limit: String(params.limit),
    });
    if (params.provider_id) query.set("provider_id", params.provider_id);
    return request<import("./types").Preflight>(
      `/api/v1/preflight?${query.toString()}`,
    );
  },

  cancelCollection: (idempotency_key: string) =>
    request<{ cancel_requested: boolean }>("/api/v1/collection/cancel", {
      method: "POST", body: JSON.stringify({ idempotency_key }),
    }),
  createInvestigation: (payload: {
    approved_credits?: number;
    username: string;
    limit: number;
    dataset_limits?: Record<string, number>;
    target_url?: string;
    scope?: string;
    provider_id?: string;
    idempotency_key?: string;
  }) =>
    request<import("./types").InvestigationOutcome>(
      "/api/v1/investigations",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),
  recollectInvestigation: (
    id: string,
    payload: {
      approved_credits?: number;
      provider_id?: string;
      idempotency_key?: string;
    } = {},
  ) =>
    request<import("./types").InvestigationOutcome>(
      `/api/v1/investigations/${id}/collect`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  importTwscrape: async (file: File, sha256?: string) => {
    const body = await file.arrayBuffer();
    return request<import("./types").TwscrapeImportResult>(
      "/api/v1/imports/twscrape",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Filename": file.name,
          ...(sha256 ? { "X-Sha256": sha256 } : {}),
        },
        body,
      },
    );
  },

  importManifest: (id: string) =>
    request<import("./types").ImportManifest>(
      `/api/v1/investigations/${id}/import-manifest`,
    ),

  datasetExports: (id: string) =>
    request<{
      datasets: import("./types").DatasetExportRow[];
      restricted: string[];
    }>(`/api/v1/investigations/${id}/dataset-exports`),

  datasetExportUrl: (id: string, name: string) =>
    `${BASE}/api/v1/investigations/${id}/dataset-exports/${encodeURIComponent(name)}`,
};

export function formatUtc(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC");
}
