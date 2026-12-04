"""Lindex SQLite store: subjects / files / paragraphs / tags + FTS5.

v1.0: subject/file management, tag AND filter (safe SQL), simplified/
traditional interchangeable search (OpenCC variants union).
"""
from __future__ import annotations
import os
import sqlite3
import time
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS subjects(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  parent_id INTEGER NULL REFERENCES subjects(id),
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT UNIQUE NOT NULL,
  subject_id INTEGER NOT NULL REFERENCES subjects(id),
  mtime REAL, size INTEGER,
  parser TEXT, status TEXT DEFAULT 'parsed', error TEXT,
  display_name TEXT
);
CREATE TABLE IF NOT EXISTS paragraphs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  ord INTEGER NOT NULL,
  page_no INTEGER NULL,
  text TEXT NOT NULL,
  edited INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tags(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS paragraph_tags(
  paragraph_id INTEGER NOT NULL REFERENCES paragraphs(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  PRIMARY KEY(paragraph_id, tag_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS paragraphs_fts USING fts5(
  text, content='paragraphs', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS paragraphs_ai AFTER INSERT ON paragraphs BEGIN
  INSERT INTO paragraphs_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS paragraphs_ad AFTER DELETE ON paragraphs BEGIN
  INSERT INTO paragraphs_fts(paragraphs_fts, rowid, text) VALUES('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS paragraphs_au AFTER UPDATE ON paragraphs BEGIN
  INSERT INTO paragraphs_fts(paragraphs_fts, rowid, text) VALUES('delete', old.id, old.text);
  INSERT INTO paragraphs_fts(rowid, text) VALUES (new.id, new.text);
END;
"""

UNCATEGORIZED = "未分類"


def default_db_path() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Lindex" / "lindex.db"
    return Path.home() / ".lindex.db"


def connect(db_path: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path))
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(files)").fetchall()}
    if "display_name" not in cols:
        con.execute("ALTER TABLE files ADD COLUMN display_name TEXT")
        con.commit()
    return con


def ensure_subject(con: sqlite3.Connection, name: str) -> int:
    name = (name or "").strip() or UNCATEGORIZED
    now = time.time()
    con.execute("INSERT OR IGNORE INTO subjects(name, parent_id, created_at) VALUES(?,?,?)",
                (name, None, now))
    con.commit()
    row = con.execute("SELECT id FROM subjects WHERE name=?", (name,)).fetchone()
    return int(row[0])


def list_subjects(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute(
        "SELECT s.id, s.name, COUNT(DISTINCT f.id), COUNT(p.id) FROM subjects s"
        " LEFT JOIN files f ON f.subject_id=s.id"
        " LEFT JOIN paragraphs p ON p.file_id=f.id"
        " GROUP BY s.id ORDER BY s.name").fetchall()
    return [{"id": r[0], "name": r[1], "files": r[2], "paras": r[3]} for r in rows]


def rename_subject(con: sqlite3.Connection, old: str, new: str) -> bool:
    new = (new or "").strip()
    if not new or old == new:
        return False
    if con.execute("SELECT 1 FROM subjects WHERE name=?", (new,)).fetchone():
        return False
    cur = con.execute("UPDATE subjects SET name=? WHERE name=?", (new, old))
    con.commit()
    return cur.rowcount > 0


def delete_subject(con: sqlite3.Connection, name: str) -> bool:
    """Delete subject; its files move to 未分類 (per plan)."""
    if name == UNCATEGORIZED:
        return False
    row = con.execute("SELECT id FROM subjects WHERE name=?", (name,)).fetchone()
    if not row:
        return False
    unc = ensure_subject(con, UNCATEGORIZED)
    con.execute("UPDATE files SET subject_id=? WHERE subject_id=?", (unc, row[0]))
    con.execute("DELETE FROM subjects WHERE id=?", (row[0],))
    con.commit()
    return True


def add_file(con: sqlite3.Connection, path: str, subject: str, parser: str = "",
             status: str = "parsed", error: str = "") -> int:
    import os as _os
    sid = ensure_subject(con, subject)
    try:
        st = _os.stat(path)
        mtime, size = st.st_mtime, st.st_size
    except OSError:
        mtime, size = None, None
    # re-import same path: replace file row while preserving custom display_name
    old = con.execute("SELECT id, display_name FROM files WHERE path=?", (path,)).fetchone()
    keep_name = old[1] if old else None
    if old:
        con.execute("DELETE FROM paragraphs WHERE file_id=?", (old[0],))
        con.execute("DELETE FROM files WHERE id=?", (old[0],))
    cur = con.execute(
        "INSERT INTO files(path, subject_id, mtime, size, parser, status, error, display_name)"
        " VALUES(?,?,?,?,?,?,?,?)", (path, sid, mtime, size, parser, status, error, keep_name))
    con.commit()
    return int(cur.lastrowid)


def list_files(con: sqlite3.Connection, subject: str | None = None) -> list[dict]:
    if subject:
        rows = con.execute(
            "SELECT f.id, f.path, s.name, f.parser, f.status, f.error,"
            " COUNT(p.id), f.display_name FROM files f JOIN subjects s ON s.id=f.subject_id"
            " LEFT JOIN paragraphs p ON p.file_id=f.id"
            " WHERE s.name=? GROUP BY f.id ORDER BY COALESCE(f.display_name, f.path)", (subject,)).fetchall()
    else:
        rows = con.execute(
            "SELECT f.id, f.path, s.name, f.parser, f.status, f.error,"
            " COUNT(p.id), f.display_name FROM files f JOIN subjects s ON s.id=f.subject_id"
            " LEFT JOIN paragraphs p ON p.file_id=f.id"
            " GROUP BY f.id ORDER BY s.name, COALESCE(f.display_name, f.path)").fetchall()
    import os as _os
    out = []
    for r in rows:
        out.append({"id": r[0], "path": r[1], "name": r[7] or _os.path.basename(r[1]),
                    "display_name": r[7], "subject": r[2], "parser": r[3], "status": r[4],
                    "error": r[5], "paras": r[6]})
    return out


def rename_file(con: sqlite3.Connection, file_id: int, new_name: str) -> bool:
    """Rename file display name inside Lindex only (does not touch disk path)."""
    new_name = (new_name or "").strip()
    if not new_name:
        return False
    cur = con.execute("UPDATE files SET display_name=? WHERE id=?", (new_name, file_id))
    con.commit()
    return cur.rowcount > 0


def update_file_path(con: sqlite3.Connection, file_id: int, new_path: str) -> bool:
    """Update stored original disk path for a file (e.g. after moving to another PC)."""
    new_path = (new_path or "").strip()
    if not new_path:
        return False
    dup = con.execute("SELECT id FROM files WHERE path=? AND id<>?", (new_path, file_id)).fetchone()
    if dup:
        raise ValueError(f"此路徑已存在於檔案庫中：\n{new_path}")
    try:
        st = os.stat(new_path)
        mtime, size = st.st_mtime, st.st_size
    except OSError:
        mtime, size = None, None
    cur = con.execute(
        "UPDATE files SET path=?, mtime=?, size=? WHERE id=?",
        (new_path, mtime, size, file_id),
    )
    con.commit()
    return cur.rowcount > 0


_REQUIRED_TABLES = {"subjects", "files", "paragraphs", "tags", "paragraph_tags"}


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return str(a) == str(b)


def backup_db(con: sqlite3.Connection, dest_path: str | Path) -> Path:
    """Create a consistent standalone SQLite backup (safe under WAL mode)."""
    dest = Path(dest_path)
    for _, name, fname in con.execute("PRAGMA database_list").fetchall():
        if name == "main" and fname and _same_file(Path(fname), dest):
            raise ValueError("備份目標不可與目前使用中的資料庫相同")
    dest.parent.mkdir(parents=True, exist_ok=True)
    con.commit()
    tmp = dest.with_name(dest.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    dst_con = sqlite3.connect(str(tmp))
    try:
        con.backup(dst_con)
        dst_con.commit()
    except Exception:
        dst_con.close()
        if tmp.exists():
            tmp.unlink()
        raise
    dst_con.close()
    os.replace(str(tmp), str(dest))
    return dest


def validate_backup_db(src_path: str | Path) -> None:
    """Verify src_path is an intact Lindex SQLite database before restoring."""
    src = Path(src_path)
    if not src.is_file():
        raise ValueError(f"找不到備份檔案：\n{src}")
    try:
        con = sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error as e:
        raise ValueError(f"無法開啟備份檔案（不是有效的 SQLite 資料庫）：{e}") from e
    try:
        chk = con.execute("PRAGMA quick_check").fetchone()
        if not chk or chk[0] != "ok":
            raise ValueError(f"備份檔完整性檢查失敗：{chk[0] if chk else 'unknown'}")
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        missing = _REQUIRED_TABLES - tables
        if missing:
            raise ValueError(f"不是有效的 Lindex 備份檔（缺少資料表：{', '.join(sorted(missing))}）")
    except sqlite3.Error as e:
        raise ValueError(f"備份檔格式損毀或無效：{e}") from e
    finally:
        con.close()


def restore_db(src_path: str | Path, target_db_path: str | Path) -> Path:
    """Safely replace target_db_path with a clean copy of src_path.

    Caller must close any active connection to target_db_path first.
    """
    src = Path(src_path)
    target = Path(target_db_path)
    if _same_file(src, target):
        raise ValueError("還原來源不可與目前使用中的資料庫相同")
    validate_backup_db(src)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".restore.tmp")
    if tmp.exists():
        tmp.unlink()
    src_con = sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True)
    tmp_con = sqlite3.connect(str(tmp))
    try:
        src_con.backup(tmp_con)
        tmp_con.commit()
    except Exception:
        tmp_con.close()
        src_con.close()
        if tmp.exists():
            tmp.unlink()
        raise
    tmp_con.close()
    src_con.close()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(target) + suffix)
        if sidecar.exists():
            sidecar.unlink()
    os.replace(str(tmp), str(target))
    return target


def update_file_subject(con: sqlite3.Connection, file_id: int, subject: str) -> None:
    sid = ensure_subject(con, subject)
    con.execute("UPDATE files SET subject_id=? WHERE id=?", (sid, file_id))
    con.commit()


def delete_file(con: sqlite3.Connection, file_id: int) -> None:
    """Delete file + its paragraphs + tag links (cascades via FK)."""
    con.execute("DELETE FROM paragraphs WHERE file_id=?", (file_id,))
    # orphan tag links of deleted paragraphs
    con.execute("DELETE FROM paragraph_tags WHERE paragraph_id NOT IN (SELECT id FROM paragraphs)")
    con.execute("DELETE FROM files WHERE id=?", (file_id,))
    con.commit()


def get_file(con: sqlite3.Connection, file_id: int) -> dict | None:
    r = con.execute(
        "SELECT f.id, f.path, s.name, f.parser, f.status, f.error, f.display_name FROM files f"
        " JOIN subjects s ON s.id=f.subject_id WHERE f.id=?", (file_id,)).fetchone()
    if not r:
        return None
    return {"id": r[0], "path": r[1], "name": r[6] or os.path.basename(r[1]),
            "display_name": r[6], "subject": r[2], "parser": r[3],
            "status": r[4], "error": r[5]}


def get_file_paragraphs(con: sqlite3.Connection, file_id: int) -> list[dict]:
    rows = con.execute(
        "SELECT id, text, page_no, ord FROM paragraphs WHERE file_id=?"
        " ORDER BY COALESCE(page_no, 0), ord", (file_id,)).fetchall()
    return [{"id": r[0], "text": r[1], "page_no": r[2], "ord": r[3]} for r in rows]


def add_tag_to_file(con: sqlite3.Connection, file_id: int, name: str) -> int:
    """Attach a tag to every paragraph belonging to file_id. Returns paragraph count."""
    name = (name or "").strip()
    if not name:
        return 0
    pids = [r[0] for r in con.execute("SELECT id FROM paragraphs WHERE file_id=?", (file_id,)).fetchall()]
    if not pids:
        return 0
    con.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (name,))
    tid = con.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()[0]
    con.executemany(
        "INSERT OR IGNORE INTO paragraph_tags(paragraph_id, tag_id) VALUES(?,?)",
        [(pid, tid) for pid in pids],
    )
    con.commit()
    return len(pids)


def add_paragraphs(con: sqlite3.Connection, file_id: int,
                   paras: list[tuple[str, int | None]]) -> list[int]:
    """paras: list of (text, page_no). ord auto-assigned. Returns ids."""
    now = time.time()
    ids = []
    base = con.execute("SELECT COALESCE(MAX(ord), -1) FROM paragraphs WHERE file_id=?",
                       (file_id,)).fetchone()[0] + 1
    for i, (text, page_no) in enumerate(paras):
        cur = con.execute(
            "INSERT INTO paragraphs(file_id, ord, page_no, text, edited, created_at)"
            " VALUES(?,?,?,?,0,?)", (file_id, base + i, page_no, text, now))
        ids.append(int(cur.lastrowid))
    con.commit()
    return ids


def get_paragraph(con: sqlite3.Connection, pid: int) -> dict | None:
    r = con.execute(
        "SELECT p.id, p.text, p.page_no, p.ord, p.file_id, f.path, s.name"
        " FROM paragraphs p JOIN files f ON f.id=p.file_id"
        " JOIN subjects s ON s.id=f.subject_id WHERE p.id=?", (pid,)).fetchone()
    if not r:
        return None
    return {"id": r[0], "text": r[1], "page_no": r[2], "ord": r[3],
            "file_id": r[4], "path": r[5], "subject": r[6],
            "tags": [t["name"] for t in get_tags_for_paragraph(con, r[0])]}


def _variants(keyword: str) -> list[str]:
    """Original + OpenCC s2t/t2s variants (dedup, order kept)."""
    out = [keyword]
    try:
        from opencc.opencc import OpenCC
        for conv in ("s2t", "t2s"):
            try:
                v = OpenCC(conv).convert(keyword)
                if v and v not in out:
                    out.append(v)
            except Exception:
                pass
    except Exception:
        pass
    return out


def _search_one(con: sqlite3.Connection, keyword: str, subject: str | None,
                tags: list[str] | None, file_id: int | None, limit: int) -> list[dict]:
    params: list = []
    where = ["paragraphs_fts MATCH ?"]
    q = '"' + keyword.replace('"', '""') + '"'
    params.append(q)
    join = "JOIN paragraphs_fts ON paragraphs_fts.rowid = paragraphs.id"
    join += " JOIN files ON files.id = paragraphs.file_id"
    join += " JOIN subjects ON subjects.id = files.subject_id"
    if subject:
        where.append("subjects.name = ?")
        params.append(subject)
    if file_id is not None:
        where.append("files.id = ?")
        params.append(file_id)
    if tags:
        for t in tags:
            where.append(
                "EXISTS (SELECT 1 FROM paragraph_tags pt JOIN tags tg"
                " ON tg.id = pt.tag_id WHERE pt.paragraph_id = paragraphs.id"
                " AND tg.name = ?)")
            params.append(t)
    sql = (f"SELECT paragraphs.id, paragraphs.text, paragraphs.page_no, paragraphs.ord,"
           f" files.path, subjects.name, files.id, files.display_name FROM paragraphs {join}"
           f" WHERE {' AND '.join(where)} LIMIT ?")
    params.append(limit)
    try:
        rows = con.execute(sql, params).fetchall()
    except Exception:
        rows = []
    if rows:
        return [{"id": r[0], "text": r[1], "page_no": r[2], "ord": r[3],
                 "path": r[4], "subject": r[5], "file_id": r[6],
                 "display_name": r[7]} for r in rows]
    # trigram FTS 對短詞/標點不友善，退回 LIKE（量小可接受）
    like = f"%{keyword}%"
    lparams: list = [like]
    lsql = ("SELECT paragraphs.id, paragraphs.text, paragraphs.page_no, paragraphs.ord,"
            " files.path, subjects.name, files.id, files.display_name"
            " FROM paragraphs JOIN files ON files.id = paragraphs.file_id"
            " JOIN subjects ON subjects.id = files.subject_id"
            " WHERE paragraphs.text LIKE ?")
    if subject:
        lsql += " AND subjects.name = ?"
        lparams.append(subject)
    if file_id is not None:
        lsql += " AND files.id = ?"
        lparams.append(file_id)
    if tags:
        for t in tags:
            lsql += (" AND EXISTS (SELECT 1 FROM paragraph_tags pt JOIN tags tg"
                     " ON tg.id = pt.tag_id WHERE pt.paragraph_id = paragraphs.id"
                     " AND tg.name = ?)")
            lparams.append(t)
    lsql += " LIMIT ?"
    lparams.append(limit)
    rows = con.execute(lsql, lparams).fetchall()
    return [{"id": r[0], "text": r[1], "page_no": r[2], "ord": r[3],
             "path": r[4], "subject": r[5], "file_id": r[6],
             "display_name": r[7]} for r in rows]


def search(con: sqlite3.Connection, keyword: str, subject: str | None = None,
           tags: list[str] | None = None, limit: int = 200,
           file_id: int | None = None) -> list[dict]:
    """Keyword FTS (trigram, substring) union 簡繁 variants.

    Optional subject + AND tag filter + file filter.
    """
    seen: dict[int, dict] = {}
    for v in _variants(keyword):
        for r in _search_one(con, v, subject, tags, file_id, limit):
            seen.setdefault(r["id"], r)
    return list(seen.values())[:limit]


def add_tag(con: sqlite3.Connection, paragraph_id: int, name: str) -> None:
    name = (name or "").strip()
    if not name:
        return
    con.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (name,))
    tid = con.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()[0]
    con.execute("INSERT OR IGNORE INTO paragraph_tags(paragraph_id, tag_id) VALUES(?,?)",
                (paragraph_id, tid))
    con.commit()


def remove_tag_from_paragraph(con: sqlite3.Connection, paragraph_id: int, name: str) -> None:
    con.execute("DELETE FROM paragraph_tags WHERE paragraph_id=? AND tag_id="
                "(SELECT id FROM tags WHERE name=?)", (paragraph_id, name))
    con.commit()


def delete_tag(con: sqlite3.Connection, name: str) -> None:
    row = con.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()
    if not row:
        return
    con.execute("DELETE FROM paragraph_tags WHERE tag_id=?", (row[0],))
    con.execute("DELETE FROM tags WHERE id=?", (row[0],))
    con.commit()


def get_tags_for_paragraph(con: sqlite3.Connection, paragraph_id: int) -> list[dict]:
    rows = con.execute(
        "SELECT t.name FROM tags t JOIN paragraph_tags pt ON pt.tag_id=t.id"
        " WHERE pt.paragraph_id=? ORDER BY t.name", (paragraph_id,)).fetchall()
    return [{"name": r[0]} for r in rows]


def list_all_tags(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute(
        "SELECT t.name, COUNT(pt.paragraph_id) FROM tags t"
        " LEFT JOIN paragraph_tags pt ON pt.tag_id=t.id"
        " GROUP BY t.id ORDER BY t.name").fetchall()
    return [{"name": r[0], "count": r[1]} for r in rows]


def paragraphs_by_tag(con: sqlite3.Connection, names: list[str]) -> list[dict]:
    if not names:
        return []
    ph = ",".join("?" for _ in names)
    rows = con.execute(
        f"""SELECT p.id, p.text, p.page_no FROM paragraphs p
        WHERE NOT EXISTS (
          SELECT 1 FROM tags t WHERE t.name IN ({ph})
          AND NOT EXISTS (SELECT 1 FROM paragraph_tags pt
                          WHERE pt.paragraph_id=p.id AND pt.tag_id=t.id))
        ORDER BY p.id""", names).fetchall()
    return [{"id": r[0], "text": r[1], "page_no": r[2]} for r in rows]
