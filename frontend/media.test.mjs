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
const { MediaContext, GraphMedia, PostMedia } = await vite.ssrLoadModule("/src/components/Media.tsx");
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
