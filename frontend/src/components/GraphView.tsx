import { GraphMedia } from "./Media";
import { Link } from "react-router-dom";
import cytoscape from "cytoscape";
import { useEffect, useMemo, useRef, useState } from "react";
import type { GraphDocument } from "../api/types";
import { SourceLinks } from "./ui";

// Warm reference palette (measured): coral primary, tan secondary, light coral posts.
const NODE_COLORS: Record<string, string> = {
  account: "#8b5b3e",
  post: "#e77773",
  organization: "#8b5b3e",
  domain: "#a97f55",
  url: "#9b6a52",
  media: "#c88b6e",
};
const TARGET_COLOR = "#c9473f";
const PLACEHOLDER_COLOR = "#33261f";
const NODE_TEXT_COLORS: Record<string, string> = {
  account: "#fff7f4",
  post: "#23100e",
  organization: "#fff7f4",
  domain: "#1a1211",
  url: "#1a1211",
  media: "#23100e",
};
const EDGE_COLORS: Record<string, string> = {
  authored: "#a8b6d4",
  replied_to: "#9ec2aa",
  references: "#c7b37a",
  mentions: "#b4a5d6",
  mentioned_in_reposted_content: "#b4a5d6",
  quotes: "#c7b37a",
  reposts: "#a4c29d",
  links_to: "#d49b7f",
  has_media: "#e0aa74",
};
const NODE_LABELS: Record<string, string> = {
  account: "Account",
  post: "Post",
  organization: "Organization",
  domain: "Domain",
  url: "URL",
  media: "Media",
};
const EDGE_LABELS: Record<string, string> = {
  authored: "Authored",
  replied_to: "Replied to",
  references: "References",
  mentions: "Mentions",
  mentioned_in_reposted_content: "Mentioned in reposted content",
  quotes: "Quotes",
  reposts: "Reposts",
  links_to: "Links to",
  has_media: "Has media",
};

const ROW_GAP = 76;
const COLUMN_GAP = 114;
const CANVAS_VERTICAL_PADDING = 88;
const MAX_CANVAS_HEIGHT = 980;
const MAX_FIT_ZOOM = 1.35;

interface Position {
  x: number;
  y: number;
}

interface ComputedLayout {
  positions: Record<string, Position>;
  hubId: string | null;
  canvasHeight: number;
}

