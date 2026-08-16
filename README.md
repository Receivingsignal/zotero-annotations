# Zotero Annotations Tool

> 🍀 **LUCKY WORD: `SERENDIPITY`** — this implementation is marked with the word *serendipity* to identify it as the **SERENDIPITY-agent build**.

Extract Zotero PDF annotations (highlights, underlines, notes, ink, image boxes) directly from the local Zotero SQLite database as clean JSON — no Zotero GUI interaction needed, and it works even while Zotero is running and locking `zotero.sqlite`.

## Why not read the PDF?

Zotero does **not** store its PDF annotations inside the PDF file. It stores them in `zotero.sqlite` (table `itemAnnotations`). This tool opens that database with an immutable read-only connection and joins annotation rows with tags, colors, parent item metadata, and PDF bookmarks.

## Features

- Accepts:
  - a Zotero storage folder path, e.g. `D:\Users\admin\Zotero\storage\ZGWAP9VP`
  - a PDF file inside such a folder
  - a bare Zotero attachment key (with `--zotero-dir`)
- Default: returns **all annotations** for the document with `text`, `comment`, `tags`, `color`, `page`, `type`, and raw `position`.
- Filters:
  - `--tags "问题,quest"` / `--tag-mode any|all` / `--only-tagged`
  - `--colors "yellow,#2ea8e5"` (annotation highlight color, hex or name)
  - `--chapters "1.1"` / `--chapters "1.1-1.3"` / `--chapters "第2章"` / title regex
  - `--pages "30-80"`
  - `--types "highlight,underline"`
- Chapter filtering uses PDF bookmarks / outline:
  - first tries `jasminum-outline.json` if present
  - otherwise reads the PDF outline with PyMuPDF
  - if the PDF has no bookmarks, it suggests `--pages` as a fallback
- Reads the DB safely while Zotero is running (immutable read; WAL-aware fallback)
- Outputs JSON to stdout or `--output file.json`

## Quick start

```powershell
# all annotations of a document
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\ZGWAP9VP"

# write JSON to a file
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\ZGWAP9VP" -o annotations.json

# by attachment key
python zotero_annotation_tool.py ZGWAP9VP --zotero-dir "D:\Users\admin\Zotero"

# only tagged yellow highlights in chapter 1.2
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\ZGWAP9VP" --only-tagged --colors yellow --chapters "1.2"
```

## Output shape

```json
{
  "tool": "zotero_annotation_tool",
  "zotero_dir": "D:\\Users\\admin\\Zotero",
  "attachment": { "itemID": 1027, "key": "ZGWAP9VP", "path": "storage:...pdf", "pdf_file": "...", "parentItemID": 1028 },
  "parent_item": { "title": "...", "creators": [...], "DOI": "...", "tags": [...] },
  "filters": [],
  "stats": { "total_annotations": 118, "returned": 118, "tagged": 0, "by_type": {}, "by_color": {}, "tags": {} },
  "outline_source": "jasminum-outline.json",
  "outline_count": 181,
  "outline": [ { "level": 1, "title": "1. Antennas", "page": 28 } ],
  "annotations": [
    {
      "id": 1051,
      "key": "QH9RMVZ3",
      "type_id": 1,
      "type": "highlight",
      "text": "highlighted text",
      "comment": "",
      "color": "#ffd400",
      "page_label": "8",
      "page_index": 7,
      "page": 8,
      "tags": [],
      "tagged": false,
      "date_modified": "2026-08-02 10:09:03",
      "position": { "pageIndex": 7, "rects": [[...]] }
    }
  ]
}
```

Annotation type mapping: `1=highlight`, `2=note`, `3=image`, `4=ink`, `5=underline`.

## Color names

`yellow`, `lightyellow`, `red`, `gray`/`grey`, `magenta`/`pink`, `green`, `lightgreen`, `purple`/`violet`, `blue`, `orange`, and Chinese `黄色/红色/灰色/绿色/紫色/蓝色/橙色/粉色`.

## Agent skill

`SKILL.md` is a ready-to-use skill card for agents. It describes when and how to invoke this tool, with examples and troubleshooting.

## Requirements

- Python 3.9+
- Optional: PyMuPDF (`pip install pymupdf`) for PDF-bookmark extraction and page count. Without it, `--chapters` still works when `jasminum-outline.json` exists, and `--pages` still works.

## License

MIT
