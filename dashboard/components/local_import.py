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


def _partial(r, files):
    profile = r["profile"]
    st.warning("PARTIAL · Public metadata only. This handle is provisional.")
    with st.container(border=True):
        avatar = next((f for f in files if f.kind == "avatar"), None)
        if avatar:
            st.image(preview_image(avatar.raw), width=96, caption="Local image · unverified")
        st.text(f"{profile['name']}  ·  @{profile['username']}")
        st.text(profile.get("description") or "Description unavailable")
        if not avatar and profile.get("profile_image"):
            st.caption("Profile image URL retained. No remote image loaded.")
        st.text("Numeric Account ID: Unknown")
        st.text("Followers: Not collected    ·    Following: Not collected    ·    Posts: Not collected")
    st.text(f"Source · {r['source']} · {profile['sources'][0]}")
    st.caption(f"Imported {r['imported_at']} · Capture time {r['declared_collected_at'] or 'Unknown'}")
    st.caption(" ".join(r["limitations"]))
    with st.expander("Partial profile evidence"):
        st.json(r["evidence"])
        st.json(profile.get("missed", []))
        if r.get("companion"):
            st.caption("Review subject is the requested scope only. Returned numeric ID unknown.")
            st.json(r["companion"])


def _overview(r, *, details=True, files=()):
    if r.get("completeness") == "PARTIAL":
        _partial(r, files)
        return
    if "companion" in r:
        st.caption(f"Public page companion · {r['investigation_id']} · {r['snapshot_id'][:18]}…")
        st.caption(f"Finished {r['companion']['finished_at']} · Received {r['imported_at']}")
        with st.expander("Companion provenance"):
            st.json(r["companion"])
    else:
        st.caption(f"Local x-cli import · {r['investigation_id']} · {r['snapshot_id'][:18]}…")
        st.caption(
            f"Received {r['imported_at']} · Declared collection {r['declared_collected_at'] or 'Unknown'}"
        )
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
    if st.toggle("Partial profile (no numeric ID)", key="partial_upload"):
        st.caption("One Tier 0 profile JSON or JSONL. Stored separately from numeric accounts and graphs.")
        f = st.file_uploader(
            "Partial profile", type=["json", "jsonl"], key="partial_json", **_UPLOAD_OPTIONS
        )
        image = st.file_uploader(
            "Optional local avatar (unverified)",
            type=["png", "jpg", "jpeg", "webp"],
            key="partial_avatar",
            **_UPLOAD_OPTIONS,
        )
        stamp = st.text_input("Declared collection time (optional RFC3339)", key="partial_time")
        inputs = [(f, "profile", None)] if f else []
        if f and image:
            inputs.append((image, "avatar", None))
        _confirm(store, None, stamp, inputs)
        return
    subject = st.text_input("Subject numeric account ID (rest_id)", key="local_subject").strip()
    stamp = st.text_input(
        "Declared collection time (optional RFC3339)", placeholder="2026-01-01T12:00:00Z"
    )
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
    _confirm(store, subject, stamp, inputs)


def _confirm(store, subject, stamp, inputs):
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
    _overview(r, files=batch.files)
    with st.expander("Review records and evidence before saving", expanded=True):
        st.json(
            {key: r[key] for key in ("evidence", "profile", "posts", "media", "members")}, expanded=False
        )
    permit = st.checkbox(
        "I have permission to store this partial profile and any attached image."
        if subject is None
        else "I have permission to store these public files and confirm the scope and list owners.",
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
        if subject is None:
            st.success("Saved PARTIAL profile. Open Profile & Posts and select Local imports.")
        else:
            st.success(
                "Saved locally. Open Profile & Posts or Network Intelligence and select Local imports."
            )


def review(store, page, network_view):
    st.subheader("Local imports · " + page)
    st.caption(
        "Saved companion runs and file imports are independent of the sidebar. No xfetch or X requests."
    )
    index = store.index()
    if not index:
        st.info("No local imports. Open New Investigation and select Import local x-cli files.")
        return
    key = st.selectbox(
        "Local snapshot",
        index,
        format_func=lambda item: (
            f"PARTIAL · @{item[0].removeprefix('partial_').rsplit('_', 1)[0]} · {item[2][:19]} UTC · {item[1][:18]}…"
            if item[0].startswith("partial_")
            else f"{item[0]} · {item[2][:19]} UTC · {item[1][:18]}…"
        ),
        key="local_case",
    )
    iid, sid, _ = key
    try:
        batch = store.load(iid, sid)
    except (ValueError, KeyError):
        st.error("Local evidence failed verification. Analysis and export withheld.")
        return
    r = batch.report
    _overview(r, details=page != "Network Intelligence", files=batch.files)
    if r.get("completeness") == "PARTIAL" and page in {"Relationship Graph", "Network Intelligence"}:
        st.info("No graph available. No posts or follow lists were collected.")
        return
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
        if r["profile"] and r.get("completeness") != "PARTIAL":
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
