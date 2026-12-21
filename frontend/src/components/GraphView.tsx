import cytoscape from "cytoscape";
import { useEffect, useMemo, useRef, useState } from "react";
import type { GraphDocument } from "../api/types";
import { SourceLinks } from "./ui";

const NODE_COLORS: Record<string, string> = {
  account: "#2563eb",
  post: "#7c3aed",
  organization: "#0d9488",
  domain: "#d97706",
  url: "#4f46e5",
  media: "#db2777",
};
const EDGE_COLORS: Record<string, string> = {
  authored: "#2563eb",
  replied_to: "#0d9488",
  references: "#9333ea",
  mentions: "#0891b2",
  quotes: "#9333ea",
  reposts: "#16a34a",
  links_to: "#d97706",
  has_media: "#db2777",
};

function shorten(value: string, max: number): string {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}

interface Selection {
  kind: "node" | "edge";
  id: string;
  label: string;
  type: string;
  collected?: boolean;
  placeholder?: boolean;
  evidenceIds: string[];
  sourceUrls: string[];
  properties: Record<string, unknown>;
}

export function GraphView({
  graph,
  height = 480,
}: {
  graph: GraphDocument;
  height?: number;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const cyRef = useRef<cytoscape.Core | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [search, setSearch] = useState("");
  const [visibleTypes, setVisibleTypes] = useState<Set<string>>(new Set());
  const [stats, setStats] = useState({ shown: 0, total: 0, edges: 0, edgeTotal: 0 });

  const elements = useMemo(
    () => ({
      nodes: graph.nodes.map((node) => ({
        data: {
          id: node.id,
          label: node.label,
          type: node.type,
          collected: node.collected,
          placeholder: node.placeholder,
          evidenceIds: node.evidence_ids,
          sourceUrls: node.source_urls,
          properties: node.properties,
        },
      })),
      edges: graph.edges.map((edge) => ({
        data: {
          id: edge.id,
          source: edge.source,
          target: edge.target,
          label: edge.label,
          type: edge.type,
          evidenceIds: edge.evidence_ids,
          sourceUrls: edge.source_urls,
          properties: edge.properties,
        },
      })),
    }),
    [graph],
  );

  const allTypes = useMemo(
    () => Array.from(new Set(graph.nodes.map((node) => node.type))).sort(),
    [graph],
  );

  useEffect(() => {
    if (!containerRef.current) return;
    const cy = cytoscape({
      container: containerRef.current,
      elements,
      layout: {
        name: "cose",
        animate: false,
        randomize: false,
        padding: 24,
        nodeRepulsion: () => 4200,
        idealEdgeLength: () => 90,
        nodeOverlap: 16,
      },
      style: [
        {
          selector: "node",
          style: {
            shape: "round-rectangle",
            width: (node: cytoscape.NodeSingular) =>
              Math.max(
                34,
                Math.min(150, String(node.data("label") ?? "").length * 6.4 + 18),
              ),
            height: 30,
            label: "data(label)",
            "font-size": 11,
            "text-valign": "center",
            "text-halign": "center",
            "text-wrap": "ellipsis",
            "text-max-width": "140px",
            color: "#0f172a",
            "background-color": (node: cytoscape.NodeSingular) =>
              NODE_COLORS[String(node.data("type"))] ?? "#64748b",
            "border-width": 1.5,
            "border-color": (node: cytoscape.NodeSingular) =>
              node.data("collected") ? "#0f172a" : "#94a3b8",
            "border-style": (node: cytoscape.NodeSingular) =>
              node.data("placeholder") ? "dashed" : "solid",
            opacity: (node: cytoscape.NodeSingular) =>
              node.data("placeholder") ? 0.62 : 1,
          },
        },
        {
          selector: "node:selected",
          style: { "border-width": 4, "border-color": "#f59e0b" },
        },
        {
          selector: "edge",
          style: {
            width: 2,
            "curve-style": "bezier",
            "target-arrow-shape": "triangle",
            "target-arrow-color": (edge) => EDGE_COLORS[String(edge.data("type"))] ?? "#64748b",
            "line-color": (edge) => EDGE_COLORS[String(edge.data("type"))] ?? "#64748b",
            "line-style": "solid",
            "arrow-scale": 0.9,
          },
        },
        {
          selector: "edge:selected",
          style: {
            width: 4,
            label: "data(label)",
            "font-size": 10,
            color: "#0f172a",
            "text-background-color": "#ffffff",
            "text-background-opacity": 0.9,
            "text-background-padding": "2px",
          },
        },
      ],
    });
    cyRef.current = cy;

    const updateStats = () => {
      setStats({
        shown: cy.nodes(":visible").length,
        total: cy.nodes().length,
        edges: cy.edges(":visible").length,
        edgeTotal: cy.edges().length,
      });
    };

    cy.on("select", "node", (event) => {
      const node = event.target;
      setSelection({
        kind: "node",
        id: node.id(),
        label: String(node.data("label") ?? node.id()),
        type: String(node.data("type") ?? ""),
        collected: Boolean(node.data("collected")),
        placeholder: Boolean(node.data("placeholder")),
        evidenceIds: (node.data("evidenceIds") as string[]) ?? [],
        sourceUrls: (node.data("sourceUrls") as string[]) ?? [],
        properties: (node.data("properties") as Record<string, unknown>) ?? {},
      });
    });
    cy.on("select", "edge", (event) => {
      const edge = event.target;
      setSelection({
        kind: "edge",
        id: edge.id(),
        label: String(edge.data("label") ?? edge.id()),
        type: String(edge.data("type") ?? ""),
        evidenceIds: (edge.data("evidenceIds") as string[]) ?? [],
        sourceUrls: (edge.data("sourceUrls") as string[]) ?? [],
        properties: (edge.data("properties") as Record<string, unknown>) ?? {},
      });
    });
    cy.on("unselect", () => setSelection(null));
    updateStats();

    const resize = new ResizeObserver(() => {
      cy.resize();
      cy.fit(cy.elements(), 40);
    });
    resize.observe(containerRef.current);
    cy.fit(cy.elements(), 40);

    return () => {
      resize.disconnect();
      cy.destroy();
      cyRef.current = null;
    };
  }, [elements]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    const needle = search.trim().toLowerCase();
    cy.batch(() => {
      cy.nodes().forEach((node) => {
        const visible =
          (visibleTypes.size === 0 || visibleTypes.has(String(node.data("type")))) &&
          (needle === "" || String(node.data("label") ?? "").toLowerCase().includes(needle));
        node.style("display", visible ? "element" : "none");
      });
      cy.edges().forEach((edge) => {
        edge.style(
          "display",
          edge.source().style("display") !== "none" && edge.target().style("display") !== "none"
            ? "element"
            : "none",
        );
      });
    });
    setStats({
      shown: cy.nodes(":visible").length,
      total: cy.nodes().length,
      edges: cy.edges(":visible").length,
      edgeTotal: cy.edges().length,
    });
  }, [search, visibleTypes]);

  function toggleType(type: string) {
    setVisibleTypes((current) => {
      const next = new Set(current);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
  }

  const metadata = graph.metadata;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2 text-xs" style={{ color: "var(--color-muted)" }}>
        <span>
          {stats.shown} of {stats.total} nodes · {stats.edges} of {stats.edgeTotal} edges visible
        </span>
        <span>·</span>
        <span>
          {metadata.node_count} nodes · {metadata.edge_count} edges · verification:{" "}
          {metadata.edge_verification ?? "—"}
        </span>
        {allTypes.map((type) => (
          <label key={type} className="flex items-center gap-1">
            <input
              type="checkbox"
              checked={visibleTypes.has(type)}
              onChange={() => toggleType(type)}
            />
            {type}
          </label>
        ))}
        <input
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search labels…"
          className="rounded-md border px-2 py-1"
          style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
        />
        <button
          type="button"
          className="rounded-md border px-2 py-1"
          style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
          onClick={() => cyRef.current?.fit(cyRef.current.elements(), 40)}
        >
          Fit
        </button>
        <button
          type="button"
          className="rounded-md border px-2 py-1"
          style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}
          onClick={() => {
            const blob = new Blob([JSON.stringify(graph, null, 2)], {
              type: "application/json",
            });
            const url = URL.createObjectURL(blob);
            const anchor = document.createElement("a");
            anchor.href = url;
            anchor.download = `graph-${metadata.graph_kind ?? "content"}.json`;
            anchor.click();
            URL.revokeObjectURL(url);
          }}
        >
          Export JSON
        </button>
      </div>

      <div
        ref={containerRef}
        className="w-full rounded-xl border"
        style={{ height, borderColor: "var(--color-line)", background: "#ffffff" }}
        role="img"
        aria-label="Evidence-linked relationship graph"
      />

      {selection && (
        <div className="rounded-xl border p-3 text-sm" style={{ borderColor: "var(--color-line)", background: "var(--color-card)" }}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold" style={{ color: "var(--color-ink)" }}>
              {selection.kind === "node" ? "Node" : "Edge"} · {selection.label}
            </span>
            {selection.kind === "node" && selection.placeholder && (
              <span className="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                style={{ background: "var(--color-warn-bg)", color: "var(--color-warn)" }}>
                Referenced, not collected
              </span>
            )}
          </div>
          <dl className="mt-1 grid grid-cols-1 gap-x-6 md:grid-cols-2">
            <div>
              <dt className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>
                {selection.kind === "node" ? "Node type" : "Relationship type"}
              </dt>
              <dd>{selection.type}</dd>
            </div>
            <div>
              <dt className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>
                Evidence records
              </dt>
              <dd className="font-mono text-xs">{selection.evidenceIds.length > 0 ? selection.evidenceIds.join(", ") : "—"}</dd>
            </div>
            <div>
              <dt className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>
                Source links
              </dt>
              <dd><SourceLinks urls={selection.sourceUrls} limit={3} /></dd>
            </div>
            {selection.properties.note != null && (
              <div>
                <dt className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: "var(--color-subtle)" }}>Note</dt>
                <dd>{String(selection.properties.note)}</dd>
              </div>
            )}
          </dl>
          <details className="mt-2">
            <summary className="cursor-pointer text-xs font-medium" style={{ color: "var(--color-muted)" }}>
              Technical JSON (full record)
            </summary>
            <pre className="mt-1 max-h-48 overflow-auto rounded-md p-2 text-[11px]"
              style={{ background: "var(--color-canvas)" }}>
              {JSON.stringify(selection.properties, null, 2)}
            </pre>
          </details>
        </div>
      )}
      {metadata.coverage_note && (
        <p className="text-xs" style={{ color: "var(--color-muted)" }}>
          {metadata.coverage_note}
        </p>
      )}
    </div>
  );
}

export function nodeLabelShort(label: string): string {
  return shorten(label, 18);
}
