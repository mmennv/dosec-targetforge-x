// Offline rendering checks with synthetic members only.
import { test, after } from "node:test";
import assert from "node:assert/strict";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

const vite = await createServer({
  configFile: false,
  server: { middlewareMode: true, hmr: false, ws: false, watch: null },
  optimizeDeps: { noDiscovery: true },
  oxc: { jsx: { runtime: "automatic" } },
});
after(() => vite.close());
const { Records, Review } = await vite.ssrLoadModule("/src/pages/Explorer.tsx");

for (const direction of ["followers","following","verified_followers"]) {
  test(direction + " separates review, inspection and export", () => {
    const receipt = "a".repeat(32);
    const access = {
      request: {receipt, request_export:false}, missing:[], required_fields:[],
      stage:"documents", inspect:false, export:false, scope:{target:"local",dataset:direction},
    };
    const section = {key:"data."+direction, sample_size:13, access};
    const payload = Array.from({length:13},(_,i) => ({
      username:"user"+i, displayname:"Test member "+i, rawDescription:"تجربة", created:"2026-01-02",
      location:"Sample location", id_str:"9007199254740993123",
    }));
    const render = component => renderToStaticMarkup(h(MemoryRouter,null,
      h(component,{section,menu:{memberships:{}},id:"inv_test",payload})));
    assert.match(render(Review), new RegExp("/review/"+direction+"/"+receipt));
    assert.match(render(Review),/Awaiting documents/);
    assert.equal(render(Records),"");
    access.inspect=true;
    access.stage="verified";
    const view=render(Records);
    for (const field of ["user0","Test member 0","9007199254740993123","تجربة","Sample location",
      "2026-01-02","Search all fields","aria-sort","Page 1 / 2","Open record 12",">JSON<"])
      assert.ok(view.includes(field),field);
    assert.doesNotMatch(view,/Open record 13|Copy record JSON|Download dataset JSON/);
    access.export=true;
    assert.match(render(Records),/Download dataset JSON/);
    assert.match(render(Records),/Copy record JSON/);
    section.key="raw."+direction;
    access.inspect=false;
    assert.equal(render(Records),"");
  });
}
