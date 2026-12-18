"""Local upload and read-only review. Deliberately separate from live start controls."""

import sqlite3
from inspect import signature

import streamlit as st

from targetforge_x.imports.content import preview_image
from targetforge_x.imports.exports import exports
from targetforge_x.imports.schema import MAX_FILE
from targetforge_x.imports.store import Upload, preview
from targetforge_x.network.evidence import digest

from .graph_view import render_relationship_graph


# Older Streamlit versions enforce this limit in the byte validator only.
_UPLOAD_OPTIONS = (
    {"max_upload_size": 5} if "max_upload_size" in signature(st.file_uploader).parameters else {}
)


def _overview(r, *, details=True):
    if "companion" in r:
        st.caption(f"Public page companion · {r['investigation_id']} · {r['snapshot_id'][:18]}…")
        st.caption(f"Finished {r['companion']['finished_at']} · Received {r['imported_at']}")
        with st.expander("Companion provenance"):
            st.json(r["companion"])
    else:
        st.caption(f"Local x-cli import · {r['investigation_id']} · {r['snapshot_id'][:18]}…")
        st.caption(f"Received {r['imported_at']} · Declared collection {r['declared_collected_at'] or 'Unknown'}")
    columns = st.columns(4)
    profile = r["profile"] or {}
    totals = profile.get("metrics", {})
    columns[0].metric("Timeline posts", r["freshness"]["timeline_entries"])
    columns[1].metric("Profile followers", totals.get("followers", "Unknown"))
    columns[2].metric("Profile following", totals.get("following", "Unknown"))
    columns[3].metric("Follow edges", len(r["follow_graph"]["edges"]) if r["network"] else "Not collected")
    for warning in r["warnings"]:
        st.warning(warning)
    st.caption(" ".join(r["limitations"]))
    if r["profile"]:
        st.caption(f"Profile · @{r['profile']['username']}")
    if details and r["coverage"]:
        st.dataframe(r["coverage"], hide_index=True)
    if details and r["posts"]:
        with st.expander("Publication dates and file order"):
            st.json(r["freshness"])


def upload(store):
    st.subheader("Preview a local x-cli export")
    st.caption(
        "Public records you have permission to import. One collection window per snapshot. "
        "Use full UTF-8 JSON arrays or JSONL. Up to 5 MiB per file, 20 MiB total. No remote reads."
    )
    subject = st.text_input("Subject numeric account ID (rest_id)", key="local_subject").strip()
    stamp = st.text_input("Declared collection time (optional RFC3339)", placeholder="2026-01-01T12:00:00Z")
    inputs = []

    def field(label, kind, owner=None):
        f = st.file_uploader(label, type=["json", "jsonl"], key="local_" + label, **_UPLOAD_OPTIONS)
        if f:
            inputs.append((f, kind, owner))

    a, b = st.columns(2)
    with a:
        field("Profile", "profile")
        field("Timeline", "timeline")
    with b:
        field("Followers", "followers", subject)
        field("Following", "following", subject)
    if st.toggle("Include lists for a second owner in the same window"):
        other = st.text_input("Second owner rest_id").strip()
        if other and other == subject:
            st.error("Choose a distinct second owner.")
            return
        field("Second owner followers", "followers", other)
        field("Second owner following", "following", other)
    with st.expander("Optional local media"):
        field("Standalone media metadata (unlinked)", "media")
        photos = st.file_uploader(
            "Photos named POSTID-POSITION.ext using the embedded order",
            type=["png", "jpg", "jpeg", "webp"],
            accept_multiple_files=True,
            **_UPLOAD_OPTIONS,
        )
        inputs.extend((f, "photo", None) for f in photos)
    if (
        len(inputs) > 24
        or any(f.size > MAX_FILE for f, *_ in inputs)
        or sum(f.size for f, *_ in inputs) > 20 * 1024 * 1024
    ):
        st.error("Upload limit exceeded.")
        return
    files = [Upload(kind, f.name, f.getvalue(), owner) for f, kind, owner in inputs]
    token = digest([subject, stamp, [(f.kind, f.owner, f.name, digest(f.raw)) for f in files]])
    if st.session_state.get("local_token") != token:
        st.session_state.pop("local_preview", None)
    if st.button("Validate and preview", disabled=not files):
        try:
            st.session_state.local_preview = preview(subject, files, stamp.strip() or None)
            st.session_state.local_token = token
        except ValueError as exc:
            st.text(str(exc))
            return
    batch = st.session_state.get("local_preview")
    if not batch:
        return
    r = batch.report
    _overview(r)
    with st.expander("Review records and evidence before saving", expanded=True):
        st.json({key: r[key] for key in ("evidence", "profile", "posts", "media", "members")}, expanded=False)
    permit = st.checkbox(
        "I have permission to store these public files and confirm the scope and list owners.",
        key="permit_" + batch.seal,
    )
    if st.button("Save verified local snapshot", disabled=not permit, type="primary"):
        try:
            store.save(batch, permitted=permit)
        except sqlite3.IntegrityError:
            st.warning("Snapshot already stored. No files were replaced.")
            return
        except ValueError:
            st.error("Preview integrity failed. Revalidate the files.")
            return
        st.session_state.pop("local_preview", None)
        st.success("Saved locally. Open Profile & Posts or Network Intelligence and select Local imports.")


