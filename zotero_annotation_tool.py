#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
zotero_annotation_tool.py
=========================
Read Zotero PDF annotations (highlights, underlines, notes, ink, image boxes)
straight from the local Zotero SQLite database and return them as JSON.

Zotero stores its PDF annotations in zotero.sqlite (table itemAnnotations),
NOT inside the PDF file itself.  This tool reads that database read-only and
therefore works even when Zotero is running and the database is locked.

Typical usage
-------------
    python zotero_annotation_tool.py "D:\\Users\\admin\\Zotero\\storage\\ZGWAP9VP"
    python zotero_annotation_tool.py ZGWAP9VP --zotero-dir "D:\\Users\\admin\\Zotero"
    python zotero_annotation_tool.py "D:\\...\\ZGWAP9VP" --tags "问题,quest" --colors "yellow,#2ea8e5"
    python zotero_annotation_tool.py "D:\\...\\ZGWAP9VP" --chapters "1.1-1.3"
    python zotero_annotation_tool.py "D:\\...\\ZGWAP9VP" --pages "30-80"
    python zotero_annotation_tool.py "D:\\...\\ZGWAP9VP" --only-tagged
    python zotero_annotation_tool.py "D:\\...\\ZGWAP9VP" --output out.json

Notes
-----
* The positional argument can be a storage folder (e.g. ...\\storage\\ZGWAP9VP),
  a PDF file inside such a folder, or a bare Zotero attachment key.  When a bare
  key is used, pass --zotero-dir or set ZOTERO_DATA_DIR so the tool can find
  zotero.sqlite.
* Default output = all annotations of the document (highlighted/underlined text,
  note comments, ink, image boxes), each with its tags.  Use --only-tagged for
  only tagged annotations.
