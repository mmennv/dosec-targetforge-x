import { Card, StatusPill } from "./ui";

interface Sample {
  dataset: string;
  status: string;
  stop_reason?: string;
  items: Record<string, unknown>[];
}

/** Stored latest-run memberships. Never fetch links or infer missing fields. */
export function DatasetRows({ datasets, names }: { datasets: unknown; names?: string[] }) {
  const groups = ((datasets ?? []) as Sample[]).filter(d => !names || names.includes(d.dataset));
  if (!groups.length) return null;
  return (
    <Card title="Latest verified observations" subtitle="Memberships overlap. Directions are relative to the target.">
      {groups.map(group => (
        <details key={group.dataset} className="py-1.5 text-sm">
          <summary className="cursor-pointer capitalize">
            {group.dataset.replaceAll("_", " ")} · {group.status === "restricted" ? "Member details withheld" : group.items.length}{" "}
            <StatusPill status={group.status} /> <span className="text-xs">{group.stop_reason}</span>
          </summary>
          {group.items.map((item, index) => (
            <article key={index} className="mt-2 rounded p-3" style={{ background: "var(--color-card-alt)" }}>
              {item.text != null && <p dir="auto" className="mb-2 whitespace-pre-wrap">{String(item.text)}</p>}
              <dl className="grid grid-cols-[minmax(7rem,25%)_1fr] gap-1 text-xs">
                {Object.entries(item).filter(([key, v]) => key !== "text" && v != null).map(([key, v]) => (
                  <div className="contents" key={key}>
                    <dt style={{ color: "var(--color-muted)" }}>{key.replaceAll("_", " ")}</dt>
                    <dd className="break-all">{Array.isArray(v) ? v.join(", ") : typeof v === "object" ? JSON.stringify(v) : String(v)}</dd>
                  </div>
                ))}
              </dl>
            </article>
          ))}
        </details>
      ))}
    </Card>
  );
}