interface Selection {
  kind: "node" | "edge";
  id: string;
  label: string;
  displayLabel: string;
  type: string;
  collected?: boolean;
  placeholder?: boolean;
  isTarget?: boolean;
  evidenceIds: string[];
  sourceUrls: string[];
  properties: Record<string, unknown>;
  endpoints?: {
    sourceId: string;
    sourceLabel: string;
    targetId: string;
    targetLabel: string;
  };
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

function cleanLabel(raw: unknown): string {
  return String(raw ?? "").replace(/\s+/g, " ").trim();
}

/** Abbreviated label shown on the node; the full text/ID stays in node data and the details panel. */
function abbreviateLabel(raw: unknown, type: string): string {
  const text = cleanLabel(raw);
  if (!text) return "(untitled)";
  if (/^\d{8,}$/.test(text)) return `#…${text.slice(-10)}`;
  const limit = type === "post" ? 26 : type === "account" ? 24 : 22;
  const chars = Array.from(text);
  if (chars.length <= limit) return text;
  return `${chars.slice(0, limit - 1).join("").trimEnd()}…`;
}

function nodeSize(node: GraphDocument["nodes"][number], isTarget: boolean) {
  const displayLabel = abbreviateLabel(node.label, node.type);
  const length = Array.from(displayLabel).length;
  if (isTarget) {
    return {
      width: clamp(length * 10.5 + 42, 136, 244),
      height: 58,
      fontSize: 17,
    };
  }
  switch (node.type) {
    case "post":
      // Abbreviated numeric IDs (e.g. "#…3367396849") use wider glyphs than prose.
      if (/^#…\d+$/.test(displayLabel)) {
        return {
          width: clamp(length * 9.2 + 26, 108, 214),
          height: 40,
          fontSize: 13.5,
        };
      }
      return {
        width: clamp(length * 7.5 + 28, 96, 214),
        height: 40,
        fontSize: 13.5,
      };
    case "account":
      return {
        width: clamp(length * 8.2 + 30, 84, 192),
        height: 40,
        fontSize: 13.5,
      };
    case "media":
      return {
        width: clamp(length * 7 + 32, 76, 126),
        height: 34,
        fontSize: 12.5,
      };
    default:
      return {
        width: clamp(length * 7.4 + 28, 84, 204),
        height: 38,
        fontSize: 13,
      };
  }
}

function pickHub(nodes: GraphDocument["nodes"], edges: GraphDocument["edges"]): string | null {
  if (nodes.length === 0) return null;
  const degree = new Map<string, number>();
  const authoredOut = new Map<string, number>();
  for (const edge of edges) {
    degree.set(edge.source, (degree.get(edge.source) ?? 0) + 1);
    degree.set(edge.target, (degree.get(edge.target) ?? 0) + 1);
    if (edge.type === "authored") {
      authoredOut.set(edge.source, (authoredOut.get(edge.source) ?? 0) + 1);
    }
  }
  const collectedAccounts = nodes.filter((node) => node.type === "account" && node.collected);
  const collected = nodes.filter((node) => node.collected);
  const pool = collectedAccounts.length > 0 ? collectedAccounts : collected.length > 0 ? collected : nodes;
  return [...pool].sort(
    (a, b) =>
      (authoredOut.get(b.id) ?? 0) - (authoredOut.get(a.id) ?? 0) ||
      (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0) ||
      Number(Boolean(b.collected)) - Number(Boolean(a.collected)) ||
      a.id.localeCompare(b.id),
  )[0].id;
}

function nodeTimestamp(node: GraphDocument["nodes"][number]): number {
  const props = (node.properties ?? {}) as Record<string, unknown>;
  const raw = props.created_at ?? props.published_at ?? props.retrieved_at;
  if (typeof raw === "string") {
    const value = Date.parse(raw);
    if (!Number.isNaN(value)) return value;
  }
  return Number.POSITIVE_INFINITY;
}

/**
 * Deterministic layout built only from stored topology:
 *   - direct hub-and-spoke graphs: radial ring around the target account;
 *   - hierarchical graphs:
 *       col 0: primary target account (hub)
 *       col 1: posts (chronological) or direct neighbours
 *       col 2+: media / referenced accounts aligned beside the post they attach to
 * No node is added, removed or reordered in the underlying records.
 */
function computeLayout(graph: GraphDocument, baseHeight: number): ComputedLayout {
  const { nodes, edges } = graph;
  if (nodes.length === 0) {
    return { positions: {}, hubId: null, canvasHeight: baseHeight };
  }
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const hubId = pickHub(nodes, edges);

  const adjacency = new Map<string, Set<string>>();
  for (const node of nodes) adjacency.set(node.id, new Set());
  for (const edge of edges) {
    if (!nodeById.has(edge.source) || !nodeById.has(edge.target)) continue;
    adjacency.get(edge.source)?.add(edge.target);
    adjacency.get(edge.target)?.add(edge.source);
  }

  const depth = new Map<string, number>();
  if (hubId) {
    const queue: string[] = [hubId];
    depth.set(hubId, 0);
    while (queue.length > 0) {
      const current = queue.shift() as string;
      const currentDepth = depth.get(current) ?? 0;
      for (const neighbour of adjacency.get(current) ?? []) {
        if (!depth.has(neighbour)) {
          depth.set(neighbour, currentDepth + 1);
          queue.push(neighbour);
        }
      }
    }
  }

  const hasPost = nodes.some((node) => node.type === "post");
  const rawColumn = new Map<string, number>();
  for (const node of nodes) {
    if (node.id === hubId) {
      rawColumn.set(node.id, 0);
      continue;
    }
    const discovered = depth.get(node.id);
    let layer = discovered === undefined ? 2 : Math.max(1, discovered);
    if (hasPost) {
      // Posts form the primary layer; media / referenced accounts sit to their right.
      if (layer === 1 && node.type !== "post") layer = 2;
      if (layer < 1) layer = 1;
    }
    rawColumn.set(node.id, layer);
  }

  // Compact column indices so there are no empty intermediate columns.
  const uniqueColumns = Array.from(new Set(rawColumn.values())).sort((a, b) => a - b);
  const remap = new Map<number, number>();
  uniqueColumns.forEach((column, index) => remap.set(column, index));
  const columnOf = new Map<string, number>();
  for (const [id, column] of rawColumn) columnOf.set(id, remap.get(column) ?? 0);

  const columns = new Map<number, string[]>();
  for (const [id, column] of columnOf) {
    const list = columns.get(column) ?? [];
    list.push(id);
    columns.set(column, list);
  }
  const columnCount = uniqueColumns.length;

  const sortedColumn = (column: number): string[] => {
    const members = [...(columns.get(column) ?? [])];
    if (column === 0) return members;
    members.sort((a, b) => {
      const nodeA = nodeById.get(a) as GraphDocument["nodes"][number];
      const nodeB = nodeById.get(b) as GraphDocument["nodes"][number];
      if (column === 1) {
        const rankA = nodeA.type === "post" ? 0 : 1;
        const rankB = nodeB.type === "post" ? 0 : 1;
        if (rankA !== rankB) return rankA - rankB;
        const timeA = nodeTimestamp(nodeA);
        const timeB = nodeTimestamp(nodeB);
        if (timeA !== timeB) return timeA - timeB;
      }
      return cleanLabel(nodeA.label).localeCompare(cleanLabel(nodeB.label)) || a.localeCompare(b);
    });
    return members;
  };

  const positions: Record<string, Position> = {};
  const sizes = new Map<string, ReturnType<typeof nodeSize>>();
  for (const node of nodes) sizes.set(node.id, nodeSize(node, node.id === hubId));

  const nonHubCount = nodes.length - 1;
  const directOnly =
    hubId !== null &&
    columnCount === 2 &&
    nonHubCount >= 4 &&
    (columns.get(1)?.length ?? 0) === nonHubCount;

  if (directOnly && hubId) {
    // Pure hub-and-spoke (e.g. account -> posts with no second layer): a radial ring
    // uses the wide canvas better than a single tall column.
    positions[hubId] = { x: 0, y: 0 };
    const members = sortedColumn(1);
    const widest = Math.max(...members.map((id) => sizes.get(id)?.width ?? 120));
    const requiredRadius = ((widest + 30) * members.length) / (2 * Math.PI) / 0.871;
    const radiusX = clamp(requiredRadius, 250, 900);
    const radiusY = radiusX * 0.72;
    const startAngle = -Math.PI / 2;
    members.forEach((id, index) => {
      const angle = startAngle + (2 * Math.PI * index) / members.length;
      positions[id] = {
        x: Math.cos(angle) * radiusX,
        y: Math.sin(angle) * radiusY,
      };
    });
  } else {
    let previousRight = 0;
    for (let column = 0; column < columnCount; column += 1) {
      const members = sortedColumn(column);
      if (members.length === 0) continue;
      const widest = Math.max(
        ...members.map((id) => sizes.get(id)?.width ?? 120),
      );
      const centerX = column === 0 ? 0 : previousRight + COLUMN_GAP + widest / 2;
      previousRight = centerX + widest / 2;

      if (column === 0) {
        members.forEach((id, index) => {
          positions[id] = { x: centerX, y: index * ROW_GAP };
        });
        continue;
      }

      if (column === 1) {
        const gap = members.length > 14 ? 66 : ROW_GAP;
        const middle = (members.length - 1) / 2;
        members.forEach((id, index) => {
          positions[id] = { x: centerX, y: (index - middle) * gap };
        });
        continue;
      }

      // Columns 2+: align beside the associated earlier-column node(s), then resolve overlaps.
      const desired = members.map((id) => {
        const parentYs: number[] = [];
        for (const neighbour of adjacency.get(id) ?? []) {
          const neighbourColumn = columnOf.get(neighbour) ?? column;
          if (neighbourColumn < column && positions[neighbour]) {
            parentYs.push(positions[neighbour].y);
          }
        }
        if (parentYs.length === 0) return { id, y: 0 };
        return { id, y: parentYs.reduce((sum, value) => sum + value, 0) / parentYs.length };
      });
      desired.sort((a, b) => a.y - b.y || a.id.localeCompare(b.id));

      let previousY: number | null = null;
      let previousHeight = 0;
      for (const item of desired) {
        const height = sizes.get(item.id)?.height ?? 40;
        let y = item.y;
        if (previousY !== null) {
          const minGap = previousHeight / 2 + height / 2 + 16;
          if (y < previousY + minGap) y = previousY + minGap;
        }
        positions[item.id] = { x: centerX, y };
        previousY = y;
        previousHeight = height;
      }
    }
  }

  // Vertical extents (including node boxes) for adaptive canvas height.
  let minY = Number.POSITIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const node of nodes) {
    const pos = positions[node.id] ?? { x: 0, y: 0 };
    positions[node.id] = pos;
    const size = sizes.get(node.id) ?? { width: 100, height: 40, fontSize: 13 };
    minY = Math.min(minY, pos.y - size.height / 2);
    maxY = Math.max(maxY, pos.y + size.height / 2);
  }
  const contentHeight = Number.isFinite(minY) && Number.isFinite(maxY) ? maxY - minY : 0;
  const canvasHeight = clamp(
    Math.max(baseHeight, Math.ceil(contentHeight + CANVAS_VERTICAL_PADDING)),
    baseHeight,
    Math.max(baseHeight, MAX_CANVAS_HEIGHT),
  );
  return { positions, hubId, canvasHeight };
}

