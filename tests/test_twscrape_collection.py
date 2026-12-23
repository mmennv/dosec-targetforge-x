"""Offline only. Use temporary stores and a stub SDK, never the operator's pool."""
import json
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from targetforge_x.api.app import create_app
from targetforge_x.application import Application
from targetforge_x.models import CapabilityName
from targetforge_x.providers.twscrape_provider import ENV_ENABLE, ENV_APPROVAL
from tests.test_phase20_twscrape_provider import USER, TWEET, _approval


def lab(tmp_path, monkeypatch, raw, network=False, stop=None):
    monkeypatch.setenv("TARGETFORGE_OFFLINE","1")
    monkeypatch.setenv(ENV_ENABLE,"1")
    monkeypatch.delenv(ENV_APPROVAL, raising=False)
    monkeypatch.setenv("XFETCH_API_KEY","offline-only")
    monkeypatch.setenv("TARGETFORGE_MAX_REQUESTS","18")
    monkeypatch.setenv("TARGETFORGE_LIVE_COOLDOWN_SECONDS","0")
    app=Application.build(data_dir=tmp_path/"db",reports_dir=tmp_path/"reports")
    tw=app.router.get("twscrape")
    target=raw["profile"]["data"]["user"]["result"]
    handle=target.get("core",target.get("legacy"))["screen_name"]
    tw._approval=replace(_approval(tmp_path,(handle,),list(CapabilityName)),about=network,
        network=frozenset(("followers","following","verified_followers")) if network else frozenset(),
        network_target=handle,network_limit=10)
    calls=[]
    def reply(payload, status=200):
        return SimpleNamespace(content=json.dumps(payload,ensure_ascii=False).encode(),headers={},status_code=status)
    class Offline:
        def __init__(self,*args,**kw):
            assert args[0]==str(tmp_path/"pool.sqlite")
        async def user_by_login_raw(self,name):
            calls.append("profile")
            assert name==handle
            if stop=="auth":
                return reply({},401)
            return reply(raw["profile"])
        async def user_about_raw(self,name):
            calls.append("about")
            return reply(raw["about"])
        async def tweet_details_raw(self,uid):
            calls.append("reference")
            detail=raw.get("referenced_tweets",{}).get(str(uid))
            return reply(detail) if detail else None
        async def search_raw(self,q,limit,kv):
            assert kv["count"]==limit
            key={"@"+handle:"at_target","from:"+handle:"from_target","to:"+handle:"to_target"}[q]
            calls.append(key)
            yield reply(raw["search"][key]["pages"][0])
            pytest.fail("Unexpected second page")
        def pages(key):
            async def stream(self,uid,limit,kv):
                assert kv["count"]==limit
                assert uid==int(target["rest_id"]) and 1<=limit<=10
                calls.append(key)
                if key=="replies_authored" and stop=="limit":
                    yield reply({},429)
                else:
                    if stop=="cancel":
                        assert not tw.cancel("wrong")
                        assert tw.cancel("test-key")
                    yield reply(raw[key][0])
                pytest.fail("Unexpected second page")
            return stream
        user_tweets_raw=pages("tweets")
        user_tweets_and_replies_raw=pages("replies_authored")
        followers_raw=pages("followers")
        following_raw=pages("following")
        verified_followers_raw=pages("verified_followers")

    monkeypatch.setattr(tw,"_twscrape_module",lambda:SimpleNamespace(API=Offline))
    monkeypatch.setattr(app.router.get("xfetch-api-v1"),"collect_username",
                        lambda *a,**kw:pytest.fail("implicit paid collection"))
    client=TestClient(create_app(app))
    return app,client,calls,handle


def synthetic():
    profile={"data":{"user":{"result":USER}}}
    reply={**TWEET,"rest_id":"71","legacy":{"full_text":"رد","in_reply_to_user_id_str":"54","in_reply_to_status_id_str":"70"}}
    other={"__typename":"User","rest_id":"42","legacy":{"screen_name":"other"}}
    incoming={**reply,"rest_id":"72","core":{"user_results":{"result":other}},
        "legacy":{**reply["legacy"],"in_reply_to_user_id_str":USER["rest_id"],
                  "entities":{"user_mentions":[{"screen_name":USER["legacy"]["screen_name"],"id_str":USER["rest_id"]}]}}}
    return dict(profile=profile,tweets=[{"data":{"items":[TWEET]}}],
        replies_authored=[{"data":{"items":[TWEET,reply,incoming]}}],
        search={k:{"pages":[{"data":{"items":[incoming] if k!="from_target" else [reply]}}]}
                for k in ("at_target","to_target","from_target")})


def run(client,handle):
    result=client.post("/api/v1/investigations",json={"username":handle,"limit":10,"idempotency_key":"test-key"})
    assert result.status_code==201
    return result.json()


