import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { DatasetRows } from "../components/DatasetRows";
import { api } from "../api/client";
import {
  Chip,
  EmptyState,
  ErrorBox,
  Loading,
  SourceLinks,
  Timestamp,
} from "../components/ui";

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
  const [onlyTarget, setOnlyTarget] = useState(false);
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
      return (!onlyTarget || (!!body?.target_account_id && post.author_account_id === body.target_account_id))
        && (kind === "" || postKind === kind) && (needle === "" || text.includes(needle));
    }).sort((a, b) => (Date.parse(String(b.created_at)) || 0) - (Date.parse(String(a.created_at)) || 0));
  }, [body, search, kind, onlyTarget]);

  const timeline = useMemo(() => {
    const counts = new Map<string, number>();
    for (const post of posts) {
      const time = Date.parse(String(post.created_at));
      if (!Number.isFinite(time)) continue;
      const month = new Date(time).toISOString().slice(0, 7);
      counts.set(month, (counts.get(month) ?? 0) + 1);
    }
    return [...counts].sort(([a], [b]) => a.localeCompare(b));
  }, [posts]);

  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;

  const summary = (body?.classification_summary as Record<string, number>) ?? {};
  const kinds = Object.keys(KIND_LABELS).filter((key) => summary[key] !== undefined);
  const totalPosts = (body?.posts as unknown[])?.length ?? 0;

  return (
    <div className="flex flex-col gap-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>
            {"\u2022"} Collected Posts
          </h1>
          <p className="text-sm" style={{ color: "var(--color-muted)" }}>
            Stored posts with corrected classification, engagement metrics and source links.
            Repost origin IDs are shown only when the source actually returned them.
          </p>
        </div>
        <span className="rounded-full px-3 py-1 text-xs font-semibold"
          style={{ background: "var(--color-card-alt)", color: "var(--color-muted)" }}>
          {posts.length} of {totalPosts} posts shown
        </span>
      </header>
      <DatasetRows datasets={body?.datasets} names={["replies", "mentions", "media", "context_tweets", "referenced_tweets", "unavailable_references"]} />

      <div className="flex flex-wrap items-center gap-2">
        {Boolean(body?.target_account_id) && (
          <Chip label="Target-authored only" active={onlyTarget} onClick={() => setOnlyTarget(!onlyTarget)} />
        )}
        {kinds.map((key) => (
          <Chip
            key={key}
            label={`${KIND_LABELS[key]} (${summary[key]})`}
            active={kind === key}
            onClick={() => setKind((current) => (current === key ? "" : key))}
          />
        ))}
        {kinds.length > 0 && (
          <Chip label="All" active={kind === ""} onClick={() => setKind("")} />
        )}
        <input
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search post text…"
          className="ml-auto rounded-md px-3 py-1.5 text-sm"
          style={{ background: "var(--color-card)", color: "var(--color-body)" }}
        />
      </div>

      {timeline.length > 0 && (
        <details className="rounded-lg p-3 text-xs" style={{ background: "var(--color-card)" }}>
          <summary className="cursor-pointer">Timeline · filtered posts by publication month (UTC)</summary>
          <p className="my-2">Only observed dates are shown. Missing months have unknown coverage.</p>
          {timeline.map(([month, count]) => (
            <div className="flex items-center gap-3 py-0.5" key={month}>
              <span>{month}</span>
              <meter className="w-1/2" min={0} max={posts.length} value={count} aria-label={month} />
              <span>{count}</span>
            </div>
          ))}
        </details>
      )}
      {posts.length === 0 ? (
        <EmptyState
          title="No posts match"
          note="Stored posts are filtered locally; nothing is fetched on filter."
        />
      ) : (
        <div className="flex flex-col gap-2">
          {posts.map((post, index) => {
            const classification = (post.post_classification as Record<string, unknown>) ?? {};
            const metrics = (post.metrics as Record<string, number>) ?? {};
            const media = (post.media as Record<string, unknown>[]) ?? [];
            const missing = (post.missing_fields as string[]) ?? [];
            const attribution = (classification.attribution_notes as string[]) ?? [];
            const postKind = String(classification.kind ?? "unclassified");
            return (
              <div key={String(post.post_id ?? index)} className="rounded-lg p-4"
                style={{ background: "var(--color-card)" }}>
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="rounded px-1.5 py-0.5 font-mono text-[10px]"
                    style={{ background: "var(--color-canvas)", color: "var(--color-subtle)" }}>
                    {String(index + 1).padStart(2, "0")}
                  </span>
                  <span className="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                    style={{ background: "var(--color-info)", color: "var(--color-info-ink)" }}>
                    {KIND_LABELS[postKind] ?? "Unclassified"}
                  </span>
                  <span className="font-mono text-xs" style={{ color: "var(--color-muted)" }}>
                    {String(post.post_id ?? "—")}
                  </span>
                  <span className="text-xs" style={{ color: "var(--color-muted)" }}>
                    by @{String(post.author_username ?? "—")} · <Timestamp value={String(post.created_at ?? "")} />
                  </span>
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm" style={{ color: "var(--color-body)" }}>
                  {String(post.text ?? "—")}
                </p>
                {attribution.length > 0 && (
                  <div className="mt-2 rounded-md px-3 py-2 text-xs"
                    style={{ background: "var(--color-warn)", color: "var(--color-warn-ink)" }}>
                    {attribution.map((note) => (
                      <p key={note}>{note}</p>
                    ))}
                  </div>
                )}
                {Object.keys(metrics).length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    {Object.entries(metrics).map(([key, value]) => (
                      <span key={key} className="rounded-md px-2 py-1 text-xs"
                        style={{ background: "var(--color-card-alt)", color: "var(--color-muted)" }}>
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
                <Link className="text-xs" to={"../explorer?section=normalized.posts&record=" + post.post_id}>Inspect source appearances →</Link>
                <details className="mt-2">
                  <summary className="cursor-pointer text-xs font-medium" style={{ color: "var(--color-muted)" }}>
                    Technical JSON
                  </summary>
                  <pre className="mt-1 max-h-56 overflow-auto rounded-md p-2 text-[11px]"
                    style={{ background: "var(--color-canvas)" }}>
                    {JSON.stringify(post, null, 2)}
                  </pre>
                </details>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
