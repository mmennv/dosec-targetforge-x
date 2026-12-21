import type { ReactNode } from "react";

const STATUS_TONES: Record<string, { label: string; bg: string; fg: string }> = {
  AVAILABLE: { label: "Available", bg: "var(--color-ok-bg)", fg: "var(--color-ok)" },
  PARTIAL: { label: "Partial", bg: "var(--color-warn-bg)", fg: "var(--color-warn)" },
  BLOCKED: { label: "Blocked", bg: "var(--color-danger-bg)", fg: "var(--color-danger)" },
  UNAVAILABLE: { label: "Unavailable", bg: "var(--color-danger-bg)", fg: "var(--color-danger)" },
  VERIFIED: { label: "Verified", bg: "var(--color-ok-bg)", fg: "var(--color-ok)" },
  FAILED: { label: "Failed", bg: "var(--color-danger-bg)", fg: "var(--color-danger)" },
  OBSERVED: { label: "Observed", bg: "var(--color-info-bg)", fg: "var(--color-info)" },
  FULL_LIVE_SUCCESS: { label: "Live success", bg: "var(--color-ok-bg)", fg: "var(--color-ok)" },
  PARTIAL_LIVE_SUCCESS: { label: "Partial live", bg: "var(--color-warn-bg)", fg: "var(--color-warn)" },
};

export function StatusPill({ status }: { status: string }) {
  const tone = STATUS_TONES[status] ?? {
    label: status.replaceAll("_", " "),
    bg: "#f1f5f9",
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
      className={`rounded-xl border bg-white p-4 ${className}`}
      style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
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
    <div className="rounded-xl border bg-white px-4 py-3"
      style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}>
      <div className="text-xs font-medium uppercase tracking-wide" style={{ color: "var(--color-muted)" }}>
        {label}
      </div>
      <div className="mt-0.5 break-words text-xl font-semibold" style={{ color: "var(--color-ink)" }}>
        {value}
      </div>
      {hint && <div className="mt-0.5 text-xs" style={{ color: "var(--color-subtle)" }}>{hint}</div>}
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
    <div className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">
      {error}
    </div>
  );
}

export function EmptyState({ title, note }: { title: string; note?: string }) {
  return (
    <div className="rounded-xl border border-dashed px-4 py-8 text-center"
      style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}>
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
      <dt className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>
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
