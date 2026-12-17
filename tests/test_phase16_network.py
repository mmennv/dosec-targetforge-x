"""Offline network regression tests. No historical follow edges or live requests."""
import sqlite3
from datetime import timedelta

import pytest

from targetforge_x.models import Investigation
from targetforge_x.network.analytics import analyze, build_follow_graph, compare
from targetforge_x.network.evidence import capture, digest, verify
from targetforge_x.network.models import Member, NetworkBudget, SyntheticPage
from targetforge_x.network.storage import NetworkStore
from targetforge_x.network.synthetic import demo_snapshot
from targetforge_x.storage import Repository
from tests.test_phase13_dashboard_api import HIST_ID, _dashboard, _historical_env, _page_radio

SECOND = "inv_1547970b0c29"
LAB = "synthetic_lab"


def recapture(bundle, **changes):
    """Replace one synthetic raw response, never the stored investigation."""
    rows = [p.raw for p in bundle.pages]
    index = changes.pop("position", 0)
    page = SyntheticPage.model_validate_json(rows[index])
    rows[index] = page.model_copy(update=changes).model_dump_json().encode()
    return capture(bundle.snapshot, rows)


@pytest.fixture
def lab(tmp_path):
    repo = Repository(tmp_path / "lab.sqlite3")
    repo.create_investigation(Investigation(investigation_id=LAB, target_username="demo_A"))
    store = NetworkStore(repo)
    store.save(demo_snapshot(1))
    return store


def test_directed_projection_deduplicates_with_all_page_evidence(lab):
    bundle = lab.load(LAB, "demo-1")
    assert bundle == demo_snapshot(1)
    graph = build_follow_graph(bundle)
    assert len(bundle.observations) == 11
    assert len(graph["nodes"]) == 6 and len(graph["edges"]) == 8
    ids = {p.evidence.evidence_id for p in bundle.pages}
    edges = {(e["source"].split(":")[-1], e["target"].split(":")[-1]): e for e in graph["edges"]}
    assert set(edges) == {("A", "B"), ("B", "A"), ("A", "C"), ("A", "G"),
                          ("B", "C"), ("D", "A"), ("H", "A"), ("D", "B")}
    assert len(edges["A", "B"]["evidence_ids"]) == 3
    assert all(e["evidence_ids"] and set(e["evidence_ids"]) <= ids for e in graph["edges"])
    assert all(o.observed_at is None and o.followed_at is None for o in bundle.observations)
    assert all(n["collected"] and n["id"].startswith("account:synthetic-v1:") for n in graph["nodes"])
    assert build_follow_graph(capture(bundle.snapshot, [p.raw for p in reversed(bundle.pages)])) == graph
    assert len(build_follow_graph(bundle, "incoming")["edges"]) == 3
    assert len(build_follow_graph(bundle, "outgoing")["edges"]) == 3
    assert len(build_follow_graph(bundle, "mutual")["edges"]) == 2
    assert lab.repo.list_evidence(LAB) == lab.repo.list_interactions(LAB) == []


def test_overlap_requires_two_explicit_lists_and_mutual_requires_both_directions():
    first = demo_snapshot(1)
    stats = analyze(first)
    assert stats["complete_for_scope"]
    assert stats["degrees"][0] == {"account_id": "A", "in_degree": 3, "out_degree": 3}
    assert stats["mutual"] == [("A", "B")]
    assert stats["shared"]["followers"] == [{"left": "A", "right": "B", "members": ["D"]}]
    assert stats["shared"]["following"] == [{"left": "A", "right": "B", "members": ["C"]}]
    assert len(stats["weak_components"]) == 1 and len(stats["strong_components"]) == 5
    snap = first.snapshot.model_copy(update={"scope": (("A", "followers"),)})
    one = capture(snap, [first.pages[0].raw])
    assert not analyze(one)["mutual"] and not analyze(one)["shared"]["following"]
    assert not build_follow_graph(one, "mutual")["edges"]
    empty = recapture(one, members=(), reported_total=0)
    assert len(build_follow_graph(empty)["nodes"]) == 1
    assert analyze(empty)["complete_for_scope"] and not empty.observations


def test_unresolved_ids_do_not_become_nodes_or_aliases():
    changed = recapture(demo_snapshot(1), members=(Member(username="demo_A"), Member(account_id="D")))
    assert changed.coverage[0].unresolved == 1
    assert not analyze(changed)["complete_for_scope"]
    assert all(e.follower_id != e.followed_id for e in changed.observations)
    assert all(a.account_id for a in changed.accounts)
    with pytest.raises(ValueError):
        recapture(changed, members=(Member(account_id="A"),))
    with pytest.raises(ValueError):
        recapture(changed, members=(Member(account_id="D"), Member(account_id="D", username="other")))


