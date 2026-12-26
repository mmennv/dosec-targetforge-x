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
const { MediaContext } = await vite.ssrLoadModule("/src/components/Media.tsx");
const { MemberAvatar, MemberSummary } = await vite.ssrLoadModule("/src/pages/MemberDetails.tsx");
const { Records, Review } = await vite.ssrLoadModule("/src/pages/Explorer.tsx");

for (const direction of ["followers","following","verified_followers"]) {
  test(direction + " separates review, inspection and export", () => {
    const receipt = "a".repeat(32);
    const access = {
      request: {receipt, request_export:false}, missing:[], required_fields:[],
      basis_requirement:"Local viewing basis for this sample",
      stage:"documents", inspect:false, export:false, scope:{target:"local",dataset:direction},
    };
    const section = {key:"data."+direction, sample_size:13, access};
    const payload = Array.from({length:13},(_,i) => ({
      username:"user"+i, displayname:"Test member "+i, rawDescription:"تجربة", created:"2026-01-02",
      protected:false, profileImageUrl:"https://pbs.twimg.com/profile_images/123/test.jpg",
      followersCount:0, friendsCount:44, statusesCount:17, mediaCount:5,
      location:"Sample location", id_str:"9007199254740993123",
    }));
    const render = component => renderToStaticMarkup(h(MemoryRouter,null,
      h(component,{section,menu:{memberships:{}},id:"inv_test",payload})));
    assert.match(render(Review), new RegExp("/review/"+direction+"/"+receipt));
    assert.match(render(Review),/Awaiting documents/);
    assert.equal(render(Records),"");
    assert.match(render(Review),/Document viewing rights/);
    assert.match(render(Review),/Local viewing basis for this sample/);
    assert.doesNotMatch(render(Review),/Load public previews|Test member|<img /);
    access.inspect=true;
    access.stage="verified";
    const view=render(Records);
    for (const field of ["user0","Test member 0","9007199254740993123","تجربة","Sample location",
      "2026-01-02","Search all fields","aria-sort","Page 1 / 2","Open record 12",">JSON<"])
      assert.ok(view.includes(field),field);
    assert.doesNotMatch(view,/Open record 13|Copy record JSON|Download dataset JSON|<img /);
    assert.match(view,/Offline · metadata only/);
    assert.match(view,/Member profile metrics/);
    assert.match(view,/Load public previews/);
    assert.match(view,/Followers<\/dt><dd>0<\/dd>/);
    assert.match(view,/Following<\/dt><dd>44<\/dd>/);
    access.export=true;
    assert.match(render(Records),/Download dataset JSON/);
    assert.match(render(Records),/Copy record JSON/);
    section.key="raw."+direction;
    access.inspect=false;
    assert.equal(render(Records),"");
  });
}

test("member previews require a separate opt-in even when gallery previews are enabled", () => {
  const row = {displayname:"Example", protected:false,profileImageUrl:"https://pbs.twimg.com/profile_images/123/test.jpg"};
  const render = (profile,src) => renderToStaticMarkup(h(MediaContext.Provider,
    {value:{online:true}}, h(MemberAvatar,{row:profile,src})));
  assert.doesNotMatch(render(row),/<img /);
  const image=render(row,row.profileImageUrl);
  assert.match(image,/no-referrer/);
  assert.match(image,/anonymous/);
  assert.match(image,/<img /);
  assert.doesNotMatch(render({...row,protected:true},row.profileImageUrl),/<img /);
  assert.doesNotMatch(render({...row,protected:undefined},row.profileImageUrl),/<img /);
  const missing = renderToStaticMarkup(h(MemberSummary,{row}));
  assert.match(missing,/Location unavailable/);
  assert.match(missing,/No biography recorded/);
  assert.doesNotMatch(missing,/Member profile metrics/);
});

