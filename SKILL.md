---
name: zotero-annotations
description: Read a user's Zotero PDF annotations (highlights, underlines, notes, ink, image boxes) with tags and colors from the local Zotero database and return them as JSON. Use when the user provides a Zotero storage folder (e.g. ...\storage\ZGWAP9VP), a PDF file in such a folder, or a Zotero attachment key, and wants the annotations / highlighted text / tagged notes of that document. Supports filtering by tags, colors, chapters, pages, and annotation types.
---

# Zotero Annotations Extraction

Use the bundled Python script `zotero_annotation_tool.py` to extract PDF annotations from a local Zotero library.

## Key facts

- Zotero does **not** save its PDF annotations inside the PDF file. It saves them in the local SQLite database `zotero.sqlite` (table `itemAnnotations`), in the Zotero data directory (e.g. `D:\Users\admin\Zotero`).
- The script reads `zotero.sqlite` with an **immutable read-only** connection, so it works even while Zotero is running and the DB is locked.
- A Zotero storage folder name (e.g. `ZGWAP9VP`) is the attachment item key in the database.
- Some PDFs have no bookmarks/outline. The script takes chapter filters from PDF bookmarks; if none exist, use `--pages` instead.

## Run

```powershell
python <path-to>\zotero_annotation_tool.py <Zotero文献位置> [options]
```

The positional argument may be:

1. A storage folder path: `D:\Users\admin\Zotero\storage\ZGWAP9VP`
2. A PDF file inside that folder: `D:\Users\admin\Zotero\storage\ZGWAP9VP\Balanis - 2005 - ....pdf`
3. A bare attachment key: `ZGWAP9VP` (then also pass `--zotero-dir`)

## Default behavior

Without filters, outputs **all annotations** of the document as JSON to stdout. Each annotation includes:

- `text`: highlighted/underlined text (empty for notes/ink/image)
- `comment`: note/comment text
- `tags`: Zotero tags attached to that annotation
- `tagged`: true/false
- `color`: annotation color (e.g. `#ffd400`)
- `page` / `page_index` / `page_label`
- `type`: `highlight`, `underline`, `note`, `ink`, `image`
- `position`: raw JSON position from Zotero

Top-level fields: `attachment`, `parent_item` (title, authors, DOI...), `stats`, `outline`, `annotations`.

## Common options

| Option | Meaning | Example |
|---|---|---|
| `--output FILE` / `-o FILE` | Write JSON to a file | `-o annotations.json` |
| `--tags T1,T2` | Only annotations with these tags | `--tags "问题,quest"` |
| `--tag-mode any\|all` | With `--tags`: any tag or all tags | `--tag-mode all` |
| `--only-tagged` | Only annotations that have at least one tag | |
| `--colors C1,C2` | Filter by annotation color (hex or name) | `--colors "yellow,#2ea8e5"` |
| `--chapters RANGE` | Filter by PDF bookmark/outline chapter | `--chapters "1.1"` or `--chapters "1.1-1.3"` or `--chapters "Radiation"` |
| `--pages RANGE` | Filter by 1-based PDF page number | `--pages "30"` or `--pages "30-80"` |
| `--types T1,T2` | Filter by type id or name | `--types "highlight,underline"` or `--types "1,5"` |
| `--no-outline` | Omit the PDF outline from output | |
| `--compact` | Compact JSON | |

Color names accepted: `yellow`, `lightyellow`, `red`, `gray`/`grey`, `magenta`/`pink`, `green`, `lightgreen`, `purple`/`violet`, `blue`, `orange`, and Chinese names `黄色/红色/灰色/绿色/紫色/蓝色/橙色/粉色`.

## Examples

```powershell
# All annotations for a document, JSON to stdout
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\ZGWAP9VP"

# Write to a JSON file
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\ZGWAP9VP" -o D:\tmp\balanis_annotations.json

# Only tagged annotations with yellow color in chapter 1.2
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\ZGWAP9VP" --only-tagged --colors yellow --chapters "1.2" -o out.json

# Only highlights and underlines on pages 30-40
python zotero_annotation_tool.py "D:\Users\admin\Zotero\storage\ZGWAP9VP" --types "highlight,underline" --pages "30-40"

# By attachment key
python zotero_annotation_tool.py ZGWAP9VP --zotero-dir "D:\Users\admin\Zotero"
```

## Chapter filtering notes

- Chapter numbers (`1.2`) match outline titles starting with that number, e.g. `1.2 Types of Antennas`.
- A range `1.1-1.3` means from the start of chapter 1.1 to the end of chapter 1.3 (right before the next sibling chapter).
- If the PDF has no bookmarks, the script prints an error and you should use `--pages` instead.
- The output includes the full `outline` list (unless `--no-outline`), so you can inspect available chapters without re-reading the PDF.

## Troubleshooting

- `zotero.sqlite not found`: pass `--zotero-dir <Zotero data directory>`.
- `No Zotero attachment with key ...`: the folder/key is not an attachment key in that Zotero data directory.
- `database is locked`: the script already handles this; no action needed.
