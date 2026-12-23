import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import type { GraphDocument } from "../api/types";
import { MembershipCoverage, type MembershipSummary } from "../components/MembershipCoverage";
import { DatasetRows } from "../components/DatasetRows";
import { GraphView } from "../components/GraphView";
import { Card, Chip, EmptyState, ErrorBox, Loading, MetricCard, SectionTitle, StatusPill } from "../components/ui";

type Mode = "corrected" | "original" | "comparison";
type Tab = "content" | "conversation" | "follow" | "sample";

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
    setGraph(null);
    setNetwork(null);
    setComparison(null);
    setTab("content");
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

  const members = network?.investigation_id === investigationId
    ? network?.restricted_membership_summary as MembershipSummary | null : null;
  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;

  return (
    <div className="flex flex-col gap-5">
      <header>
        <h1 className="text-xl font-bold" style={{ color: "var(--color-ink)" }}>
          Network Intelligence
        </h1>
        <p className="text-sm" style={{ color: "var(--color-muted)" }}>
          Content, conversations, follow snapshots and verified samples are shown separately.
        </p>
      </header>

      <div className="flex flex-wrap gap-2">
        {(
          [
            ["content", "Content Graph"],
            ["conversation", "Conversation Graph"],
            ["follow", "Follow Network"],
            ...(network?.sample_graph ? [["sample", "Sample observations"]] : []),
          ] as [Tab, string][]
        ).map(([key, label]) => (
          <Chip key={key} label={label} active={tab === key} onClick={() => setTab(key)} />
        ))}
      </div>

      {tab === "sample" && Boolean(network?.sample_graph) && (
        <>
          <GraphView graph={network?.sample_graph as GraphDocument} height={520} />
          <DatasetRows datasets={network?.datasets} />
        </>
      )}
      {tab === "content" && (
        <>
          <SectionTitle
            label="Network Graph"
            sub="drag nodes · click for detail · evidence-linked edges"
          />
          <div className="flex flex-wrap items-center gap-2">
            {(
              [
                ["corrected", "Corrected (analysis-corrections-v1)"],
                ["original", "Original stored derivation"],
                ["comparison", "Comparison summary"],
              ] as [Mode, string][]
            ).map(([key, label]) => (
              <Chip key={key} label={label} active={mode === key} onClick={() => setMode(key)} />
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
          {members && <MembershipCoverage summary={members}/>}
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
                    <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-4">
                      <MetricCard label="Accounts" value={degrees.length} />
                      <MetricCard label="Mutual pairs" value={mutual.length} />
                      <MetricCard label="Incoming" value={(summary.incoming as unknown[])?.length ?? 0} />
                      <MetricCard label="Outgoing" value={(summary.outgoing as unknown[])?.length ?? 0} />
                    </div>
                    {(() => {
                      const graph = snapshot.graph as GraphDocument | undefined;
                      return graph ? <GraphView graph={graph} height={420} /> : null;
                    })()}
                  </Card>
                );
              })}
            </div>
          ) : members ? null : (
            <EmptyState
              title="No separate follow snapshots"
              note="Verified member samples appear in Sample observations when available. Profile totals cannot identify members."
            />
          )}
        </>
      )}
    </div>
  );
}
