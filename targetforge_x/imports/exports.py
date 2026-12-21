"""Download-only exports, isolated from the historical report archive."""

import csv
import json
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile

from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate

from ..reporting.pdf import _escaped
from .store import replay


def _csv(r):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["investigation_id", "snapshot_id", "record_type", "evidence_ids", "record_json"])
    for kind, items in (
        (
            "provenance",
            [
                {
                    k: r[k]
                    for k in (
                        "source",
                        "imported_at",
                        "declared_collected_at",
                        "limitations",
                        "warnings",
                        "freshness",
                        "coverage",
                    )
                }
            ],
        ),
        ("completeness", [{"status":"PARTIAL", "numeric_account_id":None,
                           "posts":"Not collected", "follow_lists":"Not collected"}]
                         if r.get("completeness") == "PARTIAL" else []),
        ("companion", [r.get("companion")]),
        ("network_evidence", r["network_evidence"]),
        ("evidence", r["evidence"]),
        ("profile", [r["profile"]]),
        ("post", r["posts"]),
        ("media", r["media"]),
        ("list_member", r["members"]),
        ("content_edge", (r["content_graph"] or {}).get("edges", [])),
        ("network", [r["network"]]),
        ("follow_edge", (r["follow_graph"] or {}).get("edges", [])),
    ):
        for row in items:
            if row:
                refs = row.get("evidence_ids", [row.get("evidence_id", "")])
                # Untrusted cell content always starts with a JSON object delimiter.
                writer.writerow(
                    [
                        r["investigation_id"],
                        r["snapshot_id"],
                        kind,
                        " ".join(refs),
                        json.dumps(row, ensure_ascii=False),
                    ]
                )
    return stream.getvalue().encode("utf-8-sig")


def _pdf(r):
    out = BytesIO()
    styles = getSampleStyleSheet()
    story = []

    def line(text, style="BodyText"):
        story.append(Paragraph(_escaped(text), styles[style]))

    line("TargetForge | " + (r["source"] if "companion" in r else "Local x-cli import"), "Title")
    line(f"{r['investigation_id']} / {r['snapshot_id']}")
    if "companion" in r:
        line(f"Companion receipt {r['companion']['finished_at']} | Stored {r['imported_at']}")
    else:
        line(f"File receipt {r['imported_at']} | Declared collection {r['declared_collected_at'] or 'Unknown'}")
    for item in r["limitations"] + r["warnings"]:
        line(item)
    if r["profile"]:
        line("Profile", "Heading2")
        metrics = r["profile"]["metrics"] or "Unknown"
        line(f"@{r['profile']['username']} | {r['profile']['name']} | {metrics}")
    if r.get("completeness") == "PARTIAL":
        line("PARTIAL | Numeric account ID unknown", "Heading2")
        line(r["profile"].get("description") or "")
        line(r["profile"]["sources"][0])
        line("Posts, followers and following lists not collected")
    else:
        line("Timeline", "Heading2")
        line(str(r["freshness"]))
    for p in r["posts"]:
        line(
            f"{p['id']} | {(p.get('author') or {}).get('username', 'Unknown')} | "
            f"{p['published_at'] or 'Unknown'} | Repost {p['reposted_post_id']} | Quote {p['quoted_post_id']}"
        )
        line(p["text"][:280])
    line("Media", "Heading2")
    for m in r["media"]:
        line(
            f"{m['type']} | Key {m.get('key')} | Post {m.get('post_id')} | {m.get('file') or 'Metadata only'}"
        )
    line("Follow network", "Heading2")
    if r["network"]:
        line(str(r["coverage"]))
        line(
            f"Directed edges {len(r['follow_graph']['edges'])} | Mutual pairs {len(r['network']['mutual'])} | "
            f"Weak components {len(r['network']['weak_components'])}"
        )
    else:
        line("Not collected")
    line("File evidence", "Heading2")
    for e in r["evidence"]:
        line(f"{e['name']} | {e['evidence_id']} | SHA-256 {e['content_sha256']}")
    SimpleDocTemplate(out).build(story)
    return out.getvalue()


def exports(batch):
    batch = replay(batch)
    r = batch.report
    files = {"json": json.dumps(r, indent=2, ensure_ascii=False).encode(), "csv": _csv(r), "pdf": _pdf(r)}
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as z:
        for ext, data in files.items():
            z.writestr("analysis." + ext, data)
        for f in batch.files:
            z.writestr(f"evidence/{f.kind}/{f.owner or 'subject'}/{f.name}", f.raw)
        z.writestr("manifest.json", json.dumps({"canonical_report_sha256": batch.seal}))
    return {**files, "zip": out.getvalue()}