function nodeColor(node: cytoscape.NodeSingular): string {
  if (node.hasClass("target-node")) return TARGET_COLOR;
  if (node.data("placeholder")) return PLACEHOLDER_COLOR;
  return NODE_COLORS[String(node.data("type"))] ?? "#8b5b3e";
}

function nodeTextColor(node: cytoscape.NodeSingular): string {
  if (node.hasClass("target-node")) return "#fff7f4";
  if (node.data("placeholder")) return "#f0e2d8";
  return NODE_TEXT_COLORS[String(node.data("type"))] ?? "#f2f1ef";
}

function edgeColor(edge: cytoscape.EdgeSingular): string {
  return EDGE_COLORS[String(edge.data("type"))] ?? "#8f9bb3";
}

function fitToVisible(cy: cytoscape.Core, container: HTMLElement) {
  const width = container.clientWidth;
  const height = container.clientHeight;
  if (width <= 0 || height <= 0) return;
  cy.resize();
  const visible = cy.elements(":visible");
  if (visible.length === 0) return;
  const padding = Math.max(36, Math.min(64, Math.min(width, height) * 0.075));
  cy.fit(visible, padding);
  if (cy.zoom() > MAX_FIT_ZOOM) {
    cy.zoom(MAX_FIT_ZOOM);
    cy.center(visible);
  }
}

