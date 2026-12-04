"""Legacy .doc/.ppt tiered extraction (plan Tier1/2/3).

Tier1 default (no binding): try `legacy-doc`/`unword` for .doc, `ppt2txt` for .ppt
  (optional deps; absent -> status partial with guidance).
Tier2: bundled catdoc/catppt.exe if present in ./bin.
Tier3: use installed Word/LibreOffice only if detected (button-level, not auto).
"""
from __future__ import annotations
import shutil
import subprocess
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"


def extract_doc(path: str) -> tuple[str, str]:
    """Returns (text, status). status: parsed | partial."""
    try:
        from legacy_doc import LegacyDoc  # type: ignore
        return LegacyDoc(str(path)).extract(), "parsed"
    except Exception:
        pass
    exe = BIN / "catdoc.exe"
    if exe.exists():
        try:
            r = subprocess.run([str(exe), str(path)], capture_output=True, timeout=10)
            t = r.stdout.decode("utf-8", errors="replace")
            if len(t.strip()) > 20:
                return t, "parsed"
        except Exception:
            pass
    return "", "partial:請用 Word/LibreOffice 另存 docx 後重匯"


def extract_ppt(path: str) -> tuple[str, str]:
    try:
        from ppt2txt import process  # type: ignore
        data = process(str(path))
        texts = []
        for slides in (data.get("slides", {}).values() if isinstance(data, dict) else []):
            texts.append(str(slides))
        t = "\n".join(texts)
        if len(t.strip()) > 20:
            return t, "parsed"
    except Exception:
        pass
    exe = BIN / "catppt.exe"
    if exe.exists():
        try:
            r = subprocess.run([str(exe), str(path)], capture_output=True, timeout=10)
            t = r.stdout.decode("utf-8", errors="replace")
            if len(t.strip()) > 20:
                return t, "parsed"
        except Exception:
            pass
    return "", "partial:請用 PowerPoint/LibreOffice 另存 pptx 後重匯"


def detect_high_fidelity() -> dict:
    return {
        "word": bool(shutil.which("winword") or Path(r"C:\Program Files\Microsoft Office").exists()),
        "libreoffice": bool(shutil.which("soffice")),
    }