def test_timestamps_are_explicit_and_not_substituted():
    first = demo_snapshot(1)
    start = first.snapshot.started_at
    observed = start + timedelta(seconds=1)
    follow_time = start - timedelta(days=7)
    bundle = recapture(first, provider_observed_at=observed,
                       members=(Member(account_id="D", followed_at=follow_time),))
    o = next(row for row in bundle.observations if row.followed_at)
    assert o.observed_at == observed and o.followed_at == follow_time
    with pytest.raises(ValueError):
        recapture(first, retrieved_at=follow_time)


@pytest.mark.parametrize("field", ["content_sha256", "metadata_sha256", "normalized_sha256"])
def test_all_three_digests_required(field):
    first = demo_snapshot(1)
    page = first.pages[0]
    bad = page.model_copy(update={"evidence": page.evidence.model_copy(update={field: "0" * 64})})
    with pytest.raises(ValueError):
        build_follow_graph(first.model_copy(update={"pages": (bad, *first.pages[1:])}))


@pytest.mark.parametrize("change", [
    {"investigation_id": "synthetic_other"}, {"snapshot_id": "other"}, {"index": 2},
    {"position": 1, "cursor_out_sha256": None}, {"position": 2, "cursor_in_sha256": digest("bad")},
    {"position": 2, "cursor_out_sha256": digest("demo-continuation"), "stop_reason": "limit"},
    {"position": 1, "stop_reason": "limit"}, {"stop_reason": "more"},
    {"cursor_out_sha256": digest("after exhaustion")},
])
def test_bad_pagination_or_scope_rejected(change):
    with pytest.raises(ValueError):
        recapture(demo_snapshot(1), **change)


def test_snapshot_and_page_isolation():
    first = demo_snapshot(1)
    raws = [p.raw for p in first.pages]
    for invalid in ([], raws[:1], raws + raws[:1], raws[:2] + raws[3:]):
        with pytest.raises(ValueError):
            capture(first.snapshot, invalid)
    with pytest.raises(ValueError):
        verify(first.model_copy(update={"observations": demo_snapshot(2).observations}))
    with pytest.raises(ValueError):
        capture(first.snapshot.model_copy(update={"investigation_id": HIST_ID}), raws)


def test_only_comparable_complete_snapshots():
    a, b, c = [demo_snapshot(i) for i in (1, 2, 3)]
    assert compare(a, b) == {"newly_observed": [("A", "F"), ("B", "F")],
                             "no_longer_observed": [], "retained": 8, "observed_edge_delta": 2}
    assert not analyze(c)["complete_for_scope"]
    subset = capture(a.snapshot.model_copy(update={"scope": (("A", "followers"),)}), [a.pages[0].raw])
    for left, right in [(a, a), (b, a), (b, c), (subset, b),
                        (recapture(a, reported_total=50), b), (recapture(a, stop_reason="unknown"), b),
                        (recapture(a, members=()), b)]:
        with pytest.raises(ValueError):
            compare(left, right)


@pytest.mark.parametrize("statement", [
    "UPDATE network_pages SET raw = x'7B7D'",
    "UPDATE network_pages SET metadata_sha256 = 'tampered'",
    "UPDATE network_pages SET normalized_sha256 = 'tampered'",
    "UPDATE network_pages SET trace_json = '{}'",
    "UPDATE network_accounts SET username = 'wrong'",
    "UPDATE follow_observations SET followed_at = retrieved_at",
    "DELETE FROM follow_observations",
    "DELETE FROM network_pages WHERE page_index = 2",
    "UPDATE network_snapshots SET manifest_sha256 = 'tampered'",
])
def test_database_tampering_withholds_network(lab, statement):
    with lab.repo.transaction() as db:
        db.execute(statement)
    with pytest.raises(ValueError):
        lab.load(LAB, "demo-1")


def test_constraints_and_idempotent_migration(lab):
    lab.save(demo_snapshot(2))
    with pytest.raises(sqlite3.IntegrityError):
        lab.save(demo_snapshot(1))
    with pytest.raises(KeyError):
        lab.load("synthetic_other", "demo-1")
    with pytest.raises(sqlite3.IntegrityError), lab.repo.transaction() as db:
        db.execute("UPDATE follow_observations SET snapshot_id='demo-2' WHERE snapshot_id='demo-1'")
    reopened = NetworkStore(Repository(lab.repo.db_path))
    assert reopened.list_ids(LAB) == ["demo-1", "demo-2"]
    for i in (1, 2):
        assert reopened.load(LAB, f"demo-{i}") == demo_snapshot(i)
    with reopened.repo.transaction() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_live_preflight_never_authorizes_collection():
    budget = NetworkBudget(http_attempts=2, logical_operations=1, pages=1)
    assert budget.recorded_credits is None
    assert "Unbounded cost" in budget.blockers(authorized=True, consent=True)
    assert any("limit reached" in reason for reason in budget.blockers())
    priced = NetworkBudget(credit_limit=2, maximum_possible_charge=3)
    assert "Credit limit exceeded" in priced.blockers()
    assert "DISABLED" in NetworkBudget(maximum_possible_charge=0).blockers(authorized=True, consent=True)[0]