test("membership coverage keeps parsed, normalized and reported counts separate", async () => {
  const { MembershipCoverage } = await vite.ssrLoadModule("/src/components/MembershipCoverage.tsx");
  const counts={normalized:7,parsed:2,appearances:8,reported_total:null,coverage:"partial"};
  const summary={datasets:{followers:counts},unique_accounts:7,observations:8,directed_edges:7,incoming:7,outgoing:0};
  const html=renderToStaticMarkup(h(MembershipCoverage,{summary}));
  for (const label of ["Unique members","8 raw appearances","Directed follows","Normalized members","Not reported","Partial"])
    assert.ok(html.includes(label),label);
  const section={key:"data.followers",sample_size:2,raw_membership_counts:counts,access:{
    stage:"documents",inspect:false,export:false,missing:[],required_fields:[],scope:{target:"local",dataset:"followers"}}};
  const restricted=renderToStaticMarkup(h(MemoryRouter,null,h(Review,{section,id:"inv_test"})));
  assert.match(restricted,/Normalized members<\/small><strong>7/);
  assert.match(restricted,/Original parsed rows · 2/);
  assert.match(restricted,/Restricted member records/);
  assert.doesNotMatch(restricted,/Open record|Load public previews|Download dataset JSON/);
});


test("names projection displays only two text columns and filters both locally", async () => {
  const {NameTable,filterNames,MemberNames} = await vite.ssrLoadModule("/src/pages/MemberNames.tsx");
  const rows = [{name:"مثال", username:"Example", rawDescription:"forbidden", id:"secret"},
    {name:"Another", username:null}];
  const html = renderToStaticMarkup(h(NameTable,{rows}));
  assert.deepEqual(html.match(/<th>[^<]+<\/th>/g), ["<th>Name</th>","<th>@Username</th>"]);
  assert.match(html,/مثال/);
  assert.match(html,/@Example/);
  assert.doesNotMatch(html,/secret|forbidden|<img|<a |<button|JSON|Download|Copy/);
  assert.deepEqual(filterNames(rows," @exAM "),[rows[0]]);
  assert.deepEqual(filterNames(rows,"مثال"),[rows[0]]);
  assert.deepEqual(filterNames(rows,"forbidden"),[]);
  for (const dataset of ["followers","following","verified_followers"]) {
    const section={key:"data."+dataset,raw_membership_counts:{normalized:2,coverage:"partial",protected:1,unknown_privacy:0,name_candidates:1},
      access:{scope:{dataset},inspect:false,inspect_names:false,missing:[]}};
    const locked = renderToStaticMarkup(h(MemoryRouter,null,h(MemberNames,{section,id:"test"})));
    assert.match(locked,/Names restricted/);
    const renderPilot = extra => renderToStaticMarkup(h(MemoryRouter,null,h(MemberNames,{
      id:"test",section:{...section,access:{...section.access,...extra}}})));
    const local = renderPilot({inspect_names:true,names_basis:"offline_pilot"});
    assert.match(local,/Checking local access/);
    assert.doesNotMatch(local,/Names restricted|Download|Copy|JSON|<img/);
    assert.match(renderPilot({inspect_names:true}),/Names restricted/);
    assert.match(renderPilot({inspect_names:false,names_basis:"offline_pilot"}),/Names restricted/);
    assert.match(locked,/Eligible for local viewing · 0/);
    assert.match(locked,/retained follow links/);
    assert.match(locked,/Restricted records<\/small><strong>2/);
    assert.match(locked,/Protected · 1 · Unknown privacy · 0/);
    assert.match(locked,/Records passing the local filter · 1/);
    assert.match(locked,/Indexed members<\/small><strong>2/);
    assert.match(locked,/Visible records<\/small><strong>0/);
    assert.doesNotMatch(locked,/<table|<img|<input|Download|Copy|JSON|Request export/);
  }
});

test("indexed details preserve ID strings, flags, reviewed provenance and sample-only export", () => {
  const access={inspect:true,inspect_indexed:true,export:true,scope:{dataset:"following"}};
  const section={key:"data.following",raw_membership_counts:{normalized:4},access};
  const payload=[{id:"9110000000000000099",id_str:"9110000000000000099",protected:false, verified:false,
    blue:true,displayname:"تجربة",username:"demo",url:"https://x.com/demo",profileImageUrl:null,
    provenance:{dataset:"following",source_pointer:"/raw/following/0"}}];
  const render=()=>renderToStaticMarkup(h(MemoryRouter,null,h(Records,{id:"test",section,payload,menu:{}})));
  const out=render();
  for(const text of ["9110000000000000099","Reviewed indexed profiles","1 visible","3 withheld",
    "Account fields and source references","https://x.com/demo","Download reviewed parsed sample","Verified</dt><dd>false"])
    assert.ok(out.includes(text),text);
  assert.doesNotMatch(out,/Copy record JSON|Original JSON|<img /);
  access.inspect=false;
  assert.equal(render(),"");
});