def check(app,outcome):
    iid=outcome["investigation"]["investigation_id"]
    report=app.report(iid)
    assert report["evidence_integrity"]["status"]=="VERIFIED",outcome["run"].get("error_message")
    assert all(check.valid for check in app.verify_evidence(iid))
    groups={d["dataset"]:d for d in report["collection"]["datasets"]}
    assert groups
    ids={p["post_id"] for p in report["posts"]}
    assert len(ids)==len(report["posts"])==groups["own_tweets"]["collected_count"]
    assert all(p["author_account_id"]==groups["profile"]["items"][0]["id"] for p in report["posts"])
    assert all(row["evidence_ids"] for group in groups.values() for row in group["items"])
    graph=app.network_bundles(iid)["sample_graph"]
    assert graph and all(e["evidence_ids"] for e in graph["edges"])
    return groups,graph


def test_saved_schema_through_api_offline(tmp_path,monkeypatch):
    file=Path.home()/"Documents/TargetForge-twscrape-test/results/black1hp_live.json"
    if not file.is_file():
        pytest.skip("Optional offline schema sample unavailable")
    raw=json.loads(file.read_bytes())["raw"]
    if re.search(r'"(?:auth_token|ct0|cookies?|password|authorization|api_key|access_token)"\s*:',json.dumps(raw),re.I):
        pytest.fail("Unsafe input")
    app,client,calls,handle=lab(tmp_path,monkeypatch,raw,True)
    plan=client.get("/api/v1/preflight",params={"username":handle,"limit":10}).json()
    assert plan["live_start_possible"] and plan["provider_id"]=="twscrape" and not calls
    assert plan["estimate"]["maximum_credits"]==0
    outcome=run(client,handle)
    groups,graph=check(app,outcome)
    assert len(calls)<=18
    assert groups["about"]["collected_count"]==1
    assert groups["referenced_tweets"]["collected_count"]>0
    assert groups["context_tweets"]["collected_count"]>0
    assert any(i["direction"]=="incoming" for i in groups["mentions"]["items"])
    expected=set()
    target=groups["profile"]["items"][0]["id"]
    for key in ("followers","following","verified_followers"):
        assert groups[key]["collected_count"]==10
        for item in groups[key]["items"]:
            src,dst=(target,item["id"]) if key=="following" else (item["id"],target)
            assert item["source_id"]==src and item["target_id"]==dst
            expected.add(("account:x:"+src,"account:x:"+dst))
    follows=[(e["source"],e["target"]) for e in graph["edges"] if e["type"]=="follows"]
    assert set(follows)==expected and len(follows)==len(expected)
    assert groups["own_tweets"]["collected_count"]==10
    assert groups["context_tweets"]["collected_count"]==5
    assert all(item["created_at"] for item in groups["own_tweets"]["items"])
    assert all(item["author_id"]!=target for item in groups["context_tweets"]["items"])
    assert all((item["author_id"]==target)==(item["direction"]=="authored") for item in groups["replies"]["items"])
    iid=outcome["investigation"]["investigation_id"]
    for path in ("profiles","posts","network","conversations","graph","report"):
        response=client.get(f"/api/v1/investigations/{iid}/{path}")
        assert response.status_code==200
    assert app.posts(iid)["datasets"] and app.profiles(iid)["about"]
    assert app.network_bundles(iid)["datasets"]
    print("Offline replay",len(calls),len(follows), {k:v["collected_count"] for k,v in groups.items()})


def test_distinct_observations_and_scope(tmp_path,monkeypatch):
    app,client,calls,handle=lab(tmp_path,monkeypatch,synthetic())
    outcome=run(client,handle)
    groups,graph=check(app,outcome)
    assert groups["own_tweets"]["collected_count"]==2
    assert len(groups["own_tweets"]["items"][0]["evidence_ids"])==2
    assert groups["media"]["collected_count"]==1
    assert {row["direction"] for row in groups["replies"]["items"]}=={"authored","received"}
    assert groups["followers"]["stop_reason"]=="review_required" and "followers" not in calls
    assert graph["metadata"]["edge_counts"]["replies_to"]==2
    assert client.post("/api/v1/investigations",json={"username":handle,"idempotency_key":"test-key"}).status_code==409


@pytest.mark.parametrize("stop,reason",[("limit","rate_limited"),("cancel","cancelled")])
def test_safe_partial(tmp_path,monkeypatch,stop,reason):
    app,client,calls,handle=lab(tmp_path,monkeypatch,synthetic(),stop=stop)
    outcome=run(client,handle)
    groups,_=check(app,outcome)
    assert outcome["run"]["error_code"]==reason
    assert groups["own_tweets"]["collected_count"]==1
    assert len(calls)==(3 if stop=="limit" else 2)


def test_auth_failure_and_explicit_budget(tmp_path,monkeypatch):
    app,client,calls,handle=lab(tmp_path,monkeypatch,synthetic(),stop="auth")
    assert run(client,handle)["run"]["error_code"]=="access_blocked"
    assert calls==["profile"]
    for amount in (None,1,11,15):
        res=client.post("/api/v1/investigations",json={"username":handle,"provider_id":"xfetch-api-v1","approved_credits":amount})
        assert res.status_code==409 and res.json()["detail"]["code"]=="credit_approval_required"


