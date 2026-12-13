"""Label people with reference photos and query the existing offline face index."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np

from catalog import connect
from face_groups import GROUP_VERSION, group_faces


def names(catalog: Path) -> list[str]:
    with connect(catalog) as conn:
        return [row[0] for row in conn.execute(
            "SELECT person FROM reference UNION SELECT person FROM assignment ORDER BY person COLLATE NOCASE"
        )]


def add_references(catalog: Path, person: str, paths: list[Path], models: Path, report=lambda _m: None):
    import face_engine
    rows = []
    rejected = []
    for path in paths:
        report(f"Analyzing reference · {path.name}")
        try:
            faces = face_engine.analyze(path, models)
            if len(faces) != 1:
                rejected.append(f"{path.name} · {len(faces)} faces detected. Use a photo showing one person.")
                continue
            rows.append((person, str(path), faces[0][-1].tobytes()))
        except Exception as exc:
            rejected.append(f"{path.name} · {exc}")
    with connect(catalog) as conn:
        conn.executemany("INSERT OR REPLACE INTO reference VALUES(?,?,?)", rows)
    return len(rows), rejected


def faces_for(index, item, models):
    """Use the same face ordinals as the index for a displayed photograph."""
    if index.is_file():
        with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
            st = conn.execute("SELECT size,mtime,error FROM photos WHERE path=?", (item.path,)).fetchone()
            if st == (item.size, item.mtime, None):
                return conn.execute("""
                    SELECT ordinal,x,y,w,h,vector FROM faces WHERE path=? ORDER BY ordinal
                """, (item.path,)).fetchall()
    if (models / "yunet.onnx").is_file() and (models / "sface.onnx").is_file():
        import face_engine
        return [(i, x, y, w, h, v.tobytes()) for i, (x, y, w, h, _, v)
                in enumerate(face_engine.analyze(Path(item.path), models))]
    return []


def assignments(catalog, item):
    with connect(catalog) as conn:
        return dict(conn.execute("SELECT ordinal,person FROM assignment WHERE path=? AND size=? AND mtime=?",
                                 (item.path, item.size, item.mtime)))


def unknown_faces(catalog: Path, index: Path, report=lambda _m: None):
    """Return unnamed face boxes and stable group IDs for this index snapshot."""
    if not index.is_file():
        return {}
    with connect(catalog) as conn:
        named = set(conn.execute("""
            SELECT path,ordinal,size,mtime FROM assignment WHERE ordinal >= 0
        """))
    report("Reading the local face index…")
    with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
        rows = conn.execute("""
            SELECT path,size,mtime,ordinal,x,y,w,h,vector
            FROM faces JOIN photos USING(path)
            WHERE error IS NULL ORDER BY w*h DESC,path,ordinal
        """).fetchall()
    if not rows:
        return {}
    digest = hashlib.sha256(GROUP_VERSION)
    for path, size, mtime, ordinal, _x, _y, _w, _h, vector in rows:
        digest.update(f"{path}\0{size}:{mtime}:{ordinal}\0".encode("utf-8"))
        digest.update(vector)
    fingerprint = digest.digest()
    with connect(catalog) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS face_group_cache (
                id INTEGER PRIMARY KEY CHECK(id=1), fingerprint BLOB NOT NULL, groups BLOB NOT NULL
            )
        """)
        cached = conn.execute("SELECT groups FROM face_group_cache WHERE id=1 AND fingerprint=?",
                              (fingerprint,)).fetchone()
    if cached and len(cached[0]) == 4 * len(rows):
        groups = np.frombuffer(cached[0], dtype="<i4")
    else:
        report(f"Grouping {len(rows):,} faces by similarity…")
        vectors = np.frombuffer(b"".join(row[-1] for row in rows), dtype="<f4").reshape(len(rows), -1)
        groups = group_faces(vectors, [row[0] for row in rows])
        with connect(catalog) as conn:
            conn.execute("INSERT OR REPLACE INTO face_group_cache VALUES(1,?,?)",
                         (fingerprint, groups.tobytes()))
    result = {}
    for (path, size, mtime, ordinal, x, y, w, h, _vector), group in zip(rows, groups):
        if (path, ordinal, size, mtime) not in named:
            result.setdefault((path, size, mtime), []).append((ordinal, x, y, w, h, int(group)))
    return result


def assign(catalog, item, ordinal, person, vector):
    st = Path(item.path).stat()
    if (st.st_size, st.st_mtime_ns) != (item.size, item.mtime):
        raise OSError("The photo changed. Refresh the library and try again.")
    person = person.strip()
    if not person:
        raise ValueError("Enter a name.")
    with connect(catalog) as conn:
        # If this very face was an earlier reference, do not leave its old label training searches.
        if vector is not None:
            saved = conn.execute("SELECT person,vector FROM reference WHERE path=?", (item.path,)).fetchall()
            a = np.frombuffer(vector, dtype="<f4")
            for label, ref in saved:
                b = np.frombuffer(ref, dtype="<f4")
                if label.casefold() != person.casefold() and a.shape == b.shape and float(a @ b) > .99:
                    conn.execute("DELETE FROM reference WHERE person=? AND path=?", (label, item.path))
        conn.execute("INSERT OR REPLACE INTO assignment VALUES(?,?,?,?,?,?)",
                     (item.path, ordinal, person, item.size, item.mtime, vector))


def search_all(catalog: Path, index: Path, minimum=0.42, report=lambda _m: None):
    labels = {}
    vectors_by_label = {}
    scores = {}
    manual = {}
    def canonical(name):
        chosen = labels.setdefault(name.casefold(), name)
        scores.setdefault(chosen, {})
        return chosen

    with connect(catalog) as conn:
        for person, vector in conn.execute("SELECT person,vector FROM reference ORDER BY person COLLATE NOCASE"):
            vectors_by_label.setdefault(canonical(person), []).append(vector)
        for p, i, name, n, m, v in conn.execute("SELECT path,ordinal,person,size,mtime,vector FROM assignment"):
            name = canonical(name)
            scores[name][p] = (1.01, n, m)
            manual[p, i] = (n, m)
            if v is not None:
                vectors_by_label.setdefault(name, []).append(v)

    if not index.is_file() or not vectors_by_label:
        return scores, 0
    ordered = [(name, v) for name, vectors in vectors_by_label.items() for v in vectors]
    ref = np.frombuffer(b"".join(v for _, v in ordered), dtype="<f4").reshape(len(ordered), -1).T
    report("Updating People matches from the local face index…")
    with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
        indexed = conn.execute("SELECT count(*) FROM photos WHERE error IS NULL").fetchone()[0]
        cursor = conn.execute("SELECT path,ordinal,vector,size,mtime FROM faces JOIN photos USING(path)")
        while batch := cursor.fetchmany(2048):
            matrix = np.frombuffer(b"".join(row[2] for row in batch), dtype="<f4").reshape(len(batch), -1)
            similarity = matrix @ ref
            for row, column in zip(*np.where(similarity >= minimum)):
                p, ordinal, _, size, mtime = batch[row]
                if manual.get((p, ordinal)) == (size, mtime):
                    continue
                person = ordered[column][0]
                score = float(similarity[row, column])
                if score > scores[person].get(p, (-1, None, None))[0]:
                    scores[person][p] = (score, size, mtime)
    return scores, indexed


def search(catalog: Path, index: Path, person: str, minimum=0.42, report=lambda _m: None):
    scores, indexed = search_all(catalog, index, minimum, report)
    return next((v for n, v in scores.items() if n.casefold() == person.casefold()), {}), indexed