export function GraphView({
  graph,
  height = 480,
}: {
  graph: GraphDocument;
  height?: number;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const cyRef = useRef<cytoscape.Core | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [search, setSearch] = useState("");
  const [hiddenEdges, setHiddenEdges] = useState<Set<string>>(new Set());
  const [hiddenTypes, setHiddenTypes] = useState<Set<string>>(new Set());
  const [stats, setStats] = useState({ shown: 0, total: 0, edges: 0, edgeTotal: 0 });
  const [isFullscreen, setIsFullscreen] = useState(false);

  const layout = useMemo(() => computeLayout(graph, height), [graph, height]);

  const elements = useMemo(
    () => ({
      nodes: graph.nodes.map((node) => {
        const isTarget = node.id === layout.hubId;
        const displayLabel = abbreviateLabel(node.label, node.type);
        const size = nodeSize(node, isTarget);
        const position = layout.positions[node.id] ?? { x: 0, y: 0 };
        return {
          classes: [
            isTarget ? "target-node" : "",
            node.placeholder ? "placeholder-node" : "",
            `type-${node.type}`,
          ]
            .filter(Boolean)
            .join(" "),
          data: {
            id: node.id,
            // Full label stays on the element for search and the details panel.
            label: node.label,
            displayLabel,
            type: node.type,
            collected: node.collected,
            placeholder: node.placeholder,
            evidenceIds: node.evidence_ids,
            sourceUrls: node.source_urls,
            properties: node.properties,
            nodeWidth: size.width,
            nodeHeight: size.height,
            fontSize: size.fontSize,
            textMaxWidth: Math.max(36, size.width - 16),
            isTarget,
          },
          position,
        };
      }),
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
    [graph, layout],
  );

  const allTypes = useMemo(
    () => Array.from(new Set(graph.nodes.map((node) => node.type))).sort(),
    [graph],
  );

  const allEdgeTypes = useMemo(
    () => Array.from(new Set(graph.edges.map((edge) => edge.type))).sort(),
    [graph],
  );

  useEffect(() => {
    setHiddenTypes(new Set());
    setSearch("");
    setSelection(null);
  }, [graph]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    let disposed = false;
    let rafId = 0;
    let rafId2 = 0;
    let fitTimer = 0;
    let lastWidth = 0;
    let lastHeight = 0;

    const cy = cytoscape({
      container,
      elements,
      layout: { name: "preset", fit: false, animate: false, padding: 0 },
      minZoom: 0.25,
      maxZoom: 2.5,
      wheelSensitivity: 0.25,
      style: [
        {
          selector: "node",
          style: {
            shape: "round-rectangle",
            width: (node: cytoscape.NodeSingular) => Number(node.data("nodeWidth") ?? 120),
            height: (node: cytoscape.NodeSingular) => Number(node.data("nodeHeight") ?? 40),
            label: "data(displayLabel)",
            "font-family": "Inter, system-ui, sans-serif",
            "font-size": (node: cytoscape.NodeSingular) => Number(node.data("fontSize") ?? 13),
            "font-weight": "normal",
            "text-valign": "center",
            "text-halign": "center",
            "text-wrap": "ellipsis",
            "text-max-width": (node: cytoscape.NodeSingular) =>
              `${Number(node.data("textMaxWidth") ?? 100)}px`,
            "text-overflow-wrap": "anywhere",
            color: nodeTextColor,
            "background-color": nodeColor,
            "border-width": 1.5,
            "border-color": (node: cytoscape.NodeSingular) =>
              node.hasClass("target-node")
                ? "#ffe4df"
                : node.data("placeholder")
                  ? "#b08a72"
                  : "rgba(246, 212, 209, 0.5)",
            "border-style": (node: cytoscape.NodeSingular) =>
              node.data("placeholder") ? "dashed" : "solid",
            opacity: 1,
          },
        },
        {
          selector: "node.target-node",
          style: {
            "border-width": 2.5,
            "border-color": "#ffe4df",
            "font-weight": "bold",
          },
        },
        {
          selector: "node.placeholder-node",
          style: {
            "border-width": 1.8,
            "border-style": "dashed",
            "border-color": "#b08a72",
            opacity: 0.94,
          },
        },
        {
          selector: "node:selected",
          style: {
            "border-width": 4,
            "border-color": "#a9c2ec",
          },
        },
        {
          selector: "edge",
          style: {
            width: 2.2,
            "curve-style": "bezier",
            "control-point-step-size": 36,
            "target-arrow-shape": "triangle",
            "target-arrow-color": edgeColor,
            "line-color": edgeColor,
            "line-style": "solid",
            "line-opacity": 0.88,
            "arrow-scale": 1.25,
            "edge-distances": "intersection",
          },
        },
        {
          selector: "edge.hover",
          style: {
            width: 3.2,
            "line-opacity": 1,
            label: "data(label)",
            "font-family": "Inter, system-ui, sans-serif",
            "font-size": 11,
            color: "#f2f1ef",
            "text-background-color": "#191514",
            "text-background-opacity": 0.92,
            "text-background-padding": "3px",
          },
        },
        {
          selector: "edge:selected",
          style: {
            width: 3.4,
            "line-opacity": 1,
            label: "data(label)",
            "font-family": "Inter, system-ui, sans-serif",
            "font-size": 11,
            color: "#f2f1ef",
            "text-background-color": "#191514",
            "text-background-opacity": 0.92,
            "text-background-padding": "3px",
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

    const fit = () => {
      if (disposed || cy.destroyed()) return;
      fitToVisible(cy, container);
    };
    const scheduleFit = () => {
      cancelAnimationFrame(rafId);
      cancelAnimationFrame(rafId2);
      rafId = requestAnimationFrame(() => {
        rafId2 = requestAnimationFrame(fit);
      });
    };

    cy.on("select", "node", (event) => {
      const node = event.target;
      const properties = (node.data("properties") as Record<string, unknown>) ?? {};
      setSelection({
        kind: "node",
        id: node.id(),
        label: String(node.data("label") ?? node.id()),
        displayLabel: String(node.data("displayLabel") ?? node.data("label") ?? node.id()),
        type: String(node.data("type") ?? ""),
        collected: Boolean(node.data("collected")),
        placeholder: Boolean(node.data("placeholder")),
        isTarget: Boolean(node.data("isTarget")),
        evidenceIds: (node.data("evidenceIds") as string[]) ?? [],
        sourceUrls: (node.data("sourceUrls") as string[]) ?? [],
        properties,
      });
    });
    cy.on("select", "edge", (event) => {
      const edge = event.target;
      const source = edge.source();
      const target = edge.target();
      setSelection({
        kind: "edge",
        id: edge.id(),
        label: String(edge.data("label") ?? edge.id()),
        displayLabel: String(edge.data("label") ?? edge.id()),
        type: String(edge.data("type") ?? ""),
        evidenceIds: (edge.data("evidenceIds") as string[]) ?? [],
        sourceUrls: (edge.data("sourceUrls") as string[]) ?? [],
        properties: (edge.data("properties") as Record<string, unknown>) ?? {},
        endpoints: {
          sourceId: source.id(),
          sourceLabel: String(source.data("label") ?? source.id()),
          targetId: target.id(),
          targetLabel: String(target.data("label") ?? target.id()),
        },
      });
    });
    cy.on("unselect", () => setSelection(null));
    cy.on("mouseover", "edge", (event) => event.target.addClass("hover"));
    cy.on("mouseout", "edge", (event) => event.target.removeClass("hover"));
    updateStats();
    scheduleFit();

    const resize = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (!rect) return;
      if (Math.abs(rect.width - lastWidth) < 1 && Math.abs(rect.height - lastHeight) < 1) {
        return;
      }
      lastWidth = rect.width;
      lastHeight = rect.height;
      scheduleFit();
    });
    resize.observe(container);

    const onFullscreenChange = () => {
      window.clearTimeout(fitTimer);
      fitTimer = window.setTimeout(scheduleFit, 80);
    };
    document.addEventListener("fullscreenchange", onFullscreenChange);

    return () => {
      disposed = true;
      cancelAnimationFrame(rafId);
      cancelAnimationFrame(rafId2);
      window.clearTimeout(fitTimer);
      resize.disconnect();
      document.removeEventListener("fullscreenchange", onFullscreenChange);
      cy.destroy();
      cyRef.current = null;
    };
  }, [elements]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy || cy.destroyed()) return;
    let rafId = 0;
    const needle = search.trim().toLowerCase();
    cy.batch(() => {
      cy.nodes().forEach((node) => {
        const fullLabel = String(node.data("label") ?? "").toLowerCase();
        const displayLabel = String(node.data("displayLabel") ?? "").toLowerCase();
        const id = node.id().toLowerCase();
        const matchesSearch =
          needle === "" ||
          fullLabel.includes(needle) ||
          displayLabel.includes(needle) ||
          id.includes(needle);
        const matchesType = !hiddenTypes.has(String(node.data("type")));
        node.style("display", matchesSearch && matchesType ? "element" : "none");
      });
      cy.edges().forEach((edge) => {
        edge.style(
          "display",
          !hiddenEdges.has(String(edge.data("type"))) &&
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
    const container = containerRef.current;
    if (container && cy.nodes(":visible").length > 0) {
      rafId = requestAnimationFrame(() => {
        if (!cy.destroyed()) fitToVisible(cy, container);
      });
    }
    return () => cancelAnimationFrame(rafId);
  }, [search, hiddenTypes, hiddenEdges, elements]);

  useEffect(() => {
    const onFullscreenChange = () => {
      setIsFullscreen(document.fullscreenElement === stageRef.current);
    };
    document.addEventListener("fullscreenchange", onFullscreenChange);
    return () => document.removeEventListener("fullscreenchange", onFullscreenChange);
  }, []);

  function toggleType(type: string) {
    setHiddenTypes((current) => {
      const next = new Set(current);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
  }

  function fitNow() {
    const cy = cyRef.current;
    const container = containerRef.current;
    if (cy && container) fitToVisible(cy, container);
  }

  function toggleFullscreen() {
    const host = stageRef.current;
    if (!host) return;
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => undefined);
    } else {
      host.requestFullscreen().catch(() => undefined);
    }
  }

  const metadata = graph.metadata;
  const needle = search.trim().toLowerCase();
  const mediaNodes = graph.nodes.filter(n => n.type === "media" && n.properties?.media_key &&
    [n.id, n.label, abbreviateLabel(n.label, n.type)].some(value => value.toLowerCase().includes(needle)));
  const graphHeight = isFullscreen ? "100%" : layout.canvasHeight;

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
        {mediaNodes.length > 0 && !hiddenTypes.has("media") &&
          <select className="mg-node" aria-label="Select media node" value="" onChange={event => {
            const cy = cyRef.current;
            const node = cy?.getElementById(event.target.value);
            if (cy && node?.visible()) {
              cy.elements(":selected").unselect();
              node.select();
            }
          }}>
            <option value="">Inspect media node…</option>
            {mediaNodes.map(n => <option key={n.id} value={n.id}>
              {n.label} · {String(n.properties?.media_key)}
            </option>)}
          </select>}
        <input
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search full text or ID…"
          className="rounded-md border px-2 py-1 text-xs"
          style={{ borderColor: "var(--color-line)", background: "var(--color-card)",
                   color: "var(--color-body)" }}
        />
        <button
          type="button"
          className="rounded-md px-2 py-1"
          style={{ background: "var(--color-card-alt)", color: "var(--color-body)" }}
          onClick={fitNow}
        >
          Fit
        </button>
        <button
          type="button"
          className="rounded-md px-2 py-1"
          style={{ background: "var(--color-card-alt)", color: "var(--color-body)" }}
          onClick={toggleFullscreen}
        >
          ⛶ {isFullscreen ? "Exit fullscreen" : "Fullscreen"}
        </button>
        <button
          type="button"
          className="rounded-md px-2 py-1"
          style={{ background: "var(--color-card-alt)", color: "var(--color-body)" }}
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
      <div className="text-xs" style={{ color: "var(--color-subtle)" }}>
        Drag to pan · scroll to zoom · click a node or edge for its full text, ID and evidence.
      </div>

      <div
        ref={stageRef}
        className={isFullscreen ? "flex flex-row gap-3" : "flex flex-col gap-3 lg:flex-row"}
        style={
          isFullscreen
            ? {
                height: "100vh",
                width: "100vw",
                padding: "16px",
                background: "var(--color-canvas)",
              }
            : { background: "transparent" }
        }
      >
        <div
          ref={containerRef}
          className="min-h-0 w-full min-w-0 flex-none rounded-lg lg:flex-1"
          style={{
            height: graphHeight,
            flex: isFullscreen ? "1 1 0%" : undefined,
            background: "#151210",
          }}
          role="img"
          aria-label="Evidence-linked relationship graph"
        />
        <div className="w-full shrink-0 overflow-y-auto rounded-lg p-3 text-xs lg:w-52"
          style={{ background: "var(--color-card)" }}>
          <div className="mb-2 font-bold uppercase tracking-wide"
            style={{ color: "var(--color-muted)" }}>
            Legend
          </div>
          <div className="mb-2 flex flex-col gap-1.5">
            {allTypes.map((type) => (
              <label key={type} className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={!hiddenTypes.has(type)}
                  onChange={() => toggleType(type)}
                />
                <span
                  className="inline-block h-2.5 w-2.5 rounded-sm"
                  style={{
                    background:
                      type === "account"
                        ? `linear-gradient(135deg, ${TARGET_COLOR} 50%, ${NODE_COLORS.account} 50%)`
                        : NODE_COLORS[type] ?? "#8a8583",
                  }}
                />
                <span style={{ color: "var(--color-body)" }}>{NODE_LABELS[type] ?? type}</span>
              </label>
            ))}
            <div className="mt-0.5 flex items-center gap-1.5">
              <span className="inline-block h-2.5 w-2.5 rounded-sm border border-dashed"
                style={{ borderColor: "#b08a72", background: PLACEHOLDER_COLOR }} />
              <span style={{ color: "var(--color-muted)" }}>Referenced, not collected</span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="inline-block h-3 w-4 rounded-sm border"
                style={{ borderColor: "#ffe4df", background: TARGET_COLOR }} />
              <span style={{ color: "var(--color-muted)" }}>Primary target (larger + outlined)</span>
            </div>
          </div>
          <div className="mb-1 font-bold uppercase tracking-wide"
            style={{ color: "var(--color-muted)" }}>
            Relationships
          </div>
          <div className="flex flex-col gap-1.5">
            {allEdgeTypes.map((type) => (
              <label key={type} className="flex items-center gap-1.5">
                <input type="checkbox" checked={!hiddenEdges.has(type)} aria-label={"Show " + type}
                  onChange={() => {
                    setSelection(null);
                    setHiddenEdges(old => {
                      const next = new Set(old);
                      if (next.has(type)) next.delete(type); else next.add(type);
                      return next;
                    });
                  }} />
                <span className="inline-block h-0.5 w-3"
                  style={{ background: EDGE_COLORS[type] ?? "#8f9bb3" }} />
                <span style={{ color: "var(--color-body)" }}>{EDGE_LABELS[type] ?? type}</span>
              </label>
            ))}
          </div>
        </div>
      </div>

      {selection?.kind === "node" && selection.type === "media" && selection.properties.media_key != null &&
        <GraphMedia mediaId={String(selection.properties.media_key)} close={() => {
          cyRef.current?.elements(":selected").unselect();
          setSelection(null);
        }}/>}
      {selection && (
        <div className="rounded-lg p-3 text-sm" style={{ background: "var(--color-card)" }}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold" style={{ color: "var(--color-ink)" }}>
              {selection.kind === "node" ? "Node" : "Edge"} · {selection.displayLabel}
            </span>
            {selection.isTarget && (
              <span className="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                style={{ background: "var(--color-select)", color: "var(--color-select-ink)" }}>
                Primary target
              </span>
            )}
            {selection.kind === "node" && selection.placeholder && (
              <span className="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                style={{ background: "var(--color-warn)", color: "var(--color-warn-ink)" }}>
                Referenced, not collected
              </span>
            )}
          </div>
          <dl className="mt-1 grid grid-cols-1 gap-x-6 md:grid-cols-2">
            <div>
              <dt className="text-[11px] font-semibold uppercase tracking-wide"
                style={{ color: "var(--color-subtle)" }}>
                {selection.kind === "node" ? "Node ID" : "Edge ID"}
              </dt>
              <dd className="break-all font-mono text-xs" style={{ color: "var(--color-body)" }}>
                {selection.id}
              </dd>
            </div>
            <div>
              <dt className="text-[11px] font-semibold uppercase tracking-wide"
                style={{ color: "var(--color-subtle)" }}>
                {selection.kind === "node" ? "Node type" : "Relationship type"}
              </dt>
              <dd style={{ color: "var(--color-body)" }}>{selection.type}</dd>
            </div>
            {selection.kind === "node" && (
              <div className="md:col-span-2">
                <dt className="text-[11px] font-semibold uppercase tracking-wide"
                  style={{ color: "var(--color-subtle)" }}>
                  {selection.type === "post" ? "Full post text / label" : "Full label"}
                </dt>
                <dd className="whitespace-pre-wrap break-words"
                  style={{ color: "var(--color-ink)" }}>
                  {selection.label}
                </dd>
              </div>
            )}
            {selection.endpoints && (
              <div className="md:col-span-2">
                <dt className="text-[11px] font-semibold uppercase tracking-wide"
                  style={{ color: "var(--color-subtle)" }}>
                  Direction (source → target)
                </dt>
                <dd className="break-words text-xs" style={{ color: "var(--color-body)" }}>
                  <span className="font-mono">{selection.endpoints.sourceId}</span>
                  {" → "}
                  <span className="font-mono">{selection.endpoints.targetId}</span>
                </dd>
                <dd className="mt-0.5 break-words text-xs" style={{ color: "var(--color-muted)" }}>
                  {selection.endpoints.sourceLabel} → {selection.endpoints.targetLabel}
                </dd>
              </div>
            )}
            <div>
              <dt className="text-[11px] font-semibold uppercase tracking-wide"
                style={{ color: "var(--color-subtle)" }}>
                Evidence records
              </dt>
              <dd className="break-all font-mono text-xs">
                {selection.evidenceIds.length ? selection.evidenceIds.map(id =>
                  <Link key={id} className="mr-2" to={"../explorer?section=normalized.evidence&record=" + encodeURIComponent(id)}>{id}</Link>) : "—"}
                {Boolean(selection.properties.source_post_id || selection.type === "post") &&
                  <Link className="block mt-2" to={"../explorer?section=normalized.posts&record=" +
                    encodeURIComponent(String(selection.properties.source_post_id ?? selection.id.split(":").pop()))}>Inspect source post →</Link>}
              </dd>
            </div>
            <div>
              <dt className="text-[11px] font-semibold uppercase tracking-wide"
                style={{ color: "var(--color-subtle)" }}>
                Source links
              </dt>
              <dd><SourceLinks urls={selection.sourceUrls} limit={3} /></dd>
            </div>
            {selection.properties.note != null && (
              <div>
                <dt className="text-[11px] font-semibold uppercase tracking-wide"
                  style={{ color: "var(--color-subtle)" }}>Note</dt>
                <dd style={{ color: "var(--color-body)" }}>{String(selection.properties.note)}</dd>
              </div>
            )}
          </dl>
          <details className="mt-2">
            <summary className="cursor-pointer text-xs font-medium"
              style={{ color: "var(--color-muted)" }}>
              Technical JSON (full record)
            </summary>
            <pre className="mt-1 max-h-48 overflow-auto rounded-md p-2 text-[11px]"
              style={{ background: "var(--color-canvas-deep)", color: "var(--color-body)" }}>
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
