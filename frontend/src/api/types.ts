// Typed contracts for the TargetForge FastAPI backend.
// Fields the UI renders are typed explicitly; unknown fields pass through as-is.

export type ProviderStatusValue =
  | "AVAILABLE"
  | "PARTIAL"
  | "BLOCKED"
  | "UNAVAILABLE";

export interface ProviderCapability {
  name: string;
  supported: boolean;
  permitted: boolean;
  documented: boolean;
  zero_cost: boolean;
  reason: string;
}

export interface ProviderCapabilityReport {
  provider_id: string;
  display_name: string;
  status: ProviderStatusValue;
  source_kind: string;
  capabilities: ProviderCapability[];
  notes: string[];
  limitations: string[];
  checked_at: string;
}

export interface ProviderHealth {
  provider_id: string;
  status: ProviderStatusValue;
  checked_at: string;
  detail: string;
  blocked_reason?: string | null;
}

export interface InvestigationSummary {
  investigation_id: string;
  target_username: string;
  target_url: string;
  requested_limit: number;
  status: string;
  provider: string;
  created_at: string;
  completed_at?: string | null;
  records_collected?: {
    accounts: number;
    posts: number;
    interactions: number;
    evidence: number;
  };
  report_status?: string;
  is_complete?: boolean;
  evidence_integrity?: string;
  credits?: {
    total_charged: number | null;
    latest_remaining: number | null;
  };
}

export interface EvidenceIntegrity {
  status: string;
  verified_count?: number;
  evidence_count?: number;
}

export type DatasetName = "posts" | "replies" | "followers" | "following" | "search";

export interface DatasetSummary {
  dataset: string;
  status: string;
  requested_limit?: number;
  collected_count?: number;
  returned_count?: number;
  stop_reason?: string | null;
  error_code?: string | null;
  error_message?: string | null;
  query?: string | null;
  mode?: string | null;
  items?: Record<string, unknown>[];
}

export interface Report {
  investigation_id: string;
  investigation: Record<string, unknown>;
  report_status: string;
  is_complete: boolean;
  collection: Record<string, unknown>;
  accounts: Record<string, unknown>[];
  posts: Record<string, unknown>[];
  graph: GraphDocument;
  graph_original?: GraphDocument;
  evidence: Record<string, unknown>[];
  evidence_integrity: EvidenceIntegrity;
  coverage?: Record<string, unknown>;
  findings?: Record<string, unknown>[];
  analysis?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface GraphNode {
  id: string;
  type: string;
  label: string;
  observed: boolean;
  collected: boolean;
  placeholder: boolean;
  evidence_ids: string[];
  source_urls: string[];
  properties: Record<string, unknown>;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  type: string;
  label: string;
  category: string;
  evidence_ids: string[];
  source_urls: string[];
  verification_status?: string;
  source_published_at?: string | null;
  observed_at?: string | null;
  retrieved_at?: string | null;
  properties: Record<string, unknown>;
}

export interface GraphMetadata {
  graph_kind?: string;
  node_count: number;
  edge_count: number;
  node_counts: Record<string, number>;
  edge_counts: Record<string, number>;
  edge_category_counts?: Record<string, number>;
  connected_components?: number;
  every_edge_has_evidence: boolean;
  edge_verification?: string;
  placeholder_nodes?: number;
  coverage_note?: string;
  [key: string]: unknown;
}

export interface GraphDocument {
  nodes: GraphNode[];
  edges: GraphEdge[];
  metadata: GraphMetadata;
}

export interface ConversationBundle {
  investigation_id: string;
  report_status: string;
  summary: Record<string, unknown>;
  graph: GraphDocument;
}

export interface Preflight {
  provider_policy: string;
  provider_id: string;
  primary_blocker?: string | null;
  live_start_possible: boolean;
  collection_plan?: {
    default_datasets: string[];
    per_dataset_limit: number;
    search_mode: string;
    timeline_blocker?: string | null;
    timeline_credit_budget?: number | null;
    historical_search_enabled: boolean;
    note: string;
  };
  normalization: {
    normalized_username: string;
    canonical_profile_url: string;
    [key: string]: unknown;
  };
  providers: Record<string, unknown>[];
  estimate: {
    estimate_available: boolean;
    label: string;
    minimum_credits?: number | null;
    maximum_credits?: number | null;
  };
  last_known_balance?: {
    credits_remaining: number | null;
  };
  existing_investigations?: Record<string, unknown>[];
  same_username_reopen_available?: boolean;
  limits?: { errors?: string[] };
  [key: string]: unknown;
}

export interface InvestigationOutcome {
  run: { status: string; error_code?: string; error_message?: string };
  investigation: {
    investigation_id: string;
    status: string;
    target_username: string;
    [key: string]: unknown;
  };
  counts?: {
    accounts: number;
    posts: number;
    evidence: number;
  };
  limitations?: string[];
  [key: string]: unknown;
}

export interface CreditsLedger {
  total_verified_charged?: number | null;
  latest_remaining?: number | null;
  last_observation?: {
    credits_remaining: number;
    retrieved_at: string;
    provider: string;
  } | null;
  balance_refreshed_by_network: boolean;
  providers?: string[];
  [key: string]: unknown;
}

export interface TwscrapeImportResult {
  investigation_id: string;
  run_id?: string;
  status: string;
  target_username: string;
  idempotent_replay: boolean;
  source_sha256: string;
  manifest_path?: string;
  counts?: {
    accounts: number;
    posts: number;
    interactions: number;
    evidence: number;
  };
  restricted?: string[];
  warnings?: string[];
  [key: string]: unknown;
}

export interface ImportManifest {
  schema_version: string;
  source: {
    filename: string;
    sha256: string;
    byte_size: number;
    original_path?: string | null;
    preserved: boolean;
  };
  imported_at: string;
  collection?: {
    tool?: string;
    tool_version?: string;
    collected_at_utc?: string;
    collection_completed_utc?: string;
    limits?: Record<string, unknown>;
    collection_status?: Record<string, unknown>;
    [key: string]: unknown;
  };
  investigation?: {
    investigation_id: string;
    run_id: string;
    target_username: string;
    [key: string]: unknown;
  };
  verification?: {
    provenance?: { section: string; verified: boolean }[];
    evidence?: { evidence_id: string; verified: boolean }[];
    evidence_all_valid?: boolean;
    [key: string]: unknown;
  };
  counts?: Record<string, unknown>;
  warnings?: string[];
  errors?: string[];
  [key: string]: unknown;
}

export interface DatasetExportRow {
  name: string;
  file_name: string;
  byte_size: number;
  relative_path: string;
}
