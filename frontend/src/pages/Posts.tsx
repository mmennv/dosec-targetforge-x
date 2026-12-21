import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import { Card, EmptyState, ErrorBox, Loading, SourceLinks, Timestamp } from "../components/ui";

const KIND_LABELS: Record<string, string> = {
  original: "Original",
  repost: "Repost",
  quote: "Quote",
  repost_of_quote: "Repost of quote",
  reply: "Reply",
  unclassified: "Unclassified",
};

export function Posts() {
  const { investigationId } = useParams();
  const [body, setBody] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [kind, setKind] = useState("");

  useEffect(() => {
    if (!investigationId) return;
    let cancelled = false;
    api
      .posts(investigationId)
      .then((result) => {
        if (!cancelled) setBody(result);
      })
      .catch((exc: Error) => {
        if (!cancelled) setError(exc.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [investigationId]);

  const posts = useMemo(() => {
    const all = (body?.posts as Record<string, unknown>[]) ?? [];
    const needle = search.trim().toLowerCase();
    return all.filter((post) => {
      const classification = (post.post_classification as Record<string, string>) ?? {};
      const postKind = String(classification.kind ?? "unclassified");
      const text = String(post.text ?? "").toLowerCase();
      return (kind === "" || postKind === kind) && (needle === "" || text.includes(needle));
    });
  }, [body, search, kind]);

  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;

  const summary = (body?.classification_summary as Record<string, number>) ?? {};
  const kinds = Object.keys(KIND_LABELS).filter((key) => summary[key] !== undefined);

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>Posts Explorer</h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Stored posts with corrected classification, engagement metrics and source links.
          Repost origin IDs are shown only when the source actually returned them.
        </p>
      </header>

      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search post text…"
          className="rounded-md border px-3 py-1.5 text-sm"
          style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
        />
        <select
          value={kind}
          onChange={(event) => setKind(event.target.value)}
          className="rounded-md border px-2 py-1.5 text-sm"
          style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
        >
          <option value="">All classifications</option>
          {kinds.map((key) => (
            <option key={key} value={key}>
              {KIND_LABELS[key]} ({summary[key]})
            </option>
          ))}
        </select>
        <span className="text-xs" style={{ color: "var(--color-muted)" }}>
          {posts.length} of {(body?.posts as unknown[])?.length ?? 0} posts shown
        </span>
      </div>

      {posts.length === 0 ? (
        <EmptyState
          title="No posts match"
          note="Stored posts are filtered locally; nothing is fetched on filter."
        />
      ) : (
        posts.map((post, index) => {
          const classification = (post.post_classification as Record<string, unknown>) ?? {};
          const metrics = (post.metrics as Record<string, number>) ?? {};
          const media = (post.media as Record<string, unknown>[]) ?? [];
          const missing = (post.missing_fields as string[]) ?? [];
          const attribution = (classification.attribution_notes as string[]) ?? [];
          return (
            <Card
              key={String(post.post_id ?? index)}
              title={
                <span className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                    style={{ background: "var(--color-info-bg)", color: "var(--color-info)" }}>
                    {KIND_LABELS[String(classification.kind ?? "unclassified")] ?? "Unclassified"}
                  </span>
                  <span className="font-mono text-xs">{String(post.post_id ?? "—")}</span>
                  <span className="text-xs" style={{ color: "var(--color-muted)" }}>
                    by @{String(post.author_username ?? "—")} · <Timestamp value={String(post.created_at ?? "")} />
                  </span>
                </span>
              }
            >
              <p className="whitespace-pre-wrap text-sm" style={{ color: "var(--color-body)" }}>
                {String(post.text ?? "—")}
              </p>
              {attribution.length > 0 && (
                <div className="mt-2 rounded-md px-3 py-2 text-xs"
                  style={{ background: "var(--color-warn-bg)", color: "var(--color-warn)" }}>
                  {attribution.map((note) => (
                    <p key={note}>{note}</p>
                  ))}
                </div>
              )}
              {Object.keys(metrics).length > 0 && (
                <div className="mt-2 flex flex-wrap gap-2">
                  {Object.entries(metrics).map(([key, value]) => (
                    <span key={key} className="rounded-md px-2 py-1 text-xs"
                      style={{ background: "var(--color-canvas)", color: "var(--color-muted)" }}>
                      {key.replaceAll("_", " ")}: {value}
                    </span>
                  ))}
                </div>
              )}
              {media.length > 0 && (
                <div className="mt-2 text-xs" style={{ color: "var(--color-muted)" }}>
                  Media: {media.length} object(s) recorded with the post.
                </div>
              )}
              {missing.length > 0 && (
                <p className="mt-1 text-xs" style={{ color: "var(--color-subtle)" }}>
                  Missing fields: {missing.join(", ")}
                </p>
              )}
              <div className="mt-2">
                <SourceLinks urls={[post.source_url, post.canonical_url].filter(
                  (value): value is string => typeof value === "string" && value.length > 0,
                )} limit={2} />
              </div>
              <details className="mt-2">
                <summary className="cursor-pointer text-xs font-medium" style={{ color: "var(--color-muted)" }}>
                  Technical JSON
                </summary>
                <pre className="mt-1 max-h-56 overflow-auto rounded-md p-2 text-[11px]"
                  style={{ background: "var(--color-canvas)" }}>
                  {JSON.stringify(post, null, 2)}
                </pre>
              </details>
            </Card>
          );
        })
      )}
    </div>
  );
}
