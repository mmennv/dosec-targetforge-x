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
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<style>
  :root {
    --bg:#f3f6fb; --card:#ffffff; --ink:#0f172a; --body:#334155; --muted:#475569;
    --border:#dbe3ec; --accent:#1d4ed8; --accent-soft:#eff6ff; --amber:#b45309;
  }
  * { box-sizing: border-box; }
  html, body { margin:0; padding:0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    background:transparent; color:var(--ink); font-size:13px;
  }
  button, input, summary, a { outline-offset: 2px; }
  button:focus-visible, select:focus-visible, input:focus-visible, summary:focus-visible, a:focus-visible {
    outline: 2px solid #2563eb; outline-offset: 2px;
  }
  #layout {
    position:relative; display:grid; height:__HEIGHT__px; width:100%;
    grid-template-columns: 244px minmax(0, 1fr) 322px;
    grid-template-rows: auto minmax(0, 1fr);
    grid-template-areas: "toolbar toolbar toolbar" "side center details";
    border:1px solid var(--border); border-radius:12px; overflow:hidden; background:var(--card);
  }
  #toolbar {
    grid-area:toolbar; display:flex; gap:8px; align-items:center; padding:8px 10px;
    border-bottom:1px solid var(--border); background:#ffffff; flex-wrap:wrap;
  }
  #toolbar .search-wrap { flex:1 1 170px; min-width:140px; max-width:280px; }
  #search {
    width:100%; padding:6px 9px; border:1px solid #94a3b8; border-radius:8px;
    font-size:13px; color:var(--ink); background:#ffffff;
  }
  #search::placeholder { color:#475569; opacity:1; }
  #searchCount {
    width:100%; margin-top:3px; font-size:11px; line-height:1.35; color:var(--muted);
  }
  #side {
    grid-area:side; padding:11px 11px 14px 11px; background:#fbfdff;
    border-right:1px solid var(--border); overflow:auto; min-width:0;
  }
  #center { grid-area:center; min-width:0; min-height:0; display:flex; flex-direction:column; background:#ffffff; }
  #network {
    flex:1; min-height:0; width:100%;
    background:radial-gradient(circle at 50% 42%, #ffffff 0%, #f4f7fb 75%, #eef2f8 100%);
  }
  #details {
    grid-area:details; padding:11px 12px 14px 12px; background:#ffffff;
    border-left:1px solid var(--border); overflow:auto; min-width:0;
  }
  #scrim { display:none; }
  h4 {
    margin:0 0 6px 0; font-size:11px; text-transform:uppercase; letter-spacing:.07em;
    color:var(--muted); font-weight:750;
  }
  .group { margin-bottom:11px; padding-bottom:9px; border-bottom:1px solid #e8eef5; }
  .group:last-of-type { border-bottom:0; }
  .check {
    display:flex; align-items:flex-start; gap:7px; padding:2px 0;
    color:var(--body); cursor:pointer; line-height:1.35; font-size:12.5px;
  }
  .check input { accent-color:var(--accent); margin-top:2px; }
  .dot { width:10px; height:10px; border-radius:50%; display:inline-block; flex:0 0 auto; margin-top:3px; }
  .dot.square { border-radius:3px; }
  .line-swatch {
    width:18px; height:0; border-top:3px solid #64748b; display:inline-block; flex:0 0 auto; margin-top:7px;
  }
  button {
    border:1px solid #94a3b8; background:#ffffff; color:var(--ink);
    border-radius:8px; padding:6px 10px; cursor:pointer; font-size:12px; font-weight:650;
    display:inline-flex; align-items:center; justify-content:center; gap:4px;
  }
  button:hover { background:var(--accent-soft); border-color:#3b82f6; color:#1e3a8a; }
  button.primary { background:var(--accent); color:#ffffff; border-color:var(--accent); }
  button.primary:hover { background:#1e40af; border-color:#1e40af; color:#ffffff; }
  #filterToggle, #sideClose, #expandDetails { display:none; }
  #expandDetails { float:right; margin-bottom:5px; padding:4px 8px; }
  #sideClose { width:100%; margin-bottom:8px; }
  .muted { color:var(--muted); font-size:11.5px; line-height:1.5; }
  .pill {
    display:inline-block; padding:2px 8px; border-radius:999px; background:#eef2ff;
    color:#312e81; font-size:11px; font-weight:650; margin:2px 4px 2px 0; line-height:1.45;
    border:1px solid transparent; white-space:nowrap;
  }
  .pill.ok { background:#dcfce7; color:#14532d; border-color:#86efac; }
  .pill.warn { background:#fef3c7; color:#78350f; border-color:#facc15; }
  .pill.bad { background:#fee2e2; color:#7f1d1d; border-color:#fca5a5; }
  .pill.info { background:#dbeafe; color:#1e3a8a; border-color:#93c5fd; }
  .pill.purple { background:#ede9fe; color:#4c1d95; border-color:#c4b5fd; }
  .evidence {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size:10.5px; background:#f1f5f9; border:1px solid #cbd5e1;
    padding:2px 6px; border-radius:5px; display:inline-block; margin:2px 4px 2px 0;
    color:var(--ink); overflow-wrap:anywhere; max-width:100%;
  }
  details.ev { margin:3px 0; max-width:100%; }
  details.ev summary { cursor:pointer; }
  .ev-body { margin:5px 0 8px 4px; padding-left:7px; border-left:2px solid var(--border); }
  .kv-grid {
    display:grid; grid-template-columns: repeat(2, minmax(0, 1fr));
    gap:6px 10px; margin:7px 0;
  }
  .kv { margin:4px 0; min-width:0; }
  .kv b {
    display:block; font-size:10.5px; color:var(--muted); font-weight:750;
    text-transform:uppercase; letter-spacing:.04em; margin-bottom:2px;
  }
  .kv .v { word-break:break-word; overflow-wrap:anywhere; line-height:1.45; color:var(--ink); font-size:12.5px; }
  .detail-title {
    font-size:14.5px; font-weight:750; margin:0 0 2px 0; line-height:1.35;
    word-break:break-word; color:var(--ink);
  }
  .detail-sub { color:var(--muted); margin-bottom:6px; word-break:break-all; font-size:11px; }
  .detail-snippet {
    background:#f8fafc; border:1px solid var(--border); border-radius:8px;
    padding:6px 8px; margin:6px 0; color:var(--body); line-height:1.5; white-space:pre-wrap;
    overflow-wrap:anywhere; font-size:12px;
  }
  .note-box {
    background:#fffbeb; border:1px solid #fde68a; border-left:3px solid var(--amber);
    border-radius:0 8px 8px 0; padding:6px 8px; margin:6px 0;
    color:#422006; font-size:11.5px; line-height:1.5;
  }
  .link-list a { display:block; margin:2px 0; overflow-wrap:anywhere; word-break:break-all; font-size:12px; }
  a { color:var(--accent); text-decoration:none; }
  a:hover { text-decoration:underline; }
  details.tech { margin-top:9px; border-top:1px solid var(--border); padding-top:7px; }
  details.tech summary {
    cursor:pointer; color:#1e40af; font-size:12px; font-weight:700;
    padding:3px 0; list-style-position:inside;
  }
  pre {
    white-space:pre-wrap; word-break:break-word; background:#f8fafc;
    border:1px solid var(--border); border-radius:8px; padding:7px;
    font-size:10.5px; margin:5px 0; color:#1e293b; max-height:240px; overflow:auto;
  }
  #stats { color:var(--muted); font-size:11.5px; margin-left:auto; white-space:nowrap; }
  #modeNote { margin-top:8px; }
  #inspect {
    width:100%; max-width:100%; margin-bottom:8px; padding:6px; font-size:13px;
    border:1px solid #94a3b8; border-radius:7px; color:var(--ink); background:white;
  }
  #detailBody { font-size:13px; overflow-wrap:anywhere; }
  #detailBody .pill { white-space:normal; }
  @media (max-width: 1280px) {
    #layout {
      grid-template-columns: minmax(0, 1fr);
      grid-template-rows: auto minmax(0, 1fr) 164px;
      grid-template-areas: "toolbar" "center" "details";
    }
    #side {
      position:absolute; top:0; bottom:0; left:0; width:272px; max-width:86%;
      z-index:30; visibility:hidden; transform:translateX(-104%); transition:transform .18s ease;
      box-shadow:0 10px 30px rgba(15,23,42,.25); border-right:1px solid var(--border);
    }
    body.drawer-open #side { visibility:visible; transform:translateX(0); }
    body.drawer-open #scrim {
      display:block; position:absolute; inset:0; z-index:25; background:rgba(15,23,42,.38);
    }
    #filterToggle, #sideClose { display:inline-flex; }
    #details { border-left:0; border-top:1px solid var(--border); max-height:205px; }
    #stats { white-space:normal; }
    #expandDetails { display:inline-flex; }
    #layout.expanded { grid-template-rows:auto minmax(0, 1fr) 410px; }
    #layout.expanded #details { max-height:none; }
  }
  @media (max-width: 560px) {
    #layout { grid-template-rows: auto minmax(0, 1fr) 190px; }
    .kv-grid { grid-template-columns:1fr; }
    #toolbar { gap:6px; padding:7px; }
    #toolbar button { padding:5px 8px; font-size:11.5px; }
  }
</style>
</head>
<body>
<div id="layout">
  <div id="toolbar">
    <button id="filterToggle" type="button" aria-expanded="false" aria-controls="side">Filters &amp; legend</button>
    <div class="search-wrap">
      <input id="search" type="search" aria-label="Search graph nodes" placeholder="Search handle, post ID, evidence…"/>
      <div id="searchCount" role="status" aria-live="polite">Type to highlight matching nodes.</div>
    </div>
    <button id="zoomOut" type="button" aria-label="Zoom out">−</button>
    <button id="zoomIn" type="button" aria-label="Zoom in">+</button>
    <button id="fitBtn" type="button">Fit graph</button>
    <button id="jsonBtn" class="primary" type="button">Export graph JSON</button>
    <button id="pngBtn" type="button">Export PNG</button>
    <span id="stats" role="status" aria-live="polite"></span>
  </div>
  <aside id="side" aria-label="Graph filters and legend">
    <button id="sideClose" type="button">Close filters</button>
    <div class="group">
      <h4>Node types</h4>
      <div id="nodeFilters"></div>
    </div>
    <div class="group">
      <h4>Node status</h4>
      <div id="statusFilters"></div>
      <div class="muted" style="margin-top:5px;">
        Collected records are solid coloured boxes. Referenced-only placeholders are muted with dashed borders.
      </div>
    </div>
    <div class="group">
      <h4>Relationship types</h4>
      <div id="edgeTypeFilters"></div>
    </div>
    <div class="group">
      <h4>Edge categories</h4>
      <div id="edgeCategoryFilters"></div>
      <div class="muted" style="margin-top:5px;">
        Solid = target-authored, repost or quote observation. Dashed = mention inside reposted content
        or declared/verified affiliation.
      </div>
    </div>
    <div class="group">
      <h4>Legend</h4>
      <div id="legend" class="muted"></div>
    </div>
    <div class="muted">
      Zoom: wheel / buttons. Pan: drag background. Details: click a node or edge.<br/>
      Every edge is evidence-backed. No inferred private relationships.
    </div>
    <div id="modeNote" class="muted"></div>
  </aside>
  <div id="center">
    <div id="network" aria-label="Interactive relationship graph canvas"></div>
  </div>
  <div id="details" tabindex="0" role="region" aria-label="Graph details">
    <button type="button" id="expandDetails" aria-expanded="false" aria-controls="detailBody">Expand details</button>
    <h4>Details</h4>
    <select id="inspect" aria-label="Inspect a node or relationship"></select>
    <div id="detailBody" aria-live="polite" class="muted">Select a node or an edge to inspect its evidence IDs, source URLs, timestamps and verification status.</div>
  </div>
  <div id="scrim" aria-hidden="true"></div>
</div>
<script>__VIS_JS__</script>
<script>
(function() {
  const graph = __GRAPH_JSON__;
  const evidenceIndex = __EVIDENCE_INDEX__;
  const TYPE_LABELS = {
    account: "Account", post: "Post", organization: "Organization",
    domain: "Domain", url: "URL", media: "Media", unknown: "Unknown"
  };
  const TYPE_PALETTE = {
    account: {collectedBg:"#dbeafe", collectedBorder:"#1d4ed8", placeholderBg:"#f8fafc", placeholderBorder:"#64748b", text:"#0f172a", placeholderText:"#334155"},
    post: {collectedBg:"#ccfbf1", collectedBorder:"#0f766e", placeholderBg:"#f8fafc", placeholderBorder:"#64748b", text:"#0f172a", placeholderText:"#334155"},
    organization: {collectedBg:"#ede9fe", collectedBorder:"#6d28d9", placeholderBg:"#f8fafc", placeholderBorder:"#64748b", text:"#2e1065", placeholderText:"#334155"},
    domain: {collectedBg:"#d1fae5", collectedBorder:"#047857", placeholderBg:"#f8fafc", placeholderBorder:"#64748b", text:"#064e3b", placeholderText:"#334155"},
    url: {collectedBg:"#fef3c7", collectedBorder:"#b45309", placeholderBg:"#f8fafc", placeholderBorder:"#64748b", text:"#422006", placeholderText:"#334155"},
    media: {collectedBg:"#fee2e2", collectedBorder:"#b91c1c", placeholderBg:"#f8fafc", placeholderBorder:"#64748b", text:"#450a0a", placeholderText:"#334155"},
    unknown: {collectedBg:"#e2e8f0", collectedBorder:"#475569", placeholderBg:"#f8fafc", placeholderBorder:"#64748b", text:"#0f172a", placeholderText:"#334155"}
  };
  const EDGE_STYLES = {
    follows: {color:"#0f766e", dashes:false, width:2, short:"follows", description:"Follower → followed within the selected observation window"},
    authored: {color:"#1d4ed8", dashes:false, width:2.0, short:"authored", description:"Post on the account timeline. For reposts the timeline actor may differ from the original author."},
    reposts: {color:"#0f766e", dashes:false, width:2.2, short:"reposts", description:"Repost indicated by a source reference or a text-level origin handle"},
    quotes: {color:"#7c3aed", dashes:false, width:2.2, short:"quotes", description:"The post references a quoted post"},
    mentions: {color:"#b45309", dashes:[5,4], width:1.8, short:"mentions", description:"Mention observed in profile or post text"},
    mentioned_in_reposted_content: {color:"#b45309", dashes:[5,4], width:1.8, short:"mentioned", description:"Mention inside reposted content (corrected semantic)"},
    declared_affiliation: {color:"#b45309", dashes:[7,4], width:1.9, short:"declared", description:"Declared affiliation"},
    verified_affiliation: {color:"#7c3aed", dashes:[7,4], width:1.9, short:"verified", description:"Verified affiliation"}
  };
  const CATEGORY_LABELS = {
    observed_interaction: "Observed interaction",
    declared_affiliation: "Declared affiliation",
    verified_affiliation: "Verified affiliation"
  };

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function safeUrl(url) {
    const text = String(url || "");
    if (!/^https?:\/\//i.test(text) || /[\s\\]/.test(text)) return null;
    try {
      const parsed = new URL(text);
      return parsed.username || parsed.password ? null : parsed.href;
    } catch { return null; }
  }
  function fmtTs(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (isNaN(date.getTime())) return esc(value);
    return date.toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC").replace(/Z$/, " UTC");
  }
  function shortenText(value, limit) {
    const text = String(value || "");
    if (text.length <= limit) return esc(text);
    return esc(text.slice(0, limit - 1)) + "…";
  }
  function shortUrl(url) {
    const text = String(url || "");
    const stripped = text.replace(/^https?:\/\//i, "");
    return stripped.length > 48 ? stripped.slice(0, 45) + "…" : stripped;
  }
  function compactLinkList(urls, limit) {
    if (!urls || !urls.length) return '<span class="muted">none</span>';
    const cap = limit || 2;
    const shown = urls.slice(0, cap).map(function(url) {
      const safe = safeUrl(url);
      if (!safe) return '<span>' + esc(url) + '</span>';
      const label = urls.length === 1 ? "Source" : ("Source " + (urls.indexOf(url) + 1));
      return '<a href="' + esc(safe) + '" target="_blank" rel="noopener noreferrer" title="' + esc(safe) + '">' +
        esc(label) + " — " + esc(shortUrl(safe)) + '</a>';
    }).join("");
    if (urls.length <= cap) return '<div class="link-list">' + shown + '</div>';
    const extra = urls.slice(cap).map(function(url) {
      const safe = safeUrl(url);
      if (!safe) return '<div>' + esc(url) + '</div>';
      return '<a href="' + esc(safe) + '" target="_blank" rel="noopener noreferrer" title="' + esc(safe) + '">' +
        esc(shortUrl(safe)) + '</a>';
    }).join("");
    return '<div class="link-list">' + shown +
      '<details><summary class="evidence">+' + (urls.length - cap) + ' more URL(s)</summary>' +
      '<div class="ev-body">' + extra + '</div></details></div>';
  }
  function evidenceList(ids) {
    if (!ids || !ids.length) return '<span class="muted">none recorded</span>';
    return ids.map(function(id) {
      const entry = evidenceIndex[id];
      if (!entry) return '<span class="evidence">' + esc(id) + '</span>';
      return '<details class="ev"><summary class="evidence">' + esc(id) + ' · evidence metadata</summary>' +
        '<div class="ev-body">' +
        compactLinkList([entry.source_url], 1) +
        '<div class="muted" style="margin:3px 0">Retrieved ' + fmtTs(entry.retrieved_at) + '</div>' +
        '<pre>SHA-256 ' + esc(entry.content_sha256) + '</pre>' +
        '</div></details>';
    }).join("");
  }
  function technicalJson(value) {
    return '<details class="tech"><summary>Technical JSON (full raw properties)</summary>' +
      '<pre>' + esc(JSON.stringify(value || {}, null, 2)) + '</pre></details>';
  }
  function kv(label, valueHtml) {
    return '<div class="kv"><b>' + esc(label) + '</b><div class="v">' + valueHtml + '</div></div>';
  }
  function paletteFor(node) {
    const palette = TYPE_PALETTE[node.type] || TYPE_PALETTE.unknown;
    const isCollected = !!node.collected && !node.placeholder;
    return {
      bg: isCollected ? palette.collectedBg : palette.placeholderBg,
      border: isCollected ? palette.collectedBorder : palette.placeholderBorder,
      text: isCollected ? palette.text : palette.placeholderText,
      collected: isCollected
    };
  }
  function postDigits(node) {
    const props = node.properties || {};
    if (props.post_id) return String(props.post_id);
    const match = String(node.label || node.id || "").match(/\d{6,}/);
    return match ? match[0] : "";
  }
  function shortNodeLabel(node) {
    if (node.type === "account") {
      const text = String(node.label || node.id || "");
      if (node.properties && ["synthetic-v1", "x-cli-import", "xfetch-api-v1"].includes(node.properties.provider) && !node.properties.username) return text;
      const handle = text.charAt(0) === "@" ? text : "@" + text;
      return handle.length > 16 ? handle.slice(0, 15) + "…" : handle;
    }
    if (node.type === "post") {
      const digits = postDigits(node);
      const suffix = digits ? digits.slice(-6) : String(node.label || "").slice(-6);
      return "Post …" + suffix;
    }
    const text = String(node.label || node.id || "");
    return text.length > 24 ? text.slice(0, 23) + "…" : text;
  }
  function nodeDisplayTitle(node) {
    if (node.type === "post") {
      const digits = postDigits(node);
      return "Post " + (digits || node.id) + (node.placeholder ? " (referenced only)" : "");
    }
    return String(node.label || node.id || "");
  }
  function edgeStyle(edge) {
    if (EDGE_STYLES[edge.type]) return EDGE_STYLES[edge.type];
    if (edge.category === "declared_affiliation") return EDGE_STYLES.declared_affiliation;
    if (edge.category === "verified_affiliation") return EDGE_STYLES.verified_affiliation;
    const short = String(edge.label || edge.type || "edge").replace(/_/g, " ");
    return {
      color:"#475569", dashes: edge.category && edge.category !== "observed_interaction",
      width:1.6, short: short.length > 14 ? short.slice(0, 13) + "…" : short,
      description: short
    };
  }
  function edgeDisplayTitle(edge) {
    return String(edge.label || edge.type || "edge").replace(/_/g, " ");
  }
  function statusBadge(node) {
    const collected = !!node.collected && !node.placeholder;
    return collected
      ? '<span class="pill ok">collected record</span>'
      : '<span class="pill warn">referenced only · placeholder</span>';
  }
  function typeBadge(type) {
    return '<span class="pill info">' + esc(TYPE_LABELS[type] || type) + '</span>';
  }

  // Keep direct neighbors next to the hub and their references farther out.
  function computeLayout() {
    const nodes = graph.nodes;
    // Separate pure sources and sinks so arrows between adjacent accounts
    // do not disappear behind intermediate labels in the content layout.
    if (graph.metadata && ["synthetic-v1", "x-cli-import", "xfetch-api-v1"].includes(graph.metadata.provider)) {
      const sources = new Set(graph.edges.map(e => e.source));
      const targets = new Set(graph.edges.map(e => e.target));
      const lanes = [[], [], []];
      nodes.forEach(n => {
        const lane = Number(targets.has(n.id)) - Number(sources.has(n.id));
        lanes[lane + 1].push(n.id);
      });
      const coords = {};
      lanes.forEach((ids, lane) => ids.forEach((id, i) => {
        coords[id] = {x: (lane - 1) * 250, y: (i - (ids.length - 1) / 2) * 148};
      }));
      return coords;
    }
    const adjacency = {};
    nodes.forEach(function(n) { adjacency[n.id] = new Set(); });
    graph.edges.forEach(function(e) {
      if (adjacency[e.source] && adjacency[e.target]) {
        adjacency[e.source].add(e.target);
        adjacency[e.target].add(e.source);
      }
    });
    function degree(id) { return adjacency[id] ? adjacency[id].size : 0; }
    const collectedAccounts = nodes.filter(function(n) {
      return n.type === "account" && n.collected && !n.placeholder;
    }).sort(function(a, b) { return degree(b.id) - degree(a.id); });
    const hub = (collectedAccounts[0] || nodes.slice().sort(function(a, b) { return degree(b.id) - degree(a.id); })[0]) || null;
    const positions = {};
    if (!hub) return positions;
    positions[hub.id] = {x: 0, y: 0};
    const direct = adjacency[hub.id];
    const branches = nodes.filter(n => direct.has(n.id) && n !== hub);
    const references = nodes.filter(n => !direct.has(n.id) && n !== hub);
    // Adjacent branches sharing a reference keep converging edges short.
    const shared = new Map();
    for (const ref of references) {
      const parents = Array.from(adjacency[ref.id]).filter(id => direct.has(id));
      if (parents.length > 1) parents.forEach(id => shared.set(id, ref.id));
    }
    branches.sort((a, b) => (shared.get(a.id) || a.id).localeCompare(shared.get(b.id) || b.id));
    const left = [], right = [];
    for (const n of branches) {
      if (n.type === "account" || n.type === "organization") left.push(n);
      else right.push(n);
    }
    // In the original derivation all mentions can be one hop beyond the posts.
    if (!left.length || !right.length) {
      const full = left.length ? left : right;
      const empty = left.length ? right : left;
      empty.push(...full.splice(Math.ceil(full.length / 2)));
    }
    const row = 46;
    function placeLane(list, x) {
      list.forEach((n, i) => {
        positions[n.id] = {x, y: (i - (list.length - 1) / 2) * row};
      });
    }
    placeLane(left, -196);
    placeLane(right, 196);
    const outer = {left: [], right: []};
    for (const ref of references) {
      const parents = Array.from(adjacency[ref.id]).map(id => positions[id]).filter(Boolean);
      const side = parents.length && parents[0].x < 0 ? "left" : "right";
      const y = parents.reduce((sum, p) => sum + p.y, 0) / (parents.length || 1);
      outer[side].push({id: ref.id, y});
    }
    for (const side of ["left", "right"]) {
      const lane = outer[side].sort((a, b) => a.y - b.y);
      const half = (Math.max(left.length, right.length, lane.length) - 1) * row / 2;
      let next = -half;
      lane.forEach((item, i) => {
        const last = half - (lane.length - i - 1) * row;
        const y = Math.max(next, Math.min(item.y, last));
        positions[item.id] = {x: side === "left" ? -385 : 385, y};
        next = y + row;
      });
    }
    return positions;
  }
  const layoutPositions = computeLayout();

  function buildNode(node) {
    const palette = paletteFor(node);
    const placeholder = !palette.collected;
    const pos = layoutPositions[node.id] || {x: 0, y: 0};
    return {
      id: node.id,
      label: shortNodeLabel(node),
      title: esc((TYPE_LABELS[node.type] || node.type) + ": " + nodeDisplayTitle(node) +
        (placeholder ? " — referenced only" : " — collected")),
      x: pos.x,
      y: pos.y,
      physics: false,
      shape: "box",
      margin: {top: 8, right: 11, bottom: 8, left: 11},
      color: {
        background: palette.bg,
        border: palette.border,
        highlight: {background: "#fef3c7", border: "#b45309"},
        hover: {background: palette.bg, border: "#b45309"}
      },
      font: {color: palette.text, size: 14, face: "Arial, Helvetica, sans-serif"},
      borderWidth: placeholder ? 1.6 : 2.4,
      borderWidthSelected: 4,
      shapeProperties: {borderDashes: placeholder ? [5, 4] : false, borderRadius: 7},
      widthConstraint: {maximum: 146},
      chosen: true,
      shadow: palette.collected
        ? {enabled: true, color: "rgba(15, 23, 42, 0.16)", size: 5, x: 0, y: 2}
        : false
    };
  }
  function buildEdge(edge) {
    const style = edgeStyle(edge);
    return {
      id: edge.id,
      ...(edge.type === "follows" ? {smooth: {enabled:true, type:"curvedCW", roundness:0.18}} : {}),
      from: edge.source,
      to: edge.target,
      label: "",
      title: esc(edgeDisplayTitle(edge) + " — " + (edge.verification_status || "OBSERVED") + " (hover or select for label)"),
      arrows: {to: {enabled: true, scaleFactor: 0.5}},
      dashes: style.dashes,
      color: {color: style.color, highlight: "#b45309", hover: "#b45309", inherit: false, opacity: 0.95},
      width: style.width,
      selectionWidth: 2.8,
      font: {
        color: style.color, size: 11, face: "Arial, Helvetica, sans-serif",
        strokeWidth: 3.5, strokeColor: "#ffffff", align: "middle"
      }
    };
  }

  const typeCounts = {}, statusCounts = {collected: 0, referenced: 0};
  const edgeTypeCounts = {}, categoryCounts = {};
  graph.nodes.forEach(function(n) {
    typeCounts[n.type] = (typeCounts[n.type] || 0) + 1;
    if (n.collected && !n.placeholder) statusCounts.collected += 1; else statusCounts.referenced += 1;
  });
  graph.edges.forEach(function(e) {
    edgeTypeCounts[e.type] = (edgeTypeCounts[e.type] || 0) + 1;
    categoryCounts[e.category] = (categoryCounts[e.category] || 0) + 1;
  });

  const nodeFilterContainer = document.getElementById("nodeFilters");
  Object.keys(typeCounts).sort().forEach(function(type) {
    const palette = TYPE_PALETTE[type] || TYPE_PALETTE.unknown;
    nodeFilterContainer.insertAdjacentHTML("beforeend",
      '<label class="check"><input type="checkbox" data-type="' + esc(type) + '" checked/>' +
      '<span class="dot square" style="background:' + palette.collectedBg + ';border:2px solid ' + palette.collectedBorder + '"></span>' +
      '<span>' + esc(TYPE_LABELS[type] || type) + ' <span class="muted">(' + typeCounts[type] + ')</span></span></label>');
  });
  const statusContainer = document.getElementById("statusFilters");
  statusContainer.insertAdjacentHTML("beforeend",
    '<label class="check"><input type="checkbox" data-status="collected" checked/>' +
    '<span class="dot square" style="background:#dbeafe;border:2px solid #1d4ed8"></span>' +
    '<span>Collected records <span class="muted">(' + statusCounts.collected + ')</span></span></label>' +
    '<label class="check"><input type="checkbox" data-status="referenced" checked/>' +
    '<span class="dot square" style="background:#f8fafc;border:2px dashed #64748b"></span>' +
    '<span>Referenced only <span class="muted">(' + statusCounts.referenced + ')</span></span></label>');
  const edgeTypeContainer = document.getElementById("edgeTypeFilters");
  Object.keys(edgeTypeCounts).sort().forEach(function(type) {
    const style = edgeStyle({type: type, category: "observed_interaction"});
    const borderStyle = style.dashes ? "dashed" : "solid";
    edgeTypeContainer.insertAdjacentHTML("beforeend",
      '<label class="check"><input type="checkbox" data-etype="' + esc(type) + '" checked/>' +
      '<span class="line-swatch" style="border-top:3px ' + borderStyle + ' ' + style.color + '"></span>' +
      '<span>' + esc(String(type).replace(/_/g, " ")) + ' <span class="muted">(' + edgeTypeCounts[type] + ')</span></span></label>');
  });
  const edgeCategoryContainer = document.getElementById("edgeCategoryFilters");
  Object.keys(categoryCounts).sort().forEach(function(category) {
    const style = category === "observed_interaction"
      ? {color: "#1d4ed8", dashes: false}
      : edgeStyle({type: category, category: category});
    const borderStyle = category === "observed_interaction" ? "solid" : "dashed";
    edgeCategoryContainer.insertAdjacentHTML("beforeend",
      '<label class="check"><input type="checkbox" data-category="' + esc(category) + '" checked/>' +
      '<span class="line-swatch" style="border-top:3px ' + borderStyle + ' ' + style.color + '"></span>' +
      '<span>' + esc(CATEGORY_LABELS[category] || String(category).replace(/_/g, " ")) +
      ' <span class="muted">(' + categoryCounts[category] + ')</span></span></label>');
  });
  const legend = document.getElementById("legend");
  legend.insertAdjacentHTML("beforeend",
    '<div style="margin:3px 0"><span class="dot square" style="background:#dbeafe;border:2px solid #1d4ed8"></span> Account · collected</div>' +
    '<div style="margin:3px 0"><span class="dot square" style="background:#ccfbf1;border:2px solid #0f766e"></span> Post · collected</div>' +
    '<div style="margin:3px 0"><span class="dot square" style="background:#f8fafc;border:2px dashed #64748b"></span> Referenced only · placeholder</div>');
  Object.keys(edgeTypeCounts).sort().forEach(function(type) {
    const style = edgeStyle({type: type, category: "observed_interaction"});
    legend.insertAdjacentHTML("beforeend",
      '<div style="margin:3px 0"><span class="line-swatch" style="border-top:3px ' +
      (style.dashes ? "dashed" : "solid") + ' ' + style.color + '"></span> ' +
      esc(style.description) + '</div>');
  });
  const modeNote = document.getElementById("modeNote");
  if (graph.metadata && graph.metadata.edge_verification === "derived_interpretation") {
    modeNote.innerHTML = '<strong>Corrected view:</strong> mentions inside reposted content are separated from ' +
      'target-authored activity. This is a derived interpretation over verified evidence — not analyst verification.';
  } else if (graph.metadata && graph.metadata.edge_verification) {
    modeNote.innerHTML = 'Edge verification: <strong>' + esc(graph.metadata.edge_verification) +
      '</strong>. Stored relationship assertions are shown as recorded.';
  }

  // Filters drawer (medium/narrow layout)
  const filterToggle = document.getElementById("filterToggle");
  const sideClose = document.getElementById("sideClose");
  const scrim = document.getElementById("scrim");
  function setDrawer(open) {
    document.body.classList.toggle("drawer-open", !!open);
    filterToggle.setAttribute("aria-expanded", open ? "true" : "false");
    (open ? sideClose : filterToggle).focus();
  }
  document.addEventListener("keydown", function(event) {
    if (event.key === "Escape" && document.body.classList.contains("drawer-open")) setDrawer(false);
  });
  function zoom(factor) {
    network.moveTo({scale: Math.max(0.05, Math.min(4, network.getScale() * factor))});
  }
  filterToggle.addEventListener("click", function() {
    setDrawer(!document.body.classList.contains("drawer-open"));
  });
  sideClose.addEventListener("click", function() { setDrawer(false); });
  scrim.addEventListener("click", function() { setDrawer(false); });

  const rawNodeById = {}, rawEdgeById = {};
  graph.nodes.forEach(function(n) { rawNodeById[n.id] = n; });
  graph.edges.forEach(function(e) { rawEdgeById[e.id] = e; });
  const nodesView = new vis.DataSet(graph.nodes.map(buildNode));
  const edgesView = new vis.DataSet(graph.edges.map(buildEdge));

  const container = document.getElementById("network");
  const network = new vis.Network(container, {nodes: nodesView, edges: edgesView}, {
    layout: {improvedLayout: false, randomSeed: 7},
    physics: {enabled: false},
    interaction: {
      hover: true, tooltipDelay: 150, navigationButtons: false, keyboard: false, selectConnectedEdges: false,
      multiselect: false, zoomView: true, dragView: true, dragNodes: true
    },
    edges: {smooth: {enabled: true, type: "cubicBezier", forceDirection: "horizontal", roundness: 0.62}, selectionWidth: 2.8},
    nodes: {chosen: true, shape: "box"}
  });
  document.getElementById("zoomIn").onclick = () => zoom(1.35);
  document.getElementById("zoomOut").onclick = () => zoom(1 / 1.35);
  function resizeNetwork() {
    if (container.clientWidth > 0 && container.clientHeight > 0) {
      network.setSize(container.clientWidth + "px", container.clientHeight + "px");
      network.redraw();
      network.fit({animation: false});
    }
  }
  window.addEventListener("resize", resizeNetwork);
  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(resizeNetwork).observe(container);
  }
  function setEdgeLabel(id, text) {
    if (edgesView.get(id)) edgesView.update({id: id, label: text || ""});
  }
  function edgeShortLabel(id) {
    const raw = rawEdgeById[id];
    return raw ? edgeStyle(raw).short : "";
  }
  network.on("hoverEdge", function(params) { setEdgeLabel(params.edge, edgeShortLabel(params.edge)); });
  network.on("blurEdge", function(params) {
    if (network.getSelectedEdges().indexOf(params.edge) === -1) setEdgeLabel(params.edge, "");
  });
  network.on("selectEdge", function(params) {
    (params.edges || []).forEach(function(id) { setEdgeLabel(id, edgeShortLabel(id)); });
  });
  network.on("deselectEdge", function(params) {
    (params.previousSelection.edges || []).forEach(function(id) { setEdgeLabel(id, ""); });
  });

  function checkedValues(selector, attr) {
    return new Set(Array.from(document.querySelectorAll(selector + " input:checked")).map(function(el) {
      return el.dataset[attr];
    }));
  }
  function selectedNodeTypes() { return checkedValues("#nodeFilters", "type"); }
  function selectedNodeStatuses() { return checkedValues("#statusFilters", "status"); }
  function selectedEdgeTypes() { return checkedValues("#edgeTypeFilters", "etype"); }
  function selectedEdgeCategories() { return checkedValues("#edgeCategoryFilters", "category"); }

  const expand = document.getElementById("expandDetails");
  expand.onclick = function() {
    const open = document.getElementById("layout").classList.toggle("expanded");
    expand.setAttribute("aria-expanded", String(open));
    expand.textContent = open ? "Reduce details" : "Expand details";
  };
  const inspect = document.getElementById("inspect");
  const detailBody = document.getElementById("detailBody");
  const prompt = detailBody.textContent;
  function resetSelection() {
    network.getSelectedEdges().forEach(id => setEdgeLabel(id, ""));
    network.unselectAll();
    inspect.value = "";
    detailBody.textContent = prompt;
    document.getElementById("details").scrollTop = 0;
  }
  inspect.addEventListener("change", function() {
    const value = inspect.value;
    resetSelection();
    if (!value) return;
    const id = value.slice(1);
    if (value.startsWith("n")) {
      network.selectNodes([id], false);
      showNode(id);
      if (container.clientWidth < 600) network.focus(id, {scale: 1.1});
    } else {
      network.selectEdges([id]);
      setEdgeLabel(id, edgeShortLabel(id));
      showEdge(id);
    }
  });

  function applyFilters() {
    const types = selectedNodeTypes();
    const statuses = selectedNodeStatuses();
    const edgeTypes = selectedEdgeTypes();
    const categories = selectedEdgeCategories();
    const visibleNodeIds = new Set(graph.nodes.filter(function(n) {
      const status = (n.collected && !n.placeholder) ? "collected" : "referenced";
      return types.has(n.type) && statuses.has(status);
    }).map(function(n) { return n.id; }));
    const visibleNodes = graph.nodes.filter(function(n) { return visibleNodeIds.has(n.id); });
    const visibleEdges = graph.edges.filter(function(e) {
      return edgeTypes.has(e.type) && categories.has(e.category) &&
        visibleNodeIds.has(e.source) && visibleNodeIds.has(e.target);
    });
    resetSelection();
    inspect.replaceChildren(new Option("Inspect a node or relationship…", ""));
    for (const n of visibleNodes) {
      inspect.add(new Option(nodeDisplayTitle(n), "n" + n.id));
    }
    for (const e of visibleEdges) {
      const label = shortNodeLabel(rawNodeById[e.source]) + " → " + shortNodeLabel(rawNodeById[e.target]);
      inspect.add(new Option(edgeDisplayTitle(e) + " · " + label, "e" + e.id));
    }
    nodesView.clear();
    edgesView.clear();
    nodesView.add(visibleNodes.map(buildNode));
    edgesView.add(visibleEdges.map(buildEdge));
    document.getElementById("stats").textContent =
      visibleNodes.length + " of " + graph.nodes.length + " nodes · " +
      visibleEdges.length + " of " + graph.edges.length + " edges visible";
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
    graph.nodes.forEach(function(n) {
      const haystack = [
        n.id, n.type, n.label, nodeDisplayTitle(n), JSON.stringify(n.properties || {}),
        (n.evidence_ids || []).join(" "), (n.source_urls || []).join(" ")
      ].join(" ").toLowerCase();
      if (nodesView.get(n.id) && haystack.indexOf(q) !== -1) matches.add(n.id);
    });
    const visibleMatches = Array.from(matches).filter(function(id) { return nodesView.get(id); });
    counter.textContent = visibleMatches.length + " matching visible node(s)" +
      (matches.size !== visibleMatches.length ? " (" + (matches.size - visibleMatches.length) + " hidden by filters)" : "");
    applyHighlight(new Set(visibleMatches));
  }

  function applyHighlight(matches) {
    nodesView.getIds().forEach(function(id) {
      const raw = rawNodeById[id];
      if (!raw) return;
      const palette = paletteFor(raw);
      const placeholder = !palette.collected;
      const isMatch = matches.has(id);
      nodesView.update({
        id: id,
        color: {
          background: palette.bg,
          border: isMatch ? "#b45309" : palette.border,
          highlight: {background: "#fef3c7", border: "#b45309"},
          hover: {background: palette.bg, border: "#b45309"}
        },
        borderWidth: isMatch ? 4 : (placeholder ? 1.6 : 2.4)
      });
    });
    const first = matches.values().next().value;
    if (first && matches.size === 1) {
      resetSelection();
      network.selectNodes([first], false);
      showNode(first);
    }
  }

  function showNode(id) {
    const n = rawNodeById[id];
    if (!n) return;
    inspect.value = "n" + id;
    document.getElementById("details").scrollTop = 0;
    const props = n.properties || {};
    const collected = !!n.collected && !n.placeholder;
    const evidenceCount = (n.evidence_ids || []).length;
    const badges = [
      typeBadge(n.type),
      statusBadge(n),
      '<span class="pill ' + (evidenceCount ? "ok" : "warn") + '">' +
        (evidenceCount ? ("evidence linked: " + evidenceCount) : "no evidence ID") + '</span>'
    ];
    let summary = "";
    const kvItems = [];
    kvItems.push(kv("Category", esc(TYPE_LABELS[n.type] || n.type)));
    kvItems.push(kv("Record status", collected ? "Collected record" : "Referenced only · placeholder"));
    kvItems.push(kv("Evidence", esc(evidenceCount ? (evidenceCount + " evidence ID(s) linked") :
      "No evidence ID linked")));
    if (n.type === "account") {
      if (props.username) kvItems.push(kv("Username", "@" + esc(props.username)));
      if (props.display_name) kvItems.push(kv("Display name", esc(props.display_name)));
      if (props.verified != null) kvItems.push(kv("Verified", props.verified ? "true" : "false"));
      kvItems.push(kv("Collected at", fmtTs(props.collected_at || props.retrieved_at)));
      if (props.provider) kvItems.push(kv("Provider", esc(props.provider)));
      if (props.account_id) kvItems.push(kv("Account ID", esc(props.account_id)));
      if (props.bio) summary += '<div class="detail-snippet" title="' + esc(props.bio) + '">' + shortenText(props.bio, 220) + '</div>';
    } else if (n.type === "post") {
      if (collected) {
        const actor = props.author_username ? "@" + esc(props.author_username) :
          (props.author_account_id ? "Account ID " + esc(props.author_account_id) : "Unknown");
        kvItems.push(kv("Timeline actor", actor));
      }
      kvItems.push(kv("Published at", fmtTs(props.published_at || props.created_at)));
      kvItems.push(kv("Collected at", fmtTs(props.collected_at || props.retrieved_at)));
      if (props.provider) kvItems.push(kv("Provider", esc(props.provider)));
      if (props.lang) kvItems.push(kv("Language", esc(props.lang)));
      if (props.text) summary += '<div class="detail-snippet" title="Full text appears below in Technical JSON">' + shortenText(props.text, 220) + '</div>';
    } else {
      kvItems.push(kv("Observed", n.observed ? "true" : "false"));
    }
    if (props.note) {
      summary += '<div class="note-box"><strong>Referenced only:</strong> ' + esc(props.note) + '</div>';
    }
    if (n.source_urls && n.source_urls.length) {
      kvItems.push(kv("Source URLs", compactLinkList(n.source_urls, 2)));
    }
    document.getElementById("detailBody").innerHTML =
      '<div class="detail-title">' + esc(nodeDisplayTitle(n)) + '</div>' +
      '<div class="detail-sub">' + esc(n.id) + '</div>' +
      '<div>' + badges.join("") + '</div>' +
      summary +
      '<div class="kv-grid">' + kvItems.join("") + '</div>' +
      '<div class="kv"><b>Evidence IDs</b><div class="v">' + evidenceList(n.evidence_ids) + '</div></div>' +
      technicalJson(n);
  }

  function showEdge(id) {
    const e = rawEdgeById[id];
    if (!e) return;
    inspect.value = "e" + id;
    document.getElementById("details").scrollTop = 0;
    const style = edgeStyle(e);
    const categoryClass = e.category === "verified_affiliation" ? "ok" :
      (e.category === "declared_affiliation" ? "warn" : "info");
    const derived = graph.metadata && graph.metadata.edge_verification === "derived_interpretation";
    const notes = (e.properties && Array.isArray(e.properties.attribution_notes)) ? e.properties.attribution_notes : [];
    const sourceNode = rawNodeById[e.source];
    const targetNode = rawNodeById[e.target];
    const sourceLabel = sourceNode ? shortNodeLabel(sourceNode) : e.source;
    const targetLabel = targetNode ? shortNodeLabel(targetNode) : e.target;
    const evidenceCount = (e.evidence_ids || []).length;
    const badges = [
      '<span class="pill ' + categoryClass + '">' + esc(CATEGORY_LABELS[e.category] || e.category) + '</span>',
      '<span class="pill">verification: ' + esc(e.verification_status) + '</span>',
      '<span class="pill ' + (evidenceCount ? "ok" : "warn") + '">' +
        (evidenceCount ? ("evidence linked: " + evidenceCount) : "no evidence ID") + '</span>'
    ];
    if (derived) badges.push('<span class="pill warn">derived interpretation · not analyst verification</span>');
    const notesHtml = notes.length
      ? '<div class="note-box"><strong>Attribution notes</strong><br/>' + notes.map(function(note) {
          return "• " + esc(note);
        }).join("<br/>") + '</div>'
      : "";
    const gridItems = [
      kv("Relationship", esc(style.description)),
      kv("Category", esc(CATEGORY_LABELS[e.category] || e.category)),
      kv("Source published at", fmtTs(e.source_published_at)),
      kv("Observed at", fmtTs(e.observed_at)),
      kv("Retrieved at", fmtTs(e.retrieved_at)),
      kv("Analyst verified at", e.analyst_verified_at ? fmtTs(e.analyst_verified_at) : "not verified")
    ];
    document.getElementById("detailBody").innerHTML =
      '<div class="detail-title">' + esc(edgeDisplayTitle(e)) + '</div>' +
      '<div class="detail-sub">' + esc(sourceLabel) + ' &rarr; ' + esc(targetLabel) + '</div>' +
      '<div>' + badges.join("") + '</div>' +
      notesHtml +
      '<div class="kv-grid">' + gridItems.join("") + '</div>' +
      '<div class="kv"><b>Edge endpoints (exact IDs)</b><div class="v">' +
        esc(e.source) + ' &rarr; ' + esc(e.target) + '</div></div>' +
      '<div class="kv"><b>Evidence IDs</b><div class="v">' + evidenceList(e.evidence_ids) + '</div></div>' +
      '<div class="kv"><b>Source URLs</b><div class="v">' + compactLinkList(e.source_urls, 2) + '</div></div>' +
      technicalJson(e);
  }

  network.on("click", function(params) {
    if (params.nodes && params.nodes.length) showNode(params.nodes[0]);
    else if (params.edges && params.edges.length) showEdge(params.edges[0]);
    else resetSelection();
  });

  document.querySelectorAll(
    "#nodeFilters input, #statusFilters input, #edgeTypeFilters input, #edgeCategoryFilters input"
  ).forEach(function(el) { el.addEventListener("change", applyFilters); });
  document.getElementById("search").addEventListener("input", applySearchHighlight);
  document.getElementById("fitBtn").addEventListener("click", function() {
    network.fit({animation: {duration: 350, easingFunction: "easeInOutQuad"}});
  });
  function downloadBlob(content, filename, type) {
    const blob = new Blob([content], {type: type});
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = filename; document.body.appendChild(a); a.click();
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
  applyFilters();
  resizeNetwork();
  if (!graph.nodes.length) {
    document.getElementById("layout").style.display = "none";
    const status = document.createElement("output");
    status.style.color = "#475569";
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
