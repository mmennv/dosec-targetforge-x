import type { ReactNode } from "react";

const STATUS_TONES: Record<string, { label: string; bg: string; fg: string }> = {
  AVAILABLE: { label: "Available", bg: "var(--color-ok)", fg: "var(--color-ok-ink)" },
  PARTIAL: { label: "Partial", bg: "var(--color-warn)", fg: "var(--color-warn-ink)" },
  BLOCKED: { label: "Blocked", bg: "var(--color-bad)", fg: "var(--color-bad-ink)" },
  UNAVAILABLE: { label: "Unavailable", bg: "var(--color-bad)", fg: "var(--color-bad-ink)" },
  VERIFIED: { label: "Verified", bg: "var(--color-ok)", fg: "var(--color-ok-ink)" },
  FAILED: { label: "Failed", bg: "var(--color-bad)", fg: "var(--color-bad-ink)" },
  OBSERVED: { label: "Observed", bg: "var(--color-info)", fg: "var(--color-info-ink)" },
  FULL_LIVE_SUCCESS: { label: "Live success", bg: "var(--color-ok)", fg: "var(--color-ok-ink)" },
  PARTIAL_LIVE_SUCCESS: { label: "Partial live", bg: "var(--color-warn)", fg: "var(--color-warn-ink)" },
  RUNNING: { label: "Running", bg: "var(--color-danger)", fg: "var(--color-danger-ink)" },
  completed: { label: "Completed", bg: "var(--color-ok)", fg: "var(--color-ok-ink)" },
  rate_limited: { label: "Rate limited", bg: "var(--color-warn)", fg: "var(--color-warn-ink)" },
  collected: { label: "Collected", bg: "var(--color-ok)", fg: "var(--color-ok-ink)" },
  empty: { label: "Empty", bg: "var(--color-info)", fg: "var(--color-info-ink)" },
  partial: { label: "Partial", bg: "var(--color-warn)", fg: "var(--color-warn-ink)" },
  failed: { label: "Failed", bg: "var(--color-bad)", fg: "var(--color-bad-ink)" },
  unavailable: { label: "Unavailable", bg: "var(--color-bad)", fg: "var(--color-bad-ink)" },
  skipped: { label: "Skipped", bg: "var(--color-card-alt)", fg: "var(--color-muted)" },
};

export function StatusPill({ status }: { status: string }) {
  const tone = STATUS_TONES[status] ?? {
    label: status.replaceAll("_", " "),
    bg: "var(--color-card-alt)",
    fg: "var(--color-muted)",
  };
  return (
    <span
      className="inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold"
      style={{ background: tone.bg, color: tone.fg }}
      aria-label={status}
    >
      {tone.label}
    </span>
  );
}

