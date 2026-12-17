"""Pure control-flow, identity and schema checks. No provider, payload or investigation."""

import sqlite3

import pytest

from targetforge_x.evidence.hashing import cursor_hash, response_id
from targetforge_x.models.entities import PageTrace
from targetforge_x.providers.base import Pagination, RawResponse
from targetforge_x.reporting.builder import continuous_pages
from targetforge_x.storage import Repository


def test_duplicate_keys_and_empty_steps_do_not_consume_limit():
    state = Pagination(3)
    assert state.accept(["a", "a"], "one", partial=True) is None
    assert state.accept([], "two") is None
    assert state.accept(["a", "b", "c", "d"], "three") == "requested_limit"
    assert state.ids == {"a", "b", "c"}
    assert state.count == 3


def test_cycle_across_multiple_steps_is_terminal():
    state = Pagination(10)
    assert state.accept([], "one") is None
    assert state.accept([], "two") is None
    assert state.accept([], "one") == "cursor_cycle"


@pytest.mark.parametrize(("token", "partial", "stop"), [
    (None, True, "incomplete_page"),
    (None, False, "exhausted"),
    ("another", False, "page_limit"),
])
def test_explicit_termination(token, partial, stop):
    assert Pagination(5, max_pages=1).accept([], token, partial) == stop


def test_response_identity_and_opaque_cursor_linkage():
    token = cursor_hash("opaque-continuation")
    assert token and len(token) == 64 and cursor_hash(None) is None
    sequence = [
        PageTrace(run_id="r", index=0),
        PageTrace(run_id="r", index=1, cursor_out_sha256=token),
        PageTrace(run_id="r", index=2, cursor_in_sha256=token, stop_reason="exhausted"),
    ]
    assert continuous_pages(sequence)
    assert "opaque-continuation" not in sequence[1].model_dump_json()
    assert len({response_id(scope, p.page_id) for scope in ("a", "b") for p in sequence}) == 6
    assert not continuous_pages(sequence[:2])
    assert not continuous_pages(sequence[::2])
    sequence[2].cursor_in_sha256 = cursor_hash("different")
    assert not continuous_pages(sequence)
    sequence[2].cursor_in_sha256 = token
    sequence[2].run_id = "other"
    assert not continuous_pages(sequence)


def test_no_invented_http_metadata():
    fields = RawResponse.__dataclass_fields__
    assert fields["http_status"].default is None
    assert fields["content_type"].default is None


def test_schema_upgrade_is_repeatable_and_empty(tmp_path):
    path = tmp_path / "schema.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA user_version=3")
        conn.execute("CREATE TABLE evidence(evidence_id TEXT PRIMARY KEY, investigation_id TEXT)")
    Repository(path)
    repo = Repository(path)
    with repo.transaction() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        assert conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 0
        cols = {row[1] for row in conn.execute("PRAGMA table_info(evidence)")}
        assert {"run_id", "page_index", "page_json", "metadata_sha256",
                "representation", "serialization"} <= cols
        assert any(row[1] == "idx_response_order" and row[2]
                   for row in conn.execute("PRAGMA index_list(evidence)"))


def test_no_further_pages_after_terminal_error():
    failed = PageTrace(run_id="r", index=1, error_code="page_error",
                       cursor_out_sha256=cursor_hash("token"))
    assert not continuous_pages([
        PageTrace(run_id="r", index=0), failed,
        PageTrace(run_id="r", index=2, cursor_in_sha256=cursor_hash("token"), stop_reason="exhausted"),
    ])
    failed.stop_reason = "page_error"
    assert continuous_pages([PageTrace(run_id="r", index=0), failed])


def test_cursor_digest_is_stable_and_case_sensitive():
    import hashlib

    assert cursor_hash("ABC") == hashlib.sha256(b"ABC").hexdigest()
    assert cursor_hash("ABC") != cursor_hash("abc")