def test_historical_migration_and_network_page(tmp_path, monkeypatch):
    env = _historical_env(tmp_path, monkeypatch, through=None)
    if env.app.repository.get_investigation(SECOND) is None:
        pytest.skip("Second historical investigation unavailable")
    with sqlite3.connect(env.db_path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (6,)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    at = _dashboard(env, monkeypatch)
    at.session_state["page_selector"] = "Network Intelligence"
    at.run()
    for iid, baseline in [(SECOND, (25, 24)), (HIST_ID, (27, 27))]:
        report = env.app.report(iid)
        assert report["evidence_integrity"]["status"] == "VERIFIED"
        graph = report["graph"]["metadata"]
        assert (graph["node_count"], graph["edge_count"]) == baseline
        at.sidebar.selectbox[0].set_value(iid).run()
        assert not at.exception
        assert any("Follow network not collected" in m.value for m in at.markdown)
        values = {m.label: str(m.value) for m in at.metric}
        assert values["Profile followers"] == str(report["accounts"][0]["metrics"]["followers_count"])
        assert values["Profile following"] == str(report["accounts"][0]["metrics"]["following_count"])
        assert values["Observed members"] == values["Coverage"] == "Unknown"
        assert not NetworkStore(env.app.repository).list_ids(iid)
    assert not env.net_calls


def test_dashboard_demo_is_explicit_and_isolated(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from tests.test_phase13_dashboard_api import DASHBOARD_APP

    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    monkeypatch.setenv("TARGETFORGE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TARGETFORGE_DB_PATH", str(tmp_path / "empty.sqlite3"))
    monkeypatch.setenv("TARGETFORGE_REPORTS_DIR", str(tmp_path / "reports"))

    def forbidden(*args, **kwargs):
        raise AssertionError("No outbound network access permitted")

    monkeypatch.setattr("socket.socket.connect", forbidden)
    at = AppTest.from_file(str(DASHBOARD_APP), default_timeout=30).run()
    _page_radio(at).set_value("Network Intelligence").run()
    assert not at.exception and len(_page_radio(at).options) == 10
    at.radio(key="network_source_None").set_value("Synthetic Demo").run()
    assert not at.exception and any("Synthetic Demo" in w.value for w in at.warning)
    assert any("demo-1" in str(c.value) for c in at.caption)
    for mode, count in [("All", 8), ("Incoming", 3), ("Outgoing", 3), ("Mutual", 2)]:
        at.radio(key="net_demo_demo-1_mode").set_value(mode).run()
        assert not at.exception
        assert any(f"{count} directed edges" in c.value for c in at.caption)
    at.selectbox(key="net_snapshot_demo").set_value("demo-3").run()
    assert not at.exception and any("Partial coverage" in i.value for i in at.info)
    assert not any(s.label == "Compare with" for s in at.selectbox)
    with sqlite3.connect(tmp_path / "empty.sqlite3") as db:
        for table in ["investigations", "network_snapshots", "network_pages", "evidence", "live_action_log"]:
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_stored_network_tab_replays_and_withholds_corrupt_snapshot(lab, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from tests.test_phase13_dashboard_api import DASHBOARD_APP

    monkeypatch.delenv("XFETCH_API_KEY", raising=False)
    monkeypatch.setenv("TARGETFORGE_DATA_DIR", str(lab.repo.db_path.parent))
    monkeypatch.setenv("TARGETFORGE_DB_PATH", str(lab.repo.db_path))
    monkeypatch.setenv("TARGETFORGE_REPORTS_DIR", str(lab.repo.db_path.parent / "reports"))
    at = AppTest.from_file(str(DASHBOARD_APP), default_timeout=30)
    at.session_state["page_selector"] = "Network Intelligence"
    at.run()
    assert not at.exception and any("8 directed edges" in c.value for c in at.caption)
    assert any("Synthetic Demo" in w.value for w in at.warning)
    with lab.repo.transaction() as db:
        db.execute("DELETE FROM network_pages WHERE page_index = 2")
    at.run()
    assert not at.exception and any("withheld" in e.value for e in at.error)
    assert not any("directed edges" in c.value for c in at.caption)


def test_separate_scope_ids_no_cross_snapshot_or_investigation_reuse(lab):
    first = demo_snapshot(1)
    second = demo_snapshot(2)
    other = "synthetic_other"
    lab.repo.create_investigation(Investigation(investigation_id=other, target_username="demo_A"))
    other_bundle = capture(
        second.snapshot.model_copy(update={"investigation_id": other}),
        [p.raw.replace(b"synthetic_lab", b"synthetic_other") for p in second.pages],
    )
    lab.save(other_bundle)
    lab.save(second)
    assert lab.load(other, "demo-2") == other_bundle
    assert lab.load(LAB, "demo-2") == second
    with pytest.raises(ValueError):
        compare(first, other_bundle)
    with pytest.raises(sqlite3.IntegrityError), lab.repo.transaction() as db:
        db.execute("UPDATE follow_observations SET investigation_id=? WHERE investigation_id=?", (other, LAB))
