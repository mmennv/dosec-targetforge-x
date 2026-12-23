import "./evidenceStatus.css";

export interface CheckedRecord {
  endpoint?: string;
  provider?: string;
  retrieved_at?: string | null;
  http_status?: number | null;
  content_sha256?: string;
  verification_status?: string;
  representation?: string;
  current_verification?: {
    integrity: string; file_integrity: string; metadata_integrity: string;
    normalized_integrity: string; actual_sha256?: string | null; reason: string;
    provenance: string; provenance_detail: string; retrieval: string; stored_status?: string;
    checked_at: string | null;
  };
}

export function EvidenceStatus({record, compact=false}: {record: CheckedRecord; compact?: boolean}) {
  const check = record.current_verification;
  const stored = record.verification_status ?? check?.stored_status ?? "Unknown";
  return <section className="tf-check" aria-label="Retained evidence verification">
    <div className="tf-check-heading">
      <strong>{record.endpoint || "No recorded operation"}</strong>
      <span>{record.provider} · {record.http_status == null ? "No HTTP status" : "Recorded HTTP "+record.http_status}</span>
    </div>
    <div className="tf-check-line">
      <span data-result={check?.integrity}>Record integrity · {check?.integrity ?? "NOT_CHECKED"}</span>
      <span data-result={check?.provenance}>Local provenance · {check?.provenance ?? "NOT_CHECKED"}</span>
      <span>Stored status · {stored}</span>
    </div>
    <p>Checked locally · {check?.checked_at ?? "No check recorded"}</p>
    {record.representation === "parsed_serialization" &&
      <p>Serialized JSON was retained. Original HTTP bytes are unavailable. The stored label describes capture.</p>}
    {check && <p>{check.provenance_detail}</p>}
    {!compact && <>
      <dl>
        <div><dt>File SHA-256 and size</dt><dd>{check?.file_integrity ?? "NOT_CHECKED"}</dd></div>
        <div><dt>Metadata digest</dt><dd>{check?.metadata_integrity ?? "NOT_CHECKED"}</dd></div>
        <div><dt>Normalized records</dt><dd>{check?.normalized_integrity ?? "NOT_CHECKED"}</dd></div>
        <div><dt>Retrieval</dt><dd>{check?.retrieval ?? "NOT_RECORDED"}</dd></div>
      </dl>
      <p>{check?.reason}</p>
      <p>Recorded SHA-256 · <code>{record.content_sha256 ?? "Unavailable"}</code></p>
      <p>Computed SHA-256 · <code>{check?.actual_sha256 ?? "Unavailable"}</code></p>
      <small>HTTP status describes retrieval only. These checks cannot establish provider authenticity.</small>
    </>}
  </section>;
}
