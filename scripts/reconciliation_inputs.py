#!/usr/bin/env python3
"""Normalize audit references written by old and new content-review batches."""


def identity_reference(value):
    """Return ``(aid, item_id)`` for a scalar or mapping audit reference.

    Historical batches stored ``existing_identity_rechecks`` as a list of AID
    integers.  Newer batches may store objects with ``aid`` and ``id``.  Audit
    metadata is deliberately accepted in both shapes; it must never abort a
    full corpus reconciliation.
    """
    if isinstance(value, dict):
        aid = value.get("aid")
        item_id = value.get("id")
    elif isinstance(value, (str, int)) and not isinstance(value, bool):
        aid = value
        item_id = None
    else:
        return "", None
    return str(aid or "").strip(), item_id