def review(store, page, network_view):
    st.subheader("Local imports · " + page)
    st.caption("Saved companion runs and file imports are independent of the sidebar. No xfetch or X requests.")
    index = store.index()
    if not index:
        st.info("No local imports. Open New Investigation and select Import local x-cli files.")
        return
    key = st.selectbox(
        "Local snapshot",
        index,
        format_func=lambda item: f"{item[0]} · {item[2][:19]} UTC · {item[1][:18]}…",
        key="local_case",
    )
    iid, sid, _ = key
    try:
        batch = store.load(iid, sid)
    except (ValueError, KeyError):
        st.error("Local evidence failed verification. Analysis and export withheld.")
        return
    r = batch.report
    _overview(r, details=page != "Network Intelligence")
    if page == "Network Intelligence":
        if not batch.network:
            st.info("Follow network not collected")
            return
        network_view([sid], lambda _: batch.network, iid)
        with st.expander("List members and source details"):
            st.json(r["members"], expanded=False)
    elif page == "Relationship Graph":
        graph = r["content_graph"]
        if not graph["nodes"]:
            st.info("No imported posts.")
        else:
            st.caption("Explicit authors, referenced posts and embedded media. File claims only.")
            render_relationship_graph(graph, evidence=r["evidence"])
    elif page == "Reports & Export":
        st.info("ZIP includes original uploads. Check permission before sharing.")
        if st.toggle("Prepare downloads", key="export_" + sid):
            for col, (ext, data) in zip(st.columns(4), exports(batch).items()):
                col.download_button(ext.upper(), data, f"{sid}.{ext}", key="local_download_" + ext)
    elif page == "Evidence & Provenance":
        st.success("Retained bytes, metadata and normalized records match the stored manifest.")
        st.code(batch.seal)
        st.json(r["evidence"])
    else:
        if r["profile"]:
            st.json(r["profile"])
        if r["posts"]:
            st.subheader("Posts and references")
            items = {p["id"]: p for p in r["posts"]}
            chosen = st.selectbox("Post ID", list(items), key="local_post_" + sid)
            post = items[chosen]
            st.text(post["text"])
            st.json(post, expanded=False)
        if r["media"]:
            st.subheader("Media")
            images = {f.name: f.raw for f in batch.files if f.kind == "photo"}
            for item in r["media"]:
                st.caption(
                    f"{item['type']} · Post {item.get('post_id', 'Unknown')} · Position {item.get('position', '—')}"
                )
                if item.get("file"):
                    st.image(preview_image(images[item["file"]["name"]]))
                st.json(item, expanded=False)
