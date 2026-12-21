import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import type { ConversationBundle } from "../api/types";
import { GraphView } from "../components/GraphView";
import { Card, EmptyState, ErrorBox, Loading, MetricCard, SectionTitle } from "../components/ui";

interface Thread {
  conversation_id: string;
  root_post_id: string;
  root_collected: boolean;
  post_count: number;
  reply_count: number;
  authored_replies_by_target: number;
  replies_to_target_posts: number;
  started_at?: string | null;
  participants: {
    author_username?: string | null;
    is_target: boolean;
    post_count: number;
  }[];
}

interface Summary {
  distinct_conversations: number;
  collected_posts: number;
  posts_with_reply_parent: number;
  authored_replies_by_target: number;
  replies_to_target_posts: number;
  threads_with_uncollected_root: number;
  missing_parent_count: number;
  missing_parent_refs: { post_id: string; parent_post_id: string }[];
  threads: Thread[];
  coverage_note: string;
}

export function Conversations() {
  const { investigationId } = useParams();
  const [bundle, setBundle] = useState<ConversationBundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!investigationId) return;
    let cancelled = false;
    api
      .conversations(investigationId)
      .then((result) => {
        if (!cancelled) setBundle(result);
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

  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  if (!bundle) return <EmptyState title="No conversation data" />;

  const summary = bundle.summary as unknown as Summary;

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>
          Replies & Conversations
        </h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Threads derived only from collected posts. A reply keeps its actual recorded
          author; uncollected parents are reported as unavailable — never fabricated.
        </p>
      </header>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <MetricCard label="Distinct conversations" value={summary.distinct_conversations} />
        <MetricCard label="Collected posts" value={summary.collected_posts} />
        <MetricCard label="Replies by target" value={summary.authored_replies_by_target} />
        <MetricCard label="Replies to target posts" value={summary.replies_to_target_posts} />
        <MetricCard label="Posts with reply parent" value={summary.posts_with_reply_parent} />
        <MetricCard label="Uncollected parents" value={summary.missing_parent_count} />
      </div>

      <SectionTitle label="Threads" sub="derived from collected posts only" />
      <Card>
        {summary.threads.length === 0 ? (
          <EmptyState
            title="No threads recorded"
            note="Stored posts carry no conversation references for this investigation."
          />
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>
                <th className="py-1.5 pr-2 font-semibold">Conversation</th>
                <th className="py-1.5 pr-2 font-semibold">Root</th>
                <th className="py-1.5 pr-2 font-semibold">Posts</th>
                <th className="py-1.5 pr-2 font-semibold">Replies</th>
                <th className="py-1.5 pr-2 font-semibold">By target</th>
                <th className="py-1.5 pr-2 font-semibold">To target</th>
                <th className="py-1.5 font-semibold">Participants</th>
              </tr>
            </thead>
            <tbody>
              {summary.threads.map((thread) => (
                <tr key={thread.conversation_id} className="border-t" style={{ borderColor: "var(--color-line)" }}>
                  <td className="py-1.5 pr-2 font-mono text-xs">{thread.conversation_id}</td>
                  <td className="py-1.5 pr-2 font-mono text-xs">
                    {thread.root_post_id}
                    {!thread.root_collected && (
                      <span className="ml-1 rounded-full px-1.5 py-0.5 text-[10px]"
                        style={{ background: "var(--color-warn)", color: "var(--color-warn-ink)" }}>
                        root not collected
                      </span>
                    )}
                  </td>
                  <td className="py-1.5 pr-2">{thread.post_count}</td>
                  <td className="py-1.5 pr-2">{thread.reply_count}</td>
                  <td className="py-1.5 pr-2">{thread.authored_replies_by_target}</td>
                  <td className="py-1.5 pr-2">{thread.replies_to_target_posts}</td>
                  <td className="py-1.5 text-xs" style={{ color: "var(--color-muted)" }}>
                    {thread.participants
                      .map((participant) => {
                        const handle = participant.author_username ?? "unknown";
                        return `${participant.is_target ? "@" : ""}${handle}(${participant.post_count})`;
                      })
                      .join(", ")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {summary.missing_parent_refs.length > 0 && (
        <>
          <SectionTitle label="Uncollected Referenced Parents" sub="reported honestly — never fabricated" />
          <Card>
          <ul className="list-inside list-disc text-sm" style={{ color: "var(--color-body)" }}>
            {summary.missing_parent_refs.map((ref) => (
              <li key={`${ref.post_id}-${ref.parent_post_id}`} className="py-0.5">
                reply <span className="font-mono text-xs">{ref.post_id}</span> references parent{" "}
                <span className="font-mono text-xs">{ref.parent_post_id}</span> — not collected
              </li>
            ))}
          </ul>
          </Card>
        </>
      )}

      <SectionTitle
        label="Conversation Graph"
        sub="collected accounts and posts plus dashed placeholder nodes for uncollected referenced posts; every edge is evidence-linked"
      />
      <Card>
        <GraphView graph={bundle.graph} height={460} />
      </Card>
    </div>
  );
}