/** Flat dark panel — the reference's borderless card. */
export function Card({
  title,
  subtitle,
  children,
  className = "",
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-lg p-4 ${className}`}
      style={{ background: "var(--color-card)" }}
    >
      {title && (
        <header className="mb-2">
          <h2 className="text-sm font-semibold" style={{ color: "var(--color-ink)" }}>{title}</h2>
          {subtitle && (
            <div className="mt-0.5 text-xs" style={{ color: "var(--color-muted)" }}>{subtitle}</div>
          )}
        </header>
      )}
      {children}
    </section>
  );
}

/** Section header with the reference's "•" prefix. */
export function SectionTitle({ label, sub }: { label: string; sub?: string }) {
  return (
    <div className="tf-section">
      <span>{label}</span>
      {sub && <span className="tf-section-sub">{sub}</span>}
    </div>
  );
}

export function MetricCard({
  label,
  value,
  hint,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
}) {
  return (
    <div className="rounded-lg px-4 py-3"
      style={{ background: "var(--color-card)" }}>
      <div className="text-[11px] font-semibold uppercase tracking-wide"
        style={{ color: "var(--color-muted)" }}>
        {label}
      </div>
      <div className="mt-0.5 break-words text-xl font-bold"
        style={{ color: "var(--color-ink)" }}>
        {value}
      </div>
      {hint && (
        <div className="mt-0.5 text-xs" style={{ color: "var(--color-subtle)" }}>{hint}</div>
      )}
    </div>
  );
}

export function Loading() {
  return (
    <div className="py-10 text-center text-sm" style={{ color: "var(--color-muted)" }}>
      Loading stored records…
    </div>
  );
}

export function ErrorBox({ error }: { error: string }) {
  return (
    <div className="rounded-lg px-4 py-3 text-sm"
      style={{ background: "var(--color-bad)", color: "var(--color-bad-ink)" }}>
      {error}
    </div>
  );
}

export function EmptyState({ title, note }: { title: string; note?: string }) {
  return (
    <div className="rounded-lg border border-dashed px-4 py-8 text-center"
      style={{ borderColor: "var(--color-line-strong)", background: "var(--color-card)" }}>
      <div className="text-sm font-semibold" style={{ color: "var(--color-ink)" }}>{title}</div>
      {note && (
        <div className="mx-auto mt-1 max-w-xl text-xs" style={{ color: "var(--color-muted)" }}>
          {note}
        </div>
      )}
    </div>
  );
}

export function KV({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="py-1.5">
      <dt className="text-[11px] font-semibold uppercase tracking-wide"
        style={{ color: "var(--color-subtle)" }}>
        {label}
      </dt>
      <dd className="mt-0.5 break-words text-sm" style={{ color: "var(--color-body)" }}>{children}</dd>
    </div>
  );
}

export function Timestamp({ value }: { value?: string | null }) {
  if (!value) return <span style={{ color: "var(--color-subtle)" }}>—</span>;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return <span>{value}</span>;
  return <span>{date.toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC")}</span>;
}

export function SourceLinks({ urls, limit = 2 }: { urls?: string[] | null; limit?: number }) {
  if (!urls || urls.length === 0) {
    return <span style={{ color: "var(--color-subtle)" }}>None</span>;
  }
  const shown = urls.slice(0, limit);
  return (
    <span className="flex flex-col gap-0.5">
      {shown.map((url, index) => (
        <a
          key={`${url}-${index}`}
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          className="break-all text-xs"
          title={url}
        >
          {url.length > 70 ? `${url.slice(0, 67)}…` : url}
        </a>
      ))}
      {urls.length > limit && (
        <span className="text-xs" style={{ color: "var(--color-subtle)" }}>
          +{urls.length - limit} more
        </span>
      )}
    </span>
  );
}

/** Primary brick button. */
export function PrimaryButton({
  children,
  onClick,
  disabled,
  type = "button",
  className = "",
}: {
  children: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  type?: "button" | "submit";
  className?: string;
}) {
  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      className={`rounded-md px-4 py-2 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50 ${className}`}
      style={{ background: "var(--color-accent)", color: "var(--color-accent-ink)" }}
    >
      {children}
    </button>
  );
}

/** Secondary gray button. */
export function SecondaryButton({
  children,
  onClick,
  disabled,
  className = "",
}: {
  children: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`rounded-md px-3 py-1.5 text-sm font-medium disabled:opacity-50 ${className}`}
      style={{ background: "var(--color-card-alt)", color: "var(--color-body)" }}
    >
      {children}
    </button>
  );
}

/** Selectable chip: coral when active (reference "ALL" chip), flat otherwise. */
export function Chip({
  label,
  active,
  onClick,
}: {
  label: string;
  active: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="rounded-full px-3 py-1 text-xs font-semibold"
      style={
        active
          ? { background: "var(--color-coral)", color: "var(--color-coral-ink)" }
          : { background: "var(--color-card-alt)", color: "var(--color-muted)" }
      }
    >
      {label}
    </button>
  );
}

/** Navy selected-option chip (reference "RECOMMENDED"). */
export function SelectChip({
  label,
  active,
  onClick,
  detail,
}: {
  label: string;
  active: boolean;
  onClick?: () => void;
  detail?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="rounded-md px-3 py-2 text-left"
      style={
        active
          ? { background: "var(--color-select)", color: "var(--color-select-ink)" }
          : { background: "var(--color-card-alt)", color: "var(--color-muted)" }
      }
    >
      <div className="text-xs font-bold uppercase tracking-wide">{label}</div>
      {detail && <div className="text-[11px] opacity-80">{detail}</div>}
    </button>
  );
}
