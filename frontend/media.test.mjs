// From frontend/ run node --test media.test.mjs. No browser, downloads or API.
import { test, after } from "node:test";
import assert from "node:assert/strict";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

const vite = await createServer({
  configFile: false,
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
  oxc: { jsx: { runtime: "automatic" } },
});
after(() => vite.close());
const { MediaGallery } = await vite.ssrLoadModule("/src/pages/MediaGallery.tsx");
const { EvidenceStatus } = await vite.ssrLoadModule("/src/components/EvidenceStatus.tsx");
const { MediaContext, GraphMedia, PostMedia, MediaDialog, EvidenceOrigin } = await vite.ssrLoadModule("/src/components/Media.tsx");
const { parseSource, exact } = await vite.ssrLoadModule("/src/api/json.ts");
const id = "9007199254740993123";
const photo = {
  media_id: id, key: "photo:" + id, stored: true, status: "unchecked", kind: "photo",
  preview: "https://pbs.twimg.com/media/test.jpg", posts: [{id:"123",stored:true}],
  metadata: [], evidence_ids: ["ev_test"], observations: [], playback: [],
};
function render(component, online = false, items = [photo]) {
  const gallery = {items, relationships:1, counts:{photo:1}, integrity:"VERIFIED"};
  return renderToStaticMarkup(h(MemoryRouter, null,
    h(MediaContext.Provider,{value:{id:"test",gallery, online, results:{}}},component)));
}

test("gallery defaults to metadata and preserves exact identifiers", () => {
  const offline = render(h(MediaGallery));
  assert.match(offline,/Offline/);
  assert.doesNotMatch(offline,/<img|<video/);
  assert.match(offline,/media-gallery\?download=true/);
  assert.match(offline,new RegExp(id));
  assert.equal(exact(parseSource(id)), id);
  const online = render(h(MediaGallery),true);
  assert.match(online,/<img /);
  assert.match(online,/no-referrer/);
  assert.match(online,/anonymous/);
  assert.doesNotMatch(render(h(MediaGallery),true,[{...photo,status:"restricted"}]),/<img/);
});

test("graph selection opens only the exact media ID and links to its evidence", () => {
  const selected = render(h(GraphMedia,{mediaId:id}));
  assert.match(selected,/<dialog/);
  assert.match(selected,/normalized.posts&amp;record=123/);
  assert.match(selected,/normalized.evidence&amp;record=ev_test/);
  assert.doesNotMatch(render(h(GraphMedia,{mediaId:"0"})),/ev_test/);
  assert.doesNotMatch(render(h(GraphMedia,{mediaId:id}),false,[photo,photo]),/ev_test/);
  assert.match(render(h(PostMedia,{postId:"123"})),/Details/);
  assert.equal(render(h(PostMedia,{postId:"124"})), "");
});

test("video and GIF sources require explicit enablement and never autoplay", () => {
  const gif = {...photo,kind:"animated_gif",playback:["https://video.twimg.com/tweet_video/test.mp4"]};
  const view = online => render(h(GraphMedia,{mediaId:id}),online,[gif]);
  assert.doesNotMatch(view(false),/<video/);
  assert.match(view(true),/<video .*preload="none"/);
  assert.doesNotMatch(view(true),/autoplay/i);
});

test("a media link carries the exact record and item, with independent status labels", () => {
  const row = {
    endpoint:"SearchTimeline",provider:"synthetic",http_status:200,
    verification_status:"UNVERIFIED",representation:"parsed_serialization",
    current_verification:{integrity:"VERIFIED",file_integrity:"VERIFIED",metadata_integrity:"VERIFIED",
      normalized_integrity:"NOT_CHECKED",provenance:"INCOMPLETE",stored_status:"UNVERIFIED",
      checked_at:"2026-01-02T03:04:05Z",retrieval:"REPORTED_2XX"},
  };
  const avatar = {...photo,kind:"avatar",key:"avatar:sample",media_id:null,posts:[],
    observations:[{path:"raw.search.test.avatar.image_url",evidence_id:"ev_test",relationship:"response_field",
      account_id:"99",username:"sample"}]};
  const gallery={items:[avatar],evidence:{ev_test:row},integrity:"VERIFIED"};
  function screen(component) {
    return renderToStaticMarkup(h(MemoryRouter,null,h(MediaContext.Provider,
      {value:{id:"local",gallery,online:false,results:{}}},component)));
  }
  const html=screen(h(MediaDialog,{item:avatar}));
  for (const text of ["Record integrity · VERIFIED","Stored status · UNVERIFIED","Local provenance · INCOMPLETE",
    "Recorded HTTP 200","Original HTTP bytes are unavailable","2026-01-02T03:04:05Z",
    "record=ev_test&amp;media=avatar%3Asample","raw.search.test.avatar.image_url","@sample","Account 99"]) {
    assert.ok(html.includes(text),text);
  }
  assert.doesNotMatch(html,/Evidence · VERIFIED/);
  const origin=screen(h(EvidenceOrigin,{mediaKey:avatar.key,eid:"ev_test"}));
  assert.match(origin,/media\?item=avatar%3Asample/);
  assert.match(origin,/raw.search.test.avatar.image_url/);
  assert.doesNotMatch(screen(h(EvidenceOrigin,{mediaKey:avatar.key,eid:"ev_other"})),/raw.search/);
  const evidence=screen(h(EvidenceStatus,{record:row}));
  assert.match(evidence,/Normalized records<\/dt><dd>NOT_CHECKED/);
  assert.match(evidence,/Stored status · UNVERIFIED/);
  assert.doesNotMatch(screen(h(EvidenceStatus,{record:{http_status:200}})),/VERIFIED/);
});
