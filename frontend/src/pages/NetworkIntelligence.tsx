import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import type { GraphDocument } from "../api/types";
import { GraphView } from "../components/GraphView";
import { Card, EmptyState, ErrorBox, Loading, StatusPill } from "../components/ui";

type Mode = "corrected" | "original" | "comparison";
type Tab = "content" | "conversation" | "follow";

export function NetworkIntelligence() {
  const { investigationId } = useParams();
  const [tab, setTab] = useState<Tab>("content");
  const [mode, setMode] = useState<Mode>("corrected");
  const [graph, setGraph] = useState<GraphDocument | null>(null);
  const [comparison, setComparison] = useState<{
    corrected?: GraphDocument;
    original?: GraphDocument;
  } | null>(null);
  const [conversation, setConversation] = useState<GraphDocument | null>(null);
  const [network, setNetwork] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!investigationId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    Promise.all([
      api.graphComparison(investigationId).catch(() => null),
      api.conversations(investigationId).then((bundle) => bundle.graph).catch(() => null),
      api.network(investigationId).catch(() => null),
    ])
      .then(([comparisonResult, conversationGraph, networkBundles]) => {
        if (cancelled) return;
        if (comparisonResult) {
          setComparison(comparisonResult);
          setGraph(comparisonResult.corrected);
        }
        setConversation(conversationGraph);
        setNetwork(networkBundles);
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

  useEffect(() => {
    if (!investigationId || mode === "comparison") return;
    let cancelled = false;
    api
      .graph(investigationId, mode)
      .then((result) => {
        if (!cancelled) setGraph(result);
      })
      .catch((exc: Error) => {
        if (!cancelled) setError(exc.message);
      });
    return () => {
      cancelled = true;
    };
  }, [investigationId, mode]);

  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>
          Network Intelligence
        </h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Three independent graph modes: content relationships, conversations, and the
          follow network. Every edge carries evidence references — nothing is inferred.
        </p>
      </header>

      <div className="flex flex-wrap gap-2">
        {(
          [
            ["content", "Content Graph"],
            ["conversation", "Conversation Graph"],
            ["follow", "Follow Network"],
          ] as [Tab, string][]
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className="rounded-md px-3 py-1.5 text-sm font-medium"
            style={{
              background: tab === key ? "var(--color-accent)" : "var(--color-card)",
              color: tab === key ? "#ffffff" : "var(--color-muted)",
              border: "1px solid var(--color-line)",
            }}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "content" && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            {(
              [
                ["corrected", "Corrected (analysis-corrections-v1)"],
                ["original", "Original stored derivation"],
                ["comparison", "Comparison summary"],
              ] as [Mode, string][]
            ).map(([key, label]) => (
              <label key={key} className="flex items-center gap-1.5 text-sm">
                <input
                  type="radio"
                  name="graph-mode"
                  checked={mode === key}
                  onChange={() => setMode(key)}
                />
                {label}
              </label>
            ))}
          </div>
          {mode === "comparison" && comparison ? (
            <Card
              title="Comparison summary"
              subtitle="The corrected view is derived over SHA-256-verified evidence; stored rows and evidence bytes are unchanged."
            >
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-[11px] uppercase tracking-wide"
                    style={{ color: "var(--color-subtle)" }}>
                    <th className="py-1.5 pr-2 font-semibold">Metric</th>
                    <th className="py-1.5 pr-2 font-semibold">Corrected</th>
                    <th className="py-1.5 font-semibold">Original</th>
                  </tr>
                </thead>
                <tbody>
                  {[["nodes", "node_count"], ["edges", "edge_count"]].map(([label, key]) => (
                    <tr key={key} className="border-t" style={{ borderColor: "var(--color-line)" }}>
                      <td className="py-1.5 pr-2">{label}</td>
                      <td className="py-1.5 pr-2">{String(comparison.corrected?.metadata?.[key] ?? "—")}</td>
                      <td className="py-1.5">{String(comparison.original?.metadata?.[key] ?? "—")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          ) : graph ? (
            <GraphView graph={graph} height={520} />
          ) : (
            <EmptyState title="No content graph available" />
          )}
        </>
      )}

      {tab === "conversation" &&
        (conversation ? (
          <GraphView graph={conversation} height={520} />
        ) : (
          <EmptyState
            title="No conversation graph available"
            note="The conversation graph is built from collected posts only."
          />
        ))}

      {tab === "follow" && (
        <>
          <Card title="Live collection status">
            <div className="flex items-center gap-2">
              <StatusPill status="BLOCKED" />
              <span className="text-sm" style={{ color: "var(--color-body)" }}>
                {String(network?.live_status ?? "Live follower collection is not available.")}
              </span>
            </div>
          </Card>
          {network?.has_snapshots ? (
            <div className="flex flex-col gap-4">
              {(network.snapshots as Record<string, unknown>[]).map((snapshot) => {
                const summary = snapshot.summary as Record<string, unknown>;
                const degrees = (summary.degrees as { account_id: string; in_degree: number; out_degree: number }[]) ?? [];
                const mutual = (summary.mutual as [string, string][]) ?? [];
                return (
                  <Card
                    key={String(snapshot.snapshot_id)}
                    title={`Snapshot ${String(snapshot.snapshot_id)}`}
                    subtitle="Offline stored follow observations — read-only."
                  >
                    <div className="mb-2 grid grid-cols-2 gap-2 md:grid-cols-4">
                      <div className="rounded-md px-3 py-2" style={{ background: "var(--color-canvas)" }}>
                        <div className="text-[11px] uppercase" style={{ color: "var(--color-subtle)" }}>Accounts</div>
                        <div className="text-lg font-semibold">{degrees.length}</div>
                      </div>
                      <div className="rounded-md px-3 py-2" style={{ background: "var(--color-canvas)" }}>
                        <div className="text-[11px] uppercase" style={{ color: "var(--color-subtle)" }}>Mutual pairs</div>
                        <div className="text-lg font-semibold">{mutual.length}</div>
                      </div>
                      <div className="rounded-md px-3 py-2" style={{ background: "var(--color-canvas)" }}>
                        <div className="text-[11px] uppercase" style={{ color: "var(--color-subtle)" }}>Incoming</div>
                        <div className="text-lg font-semibold">{(summary.incoming as unknown[])?.length ?? 0}</div>
                      </div>
                      <div className="rounded-md px-3 py-2" style={{ background: "var(--color-canvas)" }}>
                        <div className="text-[11px] uppercase" style={{ color: "var(--color-subtle)" }}>Outgoing</div>
                        <div className="text-lg font-semibold">{(summary.outgoing as unknown[])?.length ?? 0}</div>
                      </div>
                    </div>
                    {(() => {
                      const graph = snapshot.graph as GraphDocument | undefined;
                      return graph ? <GraphView graph={graph} height={420} /> : null;
                    })()}
                  </Card>
                );
              })}
            </div>
          ) : (
            <EmptyState
              title="Follower member lists not collected"
              note="No follow snapshots are stored for this investigation. A follower count of N never means N known follower identities — no synthetic edges are built from profile metrics."
            />
          )}
        </>
      )}
    </div>
  );
}
