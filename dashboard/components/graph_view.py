"""Interactive evidence-linked relationship graph (vis-network in an iframe)."""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
VIS_JS_PATH = STATIC_DIR / "vis-network.min.js"

_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<style>
  :root { --bg:#f8fafc; --card:#ffffff; --ink:#0f172a; --muted:#64748b; --border:#e2e8f0; --accent:#1d4ed8; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
         background:var(--bg); color:var(--ink); font-size:13px; }
  #layout { display:flex; height:__HEIGHT__px; width:100%; border:1px solid var(--border); border-radius:12px; overflow:hidden; }
  #side { width:245px; min-width:245px; padding:12px; background:var(--card); border-right:1px solid var(--border); overflow:auto; }
  #center { flex:1; min-width:0; display:flex; flex-direction:column; background:#ffffff; }
  #toolbar { display:flex; gap:8px; align-items:center; padding:9px 12px; border-bottom:1px solid var(--border); flex-wrap:wrap; }
  #network { flex:1; min-height:0; background:radial-gradient(circle at 30% 20%, #ffffff 0%, #f1f5f9 100%); }
  #details { width:300px; min-width:300px; padding:12px; background:var(--card); border-left:1px solid var(--border); overflow:auto; }
  h4 { margin:0 0 8px 0; font-size:12px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }
  input[type="search"] { width:100%; padding:7px 9px; border:1px solid var(--border); border-radius:8px; font-size:13px; margin-bottom:6px; }
  .check { display:flex; align-items:center; gap:7px; padding:2px 0; color:#334155; }
  .check input { accent-color:var(--accent); }
  .dot { width:10px; height:10px; border-radius:50%; display:inline-block; flex:0 0 auto; }
  .group { margin-bottom:14px; padding-bottom:10px; border-bottom:1px solid #f1f5f9; }
  button { border:1px solid var(--border); background:#fff; color:var(--ink); border-radius:8px; padding:6px 10px; cursor:pointer; font-size:12px; }
  button:hover { background:#eff6ff; border-color:#bfdbfe; }
  button.primary { background:var(--accent); color:#fff; border-color:var(--accent); }
  .muted { color:var(--muted); font-size:11.5px; line-height:1.45; }
  .pill { display:inline-block; padding:1px 7px; border-radius:999px; background:#eef2ff; color:#3730a3; font-size:10.5px; margin:2px 3px 2px 0; }
  .pill.ok { background:#dcfce7; color:#166534; }
  .pill.warn { background:#fef3c7; color:#92400e; }
  .pill.bad { background:#fee2e2; color:#991b1b; }
  .evidence { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size:11px; background:#f1f5f9; padding:2px 5px; border-radius:5px; display:inline-block; margin:2px 4px 2px 0; }
  .kv { margin:6px 0; }
  .kv b { display:block; font-size:11px; color:var(--muted); font-weight:600; margin-bottom:2px; }
  .kv .v { word-break:break-word; line-height:1.45; }
  .detail-title { font-size:15px; font-weight:700; margin:0 0 4px 0; line-height:1.3; word-break:break-word; }
  .detail-sub { color:var(--muted); margin-bottom:10px; word-break:break-all; }
  a { color:var(--accent); text-decoration:none; word-break:break-all; }
  a:hover { text-decoration:underline; }
  pre { white-space:pre-wrap; word-break:break-word; background:#f8fafc; border:1px solid var(--border); border-radius:8px; padding:7px; font-size:11px; margin:4px 0; }
  #stats { color:var(--muted); font-size:11.5px; margin-left:auto; }
  @media (max-width: 850px) {
    #layout { display:grid; grid-template-columns: 1fr; grid-template-rows: 145px 1fr 145px; }
    #side, #details { width:100%; min-width:0; }
    #side { display:flex; gap:14px; }
    .group { min-width:140px; }
  }
</style>
</head>
<body>
<div id="layout">
  <div id="side">
    <div class="group">
      <h4>Search</h4>
      <input id="search" type="search" placeholder="label, username, evidence ID..."/>
      <div id="searchCount" class="muted">Type to highlight matching nodes.</div>
    </div>
    <div class="group">
      <h4>Node types</h4>
      <div id="nodeFilters"></div>
    </div>
    <div class="group">
      <h4>Edge categories</h4>
      <div id="edgeFilters"></div>
      <div class="muted" style="margin-top:6px;">Solid = observed interaction. Dashed = declared/verified affiliation.</div>
    </div>
    <div class="group">
      <h4>Legend</h4>
      <div id="legend" class="muted"></div>
    </div>
    <div class="muted">
      Zoom: wheel / buttons. Pan: drag background. Details: click a node or edge.<br/>
      Every edge is evidence-backed. No inferred private relationships.
    </div>
  </div>
  <div id="center">
    <div id="toolbar">
      <button id="fitBtn">Fit graph</button>
      <button id="jsonBtn" class="primary">Export graph JSON</button>
      <button id="pngBtn">Export PNG</button>
      <span id="stats"></span>
    </div>
    <div id="network"></div>
  </div>
  <div id="details">
    <h4>Details</h4>
    <div id="detailBody" class="muted">Select a node or an edge to inspect its evidence IDs, source URLs and verification status.</div>
  </div>
</div>
<script>__VIS_JS__</script>
<script>
(function() {
  const graph = __GRAPH_JSON__;
  const evidenceIndex = __EVIDENCE_INDEX__;
  const COLORS = {account:"#2563eb", post:"#0ea5e9", organization:"#7c3aed", domain:"#059669", url:"#d97706", media:"#dc2626", unknown:"#64748b"};
  const EDGE_COLORS = {observed_interaction:"#64748b", declared_affiliation:"#b45309", verified_affiliation:"#7c3aed"};
  const CATEGORY_LABELS = {observed_interaction:"Observed interaction", declared_affiliation:"Declared affiliation", verified_affiliation:"Verified affiliation"};

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function safeUrl(url) {
    return /^https?:\/\//i.test(String(url || "")) ? String(url) : null;
  }
  function linkList(urls) {
    if (!urls || !urls.length) return '<span class="muted">none</span>';
    return urls.map(function(url) {
      const safe = safeUrl(url);
      return safe ? '<a href="' + esc(safe) + '" target="_blank" rel="noopener noreferrer">' + esc(safe) + '</a>' : esc(url);
    }).join("<br/>");
  }
  function evidenceList(ids) {
    if (!ids || !ids.length) return '<span class="muted">none</span>';
    return ids.map(function(id) {
      const entry = evidenceIndex[id];
      if (!entry) return '<span class="evidence">' + esc(id) + '</span>';
      return '<details><summary class="evidence">' + esc(id) + '</summary>' +
        linkList([entry.source_url]) + '<br/>' + esc(entry.retrieved_at) +
        '<pre>SHA-256 ' + esc(entry.content_sha256) + '</pre></details>';
    }).join("");
  }
  function propertyTable(properties) {
    return '<pre>' + esc(JSON.stringify(properties || {}, null, 2)) + '</pre>';
  }

  const typeCounts = {}, categoryCounts = {};
  graph.nodes.forEach(function(n) { typeCounts[n.type] = (typeCounts[n.type] || 0) + 1; });
  graph.edges.forEach(function(e) { categoryCounts[e.category] = (categoryCounts[e.category] || 0) + 1; });

  const nodeFilterContainer = document.getElementById("nodeFilters");
  const edgeFilterContainer = document.getElementById("edgeFilters");
  Object.keys(typeCounts).sort().forEach(function(type) {
    const id = "nf_" + type;
    nodeFilterContainer.insertAdjacentHTML("beforeend",
      '<label class="check"><input type="checkbox" id="' + id + '" data-type="' + esc(type) + '" checked/>' +
      '<span class="dot" style="background:' + (COLORS[type] || COLORS.unknown) + '"></span>' +
      esc(type) + ' <span class="muted">(' + typeCounts[type] + ')</span></label>');
  });
  Object.keys(categoryCounts).sort().forEach(function(category) {
    const id = "ef_" + category;
    edgeFilterContainer.insertAdjacentHTML("beforeend",
      '<label class="check"><input type="checkbox" id="' + id + '" data-category="' + esc(category) + '" checked/>' +
      '<span class="dot" style="background:' + (EDGE_COLORS[category] || "#64748b") + '"></span>' +
      esc(CATEGORY_LABELS[category] || category) + ' <span class="muted">(' + categoryCounts[category] + ')</span></label>');
  });
  const legend = document.getElementById("legend");
  Object.keys(COLORS).filter(function(k) { return typeCounts[k]; }).forEach(function(type) {
    legend.insertAdjacentHTML("beforeend",
      '<div style="margin:2px 0"><span class="dot" style="background:' + COLORS[type] + '"></span> ' + esc(type) + '</div>');
  });

  const nodesAll = graph.nodes;
  const edgesAll = graph.edges;
  const nodesView = new vis.DataSet(nodesAll.map(function(n) {
    const color = COLORS[n.type] || COLORS.unknown;
    return {
      id: n.id, label: n.label, title: esc(n.type + ": " + n.label),
      shape: n.type === "organization" ? "box" : (n.type === "post" ? "box" : (n.type === "account" ? "dot" : "ellipse")),
      color: {background: color, border: color, highlight: {background: color, border: "#f59e0b"}},
      font: {color: "#0f172a", size: 12, face: "Arial"},
      borderWidth: n.placeholder ? 2 : 1,
      borderWidthSelected: 4,
      size: n.type === "account" ? 20 : (n.type === "post" ? 14 : 13),
      margin: n.type === "organization" || n.type === "post" ? 8 : 4
    };
  }));
  const edgesView = new vis.DataSet(edgesAll.map(function(e) {
    const color = EDGE_COLORS[e.category] || "#64748b";
    return {
      id: e.id, from: e.source, to: e.target, label: e.label || e.type, arrows: "to",
      dashes: e.category !== "observed_interaction",
      color: {color: color, highlight: "#f59e0b", hover: "#f59e0b"},
      width: e.category === "observed_interaction" ? 1.4 : 2.4,
      font: {color: "#475569", size: 10, align: "middle", strokeWidth: 3, strokeColor: "#ffffff"}
    };
  }));

  const container = document.getElementById("network");
  const network = new vis.Network(container, {nodes: nodesView, edges: edgesView}, {
    layout: {improvedLayout: true, randomSeed: 42},
    physics: {enabled: true, stabilization: {enabled: true, iterations: 220, fit: true}, barnesHut: {gravitationalConstant: -4200, springLength: 145, springConstant: 0.035}},
    interaction: {hover: true, tooltipDelay: 180, navigationButtons: true, keyboard: false, multiselect: false},
    edges: {smooth: {type: "dynamic", roundness: 0.18}},
    nodes: {chosen: true}
  });
  const rawNodeById = {}, rawEdgeById = {};
  nodesAll.forEach(function(n) { rawNodeById[n.id] = n; });
  edgesAll.forEach(function(e) { rawEdgeById[e.id] = e; });

  function selectedNodeTypes() {
    return new Set(Array.from(document.querySelectorAll("#nodeFilters input:checked")).map(function(el) { return el.dataset.type; }));
  }
  function selectedEdgeCategories() {
    return new Set(Array.from(document.querySelectorAll("#edgeFilters input:checked")).map(function(el) { return el.dataset.category; }));
  }
  function applyFilters() {
    const types = selectedNodeTypes(), categories = selectedEdgeCategories();
    const visibleNodeIds = new Set(nodesAll.filter(function(n) { return types.has(n.type); }).map(function(n) { return n.id; }));
    const visibleNodes = nodesAll.filter(function(n) { return visibleNodeIds.has(n.id); });
    const visibleEdges = edgesAll.filter(function(e) { return categories.has(e.category) && visibleNodeIds.has(e.source) && visibleNodeIds.has(e.target); });
    nodesView.clear(); edgesView.clear();
    nodesView.add(visibleNodes.map(function(n) {
      const color = COLORS[n.type] || COLORS.unknown;
      return {id:n.id, label:n.label, title:esc(n.type + ": " + n.label),
        shape: n.type === "organization" ? "box" : (n.type === "post" ? "box" : (n.type === "account" ? "dot" : "ellipse")),
        color:{background:color, border:color, highlight:{background:color, border:"#f59e0b"}},
        font:{color:"#0f172a", size:12, face:"Arial"}, borderWidth:n.placeholder ? 2 : 1,
        borderWidthSelected:4, size:n.type === "account" ? 20 : (n.type === "post" ? 14 : 13),
        margin:n.type === "organization" || n.type === "post" ? 8 : 4};
    }));
    edgesView.add(visibleEdges.map(function(e) {
      const color = EDGE_COLORS[e.category] || "#64748b";
      return {id:e.id, from:e.source, to:e.target, label:e.label || e.type, arrows:"to",
        dashes:e.category !== "observed_interaction", color:{color:color, highlight:"#f59e0b", hover:"#f59e0b"},
        width:e.category === "observed_interaction" ? 1.4 : 2.4,
        font:{color:"#475569", size:10, align:"middle", strokeWidth:3, strokeColor:"#ffffff"}};
    }));
    document.getElementById("stats").textContent = visibleNodes.length + " nodes / " + visibleEdges.length + " edges visible";
    applySearchHighlight();
  }
  function applySearchHighlight() {
    const q = (document.getElementById("search").value || "").trim().toLowerCase();
    const counter = document.getElementById("searchCount");
    if (!q) {
      counter.textContent = "Type to highlight matching nodes.";
      applyHighlight(new Set());
      return;
    }
    const matches = new Set();
    nodesAll.forEach(function(n) {
      const haystack = [n.id, n.type, n.label, JSON.stringify(n.properties || {}), (n.evidence_ids || []).join(" "), (n.source_urls || []).join(" ")].join(" ").toLowerCase();
      if (nodesView.get(n.id) && haystack.indexOf(q) !== -1) matches.add(n.id);
    });
    const visibleMatches = Array.from(matches).filter(function(id) { return nodesView.get(id); });
    counter.textContent = visibleMatches.length + " matching visible node(s)" + (matches.size !== visibleMatches.length ? " (" + (matches.size - visibleMatches.length) + " hidden by filters)" : "");
    applyHighlight(new Set(visibleMatches));
  }
  function applyHighlight(matches) {
    nodesView.getIds().forEach(function(id) {
      const raw = rawNodeById[id];
      const base = COLORS[raw.type] || COLORS.unknown;
      const isMatch = matches.has(id);
      nodesView.update({id:id, color:{background:base, border:isMatch ? "#f59e0b" : base, highlight:{background:base, border:"#f59e0b"}}, borderWidth:isMatch ? 4 : (raw.placeholder ? 2 : 1)});
    });
    const first = matches.values().next().value;
    if (first && matches.size === 1) { network.selectNodes([first]); showNode(first); }
  }

  function showNode(id) {
    const n = rawNodeById[id];
    if (!n) return;
    const badges = [];
    badges.push('<span class="pill">' + esc(n.type) + '</span>');
    if (n.collected) badges.push('<span class="pill ok">collected</span>');
    if (n.placeholder) badges.push('<span class="pill warn">referenced only</span>');
    document.getElementById("detailBody").innerHTML =
      '<div class="detail-title">' + esc(n.label) + '</div>' +
      '<div class="detail-sub">' + esc(n.id) + '</div>' +
      '<div>' + badges.join(" ") + '</div>' +
      '<div class="kv"><b>Evidence IDs</b><div class="v">' + evidenceList(n.evidence_ids) + '</div></div>' +
      '<div class="kv"><b>Source URLs</b><div class="v">' + linkList(n.source_urls) + '</div></div>' +
      '<div class="kv"><b>Properties</b>' + propertyTable(n.properties) + '</div>';
  }
  function showEdge(id) {
    const e = rawEdgeById[id];
    if (!e) return;
    const cls = e.category === "verified_affiliation" ? "ok" : (e.category === "declared_affiliation" ? "warn" : "");
    const derived = graph.metadata && graph.metadata.edge_verification === "derived_interpretation";
    const notes = (e.properties && Array.isArray(e.properties.attribution_notes)) ? e.properties.attribution_notes : [];
    document.getElementById("detailBody").innerHTML =
      '<div class="detail-title">' + esc(e.label || e.type) + '</div>' +
      '<div class="detail-sub">' + esc(e.source) + ' &rarr; ' + esc(e.target) + '</div>' +
      '<div><span class="pill ' + cls + '">' + esc(CATEGORY_LABELS[e.category] || e.category) + '</span>' +
      '<span class="pill">' + esc(e.verification_status) + '</span>' +
      (derived ? '<span class="pill warn">derived interpretation · not analyst verification</span>' : '') + '</div>' +
      (notes.length ? '<div class="kv"><b>Attribution notes</b><div class="v">' + notes.map(function(n) { return '• ' + esc(n); }).join('<br/>') + '</div></div>' : '') +
      '<div class="kv"><b>Source published at</b><div class="v">' + esc(e.source_published_at || "not returned") + '</div></div>' +
      '<div class="kv"><b>Observed at</b><div class="v">' + esc(e.observed_at || "unknown") + '</div></div>' +
      '<div class="kv"><b>Retrieved at</b><div class="v">' + esc(e.retrieved_at || "not returned") + '</div></div>' +
      '<div class="kv"><b>Analyst verified at</b><div class="v">' + esc(e.analyst_verified_at || "not verified") + '</div></div>' +
      '<div class="kv"><b>Evidence IDs</b><div class="v">' + evidenceList(e.evidence_ids) + '</div></div>' +
      '<div class="kv"><b>Source URLs</b><div class="v">' + linkList(e.source_urls) + '</div></div>' +
      '<div class="kv"><b>Properties</b>' + propertyTable(e.properties) + '</div>';
  }
  network.on("click", function(params) {
    if (params.nodes && params.nodes.length) showNode(params.nodes[0]);
    else if (params.edges && params.edges.length) showEdge(params.edges[0]);
  });

  document.querySelectorAll("#nodeFilters input, #edgeFilters input").forEach(function(el) { el.addEventListener("change", applyFilters); });
  document.getElementById("search").addEventListener("input", applySearchHighlight);
  document.getElementById("fitBtn").addEventListener("click", function() { network.fit({animation: {duration: 350, easingFunction: "easeInOutQuad"}}); });
  function downloadBlob(content, filename, type) {
    const blob = new Blob([content], {type: type});
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a"); a.href = url; a.download = filename; document.body.appendChild(a); a.click();
    setTimeout(function() { URL.revokeObjectURL(url); a.remove(); }, 500);
  }
  document.getElementById("jsonBtn").addEventListener("click", function() {
    downloadBlob(JSON.stringify(graph, null, 2), "targetforge_graph.json", "application/json");
  });
  document.getElementById("pngBtn").addEventListener("click", function() {
    try {
      const canvas = container.querySelector("canvas");
      canvas.toBlob(function(blob) {
        if (blob) downloadBlob(blob, "targetforge_graph.png", "image/png");
      }, "image/png");
    } catch (err) { alert("PNG snapshot failed: " + err); }
  });
  network.once("stabilizationIterationsDone", function() { network.fit({animation: false}); });
  applyFilters();
  if (!nodesAll.length) {
    document.getElementById("layout").style.display = "none";
    const status = document.createElement("output");
    document.body.style.background = "transparent";
    status.style.color = "#79899c";
    status.textContent = "Graph renderer ready · 0 nodes · 0 edges";
    document.body.appendChild(status);
  }
})();
</script>
</body>
</html>
"""


def graph_html(graph: dict, height: int = 720, evidence=()) -> str:
    """Return the standalone HTML document for a graph (used by the dashboard)."""

    vis_js = VIS_JS_PATH.read_text(encoding="utf-8") if VIS_JS_PATH.exists() else ""
    index = {entry["evidence_id"]: {key: entry[key] for key in
             ("source_url", "retrieved_at", "content_sha256")} for entry in evidence}
    def encode(value):
        return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace("_", "\\u005f")
    return (
        _HTML_TEMPLATE.replace("__VIS_JS__", vis_js)
        .replace("__HEIGHT__", str(int(height)))
        .replace("__GRAPH_JSON__", encode(graph))
        .replace("__EVIDENCE_INDEX__", encode(index))
    )


def render_relationship_graph(graph: dict, *, height: int = 720, evidence=()) -> None:
    """Exercise the same local renderer for empty and populated datasets."""
    if not VIS_JS_PATH.is_file():
        st.error("The bundled vis-network library is missing.")
        return
    height = height if graph.get("nodes") else 38
    html = graph_html(graph, height=height, evidence=evidence)
    if hasattr(st, "iframe"):
        st.iframe(html, height=height, alt="Evidence-linked graph")
    else:
        components.html(html, height=height, scrolling=False)
