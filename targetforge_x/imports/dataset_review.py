"""Offline decisions for stored membership samples. No provider or platform permission."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from ..config import PROJECT_ROOT
from ..offline import offline_mode
from .network_permissions import (
    NETWORK_DATASETS,
    load_network_authorization,
    network_authorized,
)

LOCAL_BASIS = (
    "For full inspection, a reviewer must cite a documented right to inspect this stored sample and its "
    "filtered raw section locally. This review accepts a relevant policy, licence or "
    "permission covering the use. It does not require a particular issuer. "
    "Names-only inspection needs a basis covering local use of the retained membership "
    "links and names of non-protected accounts for this purpose. A privacy flag alone "
    "does not establish that a follow was public."
)

SCOPE = ("investigation_id", "target", "source_sha256", "dataset")
RECEIPT = re.compile(r"[a-f0-9]{32}")
DECISION_SCOPE = (
    *SCOPE,
    "receipt",
    "reviewer",
    "document_ref",
    "approved_at",
    "expires_at",
)
REQUIRED = (*DECISION_SCOPE, "inspect", "export")
NAMES_REQUIRED = (*DECISION_SCOPE, "inspect_names")


def now():
    return datetime.now(timezone.utc)


def root_for(data_dir: Path) -> Path:
    root = data_dir / "dataset-review"
    if (
        not offline_mode()
        or root.is_symlink()
        or root.resolve().is_relative_to(PROJECT_ROOT)
    ):
        raise ValueError("Review actions require isolated offline storage.")
    return root


def write_event(root, scope, action, *, decision_id=None, request_id=None, **details):
    root.mkdir(mode=0o700, exist_ok=True)
    receipt = uuid.uuid4().hex
    entry = dict(
        scope,
        action=action,
        receipt=receipt,
        at=now().isoformat(),
        decision_id=decision_id,
        request_id=request_id,
        **details,
    )
    filename = f"verified-{decision_id}" if action == "operator_verified" else receipt
    with (root / (filename + ".json")).open("x") as stream:
        json.dump(entry, stream)
    return entry


def read_json(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing local document")
    return json.loads(path.read_bytes())


def read_request(root, receipt):
    if not isinstance(receipt, str) or not RECEIPT.fullmatch(receipt):
        raise ValueError("Invalid receipt")
    event = read_json(root / (receipt + ".json"))
    if (
        not isinstance(event, dict)
        or event.get("action") != "review_requested"
        or event.get("receipt") != receipt
        or event.get("dataset") not in NETWORK_DATASETS
    ):
        raise ValueError("Not a membership review request")
    return event


def latest_request(root, scope):
    if not root.exists():
        return None
    latest = None
    for path in root.glob("?" * 32 + ".json"):
        try:
            event = read_request(root, path.stem)
            if all(event.get(k) == v for k, v in scope.items()) and (
                not latest or event["at"] > latest["at"]
            ):
                latest = event
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if latest:
        return {
            "receipt": latest["receipt"],
            "at": latest["at"],
            "request_export": latest.get("request_export") is True,
        }
    return None


def request_access(data_dir, scope, request_export):
    root = root_for(data_dir)
    return write_event(
        root,
        scope,
        "review_requested",
        request_export=request_export,
        required_fields=REQUIRED,
    )


def _direction_error(path, scope):
    if not path:
        return (
            f"Missing operator scope for @{scope['target']} / {scope['dataset']}. "
            "No local names reference or reviewed direction scope was supplied."
        )
    try:
        grants = load_network_authorization(path)
    except (OSError, ValueError):
        return "The direction allowlist is unreadable or invalid."
    if not network_authorized(grants, scope["target"], scope["dataset"]):
        return "The direction file does not authorize this target and list."
    return None


def check_documents(root, scope):
    """Both operator allowlist and independently reviewed rights are mandatory."""
    missing = []
    configured = os.getenv("TARGETFORGE_DATASET_REVIEWS")
    decision_file = Path(configured).expanduser() if configured else None
    local = decision_file is not None and decision_file.is_dir()
    direction_file = os.getenv("TARGETFORGE_NETWORK_AUTHORIZATION")
    if local:
        iid = scope["investigation_id"]
        if (
            not re.fullmatch(r"inv_[0-9a-f]{24}", iid)
            or not decision_file.is_absolute()
            or decision_file.is_symlink()
        ):
            return None, ["Invalid local investigation scope."], None
        folder = decision_file / iid
        directions = folder / "directions.json"
        if folder.is_symlink() or directions.is_symlink():
            return None, ["Invalid local direction allowlist."], None
        if error := _direction_error(directions, scope):
            missing.append(error)
        decision_file = folder / "decisions.json"
    # Never ignore a configured global restriction, including an empty file setting.
    if not local or direction_file is not None:
        if error := _direction_error(direction_file, scope):
            missing.append(error)
    if decision_file is None:
        missing.append(
            "No pinned permission covers names and follow direction for this source. "
            "The alternative TARGETFORGE_DATASET_REVIEWS path is not configured. "
            "A collection permit cannot substitute for a document_ref covering local viewing."
        )
        return None, missing, None
    try:
        decisions = read_json(decision_file)
        if not isinstance(decisions, list):
            raise ValueError
    except (OSError, ValueError):
        missing.append("The stored decisions must be a readable JSON array.")
        return None, missing, None
    matches = [
        row
        for row in decisions
        if isinstance(row, dict) and all(row.get(k) == v for k, v in scope.items())
    ]
    if len(matches) != 1:
        missing.append(
            "Multiple decisions match this scope. The reviewer must resolve the conflict."
            if matches
            else "No documented decision matches this investigation, source, target and list."
        )
        return None, missing, None
    grant = matches[0]
    # Cap the directory at the two-field projection, even for a broader
    # indexed grant. A separate names decision would duplicate that scope.
    if local and (not _permits_names(grant) or grant.get("export", False) is not False):
        missing.append("Local investigation directories cover names only.")
    for name in ("reviewer", "document_ref"):
        if not isinstance(grant.get(name), str) or not grant[name].strip():
            missing.append(f"Missing {name}.")
    # A narrower decision can use an existing view receipt. Never promote
    # this flag to inspection of parsed rows, raw sections or previews.
    if type(grant.get("inspect_indexed", False)) is not bool:
        missing.append("Invalid inspect_indexed scope.")
    if grant.get("inspect_names") is True:
        # A document covering names alone need not decide unrelated uses.
        # Check exact booleans. Fingerprint the original unmodified document.
        if any(
            grant.get(k, False) is not False
            for k in ("inspect", "inspect_indexed", "export")
        ):
            missing.append(
                "Names-only review cannot authorize full inspection or export."
            )
    elif grant.get("inspect_names", False) is not False:
        missing.append("Invalid inspect_names decision.")
    elif grant.get("inspect") is not True:
        missing.append("Explicit inspect approval is missing.")
    elif "export" in grant and type(grant["export"]) is not bool:
        missing.append("Invalid export decision.")
    elif "export" not in grant and not _permits_names(grant):
        missing.append("A separate boolean export decision is required.")
    try:
        start = datetime.fromisoformat(grant["approved_at"])
        end = datetime.fromisoformat(grant["expires_at"])
        instant = now()
        if instant >= end:
            missing.append("Approval is expired. Request a new review.")
        elif instant < start:
            missing.append("Approval is not yet active.")
    except (TypeError, KeyError, ValueError):
        missing.append("Provide approved_at and expires_at with explicit time zones.")
    try:
        event = read_request(root, grant.get("receipt"))
        if any(event.get(k) != v for k, v in scope.items()):
            raise ValueError
        if grant.get("export") is True and event.get("request_export") is not True:
            missing.append(
                "This receipt covers viewing only. Request export separately."
            )
    except (OSError, ValueError):
        missing.append("A matching local request receipt is required.")
    if missing:
        return None, missing, None
    return grant, [], fingerprint(grant, local=local)


def review_packet(data_dir, scope, receipt):
    """Share a pending request without sharing records, decisions or operator details."""
    event = read_request(root_for(data_dir), receipt)
    if any(event.get(k) != v for k, v in scope.items()):
        raise ValueError("Request scope mismatch")
    return {
        "kind": "stored_membership_review_request",
        "scope": scope,
        "receipt": receipt,
        "requested_at": event["at"],
        "requested_access": ["inspect", "export"]
        if event.get("request_export") is True
        else ["inspect"],
        "purpose": "Review local use of the retained sample. A decision may narrow this to names only. No live collection.",
        "decision_fields": REQUIRED,
        "names_only_decision_fields": NAMES_REQUIRED,
        "reviewer_instructions": [
            LOCAL_BASIS,
            "For the narrower view, check the source terms and the applicable research data-use "
            "basis for displaying membership with names and handles of non-protected accounts "
            "across the retained pages. If supported, "
            "document only inspect_names=true. Full inspection and export default to denied.",
            "If full inspection covers profile details and membership across every retained "
            "page, include inspect_indexed=true with inspect=true. Without an export field "
            "only the local names projection can be released. Export covers only the filtered parsed sample.",
            "Verify the documented rights for this target, direction, investigation and source digest.",
            "The source hash identifies the sample. A collection permit alone does not establish viewing rights.",
            "Record reviewer, document_ref and timezone-aware approved_at and expires_at.",
            "For full review, decide inspect and export separately. View-only requests cannot authorize export.",
            "A trusted local operator must independently check the decision. This request grants no access.",
        ],
    }


def fingerprint(grant, *, local=False):
    # Bind the confirmation to the configuration used when checking the decision.
    if local:
        grant = {"local_names_decision": grant}
    return hashlib.sha256(json.dumps(grant, sort_keys=True).encode()).hexdigest()


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Ambiguous authorization document")
    return result


def _pinned_names(root, scope, operator_path):
    """Read a separately issued permission pinned by the trusted operator.

    No importer, request body, receipt or provider flag can supply the pin.
    Return None when the operator has not selected this alternative.
    """

    def read_external(path):
        if (
            not path.is_absolute()
            or path.resolve() != path
            or path.is_relative_to(PROJECT_ROOT)
            or path.is_relative_to(root.parent.parent)
            or not path.is_file()
            or path.stat().st_size > 65536
        ):
            raise ValueError("Invalid external basis location")
        return path.read_bytes()

    failure = (None, ["Cannot verify the pinned local membership permission."], None)
    try:
        settings = json.loads(
            read_external(Path(operator_path).expanduser()),
            object_pairs_hook=_unique_keys,
        )
        if not isinstance(settings, dict):
            return failure
        target = scope["target"]
        direction = scope["dataset"]
        matches = [v for k, v in settings.items() if k.casefold() == target.casefold()]
        if len(matches) != 1 or not isinstance(matches[0], dict):
            return None
        entry = matches[0]
        if "local_names" not in entry:
            return None
        # local_names[direction] is an explicit, narrower operator scope.
        # Requiring the sibling flag would also grant the importer this list.
        # An explicit exclusion or malformed flag still blocks local use.
        if direction not in NETWORK_DATASETS or (
            direction in entry and entry[direction] is not True
        ):
            return None, ["Operator scope excludes this target or direction."], None
        refs = entry["local_names"]
        if not isinstance(refs, dict) or direction not in refs:
            return None, ["No pinned identity-level permission covers this list."], None
        ref = refs[direction]
        if not isinstance(ref, dict) or set(ref) != {"path", "sha256"}:
            return failure
        body = read_external(Path(ref["path"]))
        digest = hashlib.sha256(body).hexdigest()
        if digest != ref["sha256"]:
            return failure
        basis = json.loads(body, object_pairs_hook=_unique_keys)
        if (
            not isinstance(basis, dict)
            or set(basis)
            != {
                *SCOPE,
                "issuer",
                "document_ref",
                "purpose",
                "coverage",
                "inspect_names",
                "approved_at",
                "expires_at",
            }
            or any(basis[k] != scope[k] for k in SCOPE)
            or basis["purpose"] != "local_research"
            or basis["coverage"] != "indexed_membership"
            or basis["inspect_names"] is not True
            or any(
                not isinstance(basis[k], str) or not basis[k].strip()
                for k in ("issuer", "document_ref")
            )
        ):
            return failure
        if not (
            datetime.fromisoformat(basis["approved_at"])
            <= now()
            < datetime.fromisoformat(basis["expires_at"])
        ):
            return (
                None,
                ["Local membership permission is outside its validity interval."],
                None,
            )
        return basis, [], digest
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return failure


def _verified_decision(root, scope):
    """Use one source of authority. A configured review always takes precedence."""
    operator = os.getenv("TARGETFORGE_NETWORK_AUTHORIZATION")
    if operator and "TARGETFORGE_DATASET_REVIEWS" not in os.environ:
        direct = _pinned_names(root, scope, operator)
        if direct is not None:
            grant, missing, digest = direct
            return grant, digest, missing
    decision_id = None
    grant, missing, digest = check_documents(root, scope)
    if grant:
        try:
            confirmation = read_json(root / f"verified-{digest}.json")
            if (
                not isinstance(confirmation, dict)
                or confirmation.get("inspect") is not grant.get("inspect", False)
                or confirmation.get("inspect_names", False)
                is not grant.get("inspect_names", False)
                or confirmation.get("inspect_indexed", False)
                is not grant.get("inspect_indexed", False)
                or confirmation.get("export") is not grant.get("export", False)
                or confirmation.get("expires_at") != grant["expires_at"]
                or confirmation.get("action") != "operator_verified"
                or confirmation.get("decision_id") != digest
                or confirmation.get("request_id") != grant["receipt"]
                or any(confirmation.get(k) != v for k, v in scope.items())
            ):
                raise ValueError
            verified_at = datetime.fromisoformat(confirmation["at"])
            if not (
                datetime.fromisoformat(grant["approved_at"])
                <= verified_at
                <= now()
                < datetime.fromisoformat(grant["expires_at"])
            ):
                raise ValueError
            decision_id = digest
        except (OSError, ValueError, KeyError, TypeError):
            missing.append(
                "No valid operator confirmation matches the decision, permissions and validity interval. "
                "A trusted operator must verify the document for this receipt."
            )
    return grant, decision_id, missing


def _permits_names(grant):
    """Only a verified names decision or its exact indexed field subset qualifies."""
    if "inspect_names" in grant:
        return grant["inspect_names"] is True
    return grant.get("inspect") is True and grant.get("inspect_indexed") is True


def _permits_details(grant, decision_id):
    """Only a full file decision can release details, never a directory projection."""
    return (
        grant.get("inspect") is True
        and type(grant.get("export")) is bool
        and decision_id == fingerprint(grant)
    )


def _names_projection(scope, grant, decision_id, missing):
    if missing or not decision_id or not grant or not _permits_names(grant):
        return None
    return {
        "scope": scope,
        "decision_id": decision_id,
        "request_id": grant.get("receipt"),
        "inspect_names": True,
    }


# The project owner expressly scoped private, two-field inspection to one
# existing snapshot in one pilot. Import IDs are content-addressed. Never
# infer local inspection rights from another import, operator flag or count.
LOCAL_PILOT_SCOPE = (
    Path.home() / "targetforge-pilots/live-pilot-20261222-183054/data",
    "inv_dbe7282ee8758bb18997cbf3",
)


def _pilot_excluded(scope):
    """Respect explicit denials. Missing review artifacts are not prerequisites."""
    directions = os.getenv("TARGETFORGE_NETWORK_AUTHORIZATION")
    paths = [Path(directions).expanduser()] if directions else []
    reviews = os.getenv("TARGETFORGE_DATASET_REVIEWS")
    if reviews:
        file = Path(reviews).expanduser()
        if file.is_symlink():
            return True
        if file.is_dir():
            folder = file / scope["investigation_id"]
            if folder.is_symlink():
                return True
            paths.append(folder / "directions.json")
            file = folder / "decisions.json"
        if file.exists() or file.is_symlink():
            decisions = read_json(file)
            if not isinstance(decisions, list):
                return True
            matching = [
                row
                for row in decisions
                if isinstance(row, dict) and all(row.get(k) == scope[k] for k in SCOPE)
            ]
            if len(matching) > 1:
                return True
            if matching:
                row = matching[0]
                if row.get("inspect_names", True) is not True or (
                    "inspect_names" not in row and row.get("inspect") is False
                ):
                    return True
    for path in paths:
        if path.is_symlink():
            return True
        if path.exists():
            flags = load_network_authorization(path).get(scope["target"].casefold(), {})
            if flags.get(scope["dataset"]) is False:
                return True
    return False


def names_access(data_dir, scope, *, source=None):
    """Only the selected pilot can project names without a separate review."""
    if (data_dir, scope["investigation_id"]) == LOCAL_PILOT_SCOPE:
        if not offline_mode() or not source or scope["dataset"] not in NETWORK_DATASETS:
            return None
        # Retained source verification and isolated index matching are also
        # required at the API boundary. Never accept a client-supplied scope.
        try:
            profile = source["data"]["profile"]
            raw = source["raw"]["profile"]["data"]["user"]["result"]
            if (
                profile.get("protected") is not False
                or profile.get("placeholder_author")
                or raw["privacy"]["protected"] is not False
                or _pilot_excluded(scope)
            ):
                return None
        except (OSError, ValueError, KeyError, AttributeError, TypeError, RuntimeError):
            return None
        return {
            "scope": scope,
            "names_basis": "offline_pilot",
            "inspect_names": True,
            "decision_id": None,
            "request_id": None,
        }
    try:
        return _names_projection(scope, *_verified_decision(root_for(data_dir), scope))
    except (ValueError, OSError):
        return None


def review(data_dir, scope):
    """Catalog status includes pending requests and separate profile/export guidance."""
    pending = None
    decision_id = None
    grant = None
    names = False
    try:
        root = root_for(data_dir)
        grant, decision_id, missing = _verified_decision(root, scope)
    except (ValueError, OSError):
        missing = ["An isolated offline review directory is required."]
    else:
        names = _names_projection(scope, grant, decision_id, missing) is not None
        # Browsing other requests is optional. Verification above still reads
        # the exact referenced receipt and confirmation on every request.
        try:
            pending = latest_request(root, scope)
        except (ValueError, OSError):
            missing.append("Pending request history is unavailable.")
    if pending is None and grant is None:
        missing.append("Request local review for this stored list.")
    verified = decision_id is not None
    inspect = verified and _permits_details(grant, decision_id)
    if names and not inspect:
        missing.append(
            "Only names and handles are approved. Full inspection is restricted."
        )
    export = inspect and grant.get("export") is True
    if not export:
        missing.append("Copy and download require separate export permission.")
    return {
        "stage": (
            "verified"
            if verified
            else "operator_verification"
            if grant
            else "documents"
            if pending
            else "request"
        ),
        "basis_requirement": LOCAL_BASIS,
        "inspect": inspect,
        "inspect_indexed": inspect and grant.get("inspect_indexed") is True,
        "inspect_names": names,
        "export": export,
        "scope": scope,
        "missing": missing,
        "request": pending,
        "required_fields": REQUIRED,
        "names_only_decision_fields": NAMES_REQUIRED,
        "expires_at": grant["expires_at"] if verified else None,
        "request_id": grant.get("receipt") if verified else None,
        "decision_id": decision_id,
    }


def confirm_document(data_dir, receipt, *, prompt=input):
    """Trusted terminal only. No API route can create a confirmation or grant."""
    root = root_for(data_dir)
    event = read_request(root, receipt)
    scope = {key: event[key] for key in SCOPE}
    grant, missing, digest = check_documents(root, scope)
    if missing or grant["receipt"] != receipt:
        raise ValueError(" ".join(missing) or "Receipt does not match this decision.")
    print(
        json.dumps(
            {
                **{key: grant[key] for key in DECISION_SCOPE},
                "inspect": grant.get("inspect", False),
                "inspect_indexed": grant.get("inspect_indexed", False),
                "export": grant.get("export"),
                "inspect_names": grant.get("inspect_names"),
                "effective_local_names": _permits_names(grant),
                "effective_details": _permits_details(grant, digest),
            },
            indent=2,
            ensure_ascii=True,
        )
    )
    if (
        prompt(
            "After independently verifying the referenced approval, type VERIFY and the receipt ID: "
        )
        != "VERIFY " + receipt
    ):
        raise ValueError("Confirmation cancelled.")
    _, missing, current_digest = check_documents(root, scope)
    if missing or current_digest != digest:
        raise ValueError("Decision changed during verification.")
    return write_event(
        root,
        scope,
        "operator_verified",
        decision_id=digest,
        request_id=receipt,
        operator_uid=os.getuid() if hasattr(os, "getuid") else None,
        inspect=grant.get("inspect", False),
        inspect_indexed=grant.get("inspect_indexed", False),
        inspect_names=grant.get("inspect_names", False),
        export=grant.get("export", False),
        expires_at=grant["expires_at"],
    )


def main():
    parser = argparse.ArgumentParser(
        description="Confirm an existing documented decision for one stored dataset."
    )
    parser.add_argument("receipt")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate the receipt and configured documents without granting access or writing an event.",
    )
    args = parser.parse_args()
    try:
        data_dir = Path(os.environ["TARGETFORGE_DATA_DIR"]).expanduser()
        if args.check:
            root = root_for(data_dir)
            event = read_request(root, args.receipt)
            scope = {key: event[key] for key in SCOPE}
            grant, missing, digest = check_documents(root, scope)
            if missing or grant["receipt"] != args.receipt:
                raise ValueError(
                    " ".join(missing) or "Receipt does not match this decision."
                )
            verified = review(data_dir, scope)["decision_id"] == digest
            print(
                "Operator verification recorded."
                if verified
                else "Documents match. Independent operator verification is pending."
            )
            return
        outcome = confirm_document(data_dir, args.receipt)
    except (OSError, KeyError, ValueError, EOFError) as exc:
        parser.error(
            str(exc)
            if isinstance(exc, ValueError)
            else "Check offline storage, existing confirmation and receipt."
        )
    print("Local verification recorded", outcome["receipt"])


if __name__ == "__main__":
    main()
