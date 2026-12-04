"""Extractors: txt / docx / pptx / pdf-text + logical paragraph splitting.

Contract: each returns list[(text, page_no|None)].
- word/txt: split on paragraph breaks / blank lines, drop empties
- ppt: one paragraph per slide
- pdf: logical paragraphs per page, preserving page_no (no cross-page merge)
"""
from __future__ import annotations

import re
import statistics
from pathlib import Path

ENCODINGS = ["utf-8-sig", "utf-8", "cp950", "big5", "gbk", "cp1252"]

_VERT_TO_HORIZ = str.maketrans({
    "﹁": "「", "﹂": "」", "﹃": "『", "﹄": "』",
    "︵": "（", "︶": "）", "︽": "《", "︾": "》",
    "︿": "〈", "﹀": "〉", "︻": "【", "︼": "】",
})

_SPEAKER_HEAD = re.compile(r"^(?:[\u4e00-\u9fff]{2,6}(?:曰|慈示|慈悲)|象曰)[：:]")
_HEADING_HEAD = re.compile(
    r"^(?:[壹貳參肆伍陸柒捌玖拾]、|[一二三四五六七八九十]+、|[（(][一二三四五六七八九十]+[）)]|\d{1,3}[.．、])"
)


def split_blank_lines(text: str) -> list[str]:
    parts = [p.strip() for p in text.replace("\r\n", "\n").split("\n")]
    paras, buf = [], []
    for line in parts:
        if line:
            buf.append(line)
        elif buf:
            paras.append("\n".join(buf))
            buf = []
    if buf:
        paras.append("\n".join(buf))
    return [p for p in paras if p]


def extract_txt(path: str | Path) -> list[tuple[str, None]]:
    raw: str | None = None
    data = Path(path).read_bytes()
    for enc in ENCODINGS:
        try:
            raw = data.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if raw is None:
        raw = data.decode("utf-8", errors="replace")
    return [(p, None) for p in split_blank_lines(raw)]


def extract_docx(path: str | Path) -> list[tuple[str, None]]:
    from docx import Document
    doc = Document(str(path))
    return [(p.text.strip(), None) for p in doc.paragraphs if p.text.strip()]


def extract_pptx(path: str | Path) -> list[tuple[str, int]]:
    from pptx import Presentation
    prs = Presentation(str(path))
    out = []
    for i, slide in enumerate(prs.slides, start=1):
        texts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                t = shape.text.strip()
                if t:
                    texts.append(t)
            if shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        texts.append(" ".join(cells))
        if texts:
            out.append(("\n".join(texts), i))
    return out


def pdf_has_text_page(page) -> bool:
    return len((page.get_text() or "").strip()) > 20


def _join_inline(a: str, b: str) -> str:
    if not a:
        return b
    if not b:
        return a
    if a[-1].isascii() and a[-1].isalnum() and b[0].isascii() and b[0].isalnum():
        return a + " " + b
    return a + b


def _extract_pdf_page_paragraphs(page) -> list[str]:
    """Split a text-based PDF page into logical paragraphs using span geometry."""
    spans: list[dict] = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for s in line.get("spans", []):
                txt = s.get("text", "")
                if not txt or not txt.strip():
                    continue
                spans.append({
                    "y": round(s["origin"][1], 2),
                    "x0": round(s["bbox"][0], 2),
                    "x1": round(s["bbox"][2], 2),
                    "size": round(s["size"], 2),
                    "font": s.get("font", ""),
                    "text": txt,
                })
    if not spans:
        return []

    spans.sort(key=lambda s: (s["y"], s["x0"]))
    rows: list[list[dict]] = []
    for s in spans:
        if rows and abs(s["y"] - rows[-1][-1]["y"]) <= 3.0:
            rows[-1].append(s)
        else:
            rows.append([s])

    page_h = float(page.rect.height) or 800.0
    body_size = statistics.median(s["size"] for s in spans)

    lines: list[dict] = []
    for row in rows:
        row.sort(key=lambda s: s["x0"])
        txt = ""
        for s in row:
            txt = _join_inline(txt, s["text"].strip())
        if not txt:
            continue
        y = statistics.mean(s["y"] for s in row)
        size = max(s["size"] for s in row)
        # Drop tiny running headers/footers at extreme top/bottom
        if (y < page_h * 0.08 or y > page_h * 0.92) and size < body_size * 0.85:
            continue
        fonts = [s["font"] for s in row for _ in range(max(1, len(s["text"])))]
        lines.append({
            "y": y,
            "x0": row[0]["x0"],
            "x1": max(s["x1"] for s in row),
            "size": size,
            "font": statistics.mode(fonts) if fonts else "",
            "text": txt,
        })

    if not lines:
        return []

    xs = sorted(l["x0"] for l in lines)
    left_margin = xs[max(0, int(len(xs) * 0.2))]
    x1s = sorted(l["x1"] for l in lines)
    right_margin = x1s[min(len(x1s) - 1, int(len(x1s) * 0.85))]
    deltas = [b["y"] - a["y"] for a, b in zip(lines, lines[1:]) if 0 < b["y"] - a["y"] < body_size * 2.5]
    pitch = statistics.median(deltas) if deltas else body_size * 1.4

    groups: list[list[dict]] = []
    cur: list[dict] = []
    for ln in lines:
        if cur:
            prev = cur[-1]
            t = ln["text"].lstrip("　 ")
            has_hanging = len(cur) >= 2 and (cur[1]["x0"] - cur[0]["x0"]) > body_size * 0.5
            new_para = False
            if abs(ln["size"] - prev["size"]) > 0.6 or ln["font"] != prev["font"]:
                new_para = True
            elif pitch and (ln["y"] - prev["y"]) > pitch * 1.5:
                new_para = True
            elif has_hanging and abs(ln["x0"] - cur[0]["x0"]) <= 2.5:
                new_para = True
            elif (ln["x0"] - left_margin) >= body_size * 1.2 and (prev["x0"] - left_margin) < body_size * 0.6 and (
                prev["text"][-1] in "。！？：」』" or prev["x1"] < right_margin - body_size * 2.5
            ):
                new_para = True
            elif _SPEAKER_HEAD.match(t) or _HEADING_HEAD.match(t):
                new_para = True
            elif prev["x1"] < right_margin - body_size * 3.0 and prev["text"][-1] in "。！？：」』":
                new_para = True
            if new_para:
                groups.append(cur)
                cur = []
        cur.append(ln)
    if cur:
        groups.append(cur)

    out: list[str] = []
    for g in groups:
        text = ""
        for ln in g:
            text = _join_inline(text, ln["text"])
        text = text.translate(_VERT_TO_HORIZ).strip()
        if text:
            out.append(text)
    return out


def extract_pdf_textonly(path: str | Path) -> tuple[list[tuple[str, int]], list[int]]:
    """Text-based pages -> logical paragraphs with page_no. Returns (paras, scanned_page_nos)."""
    import pymupdf
    doc = pymupdf.open(str(path))
    try:
        paras: list[tuple[str, int]] = []
        scanned: list[int] = []
        for i, page in enumerate(doc):
            raw = (page.get_text() or "").strip()
            if len(raw) > 20:
                pg_paras = _extract_pdf_page_paragraphs(page)
                if pg_paras:
                    paras.extend((p, i + 1) for p in pg_paras)
                else:
                    paras.append((raw, i + 1))
            else:
                scanned.append(i + 1)
        return paras, scanned
    finally:
        doc.close()
