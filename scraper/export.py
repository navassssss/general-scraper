"""Save results as JSON or CSV."""
from __future__ import annotations

import csv
import io
import json


def to_json(result: dict, indent: int = 2) -> str:
    return json.dumps(result, ensure_ascii=False, indent=indent)


def _flat(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return " | ".join(_flat(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def csv_rows(result: dict) -> tuple[list[str], list[dict]]:
    """Rows for CSV.

    With an item selector, one row per item (plus its page URL).
    Otherwise one row per page with a summary and any custom fields.
    """
    pages = result.get("pages", [])
    if any("items" in p for p in pages):
        rows, cols = [], ["page_url"]
        for p in pages:
            for item in p.get("items", []):
                row = {"page_url": p["url"]}
                for k, v in item.items():
                    if k not in cols:
                        cols.append(k)
                    row[k] = _flat(v)
                rows.append(row)
        return cols, rows

    cols = ["url", "status", "depth", "title", "description", "language",
            "word_count", "links", "images", "tables", "text"]
    rows = []
    for p in pages:
        row = {
            "url": p.get("url"), "status": p.get("status"), "depth": p.get("depth"),
            "title": p.get("title"), "description": p.get("description"),
            "language": p.get("language"), "word_count": p.get("word_count"),
            "links": len(p.get("links", [])), "images": len(p.get("images", [])),
            "tables": len(p.get("tables", [])), "text": (p.get("text") or "")[:2000],
        }
        for name, values in (p.get("fields") or {}).items():
            if name not in cols:
                cols.append(name)
            row[name] = _flat(values)
        rows.append(row)
    return cols, rows


def to_csv(result: dict) -> str:
    cols, rows = csv_rows(result)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    return buf.getvalue()