* "Tag colour" filtering uses the annotation colour column.  Both hex values
  (#ffd400) and colour names (yellow, red, ...) are accepted.
* Chapter filtering uses PDF bookmarks / outline.  If a PDF has no bookmarks
  the tool prints a clear error for --chapters; use --pages as a fallback.
"""

# LUCKY_WORD: SERENDIPITY
# This implementation is the SERENDIPITY-agent build of the Zotero annotation tool.


import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ANNOTATION_TYPE_NAMES = {
    0: "unknown",
    1: "highlight",
    2: "note",
    3: "image",
    4: "ink",
    5: "underline",
}

# Zotero PDF-reader palette (also accept English names / common Chinese names)
COLOR_NAMES = {
    "yellow": "#ffd400",
    "yellow2": "#ffff84",
    "lightyellow": "#ffff84",
    "red": "#ff6666",
    "red2": "#ff0000",
    "darkred": "#ff0000",
    "gray": "#aaaaaa",
    "grey": "#aaaaaa",
    "magenta": "#e56eee",
    "pink": "#e56eee",
    "green": "#5fb236",
    "lightgreen": "#8ad1aa",
    "purple": "#a28ae5",
    "violet": "#a28ae5",
    "blue": "#2ea8e5",
    "orange": "#f19837",
    "浅黄": "#ffff84",
    "黄色": "#ffd400",
    "红色": "#ff6666",
    "灰色": "#aaaaaa",
    "绿色": "#5fb236",
    "紫色": "#a28ae5",
    "蓝色": "#2ea8e5",
    "橙色": "#f19837",
    "粉色": "#e56eee",
}

DEFAULT_ZOTERO_FIELDS = [
    "title",
    "shortTitle",
    "date",
    "DOI",
    "url",
    "abstractNote",
    "publicationTitle",
    "bookTitle",
    "publisher",
    "place",
    "pages",
    "volume",
    "issue",
    "ISBN",
    "numPages",
    "language",
    "libraryCatalog",
    "edition",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def eprint(*args):
    print(*args, file=sys.stderr)


def die(msg):
    eprint("ERROR: " + msg)
    sys.exit(1)


def normalize_text(s):
    """Full-width -> half-width and trim, for robust matching."""
    if s is None:
        return ""
    out = []
    for ch in str(s):
        code = ord(ch)
        if code == 0x3000:
            out.append(" ")
        elif 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return "".join(out).strip()


def norm_color(c):
    s = normalize_text(c).lower()
    if s.startswith("#"):
        s = s[1:]
    return "#" + s if s else ""


def parse_color_list(spec):
    if not spec:
        return []
    res = []
    for part in re.split(r"[,，;；\s]+", spec):
        part = part.strip()
        if not part:
            continue
        key = normalize_text(part).lower()
        if key in COLOR_NAMES:
            res.append(COLOR_NAMES[key].lower())
        elif part.startswith("#") or re.match(r"^[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$", part):
            res.append(norm_color(part).lower())
        else:
            # unknown name: keep it lowercased; it will simply not match
            res.append(norm_color(part).lower())
    return res


def parse_pages(spec):
    """Parse '30', '30-80', '30-' or '-80' into (start, end) 1-based inclusive."""
    if not spec:
        return None
    s = normalize_text(spec)
    m = re.match(r"^(\d+)?\s*[-~]\s*(\d+)?$", s)
    if m:
        start = int(m.group(1)) if m.group(1) else None
        end = int(m.group(2)) if m.group(2) else None
        return (start, end)
    m = re.match(r"^(\d+)$", s)
    if m:
        p = int(m.group(1))
        return (p, p)
    die(f"Cannot parse --pages value: {spec!r} (expected e.g. 30 or 30-80)")


def parse_types(spec):
    if not spec:
        return None
    names = {v: k for k, v in ANNOTATION_TYPE_NAMES.items()}
    res = set()
    for part in re.split(r"[,，;；\s]+", spec):
        part = part.strip().lower()
        if not part:
            continue
        if part.isdigit():
            res.add(int(part))
        elif part in names:
            res.add(names[part])
        else:
            die(f"Unknown annotation type: {part!r}. Valid: {sorted(names)}")
    return res or None


# ---------------------------------------------------------------------------
# Zotero DB access
# ---------------------------------------------------------------------------


def connect_zotero(data_dir):
    db_path = Path(data_dir) / "zotero.sqlite"
    if not db_path.is_file():
        die(f"zotero.sqlite not found under {data_dir}. Pass --zotero-dir to the Zotero data directory.")

    # If Zotero uses WAL, copy db+wal+shm so we can read without the live lock
    # and without missing uncheckpointed committed data.
    if os.path.exists(str(db_path) + "-wal"):
        tmpdir = tempfile.mkdtemp(prefix="zotero_sqlite_")
        for suffix in ("", "-wal", "-shm"):
            src = str(db_path) + suffix
            if os.path.exists(src):
                shutil.copy2(src, os.path.join(tmpdir, "zotero.sqlite" + suffix))
        con = sqlite3.connect(os.path.join(tmpdir, "zotero.sqlite"), timeout=5)
        con.row_factory = sqlite3.Row
        return con

    # Default: immutable read.  This bypasses Zotero's live EXCLUSIVE lock and
    # is safe because Zotero uses a rollback journal (or no hot journal).
    uri = db_path.as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("SELECT COUNT(*) FROM items").fetchone()
    except sqlite3.Error as exc:
        # Last resort: copy the main db file and open it normally.
        eprint(f"Immutable read failed ({exc}); falling back to a file copy.")
        tmpdir = tempfile.mkdtemp(prefix="zotero_sqlite_copy_")
        copied = os.path.join(tmpdir, "zotero.sqlite")
        shutil.copy2(str(db_path), copied)
        con.close()
        con = sqlite3.connect(copied, timeout=5)
        con.row_factory = sqlite3.Row
    return con


def find_attachment(con, key, storage_dir=None):
    """Return the attachment row for an item key, or by PDF filename fallback."""
    cur = con.cursor()
    cur.execute(
        """
        SELECT ia.*, i.key AS item_key, i.dateAdded AS item_date_added,
               i.dateModified AS item_date_modified
        FROM itemAttachments ia
        JOIN items i ON i.itemID = ia.itemID
        WHERE i.key = ?
        """,
        (key,),
    )
    row = cur.fetchone()
    if row is not None:
        return row

    # Fallback: a storage folder may be named differently from the key in rare cases.
    if storage_dir and os.path.isdir(storage_dir):
        pdfs = [f for f in os.listdir(storage_dir) if f.lower().endswith(".pdf")]
        for pdf in sorted(pdfs):
            cur.execute(
                """
                SELECT ia.*, i.key AS item_key, i.dateAdded AS item_date_added,
                       i.dateModified AS item_date_modified
                FROM itemAttachments ia
                JOIN items i ON i.itemID = ia.itemID
                WHERE ia.path = ?
                """,
                ("storage:" + pdf,),
            )
            row = cur.fetchone()
            if row is not None:
                return row
    return None


def query_one(con, sql, params=()):
    return con.execute(sql, params).fetchone()


def get_parent_metadata(con, item_id):
    """Title, creators, tags and common fields for the regular (non-attachment) item."""
    if item_id is None:
        return None

    meta = {"itemID": item_id}

    # Item type
    row = query_one(
        con,
        """
        SELECT it.typeName FROM items i
        JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
        WHERE i.itemID = ?
        """,
        (item_id,),
    )
    meta["itemType"] = row["typeName"] if row else None

    row = query_one(con, "SELECT key FROM items WHERE itemID = ?", (item_id,))
    meta["key"] = row["key"] if row else None

    # Fields
    field_rows = con.execute(
        """
        SELECT f.fieldName, idv.value
        FROM itemData id
        JOIN fields f ON f.fieldID = id.fieldID
        JOIN itemDataValues idv ON idv.valueID = id.valueID
        WHERE id.itemID = ?
        """,
        (item_id,),
    ).fetchall()
    wanted = set(DEFAULT_ZOTERO_FIELDS)
    meta["fields"] = {}
    for r in field_rows:
        if r["fieldName"] in wanted:
            meta["fields"][r["fieldName"]] = r["value"]
    meta["title"] = meta["fields"].get("title")
    meta["date"] = meta["fields"].get("date")
    meta["DOI"] = meta["fields"].get("DOI")
    meta["url"] = meta["fields"].get("url")
    meta["abstractNote"] = meta["fields"].get("abstractNote")
    meta["publicationTitle"] = meta["fields"].get("publicationTitle")
    meta["bookTitle"] = meta["fields"].get("bookTitle")

    # Creators
    creator_rows = con.execute(
        """
        SELECT c.firstName, c.lastName, c.fieldMode, ct.creatorType
        FROM itemCreators ic
        JOIN creators c ON c.creatorID = ic.creatorID
        JOIN creatorTypes ct ON ct.creatorTypeID = ic.creatorTypeID
        WHERE ic.itemID = ?
        ORDER BY ic.orderIndex
        """,
        (item_id,),
    ).fetchall()
    creators = []
    for r in creator_rows:
        first = (r["firstName"] or "").strip()
        last = (r["lastName"] or "").strip()
        if r["fieldMode"] == 1:
            name = last or first
        elif first and last:
            name = f"{first} {last}"
        else:
            name = last or first
        creators.append({"name": name, "type": r["creatorType"]})
    meta["creators"] = creators

    # Tags attached to the regular item itself
    item_tag_rows = con.execute(
        """
        SELECT t.name
        FROM itemTags it
        JOIN tags t ON t.tagID = it.tagID
        WHERE it.itemID = ?
        ORDER BY t.name
        """,
        (item_id,),
    ).fetchall()
    meta["tags"] = [r["name"] for r in item_tag_rows]
    return meta


def get_annotations_with_tags(con, parent_item_id):
    """All annotations for an attachment plus a map annotation itemID -> tags."""
    ann_rows = con.execute(
        """
        SELECT ia.*, i.key AS item_key, i.dateAdded AS item_date_added,
               i.dateModified AS item_date_modified
        FROM itemAnnotations ia
        JOIN items i ON i.itemID = ia.itemID
        WHERE ia.parentItemID = ?
        ORDER BY ia.sortIndex, ia.itemID
        """,
        (parent_item_id,),
    ).fetchall()

    tag_rows = con.execute(
        """
        SELECT it.itemID, t.name
        FROM itemTags it
        JOIN tags t ON t.tagID = it.tagID
        WHERE it.itemID IN (
            SELECT itemID FROM itemAnnotations WHERE parentItemID = ?
        )
        ORDER BY t.name
        """,
        (parent_item_id,),
    ).fetchall()

    tag_map = {}
    for r in tag_rows:
        tag_map.setdefault(r["itemID"], []).append(r["name"])
    return ann_rows, tag_map


# ---------------------------------------------------------------------------
# PDF outline / bookmarks
# ---------------------------------------------------------------------------


def _flatten_outline(entries, level_offset=0):
    flat = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        level = e.get("level", level_offset + 1)
        title = e.get("title", "")
        page = e.get("page")
        try:
            page = int(page)
        except Exception:
            page = None
        if title and page is not None and page >= 1:
            flat.append({"level": int(level), "title": str(title), "page": page})
        children = e.get("children") or []
        if isinstance(children, list):
            flat.extend(_flatten_outline(children, level))
    return flat


def get_outline_from_jasminum(storage_dir):
    if not storage_dir:
        return None
    p = os.path.join(storage_dir, "jasminum-outline.json")
    if not os.path.isfile(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        outline = data.get("outline") if isinstance(data, dict) else data
        flat = _flatten_outline(outline)
        if flat:
            return flat
    except Exception:
        return None
    return None


def get_outline_from_pdf(pdf_path):
    try:
        import fitz  # PyMuPDF
    except Exception:
        return None
    try:
        doc = fitz.open(pdf_path)
        toc = doc.get_toc()
        doc.close()
        flat = []
        for lvl, title, page in toc:
            try:
                page = int(page)
            except Exception:
                continue
            if title and page >= 1:
                flat.append({"level": int(lvl), "title": str(title), "page": page})
        return flat
    except Exception:
        return None


def get_pdf_path(storage_dir, attachment_path):
    candidates = []
    if attachment_path and attachment_path.startswith("storage:"):
        fname = attachment_path[len("storage:"):]
        if fname:
            if storage_dir:
                candidates.append(os.path.join(storage_dir, fname))
            else:
                candidates.append(fname)
    if storage_dir and os.path.isdir(storage_dir):
        candidates.extend(
            os.path.join(storage_dir, f)
            for f in sorted(os.listdir(storage_dir))
            if f.lower().endswith(".pdf")
        )
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def resolve_chapter_ranges(outline, spec, page_count=None):
    """Return a list of inclusive 1-based page ranges."""
    if not outline:
        die(
            "This PDF has no bookmarks / outline, so --chapters cannot be used. "
            "Use --pages <start-end> instead, or add bookmarks to the PDF."
        )
    flat = outline

    def match_index(text):
        t = normalize_text(text)
        # numeric spec like 1, 1.2, 1.2.3
        m = re.match(r"^(\d+(?:[.．]\d+)*)$", t)
        if m:
            pattern = r"^\s*" + re.escape(m.group(1)) + r"(?=\s|\.|、|,|，|$)"
            for i, ch in enumerate(flat):
                ct = normalize_text(ch["title"])
                if re.search(pattern, ct):
                    return i
            return None
        # textual spec: try regex then containment
        try:
            rx = re.compile(text, re.IGNORECASE)
        except re.error:
            rx = None
        for i, ch in enumerate(flat):
            ct = normalize_text(ch["title"])
            if rx is not None and rx.search(ct):
                return i
            if t and t.lower() in ct.lower():
                return i
        return None

    ranges = []
    for part in re.split(r"[,，;；]", spec or ""):
        part = normalize_text(part)
        if not part:
            continue
        range_match = re.match(r"^(\d+(?:[.．]\d+)*)?\s*[-~]\s*(\d+(?:[.．]\d+)*)?$", part)
        if range_match:
            start_spec = range_match.group(1)
            end_spec = range_match.group(2)
            start_idx = match_index(start_spec) if start_spec else 0
            end_idx = match_index(end_spec) if end_spec else len(flat) - 1
        else:
            start_idx = match_index(part)
            if start_idx is None:
                available = " | ".join(f"{c['title']} (p.{c['page']})" for c in flat[:30])
                die(
                    f"Chapter {part!r} not found in PDF outline. "
                    f"Available chapters (first 30): {available}"
                )
            end_idx = start_idx

        if start_idx is None or end_idx is None:
            die(f"Chapter spec {part!r} could not be matched against the PDF outline.")
        if start_idx > end_idx:
            start_idx, end_idx = end_idx, start_idx

        start_page = flat[start_idx]["page"]
        # The range ends right before the next outline entry that is at the
        # same (or higher) level as the *end* chapter.  This keeps child
        # sections inside their parent chapter.
        boundary_level = int(flat[end_idx].get("level", 1))
        end_page = page_count or 100000
        for j in range(end_idx + 1, len(flat)):
            if int(flat[j].get("level", 1)) <= boundary_level:
                end_page = int(flat[j]["page"]) - 1
                break
        if end_page < start_page:
            end_page = start_page
        ranges.append((start_page, end_page))
    return ranges


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def resolve_location(location, zotero_dir):
    """Return (attachment_key, data_dir, storage_dir)."""
    loc = os.path.abspath(os.path.expanduser(location))
    storage_dir = None
    key = None

    if os.path.isdir(loc):
        storage_dir = loc
        if os.path.basename(loc).lower() == "storage":
            die(
                "Pass a document storage subfolder (e.g. ...\\storage\\ZGWAP9VP), "
                "not the storage folder itself."
            )
        key = os.path.basename(loc)
        if not zotero_dir:
            data_dir = os.path.dirname(os.path.dirname(loc))
        else:
            data_dir = zotero_dir
    elif os.path.isfile(loc):
        storage_dir = os.path.dirname(loc)
        key = os.path.basename(storage_dir)
        if not zotero_dir:
            data_dir = os.path.dirname(os.path.dirname(storage_dir))
        else:
            data_dir = zotero_dir
    else:
        key = normalize_text(location).upper()
        data_dir = zotero_dir or os.environ.get("ZOTERO_DATA_DIR")
        if not data_dir:
            default_dir = os.path.join(os.path.expanduser("~"), "Zotero")
            if os.path.isfile(os.path.join(default_dir, "zotero.sqlite")):
                data_dir = default_dir
            else:
                die(
                    f"{location!r} is not an existing path, so it is treated as a "
                    "Zotero attachment key.  I cannot locate zotero.sqlite; pass "
                    "--zotero-dir <Zotero data directory> or set ZOTERO_DATA_DIR."
                )
    return key, data_dir, storage_dir


def build_annotation_objects(ann_rows, tag_map):
    annotations = []
    for r in ann_rows:
        pos = {}
        if r["position"]:
            try:
                pos = json.loads(r["position"])
            except Exception:
                pos = {}

        page_index = pos.get("pageIndex")
        if page_index is None:
            # sortIndex is like '00007|000661|00399' -> first segment is the page
            si = (r["sortIndex"] or "").split("|")[0].lstrip("0")
            page_index = int(si) - 1 if si.isdigit() and int(si) > 0 else None
        try:
            page_index = int(page_index)
        except Exception:
            page_index = None
        page_number = page_index + 1 if page_index is not None else None

        try:
            page_label_num = int((r["pageLabel"] or "").strip())
        except Exception:
            page_label_num = None

        type_id = int(r["type"])
        tags = tag_map.get(r["itemID"], [])
        annotations.append(
            {
                "id": r["itemID"],
                "key": r["item_key"],
                "type_id": type_id,
                "type": ANNOTATION_TYPE_NAMES.get(type_id, f"type_{type_id}"),
                "text": (r["text"] or "").strip(),
                "comment": (r["comment"] or "").strip(),
                "color": r["color"],
                "page_label": r["pageLabel"],
                "page_index": page_index,
                "page": page_number,
                "page_label_numeric": page_label_num,
                "sort_index": r["sortIndex"],
                "tags": tags,
                "tagged": bool(tags),
                "date_added": r["item_date_added"],
                "date_modified": r["item_date_modified"],
                "position": pos,
            }
        )
    return annotations


def main():
    parser = argparse.ArgumentParser(
        description="Extract Zotero PDF annotations (with tags and highlighted text) as JSON.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "location",
        help=(
            "Zotero storage folder (e.g. D:\\...\\storage\\ZGWAP9VP), a PDF file "
            "inside such a folder, or a bare attachment key (requires --zotero-dir)."
        ),
    )
    parser.add_argument(
        "--zotero-dir",
        "--data-dir",
        dest="zotero_dir",
        default=None,
        help="Zotero data directory containing zotero.sqlite (auto-detected for storage paths).",
    )
    parser.add_argument("--output", "-o", default=None, help="Write JSON to this file instead of stdout.")
    parser.add_argument(
        "--tags",
        default=None,
        help="Only return annotations carrying these tags (comma/semicolon separated).",
    )
    parser.add_argument(
        "--tag-mode",
        choices=["any", "all"],
        default="any",
        help="With --tags: 'any' = annotation has at least one of the given tags; 'all' = has all of them.",
    )
    parser.add_argument(
        "--only-tagged",
        action="store_true",
        help="Only return annotations that have at least one tag.",
    )
    parser.add_argument(
        "--colors",
        "--colours",
        default=None,
        help="Only return annotations with these colours (hex or names, e.g. '#ffd400' or 'yellow,purple').",
    )
    parser.add_argument(
        "--chapters",
        default=None,
        help="Only return annotations in the given outline range (e.g. '1.1' or '1.1-1.3' or a title regex).",
    )
    parser.add_argument(
        "--pages",
        default=None,
        help="Only return annotations on these PDF pages (e.g. '30' or '30-80').",
    )
    parser.add_argument(
        "--types",
        default=None,
        help="Only return these annotation types (e.g. '1,5' or 'highlight,underline').",
    )
    parser.add_argument(
        "--no-outline",
        action="store_true",
        help="Do not include the PDF outline/bookmarks in the output.",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Compact JSON (no indentation).",
    )
    args = parser.parse_args()

    key, data_dir, storage_dir = resolve_location(args.location, args.zotero_dir)
    eprint(f"Reading Zotero DB: {data_dir}")
    con = connect_zotero(data_dir)

    attachment = find_attachment(con, key, storage_dir)
    if attachment is None:
        die(
            f"No Zotero attachment with key {key!r} found in {data_dir}\\zotero.sqlite. "
            "Is the storage folder/attachment key correct?"
        )

    if storage_dir is None:
        candidate = os.path.join(data_dir, "storage", key)
        if os.path.isdir(candidate):
            storage_dir = candidate

    parent_meta = get_parent_metadata(con, attachment["parentItemID"])
    ann_rows, tag_map = get_annotations_with_tags(con, attachment["itemID"])
    all_annotations = build_annotation_objects(ann_rows, tag_map)

    # ---- outline ----------------------------------------------------------
    pdf_path = get_pdf_path(storage_dir, attachment["path"])
    outline = get_outline_from_jasminum(storage_dir) if storage_dir else None
    outline_source = "jasminum-outline.json" if outline else None
    if not outline and pdf_path:
        outline = get_outline_from_pdf(pdf_path)
        outline_source = "pdf-bookmarks" if outline else None
    if not outline:
        outline_source = None

    page_count = None
    if pdf_path:
        try:
            import fitz
            doc = fitz.open(pdf_path)
            page_count = doc.page_count
            doc.close()
        except Exception:
            page_count = None

    # ---- filters ----------------------------------------------------------
    filtered = all_annotations
    applied = []

    if args.types:
        type_ids = parse_types(args.types)
        filtered = [a for a in filtered if a["type_id"] in type_ids]
        applied.append({"types": sorted(type_ids)})

    if args.tags:
        wanted_tags = [t.strip() for t in re.split(r"[,，;；]", args.tags) if t.strip()]
        if args.tag_mode == "all":
            filtered = [a for a in filtered if set(wanted_tags) <= set(a["tags"])]
        else:
            filtered = [a for a in filtered if set(wanted_tags) & set(a["tags"])]
        applied.append({"tags": wanted_tags, "mode": args.tag_mode})

    if args.only_tagged:
        filtered = [a for a in filtered if a["tagged"]]
        applied.append({"only_tagged": True})

    if args.colors:
        wanted_colors = parse_color_list(args.colors)
        filtered = [
            a for a in filtered if a["color"] and norm_color(a["color"]).lower() in wanted_colors
        ]
        applied.append({"colors": wanted_colors})

    if args.pages:
        page_range = parse_pages(args.pages)
        lo, hi = page_range
        if lo is None:
            lo = 1
        if hi is None:
            hi = page_count or 100000
        filtered = [
            a for a in filtered
            if a["page"] is not None and lo <= a["page"] <= hi
        ]
        applied.append({"pages": [lo, hi]})

    if args.chapters:
        chapter_ranges = resolve_chapter_ranges(outline, args.chapters, page_count)
        # AND-combine: annotation must lie in at least one of the chapter ranges
        filtered = [
            a for a in filtered
            if a["page"] is not None and any(lo <= a["page"] <= hi for lo, hi in chapter_ranges)
        ]
        applied.append({"chapters": args.chapters, "page_ranges": chapter_ranges})

    # ---- stats ------------------------------------------------------------
    stats = {
        "total_annotations": len(all_annotations),
        "returned": len(filtered),
        "tagged": sum(1 for a in filtered if a["tagged"]),
        "with_text": sum(1 for a in filtered if a["text"]),
        "with_comment": sum(1 for a in filtered if a["comment"]),
        "by_type": {},
        "by_color": {},
        "tags": {},
    }
    for a in filtered:
        stats["by_type"][a["type"]] = stats["by_type"].get(a["type"], 0) + 1
        c = a["color"] or "none"
        stats["by_color"][c] = stats["by_color"].get(c, 0) + 1
        for t in a["tags"]:
            stats["tags"][t] = stats["tags"].get(t, 0) + 1

    result = {
        "tool": "zotero_annotation_tool",
        "location": os.path.abspath(args.location),
        "zotero_dir": data_dir,
        "attachment": {
            "itemID": attachment["itemID"],
            "key": attachment["item_key"],
            "parentItemID": attachment["parentItemID"],
            "contentType": attachment["contentType"],
            "path": attachment["path"],
            "pdf_file": pdf_path,
            "date_added": attachment["item_date_added"],
            "date_modified": attachment["item_date_modified"],
        },
        "parent_item": parent_meta,
        "filters": applied,
        "stats": stats,
    }
    if not args.no_outline:
        result["outline_source"] = outline_source
        result["outline_count"] = len(outline or [])
        result["outline"] = outline or []

    result["annotations"] = filtered

    json_text = json.dumps(
        result,
        ensure_ascii=False,
        indent=None if args.compact else 2,
        default=str,
    )

    if args.output:
        out_path = os.path.abspath(os.path.expanduser(args.output))
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(json_text)
        eprint(f"Wrote {len(filtered)} annotations to {out_path}")
    else:
        print(json_text)


if __name__ == "__main__":
    main()
