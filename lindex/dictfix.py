"""Domain dict post-correction. Built-in + user dict merged, phrase replace.

- Built-in: repo `domain_dict.txt` (bundled as _MEIPASS/domain_dict.txt when packed)
- User: `%AppData%\\Lindex\\domain_dict.user.txt` (Settings page add/delete)
- User line formats: `錯→正`, `錯->正`, `錯=正` (explicit mapping),
  or plain phrase `座談` (used to repair simplified-mixed OCR: simplified form -> phrase)
"""
from __future__ import annotations
import os
import re
from pathlib import Path

BASE_FIXES = [
    ("傅承", "傳承"), ("之傅也", "之傳也"), ("乙已", "乙巳"),
    ("座獎", "座談"), ("座谈", "座談"), ("46蕨", "46歲"), ("46崴", "46歲"),
    ("七十二腎", "七十二賢"), ("記载", "記載"), ("出弟子", "傑出弟子"),
    ("己經", "已經"), ("訓誠", "訓誡"), ("規誠", "規誡"), ("孑要", "不要"),
]


def _base_dir() -> Path:
    import sys
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def builtin_path() -> Path:
    for c in (_base_dir() / "domain_dict.txt",
              Path(__file__).resolve().parent.parent / "domain_dict.txt"):
        if c.exists():
            return c
    return Path(__file__).resolve().parent.parent / "domain_dict.txt"


BUILTIN = builtin_path()


def user_dict_path() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Lindex" / "domain_dict.user.txt"
    return Path.home() / ".lindex.user.dict.txt"


def load_phrases(user_dict: str | Path | None = None,
                 include_user: bool = True) -> list[str]:
    phrases = []
    paths = [builtin_path()]
    if include_user:
        paths.append(Path(str(user_dict)) if user_dict else user_dict_path())
    for p in paths:
        try:
            phrases += [l.strip() for l in Path(p).read_text(encoding="utf-8").splitlines()
                        if l.strip() and not l.startswith("#")]
        except OSError:
            pass
    return phrases


def parse_user_mappings(lines: list[str]) -> list[tuple[str, str]]:
    maps = []
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        for sep in ("→", "->", "=>", "="):
            if sep in ln:
                a, b = ln.split(sep, 1)
                a, b = a.strip(), b.strip()
                if a and b:
                    maps.append((a, b))
                break
    return maps


def _s2t_variants(phrases: list[str]) -> list[tuple[str, str]]:
    """plain phrases -> (simplified_form, phrase) for repairing 簡體混入."""
    out = []
    try:
        from opencc.opencc import OpenCC
        t2s = OpenCC("t2s")
        for ph in phrases:
            if any(sep in ph for sep in ("→", "->", "=>", "=")):
                continue
            try:
                simp = t2s.convert(ph)
            except Exception:
                continue
            if simp and simp != ph:
                out.append((simp, ph))
    except Exception:
        pass
    return out


def correct(text: str, extra: list[tuple[str, str]] | None = None,
            user_dict: str | Path | None = None) -> str:
    lines = load_phrases(user_dict)
    user_maps = parse_user_mappings(lines)
    for a, b in (extra or []) + user_maps + BASE_FIXES:
        if a and a in text:
            if a in b:
                text = re.sub(re.escape(b) + "|" + re.escape(a), lambda _: b, text)
            else:
                text = text.replace(a, b)
    for simp, trad in _s2t_variants(lines):
        if simp and simp in text:
            text = text.replace(simp, trad)
    return text


def get_user_lines(user_dict: str | Path | None = None) -> list[str]:
    p = Path(str(user_dict)) if user_dict else user_dict_path()
    try:
        return [l.rstrip("\n") for l in p.read_text(encoding="utf-8").splitlines()]
    except OSError:
        return []


def save_user_lines(lines: list[str], user_dict: str | Path | None = None) -> None:
    p = Path(str(user_dict)) if user_dict else user_dict_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