def test_missing_or_wrong_scope(tmp_path,monkeypatch):
    app,client,calls,handle=lab(tmp_path,monkeypatch,synthetic())
    assert not app.credit_preflight("another",provider_id="twscrape")["live_start_possible"]
    (tmp_path/"pool.sqlite").unlink()
    assert not app.credit_preflight(handle,provider_id="twscrape")["live_start_possible"]
    run(client,handle)
    assert not calls

def test_profile_identity_and_protected_handling(tmp_path,monkeypatch):
    raw=synthetic()
    app,client,calls,handle=lab(tmp_path,monkeypatch,raw)
    raw["profile"]["data"]["user"]["result"]={**USER,"legacy":{**USER["legacy"],"screen_name":"another"}}
    assert run(client,handle)["run"]["error_code"]=="malformed_response"
    assert calls==["profile"]
    raw["profile"]["data"]["user"]["result"]={**USER,"privacy":{"protected":True}}
    assert app.investigate(handle).run.error_code=="access_blocked"
    assert calls==["profile","profile"]


def test_offline_rate_and_duplicate_network_coverage(tmp_path,monkeypatch):
    raw=synthetic()
    member={"__typename":"User","rest_id":"44","legacy":{"screen_name":"member"}}
    entry={"entryId":"user-44","content":{"itemContent":{"user_results":{"result":member}}}}
    for k in ("followers","following","verified_followers"):
        raw[k]=[{"data":{"entries":[entry,entry]}}]
    raw["about"]=raw["profile"]
    app,client,calls,handle=lab(tmp_path,monkeypatch,raw,True)
    groups,graph=check(app,run(client,handle))
    edges=[e for e in graph["edges"] if e["type"]=="follows"]
    assert len(edges)==2
    assert sorted(len(e["evidence_ids"]) for e in edges)==[2,3]
    assert groups["verified_followers"]["collected_count"]==1


def test_profile_only_budget_and_credential_like_fields(tmp_path,monkeypatch):
    raw=synthetic()
    app,client,calls,handle=lab(tmp_path,monkeypatch,raw)
    tw=app.router.get("twscrape")
    result=tw.collect_username(handle,max_requests=1)
    assert result.error_code=="request_budget_exhausted" and calls==["profile"]
    raw["profile"]["data"]["auth_token"]="sentinel"
    refused=run(client,handle)
    assert refused["run"]["error_code"]=="malformed_response"
    assert refused["counts"]["evidence"]==0 and "sentinel" not in json.dumps(refused)


def test_scoped_network_review(tmp_path,monkeypatch):
    from targetforge_x.providers.twscrape_provider import load_approval_from_env
    approval=_approval(tmp_path,targets=("actor",))
    path=tmp_path/"review.json"
    review=dict(reference="test",targets=["actor"],expires_at=approval.expires_at.isoformat(),
                pool_path=str(approval.pool_path),capabilities=["profile"],
                network_review=dict(target="actor",directions=["followers"],max_items=4,
                    platform_permission=True,provider_permission=True,public_target_confirmed=True,
                    retention_permission=True))
    monkeypatch.setenv(ENV_APPROVAL,str(path))
    path.write_text(json.dumps(review))
    assert load_approval_from_env().network=={"followers"}
    for invalid in (dict(target="other"),dict(max_items=11),dict(platform_permission=False),
                    dict(retention_permission=False),dict(directions=["all"])):
        path.write_text(json.dumps({**review,"network_review":{**review["network_review"],**invalid}}))
        with pytest.raises(ValueError):
            load_approval_from_env()


def test_pinned_sdk_stops_at_empty_cursor(tmp_path,monkeypatch):
    # Use the installed SDK with its entire transport replaced before creating an API.
    import sys
    from targetforge_x.providers.twscrape_provider import TwscrapeProvider
    isolated=Path(__file__).resolve().parents[1]/".venv-twscrape"/"lib"/f"python{sys.version_info.major}.{sys.version_info.minor}"/"site-packages"
    if isolated.is_dir():
        monkeypatch.syspath_prepend(str(isolated))
    monkeypatch.setenv(ENV_ENABLE,"1")
    monkeypatch.setenv("TWS_TELEMETRY","0")
    sdk=pytest.importorskip("twscrape.api")
    calls=[]
    class NoNetwork:
        def __init__(self,pool,queue,*a,**kw):
            assert isinstance(pool,sdk.AccountsPool)
        async def __aenter__(self):
            return self
        async def __aexit__(self,*args):
            pass
        async def get(self,url,params):
            calls.append(json.loads(params["variables"]))
            assert len(calls)==1
            data={"data":{"entries":[{"entryId":"cursor-bottom","cursorType":"Bottom","value":"another"}]}}
            return SimpleNamespace(content=json.dumps(data).encode(),json=lambda:data,status_code=200,headers={})
    monkeypatch.setattr(sdk,"QueueClient",NoNetwork)
    monkeypatch.setattr(TwscrapeProvider,"_twscrape_module",lambda self:sys.modules["twscrape"])
    provider=TwscrapeProvider(_approval(tmp_path))
    sample=provider._fetch_page("user_tweets_raw",42,3,"https://x.com/actor")
    assert sample.http_status==200 and len(calls)==1 and calls[0]["count"]==3
