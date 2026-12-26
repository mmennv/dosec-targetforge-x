"""No real users, provider calls, or permission changes."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from targetforge_x.api.app import create_app
from targetforge_x.evidence.hashing import canonical_json_bytes, sha256_bytes
from targetforge_x.imports import raw_memberships as index
from targetforge_x.imports.twscrape_import import TwscrapeImportError
from targetforge_x.pilot_env import prepare_pilot_environment, PilotIsolationError
from tests.test_twscrape_import import build_artifact, do_import, make_app


EXTRA = "9100000000000000099"


def entry(uid, **attrs):
    user = {"__typename": "User", "rest_id": uid, **attrs}
    item = {"itemType": "TimelineUser", "user_results": {"result": user}}
    return {
        "entryId": "user-" + uid,
        "content": {"entryType": "TimelineTimelineItem", "itemContent": item},
    }


def page(entries):
    instructions = [{"type": "TimelineAddEntries", "entries": entries}]
    return {
        "data": {
            "user": {
                "result": {"timeline": {"timeline": {"instructions": instructions}}}
            }
        }
    }


@pytest.fixture
def lab(tmp_path, request):
    source = make_app(tmp_path / "source")
    env = prepare_pilot_environment(
        root=tmp_path / "pilot",
        source_db=source.settings.db_path,
        source_evidence_dir=source.settings.evidence_dir,
    )
    doc = build_artifact()
    if getattr(request, "param", "") == "pilot":
        raw = doc["raw"]["profile"]
        raw["data"]["user"]["result"]["privacy"] = {"protected": False}
        doc["provenance"]["profile"]["raw_payload_sha256"] = sha256_bytes(
            canonical_json_bytes(raw)
        )
    for key in index.OPERATIONS:
        first = doc["data"][key][0]["id_str"]
        pages = [
            page(
                [
                    entry(
                        first,
                        core={"screen_name": "example_user", "name": "مثال"},
                        profile_bio={"description": "never_visible"},
                        privacy={"protected": False},
                    ),
                    entry(
                        EXTRA,
                        core={"screen_name": "private_sentinel", "name": "خاص"},
                        profile_bio={"description": "restricted_bio"},
                        privacy={"protected": True},
                        avatar={
                            "image_url": "https://pbs.twimg.com/profile_images/1/restricted_avatar.jpg"
                        },
                    ),
                ]
            )
        ]
        if key == "followers":
            pages.append(
                page(
                    [
                        entry(EXTRA),
                        entry("bad"),
                        entry(doc["metadata"]["target_user_id"]),
                        {"content": {"entryType": "TimelineTimelineCursor"}},
                        entry("833", __typename="UserUnavailable"),
                    ]
                )
            )
        if getattr(request, "param", "") == "details":
            sample = doc["data"][key][0]
            sample["username"] = "example_user"
            sample["url"] = "https://x.com/example_user"
            more = entry(
                "9007199254740993199",
                id="opaque_never_copy",
                core={"screen_name": "raw_only", "name": "ثاني"},
                verification={"verified": False},
                is_blue_verified=True,
                avatar={
                    "image_url": "https://pbs.twimg.com/profile_images/12/public.jpg"
                },
                profile_bio={"description": "@private_sentinel"},
                pinned_items={"tweet_ids_str": ["9007199254740993198"]},
                privacy={"protected": False},
                tipjar_settings={"bitcoin_handle": "secret_payment"},
            )
            pages.append(
                page(
                    [
                        more,
                        more,
                        entry(
                            "198",
                            core={
                                "name": "www.example.org",
                                "screen_name": "link_only",
                            },
                            privacy={"protected": False},
                        ),
                        entry(
                            "199", core={"name": "unknown", "screen_name": "not_public"}
                        ),
                    ]
                )
            )
        doc["raw"][key] = pages
        doc["provenance"][key].update(
            raw_payload_sha256=sha256_bytes(canonical_json_bytes(pages)),
            pages_fetched=len(pages),
            http_statuses=[200] * len(pages),
        )
    app = env.open_application()
    iid = do_import(app, doc)["investigation_id"]
    return env, app, iid, doc


@pytest.mark.parametrize("lab", ["pilot"], indirect=True)
def test_private_pilot_names_are_limited_to_the_selected_snapshot(
    lab, monkeypatch, tmp_path
):
    from targetforge_x.imports import dataset_review as policy

    env, app, iid, doc = lab
    index.reconcile(env.root, iid, apply=True)
    api = create_app(app)
    client = TestClient(api, base_url="http://localhost", client=("127.0.0.1", 4000))
    base = f"/api/v1/investigations/{iid}/explorer"
    path = base + "/names/followers"

    def section(direction, **kwargs):
        return next(
            s
            for s in client.get(base, **kwargs).json()["sections"]
            if s["key"] == "data." + direction
        )

    for outside in ((tmp_path, iid), (env.data_dir, "inv_" + "0" * 24)):
        monkeypatch.setattr(policy, "LOCAL_PILOT_SCOPE", outside)
        assert client.get(path).status_code == 403
        assert not section("followers")["access"]["inspect_names"]

    monkeypatch.setattr(policy, "LOCAL_PILOT_SCOPE", (env.data_dir, iid))
    for direction in index.OPERATIONS:
        item = section(direction)
        access = item["access"]
        assert access["inspect_names"] and access["names_basis"] == "offline_pilot"
        assert not access["inspect"] and not access["export"]
        assert (
            access["request_id"]
            is access["decision_id"]
            is access["expires_at"]
            is None
        )
        with monkeypatch.context() as patch:
            patch.setattr(
                policy, "_verified_decision", lambda *_: pytest.fail("unneeded review")
            )
            response = client.get(base + "/names/" + direction)
        assert response.status_code == 200
        assert response.json() == [{"name": "مثال", "username": "example_user"}]
        assert "no-store" in response.headers["cache-control"]
        assert item["raw_membership_counts"]["name_candidates"] == len(response.json())
        for url in (
            "/raw." + direction,
            "/data." + direction,
            "/data." + direction + "?previews=1",
            "/data." + direction + "?download=true",
            "/names/" + direction + "?download=true",
        ):
            assert client.get(base + url).status_code == 403
    events = [
        json.loads(f.read_bytes())
        for f in (env.data_dir / "dataset-review").glob("*.json")
    ]
    assert len(events) == 3
    assert all(
        e["action"] == "inspect"
        and e["basis"] == "offline_pilot"
        and e["decision_id"] is e["request_id"] is None
        for e in events
    )
    assert "example_user" not in str(events)

    for headers in (
        {"Origin": "https://example.org"},
        {"X-Forwarded-For": "127.0.0.1"},
        {"Host": "external.invalid"},
        {"Sec-Fetch-Site": "cross-site"},
    ):
        assert client.get(path, headers=headers).status_code == 403
        assert not section("followers", headers=headers)["access"]["inspect_names"]
    remote = TestClient(api, base_url="http://localhost", client=("192.0.2.1", 4000))
    assert remote.get(path).status_code == 403
    with monkeypatch.context() as patch:
        patch.setenv("TARGETFORGE_OFFLINE", "0")
        assert client.get(path).status_code == 403
    scope = section("followers")["access"]["scope"]
    for value in (True, None):
        with monkeypatch.context() as patch:
            patch.setitem(
                doc["raw"]["profile"]["data"]["user"]["result"]["privacy"],
                "protected",
                value,
            )
            assert policy.names_access(env.data_dir, scope, source=doc) is None
    # Unrelated review state never grants access or vetoes the owner scope.
    with monkeypatch.context() as patch:
        file = tmp_path / "reviews.json"
        patch.setenv("TARGETFORGE_DATASET_REVIEWS", str(file))
        file.write_text(
            json.dumps([{**scope, "dataset": "following", "inspect_names": False}])
        )
        assert client.get(path).status_code == 200
        assert client.get(base + "/names/following").status_code == 403
        assert not section("following")["access"]["inspect_names"]
        flags = tmp_path / "flags.json"
        flags.write_text(json.dumps({scope["target"]: {"followers": False}}))
        patch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(flags))
        assert client.get(path).status_code == 403
    with app.repository.transaction() as conn:
        conn.execute("UPDATE restricted_member_observations SET profile_json='{}'")
    assert client.get(path).status_code == 409
    assert not section("followers")["access"]["inspect_names"]


def test_replay_preserves_duplicates_as_observations_only(lab):
    env, app, iid, doc = lab
    report = app.report(iid)
    assert index.reconcile(env.root, iid)["result"] == "preview"
    assert index.restricted_summary(app, iid) is None
    result = index.reconcile(env.root, iid, apply=True)
    assert result.pop("result") == "inserted"
    assert result["unique_accounts"] == 4 and result["observations"] == 7
    assert (
        result["directed_edges"] == 5
        and result["incoming"] == 3
        and result["outgoing"] == 2
    )
    assert result["datasets"]["followers"] == dict(
        parsed=1,
        normalized=2,
        appearances=3,
        coverage="partial",
        reported_total=10,
        protected=1,
        unknown_privacy=0,
        name_candidates=1,
    )
    assert result["datasets"]["verified_followers"]["reported_total"] is None
    assert do_import(app, doc)["idempotent_replay"]
    assert index.reconcile(env.root, iid, apply=True) == {
        "result": "unchanged",
        **result,
    }
    assert index.restricted_summary(app, iid) == result
    with app.repository.transaction() as conn:
        rows = conn.execute(
            "SELECT * FROM restricted_member_observations WHERE account_id=? AND dataset='followers' ORDER BY source_pointer",
            (EXTRA,),
        ).fetchall()
        assert len(rows) == 2
        first, second = [json.loads(r["profile_json"]) for r in rows]
        assert first["displayname"] == "خاص" and first["protected"] is True
        assert all(value is None for value in second.values())
        assert "/followers/1/" in rows[1]["source_pointer"]
        target = doc["metadata"]["target_user_id"]
        edges = set(
            map(
                tuple,
                conn.execute(
                    "SELECT follower_id,followed_id FROM restricted_member_edges"
                ),
            )
        )
        assert len(edges) == 5 and (EXTRA, target) in edges and (target, EXTRA) in edges
        assert conn.execute("pragma foreign_key_check").fetchall() == []
    assert report["evidence"] == app.report(iid)["evidence"]
    assert report["collection"]["datasets"] == app.report(iid)["collection"]["datasets"]


def test_aggregates_never_expose_members_or_enable_access(lab):
    env, app, iid, _ = lab
    index.reconcile(env.root, iid, apply=True)
    client = TestClient(create_app(app))
    base = "/api/v1/investigations/" + iid
    network = client.get(base + "/network").json()
    assert network["restricted_membership_summary"]["directed_edges"] == 5
    assert all(
        not d["items"] and d["status"] == "restricted" for d in network["datasets"]
    )
    menu = client.get(base + "/explorer").json()
    for d in index.OPERATIONS:
        section = next(s for s in menu["sections"] if s["key"] == "data." + d)
        assert section["status"] == "restricted" and section["sample_size"] == 1
        assert section["raw_membership_counts"]["normalized"] == 2
        for kind in ("data.", "raw."):
            for suffix in ("", "?download=true", "?previews=true"):
                assert (
                    client.get(base + "/explorer/" + kind + d + suffix).status_code
                    == 403
                )
    for path in (
        "/network",
        "/report",
        "/graph",
        "/media-gallery",
        "/explorer",
        "/explorer/raw",
        "/explorer/original",
        "/dataset-exports/full_investigation",
    ):
        response = client.get(base + path)
        assert response.status_code == 200
        for token in (EXTRA, "private_sentinel", "restricted_bio", "restricted_avatar"):
            assert token not in response.text


def test_atomic_rollback_and_pilot_guard(lab, monkeypatch):
    env, app, iid, _ = lab
    with pytest.raises(PilotIsolationError):
        index.reconcile(env.source_db.parent, iid, apply=True)
    monkeypatch.setenv("TARGETFORGE_OFFLINE", "0")
    with pytest.raises(TwscrapeImportError):
        index.reconcile(env.root, iid, apply=True)
    monkeypatch.setenv("TARGETFORGE_OFFLINE", "1")
    monkeypatch.setattr(
        index,
        "SCHEMA",
        (
            *index.SCHEMA,
            "CREATE TRIGGER stop_write BEFORE INSERT ON restricted_member_observations BEGIN SELECT RAISE(ABORT,'test'); END",
        ),
    )
    with pytest.raises(sqlite3.IntegrityError):
        index.reconcile(env.root, iid, apply=True)
    with app.repository.transaction() as conn:
        assert not conn.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'restricted_member_%'"
        ).fetchall()


def test_inconsistent_evidence_and_private_index_are_withheld(lab):
    env, app, iid, _ = lab
    index.reconcile(env.root, iid, apply=True)
    with app.repository.transaction() as conn:
        conn.execute("UPDATE restricted_member_observations SET profile_json='{}'")
    assert index.restricted_summary(app, iid) is None
    with pytest.raises(TwscrapeImportError):
        index.reconcile(env.root, iid, apply=True)
    record = next(
        r for r in app.repository.list_evidence(iid) if r.endpoint == "Followers"
    )
    (env.evidence_dir / record.stored_path).write_bytes(b"changed test evidence")
    with pytest.raises(PilotIsolationError):
        index.reconcile(env.root, iid, apply=True)


@pytest.mark.parametrize("direction", index.OPERATIONS)
@pytest.mark.parametrize(
    "explicit_denials,local_directory", [(True, False), (False, False), (False, True)]
)
def test_names_only_is_a_separate_local_permission(
    lab, tmp_path, monkeypatch, direction, explicit_denials, local_directory
):
    from datetime import timedelta
    from targetforge_x.imports import dataset_review as policy

    env, app, iid, _ = lab
    index.reconcile(env.root, iid, apply=True)
    backend = create_app(app)
    local = "http://127.0.0.1:5188"
    client = TestClient(backend, base_url=local, client=("127.0.0.1", 39500))
    base = f"/api/v1/investigations/{iid}/explorer"
    path = f"{base}/names/{direction}"
    assert client.get(path).status_code == 403
    req = client.post(base + "/review/" + direction).json()
    receipt = req["receipt"]
    if local_directory:
        root = tmp_path / "local-policy"
        folder = root / iid
        folder.mkdir(parents=True)
        scopes, decisions = folder / "directions.json", folder / "decisions.json"
        monkeypatch.setenv("TARGETFORGE_DATASET_REVIEWS", str(root))
    else:
        scopes, decisions = tmp_path / "scope.json", tmp_path / "decision.json"
        monkeypatch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(scopes))
        monkeypatch.setenv("TARGETFORGE_DATASET_REVIEWS", str(decisions))
    scopes.write_text(json.dumps({req["target"]: {direction: True}}))
    now = policy.now()
    grant = {k: req[k] for k in (*policy.SCOPE, "receipt")}
    grant.update(
        reviewer="Test only",
        document_ref="SYNTHETIC ONLY",
        approved_at=now.isoformat(),
        expires_at=(now + timedelta(minutes=2)).isoformat(),
        inspect_names=True,
    )
    if explicit_denials:
        grant.update(inspect=False, export=False)
    packet = client.get(f"{base}/review/{direction}/{receipt}").json()
    assert set(packet["names_only_decision_fields"]) == set(grant) - {
        "inspect",
        "export",
    }
    assert "example_user" not in json.dumps(packet)
    for change in (
        {"inspect": True},
        {"export": True},
        {"inspect": None},
        {"export": 0},
        {"export": "false"},
        {"document_ref": ""},
        {"inspect_names": False},
        {"inspect_names": "true"},
        {"source_sha256": "0" * 64},
    ):
        decisions.write_text(json.dumps([{**grant, **change}]))
        with pytest.raises(ValueError):
            policy.confirm_document(
                app.settings.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
            )
    decisions.write_text(json.dumps([grant]))
    assert client.get(path).status_code == 403
    policy.confirm_document(
        app.settings.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
    )
    meta = next(
        s
        for s in client.get(base).json()["sections"]
        if s["key"] == "data." + direction
    )
    assert meta["status"] == "restricted" and not meta["access"]["inspect"]
    assert meta["access"]["inspect_names"] and not meta["access"]["export"]
    # A later export request is pending, not the basis for an inspection.
    later = client.post(base + "/review/" + direction + "?request_export=true").json()
    assert later["receipt"] != receipt
    access = policy.names_access(app.settings.data_dir, meta["access"]["scope"])
    assert access == {
        "scope": meta["access"]["scope"],
        "inspect_names": True,
        "request_id": receipt,
        "decision_id": meta["access"]["decision_id"],
    }
    # The names endpoint checks the signed-off receipt directly, without
    # consulting unrelated pending requests or building export guidance.
    with monkeypatch.context() as patch:
        patch.setattr(policy, "latest_request", lambda *_: pytest.fail("catalog scan"))
        assert client.get(path).status_code == 200
    # Pending export requests are status information, never a names prerequisite.
    with monkeypatch.context() as patch:

        def unavailable(*_):
            raise OSError("Cannot list pending requests")

        patch.setattr(policy, "latest_request", unavailable)
        listing = client.get(base)
        active = next(
            s["access"]
            for s in listing.json()["sections"]
            if s["key"] == "data." + direction
        )
        assert active["inspect_names"] and active["request_id"] == receipt
        assert not active["inspect"] and not active["export"]
        assert not any(m.startswith("Request local review") for m in active["missing"])
        assert client.get(path).status_code == 200
    if local_directory:
        # Scope removal blocks access even when the decision remains valid.
        scopes.rename(folder / "removed.json")
        assert client.get(path).status_code == 403
        (folder / "removed.json").rename(scopes)
        assert client.get(path).status_code == 200
        with monkeypatch.context() as patch:
            additional = tmp_path / "global.json"
            additional.write_text(json.dumps({req["target"]: {direction: False}}))
            patch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(additional))
            assert client.get(path).status_code == 403
            patch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(scopes))
            assert client.get(path).status_code == 200
            # The same review in another configuration requires fresh confirmation.
            patch.setenv("TARGETFORGE_DATASET_REVIEWS", str(decisions))
            assert client.get(path).status_code == 403
        # A full decision cannot be verified through the names-only directory.
        full = dict(grant, inspect_names=False, inspect=True, export=False)
        decisions.write_text(json.dumps([full]))
        with pytest.raises(ValueError, match="names only"):
            policy.confirm_document(
                app.settings.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
            )
        decisions.write_text(json.dumps([grant]))
    else:
        with monkeypatch.context() as patch:
            patch.delenv("TARGETFORGE_NETWORK_AUTHORIZATION")
            assert policy.names_access(app.settings.data_dir, access["scope"]) is None
            assert client.get(path).status_code == 403
    with monkeypatch.context() as patch:
        patch.delenv("TARGETFORGE_DATASET_REVIEWS")
        assert client.get(path).status_code == 403
    result = client.get(
        path, headers={"origin": local, "sec-fetch-site": "same-origin"}
    )
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert result.json() == [{"name": "مثال", "username": "example_user"}]
    counts = meta["raw_membership_counts"]
    assert counts["name_candidates"] == counts["protected"] == 1
    assert counts["normalized"] == 2 and not counts["unknown_privacy"]
    audit = [
        json.loads(f.read_text())
        for f in (env.data_dir / "dataset-review").glob("*.json")
    ]
    assert any(
        e.get("section") == "names." + direction and e["request_id"] == receipt
        for e in audit
    )
    assert "private_sentinel" not in json.dumps(audit)
    assert "example_user" not in json.dumps(audit)
    proof = next(e for e in audit if e["action"] == "operator_verified")
    assert proof["inspect_names"] is True
    assert proof["inspect"] is proof["export"] is False
    # Even equivalent denials cannot replace the exact document the operator saw.
    changed = dict(grant)
    if explicit_denials:
        del changed["export"]
    else:
        changed["export"] = False
    decisions.write_text(json.dumps([changed]))
    assert client.get(path).status_code == 403
    decisions.write_text(json.dumps([grant]))
    assert client.get(path).status_code == 200
    for suffix in ("?download=true", "?previews=true", "?q=x"):
        assert client.get(path + suffix).status_code == 403
    for name in index.OPERATIONS:
        if name != direction:
            assert client.get(base + "/names/" + name).status_code == 403
        for key in ("data.", "raw."):
            for suffix in ("", "?download=true", "?previews=true"):
                assert client.get(base + "/" + key + name + suffix).status_code == 403
    for headers in (
        {"Host": "other.invalid"},
        {"Origin": "https://other.invalid"},
        {"Sec-Fetch-Site": "cross-site"},
        {"X-Forwarded-For": "127.0.0.1"},
    ):
        assert client.get(path, headers=headers).status_code == 403
    # Losing the scope while the verified index is being read prevents release.
    original = index.reviewed_names

    def revoke_during_read(*args):
        rows = original(*args)
        scopes.write_text("{}")
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(index, "reviewed_names", revoke_during_read)
        revoked = client.get(path)
        assert revoked.status_code == 403 and "example_user" not in revoked.text
    scopes.write_text(json.dumps({req["target"]: {direction: True}}))
    remote = TestClient(backend, base_url=local, client=("192.0.2.5", 1234))
    assert remote.get(path).status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(policy, "now", lambda: now + timedelta(minutes=3))
        assert client.get(path).status_code == 403
    scopes.write_text("{}")
    assert client.get(path).status_code == 403
    scopes.write_text(json.dumps({req["target"]: {direction: True}}))
    if local_directory:
        # A single indexed decision suffices, without a pin or second review.
        indexed = dict(grant, inspect=True, inspect_indexed=True)
        del indexed["inspect_names"]

        def verify_local():
            policy.confirm_document(
                env.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
            )

        for invalid in (dict(indexed, inspect_names=False), dict(indexed, export=True)):
            decisions.write_text(json.dumps([invalid]))
            with pytest.raises(ValueError):
                verify_local()
            assert client.get(path).status_code == 403
        for valid in (indexed, dict(indexed, export=False)):
            decisions.write_text(json.dumps([valid]))
            assert client.get(path).status_code == 403
            verify_local()
            permitted = next(
                s["access"]
                for s in client.get(base).json()["sections"]
                if s["key"] == "data." + direction
            )
            assert permitted["inspect_names"] and not permitted["inspect_indexed"]
            assert not permitted["inspect"] and not permitted["export"]
            assert client.get(path).json() == result.json()
            for suffix in (
                "/data." + direction,
                "/raw." + direction,
                "/data." + direction + "?download=1",
            ):
                assert client.get(base + suffix).status_code == 403
    with app.repository.transaction() as conn:
        conn.execute("UPDATE restricted_member_observations SET profile_json='{}'")
    assert client.get(path).status_code == 409
    assert not next(
        s["access"]["inspect_names"]
        for s in client.get(base).json()["sections"]
        if s["key"] == "data." + direction
    )


@pytest.mark.parametrize("direction", index.OPERATIONS)
@pytest.mark.parametrize("include_import_scope", [False, True])
def test_pinned_local_names_basis_without_review_artifacts(
    lab, tmp_path, monkeypatch, direction, include_import_scope
):
    from datetime import timedelta
    from targetforge_x.imports import dataset_review as policy

    env, app, iid, _ = lab
    index.reconcile(env.root, iid, apply=True)
    api = create_app(app)
    client = TestClient(api, base_url="http://localhost", client=("127.0.0.1", 1000))
    base = f"/api/v1/investigations/{iid}/explorer"
    path = f"{base}/names/{direction}"

    def access():
        return next(
            s["access"]
            for s in client.get(base).json()["sections"]
            if s["key"] == "data." + direction
        )

    scope = access()["scope"]
    operator = tmp_path / "operator.json"
    document = tmp_path / "test-only.json"
    monkeypatch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(operator))
    now = policy.now()
    basis = dict(
        scope,
        issuer="Test only",
        document_ref="Synthetic unit test",
        purpose="local_research",
        coverage="indexed_membership",
        inspect_names=True,
        approved_at=now.isoformat(),
        expires_at=(now + timedelta(minutes=1)).isoformat(),
    )

    def configure(record, **flags):
        document.write_bytes(json.dumps(record).encode())
        ref = {"path": str(document), "sha256": sha256_bytes(document.read_bytes())}
        entry = {"local_names": {direction: ref}}
        if include_import_scope:
            entry[direction] = True
        entry.update(flags)
        operator.write_text(json.dumps({scope["target"]: entry}))
        return ref["sha256"]

    operator.write_text(json.dumps({scope["target"]: {direction: True}}))
    assert client.get(path).status_code == 403
    for denial in (False, None, 0, 1, "true"):
        configure(basis, **{direction: denial})
        assert client.get(path).status_code == 403
    other = next(k for k in index.OPERATIONS if k != direction)
    for change in (
        {"source_sha256": "0" * 64},
        {"investigation_id": "inv_other"},
        {"target": "other"},
        {"dataset": other},
        {"inspect_names": 1},
        {"issuer": ""},
        {"document_ref": ""},
        {"coverage": "parsed"},
        {"purpose": "collection"},
        {"export": True},
        {"inspect": True},
        {"expires_at": now.isoformat()},
        {"approved_at": "2020-01-01"},
        {"approved_at": (now + timedelta(seconds=15)).isoformat()},
    ):
        configure({**basis, **change})
        assert client.get(path).status_code == 403
    digest = configure(basis)
    document.write_bytes(document.read_bytes() + b" ")
    assert client.get(path).status_code == 403
    configure(basis)
    with monkeypatch.context() as patch:
        patch.setenv("TARGETFORGE_DATASET_REVIEWS", str(tmp_path / "missing"))
        assert client.get(path).status_code == 403
    from targetforge_x.imports.network_permissions import (
        load_network_authorization,
        network_authorized,
    )

    # The operator's names-only reference must not authorize a network import.
    assert (
        network_authorized(
            load_network_authorization(operator), scope["target"], direction
        )
        is include_import_scope
    )
    meta = access()
    assert meta["inspect_names"] and not meta["inspect"] and not meta["export"]
    assert meta["request_id"] is None and meta["decision_id"] == digest
    assert "Synthetic unit test" not in json.dumps(meta)
    result = client.get(path)
    assert result.status_code == 200
    assert result.json() == [{"name": "مثال", "username": "example_user"}]
    for suffix in (
        "/names/" + other,
        "/names/" + direction + "?download=true",
        "/data." + direction,
        "/raw." + direction,
        "/data." + direction + "?download=true",
    ):
        assert client.get(base + suffix).status_code == 403
    remote = TestClient(api, base_url="http://localhost", client=("192.0.2.1", 1000))
    assert remote.get(path).status_code == 403
    for requester, headers in (
        (remote, {}),
        (client, {"origin": "https://example.org"}),
        (client, {"x-forwarded-for": "127.0.0.1"}),
    ):
        menu = requester.get(base, headers=headers).json()
        assert not next(
            s["access"]["inspect_names"]
            for s in menu["sections"]
            if s["key"] == "data." + direction
        )
        assert requester.get(path, headers=headers).status_code == 403
    events = [
        json.loads(p.read_bytes())
        for p in (env.data_dir / "dataset-review").glob("*.json")
    ]
    assert [e["action"] for e in events] == ["inspect"]
    assert events[0]["basis"] == "pinned_local_names"
    assert events[0]["decision_id"] == digest and events[0]["request_id"] is None
    assert "example_user" not in json.dumps(events)
    with monkeypatch.context() as patch:
        patch.setattr(policy, "now", lambda: now + timedelta(minutes=1))
        assert not access()["inspect_names"]
        assert client.get(path).status_code == 403
    original = index.reviewed_names

    def revoke(*args):
        rows = original(*args)
        operator.write_text(json.dumps({scope["target"]: {direction: True}}))
        return rows

    monkeypatch.setattr(index, "reviewed_names", revoke)
    assert client.get(path).status_code == 403
    assert not access()["inspect_names"]


def test_names_filter_fails_closed_across_lists_and_duplicate_appearances():
    def observation(
        uid, page, flag, direction="followers", name="Test", username="test"
    ):
        profile = {"displayname": name, "username": username, "protected": flag}
        return (
            "inv",
            direction,
            uid,
            "target",
            f"/raw/{direction}/{page}",
            json.dumps(profile),
        )

    observations = [
        observation("1", 0, False),
        observation("1", 0, True, "following"),
        observation("2", 0, None),
        observation("2", 1, False),
        observation("3", 0, 0),
        observation("4", 0, False, name="mail@example.org"),
        observation("5", 0, False, name="+20 (123) 456-789"),
        observation("6", 0, False, username="a@example.com"),
        observation("7", 0, False, name=""),
        observation("8", 10, False, name="Later"),
        observation("8", 2, False, name="First"),
        observation("9", 0, False, name="٠١٢٣٤٥٦٧٨٩"),
    ]
    counts, withheld = index._name_subset(observations)
    assert withheld == []
    assert counts["followers"] == dict(
        protected=1, unknown_privacy=2, name_candidates=1
    )
    assert counts["following"]["protected"] == 1
    _, rows = index._name_subset(observations, reviewed_direction="followers")
    assert rows == [{"name": "First", "username": "test"}]
    conflict = {"data": {"following": [{"id": 8, "id_str": "8", "protected": True}]}}
    _, denied = index._parsed(conflict)
    counts, filtered = index._name_subset(
        observations, reviewed_direction="followers", denied=denied
    )
    assert not filtered and counts["followers"]["name_candidates"] == 0
    assert not index._name_subset(observations, reviewed_direction="following")[1]


@pytest.mark.parametrize("lab", ["details"], indirect=True)
@pytest.mark.parametrize("direction", index.OPERATIONS)
@pytest.mark.parametrize("allow_export", [False, True])
def test_reviewed_profile_fields_are_local_filtered_and_scoped(
    lab, direction, tmp_path, monkeypatch, allow_export
):
    from datetime import timedelta
    from targetforge_x.imports import dataset_review as policy

    env, app, iid, doc = lab
    index.reconcile(env.root, iid, apply=True)
    client = TestClient(
        create_app(app), base_url="http://localhost", client=("127.0.0.1", 1000)
    )
    base = f"/api/v1/investigations/{iid}/explorer"
    path = base + "/data." + direction
    names_path = base + "/names/" + direction
    req = client.post(
        base + "/review/" + direction, params={"request_export": allow_export}
    ).json()
    receipt = req["receipt"]
    scopes, decisions = tmp_path / "scopes.json", tmp_path / "decisions.json"
    scopes.write_text(json.dumps({req["target"]: {direction: True}}))
    monkeypatch.setenv("TARGETFORGE_NETWORK_AUTHORIZATION", str(scopes))
    monkeypatch.setenv("TARGETFORGE_DATASET_REVIEWS", str(decisions))
    now = policy.now()
    grant = {k: req[k] for k in (*policy.SCOPE, "receipt")}
    grant.update(
        reviewer="Test",
        document_ref="SYNTHETIC TEST",
        inspect=True,
        export=allow_export,
        approved_at=now.isoformat(),
        expires_at=(now + timedelta(minutes=3)).isoformat(),
    )

    def confirm():
        policy.confirm_document(
            app.settings.data_dir, receipt, prompt=lambda _: "VERIFY " + receipt
        )

    for invalid in (
        dict(grant, inspect_indexed=1),
        dict(
            grant, inspect=False, export=False, inspect_names=True, inspect_indexed=True
        ),
    ):
        decisions.write_text(json.dumps([invalid]))
        with pytest.raises(ValueError):
            confirm()
    decisions.write_text(json.dumps([grant]))
    confirm()
    sample = client.get(path).json()
    assert len(sample) == 1 and sample[0]["username"] == "example_user"
    assert client.get(names_path).status_code == 403  # Parsed sample only.
    indexed = dict(grant, inspect_indexed=True)
    # A documented indexed scope without an export decision covers just the
    # existing local names projection. No implicit profiles or downloads.
    read_only = {k: v for k, v in indexed.items() if k != "export"}
    for invalid in (
        dict(read_only, inspect_names=False),
        dict(read_only, export=None),
        dict(read_only, export=0),
        dict(read_only, export="false"),
        dict(read_only, inspect_indexed=False),
        dict(read_only, document_ref=""),
    ):
        decisions.write_text(json.dumps([invalid]))
        with pytest.raises(ValueError):
            confirm()
        assert client.get(names_path).status_code == 403
    decisions.write_text(json.dumps([read_only]))
    assert client.get(names_path).status_code == 403
    confirm()
    narrow = client.get(names_path)
    assert narrow.status_code == 200
    section = next(
        s
        for s in client.get(base).json()["sections"]
        if s["key"] == "data." + direction
    )
    # MemberNames rejects the entire response if the count disagrees.
    assert (
        section["raw_membership_counts"]["name_candidates"] == len(narrow.json()) == 2
    )
    access = section["access"]
    assert access["inspect_names"] and not access["inspect_indexed"]
    assert not access["inspect"] and not access["export"]
    for endpoint in (
        path,
        path + "?download=true",
        path + "?previews=true",
        base + "/raw." + direction,
        names_path + "?download=true",
    ):
        assert client.get(endpoint).status_code == 403
    decisions.write_text(json.dumps([dict(indexed, inspect_names=False)]))
    confirm()
    assert client.get(path).status_code == 200
    assert client.get(names_path).status_code == 403  # Explicit denial wins.
    decisions.write_text(json.dumps([indexed]))
    assert client.get(path).status_code == 403
    assert client.get(names_path).status_code == 403  # Changed fingerprint.
    confirm()
    result = client.get(path)
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert result.headers["X-Review-Decision"] == policy.fingerprint(
        dict(grant, inspect_indexed=True)
    )
    first, more = result.json()
    assert first["id"] == first["id_str"] == doc["data"][direction][0]["id_str"]
    assert (
        first["url"] == "https://x.com/example_user" and first["displayname"] == "مثال"
    )
    assert first["verified"] is None and first["protected"] is False
    assert more["id"] == more["id_str"] == "9007199254740993199"
    assert more["pinnedIds"] == ["9007199254740993198"]
    assert more["url"] is None and more["rawDescription"] is None
    assert more["verified"] is False and more["blue"] is True
    proof = more["provenance"]
    assert proof["dataset"] == direction and proof["parsed_pointer"] is None
    assert proof["source_pointer"].startswith("/raw/" + direction + "/")
    from datetime import datetime

    assert datetime.fromisoformat(proof["collected_at"]) == datetime.fromisoformat(
        doc["metadata"]["collected_at_utc"]
    )
    assert app.repository.get_evidence(iid, proof["source_evidence_id"])
    assert app.repository.get_evidence(iid, proof["section_evidence_id"])
    previews = client.get(path + "?previews=true")
    assert previews.json()["avatars"] == [
        None,
        "https://pbs.twimg.com/profile_images/12/public.jpg",
    ]
    raw = client.get(base + "/raw." + direction)
    assert raw.json()["member_payloads"] == "withheld"
    download = client.get(path + "?download=1")
    if allow_export:
        assert download.json() == sample
    else:
        assert download.status_code == 403
    for response in (
        result,
        previews,
        raw,
        download,
        client.get(base + "/raw." + direction + "?download=1"),
    ):
        assert not any(
            secret in response.text
            for secret in (
                "secret_payment",
                "private_sentinel",
                EXTRA,
                "restricted_avatar",
                "not_public",
                "opaque_never_copy",
            )
        )
    names = client.get(names_path)
    assert names.status_code == 200
    assert (
        narrow.json()
        == names.json()
        == [
            {"name": row["displayname"], "username": row["username"]}
            for row in result.json()
        ]
    )
    meta = next(
        s["access"]
        for s in client.get(base).json()["sections"]
        if s["key"] == "data." + direction
    )
    assert meta["inspect_names"] and meta["inspect_indexed"]
    assert meta["export"] is allow_export
    assert not any("Full inspection is restricted" in m for m in meta["missing"])
    assert client.get(names_path + "?download=true").status_code == 403
    assert (
        client.get(names_path, headers={"origin": "https://example.org"}).status_code
        == 403
    )
    assert client.get(path, headers={"x-forwarded-for": "127.0.0.1"}).status_code == 403
    assert (
        client.get(path, headers={"origin": "https://example.org"}).status_code == 403
    )
    assert (
        client.get(
            base + "/data." + next(k for k in index.OPERATIONS if k != direction)
        ).status_code
        == 403
    )
    with app.repository.transaction() as conn:
        conn.execute("UPDATE restricted_member_observations SET profile_json='{}'")
    for suffix in ("", "?previews=true", "?download=1"):
        expected = 403 if suffix == "?download=1" and not allow_export else 409
        assert client.get(path + suffix).status_code == expected
    assert client.get(names_path).status_code == 409
    monkeypatch.setattr(policy, "now", lambda: now + timedelta(minutes=3))
    assert client.get(path).status_code == 403
    assert client.get(names_path).status_code == 403


def test_profile_aliases_and_unsafe_fields():
    from targetforge_x.imports.member_fields import _fields

    item = dict(
        screen_name="alias",
        display_name="Name",
        protected=False,
        verified=1,
        favoritesCount=0,
        profile_image_url_https="https://pbs.twimg.com/profile_images/1/a.jpg?token=hidden",
        url="https://x.com/other",
        location={"hidden": "value"},
        bio="user@example.org",
    )
    profile = _fields("123", item, item, {})
    assert profile["username"] == "alias" and profile["displayname"] == "Name"
    assert profile["favouritesCount"] == 0 and profile["verified"] is None
    assert all(
        profile[k] is None
        for k in ("url", "location", "rawDescription", "profileImageUrl")
    )
    assert _fields("123", dict(item, protected=None), item, {}) is None
