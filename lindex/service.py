"""Import service: file -> subject -> paragraphs -> DB."""
from __future__ import annotations
import sqlite3
from pathlib import Path
from . import db, extract, dictfix

ROUTED_PARSERS = {"rapidocr", "tesseract_vert", "ppocrv5_vert", "ppocrv5_horiz"}
SUPPORTED_EXTS = {".txt", ".docx", ".pptx", ".pdf", ".doc", ".ppt"}


def list_importable_files(folder: str | Path) -> list[Path]:
    """Return supported document files directly inside folder (first level only)."""
    p = Path(folder)
    if not p.is_dir():
        return []
    out: list[Path] = []
    for child in p.iterdir():
        if not child.is_file():
            continue
        if child.name.startswith("~$"):
            continue
        if child.suffix.lower() in SUPPORTED_EXTS:
            out.append(child)
    return sorted(out, key=lambda x: x.name.lower())


def import_file(con: sqlite3.Connection, path: str, subject: str,
                user_dict: str | Path | None = None) -> dict:
    p = Path(path)
    suf = p.suffix.lower()
    paras: list[tuple[str, int | None]] = []
    parser, status, error = suf, "parsed", ""
    if suf == ".txt":
        paras = extract.extract_txt(p)
    elif suf == ".docx":
        paras = extract.extract_docx(p)
    elif suf in (".pptx",):
        paras = extract.extract_pptx(p)
    elif suf == ".pdf":
        from . import ocr_router
        text_paras, scanned = extract.extract_pdf_textonly(p)
        paras = list(text_paras)
        parser = "pypdf"
        if scanned:
            try:
                engines: list[str] = []
                for pg, pg_paras, eng in ocr_router.ocr_pdf_pages(p, scanned):
                    if eng == "blank":
                        continue
                    cleaned = [dictfix.correct(t, user_dict=user_dict).strip() for t in pg_paras]
                    cleaned = [t for t in cleaned if t]
                    if cleaned:
                        paras.extend((t, pg) for t in cleaned)
                        if eng not in engines:
                            engines.append(eng)
                    else:
                        status = "partial"
                if engines:
                    parser = "pypdf+" + "+".join(engines)
            except Exception as e:  # noqa: BLE001
                status, error = "partial", f"ocr:{e}"
        paras.sort(key=lambda x: (x[1] or 0))
    elif suf == ".doc":
        from . import legacy
        t, st = legacy.extract_doc(str(p))
        parser = "legacy-doc"
        if st.startswith("partial"):
            status, error = "partial", st
        else:
            paras = [(x, None) for x in extract.split_blank_lines(t)]
    elif suf == ".ppt":
        from . import legacy
        t, st = legacy.extract_ppt(str(p))
        parser = "ppt2txt"
        if st.startswith("partial"):
            status, error = "partial", st
        else:
            paras = [(t, 1)]
    else:
        return {"ok": False, "error": f"不支援格式 {suf}"}
    if not paras and status == "parsed":
        status = "partial"
        error = "抽不到文字"
    fid = db.add_file(con, str(p), subject, parser=parser, status=status, error=error)
    # clear old paragraphs on re-import (add_file already drops stale rows)
    con.execute("DELETE FROM paragraphs WHERE file_id=?", (fid,))
    ids = db.add_paragraphs(con, fid, paras) if paras else []
    return {"ok": True, "file_id": fid, "paragraphs": len(ids), "status": status,
            "parser": parser, "error": error}


def recorrect_paragraphs(con: sqlite3.Connection, file_id: int | None = None,
                         include_edited: bool = False,
                         user_dict: str | Path | None = None) -> int:
    """Re-apply dictfix to stored paragraphs (Settings -> 重新校正).

    Skips hand-edited paragraphs unless include_edited=True.
    Returns number of paragraphs updated.
    """
    if file_id is not None:
        rows = con.execute("SELECT id, text, edited FROM paragraphs WHERE file_id=?",
                           (file_id,)).fetchall()
    else:
        rows = con.execute("SELECT id, text, edited FROM paragraphs").fetchall()
    n = 0
    for pid, text, edited in rows:
        if edited and not include_edited:
            continue
        fixed = dictfix.correct(text, user_dict=user_dict)
        if fixed != text:
            con.execute("UPDATE paragraphs SET text=? WHERE id=?", (fixed, pid))
            n += 1
    con.commit()
    return n
