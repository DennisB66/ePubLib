"""ePubLib: a small local web app to manage a library of EPUB (and PDF) ebooks.

Run:  python app.py      then open http://127.0.0.1:5000
Data is kept in ./library: the database and login key in library/data, the books, covers
and deleted books in library/books, library/covers and library/deleted. With the EPUBLIB_DATA
environment variable (as in Docker) that folder holds the database and the other folders.
"""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone

from flask import Flask, abort, g, jsonify, redirect, request, send_from_directory, session

from epub_meta import EpubError, read_epub
import updater


def read_pdf(path):
    # Imported here so the app still starts (for EPUBs) if the PDF library isn't installed yet.
    try:
        from pdf_meta import read_pdf as _read_pdf
    except ImportError as e:
        raise EpubError("PDF support isn't installed; run: pip install -r requirements.txt") from e
    return _read_pdf(path)


# Supported formats: file extension -> (MIME type, metadata reader)
FORMATS = {
    ".epub": ("application/epub+zip", read_epub),
    ".pdf": ("application/pdf", read_pdf),
}


def file_ext(file_name):
    return os.path.splitext(file_name)[1].lower()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories (
    name TEXT PRIMARY KEY COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS books (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL,
    author        TEXT NOT NULL DEFAULT '',
    category      TEXT NOT NULL DEFAULT '',
    pub_date      TEXT NOT NULL DEFAULT '',
    uploaded_at   TEXT NOT NULL,
    language      TEXT NOT NULL DEFAULT '',
    publisher     TEXT NOT NULL DEFAULT '',
    description   TEXT NOT NULL DEFAULT '',
    original_name TEXT NOT NULL DEFAULT '',
    file_name     TEXT NOT NULL,
    cover_name    TEXT,
    file_size     INTEGER NOT NULL DEFAULT 0,
    sha256        TEXT NOT NULL UNIQUE,
    rating        INTEGER NOT NULL DEFAULT 0 CHECK (rating BETWEEN 0 AND 5),
    in_todo       INTEGER NOT NULL DEFAULT 0,
    todo_done     INTEGER NOT NULL DEFAULT 0,
    todo_added_at TEXT
);
"""

EDITABLE_TEXT = ("title", "author", "category", "pub_date", "description")
SORTS = {
    "pub_date": "pub_date = '', pub_date {order}, title COLLATE NOCASE",
    "uploaded_at": "uploaded_at {order}, id {order}",
    "title": "title COLLATE NOCASE {order}",
    "rating": "rating {order}, title COLLATE NOCASE",
    "todo_added_at": "todo_added_at {order}",
}


INVALID_CHARS = '\\/:*?"<>|'
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *("COM%d" % i for i in range(1, 10)), *("LPT%d" % i for i in range(1, 10))}


NAME_PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "di", "da", "du", "le", "la", "ten", "ter", "te", "'t", "op", "het", "in"}
NAME_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}


def last_first(author):
    """'Jan van der Berg' -> 'Berg (van der), Jan'. Several authors joined by '&' are each turned around.

    Lowercase name prefixes (van, der, de...) go in brackets after the last name, Dutch style.
    A capitalised one, as in 'Ursula K. Le Guin', is part of the last name. A name that already
    holds a comma ('Herbert, Frank', 'Berg, Jan van der') keeps its order, and a single word
    ('Homer') is kept as it is.
    """
    def fmt(last, prefix, first):
        text = " ".join(last) + (" (%s)" % " ".join(prefix) if prefix else "")
        return text + (", " + " ".join(first) if first else "")

    out = []
    for name in author.split("&"):
        name = " ".join(name.split())
        if not name:
            continue
        if "," in name:
            last, first = (p.split() for p in name.split(",", 1))
            prefix = []
            while len(last) > 1 and last[0] in NAME_PARTICLES:      # 'van der Berg, Jan'
                prefix.append(last.pop(0))
            tail = []
            while len(first) > 1 and first[-1] in NAME_PARTICLES:   # 'Berg, Jan van der'
                tail.insert(0, first.pop())
            out.append(fmt(last, prefix + tail, first))
            continue
        words = name.split()
        suffix = []
        while len(words) > 2 and words[-1].lower() in NAME_SUFFIXES:
            suffix.insert(0, words.pop())
        if len(words) < 2:
            out.append(" ".join(words + suffix))
            continue
        i = len(words) - 1
        while i > 1 and words[i - 1].lower() in NAME_PARTICLES:
            i -= 1
        particles = words[i:-1]
        prefix = [w for w in particles if w in NAME_PARTICLES]
        last = [w for w in particles if w not in NAME_PARTICLES] + words[-1:]
        out.append(fmt(last, prefix, words[:i] + suffix))
    return " & ".join(out)


def book_base_name(author, pub_date, title):
    """'<last name>, <first name> (<year>) <title>', made safe for Windows file names.

    The year part is left out when the publication date is unknown.
    """
    def clean(text):
        text = "".join(" " if c in INVALID_CHARS or ord(c) < 32 else c for c in text or "")
        return " ".join(text.split())
    author = clean(last_first(author or "")) or "Unknown author"
    year = (pub_date or "")[:4]
    name = author + (" (%s)" % year if year.isdigit() else "") + " " + (clean(title) or "Untitled")
    name = name[:150].rstrip(" .")
    if name.upper() in RESERVED_NAMES:
        name += "_"
    return name


def unique_file_name(folder, base, current=None, ext=".epub"):
    """Return base + ext, adding ' (2)', ' (3)'... if another file already has that name."""
    n = 1
    while True:
        candidate = base + (" (%d)" % n if n > 1 else "") + ext
        if candidate == current or not os.path.exists(os.path.join(folder, candidate)):
            return candidate
        # Windows file names are case-insensitive, so compare that way too.
        if current and candidate.lower() == current.lower():
            return candidate
        n += 1


def rename_book_file(conn, books_dir, book):
    """Keep the stored file named '<last name>, <first name> (<year>) <title>.epub' (or .pdf)."""
    old = book["file_name"]
    new = unique_file_name(books_dir, book_base_name(book["author"], book["pub_date"], book["title"]), old,
                           file_ext(old))
    if new == old or not os.path.exists(os.path.join(books_dir, old)):
        return
    os.replace(os.path.join(books_dir, old), os.path.join(books_dir, new))
    conn.execute("UPDATE books SET file_name = ? WHERE id = ?", (new, book["id"]))
    conn.commit()


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


DATA_FILES = ("library.db", "library.db-journal", "secret_key")


def move_into_data_folder(root_dir, data_dir):
    r"""Earlier versions kept the database and the login key straight in the library folder.
    Move them into library\data once. If library\data already has a database, nothing is
    moved and the app stops, so it never picks the wrong one or starts with an empty library."""
    old_db, new_db = os.path.join(root_dir, "library.db"), os.path.join(data_dir, "library.db")
    if not os.path.exists(old_db):
        return
    if os.path.exists(new_db):
        raise SystemExit("ePubLib: there is a library.db in both %s and %s. Keep the right one "
                         "(normally the newest) in %s and move the other away, then start again."
                         % (root_dir, data_dir, data_dir))
    os.makedirs(data_dir, exist_ok=True)
    for name in DATA_FILES:
        src = os.path.join(root_dir, name)
        if os.path.exists(src) and not os.path.exists(os.path.join(data_dir, name)):
            os.replace(src, os.path.join(data_dir, name))
    print("ePubLib: moved the database and login key into %s" % data_dir, flush=True)


def create_app(data_dir=None):
    app = Flask(__name__, static_folder=os.path.join(BASE_DIR, "static"), static_url_path="/static")
    data_dir = data_dir or os.environ.get("EPUBLIB_DATA")
    if data_dir:
        data_dir = root_dir = os.path.abspath(data_dir)
    else:
        # Default (the PC): library\data holds the database and the login key, next to
        # library\books, library\covers and library\deleted.
        root_dir = os.path.join(BASE_DIR, "library")
        data_dir = os.path.join(root_dir, "data")
        move_into_data_folder(root_dir, data_dir)
    # The book files, covers and deleted books can each be kept somewhere else (for example
    # another folder on the NAS) with these settings.
    books_dir = os.path.abspath(os.environ.get("EPUBLIB_BOOKS_DIR") or os.path.join(root_dir, "books"))
    covers_dir = os.path.abspath(os.environ.get("EPUBLIB_COVERS_DIR") or os.path.join(root_dir, "covers"))
    deleted_dir = os.path.abspath(os.environ.get("EPUBLIB_DELETED_DIR") or os.path.join(root_dir, "deleted"))
    db_path = os.path.join(data_dir, "library.db")
    for d in (data_dir, books_dir, covers_dir):
        os.makedirs(d, exist_ok=True)
    app.config.update(BOOKS_DIR=books_dir, COVERS_DIR=covers_dir, DELETED_DIR=deleted_dir)
    print("ePubLib folders - data: %s | books: %s | covers: %s | deleted: %s"
          % (data_dir, books_dir, covers_dir, deleted_dir), flush=True)
    app.config.update(DATA_DIR=data_dir, MAX_CONTENT_LENGTH=1024 * 1024 * 1024)

    # ----- Password (optional) -----
    # Set EPUBLIB_PASSWORD to require a password. On the PC it is normally left unset; in the
    # Docker container (Synology) the app refuses to start without one.
    password = os.environ.get("EPUBLIB_PASSWORD", "")
    if os.environ.get("EPUBLIB_REQUIRE_PASSWORD") == "1" and not password:
        raise SystemExit("ePubLib: set EPUBLIB_PASSWORD (in docker-compose.yml) before starting the app.")
    # "Open in app" opens the book on the machine running the app, which is useless on a NAS.
    open_in_app_enabled = os.environ.get("EPUBLIB_OPEN_IN_APP", "1") != "0"
    # The key that signs the login cookie is made once and kept in the library folder.
    key_file = os.path.join(data_dir, "secret_key")
    if not os.path.exists(key_file):
        with open(key_file, "w") as fh:
            fh.write(secrets.token_hex(32))
    with open(key_file) as fh:
        app.secret_key = fh.read().strip()
    app.config.update(
        # Browsers share cookies between all ports of one address, so a plain "session" cookie
        # would be overwritten by any other web app on the NAS (and log you out). Use our own name.
        SESSION_COOKIE_NAME="epublib_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    )
    # A changed password logs everyone out, because the cookie holds a fingerprint of it.
    password_tag = hashlib.sha256(("epublib:" + password).encode()).hexdigest()[:16]

    # closing(): sqlite3's own 'with' commits but leaves the file open (and locked on Windows).
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)
        # Categories used by books (also those from before categories were managed) are in the list.
        conn.execute("INSERT OR IGNORE INTO categories (name) SELECT DISTINCT category FROM books WHERE category != ''")
        # Bring files added by earlier versions in line with the naming format.
        conn.row_factory = sqlite3.Row
        books = conn.execute("SELECT * FROM books").fetchall()
        for book in books:
            rename_book_file(conn, books_dir, book)
        # Warn (but change nothing) when book files can't be found, e.g. after a folder moved.
        missing = sum(not os.path.exists(os.path.join(books_dir, b["file_name"])) for b in books)
        if missing:
            print("ePubLib WARNING: %d of %d book files are not in %s. Check the books folder setting."
                  % (missing, len(books), books_dir), flush=True)

    def db():
        if "db" not in g:
            g.db = sqlite3.connect(db_path)
            g.db.row_factory = sqlite3.Row
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    def book_json(row):
        d = dict(row)
        d["has_cover"] = bool(d.pop("cover_name"))
        d["in_todo"] = bool(d["in_todo"])
        d["todo_done"] = bool(d["todo_done"])
        d["author_display"] = last_first(d["author"])
        d["format"] = file_ext(d["file_name"]).lstrip(".")
        for k in ("file_name", "sha256"):
            d.pop(k)
        return d

    def clean_name(value):
        return " ".join(str(value or "").split())

    def existing_category(value):
        """The managed category with this name (ignoring capitals and spaces), or None."""
        value = clean_name(value)
        if not value:
            return None
        row = db().execute("SELECT name FROM categories WHERE name = ?", (value,)).fetchone()
        return row["name"] if row else None

    def category_from_subjects(subjects):
        """On upload: the first of the book's subjects that is a category in the list, else none."""
        for subject in subjects:
            found = existing_category(subject)
            if found:
                return found
        return ""

    # ----- Category management (the Settings window) -----

    def category_list():
        rows = db().execute(
            """SELECT c.name, COUNT(b.id) AS count FROM categories c
               LEFT JOIN books b ON b.category = c.name GROUP BY c.name ORDER BY c.name COLLATE NOCASE"""
        )
        return [dict(r) for r in rows]

    @app.get("/api/categories")
    def list_categories():
        return jsonify(category_list())

    @app.post("/api/categories")
    def add_category():
        name = clean_name((request.get_json(silent=True) or {}).get("name"))
        if not name:
            return jsonify(error="Type a name for the category"), 400
        if existing_category(name):
            return jsonify(error='"%s" is already a category' % existing_category(name)), 409
        db().execute("INSERT INTO categories (name) VALUES (?)", (name,))
        db().commit()
        return jsonify(category_list())

    @app.post("/api/categories/rename")
    def rename_category():
        data = request.get_json(silent=True) or {}
        old = existing_category(data.get("name"))
        new = clean_name(data.get("new_name"))
        if not old:
            return jsonify(error="That category doesn't exist"), 404
        if not new:
            return jsonify(error="Type a name for the category"), 400
        target = existing_category(new)
        if target and target != old:
            # Renaming to another category's name merges the two.
            db().execute("UPDATE books SET category = ? WHERE category = ?", (target, old))
            db().execute("DELETE FROM categories WHERE name = ?", (old,))
        else:
            db().execute("UPDATE categories SET name = ? WHERE name = ?", (new, old))
            db().execute("UPDATE books SET category = ? WHERE category = ?", (new, old))
        db().commit()
        return jsonify(category_list())

    @app.post("/api/categories/delete")
    def delete_category():
        name = existing_category((request.get_json(silent=True) or {}).get("name"))
        if not name:
            return jsonify(error="That category doesn't exist"), 404
        db().execute("UPDATE books SET category = '' WHERE category = ?", (name,))
        db().execute("DELETE FROM categories WHERE name = ?", (name,))
        db().commit()
        return jsonify(category_list())

    def get_book(book_id):
        row = db().execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if row is None:
            abort(404)
        return row

    @app.after_request
    def no_stale_pages(resp):
        # Make the browser check for a newer page, script or style sheet every time,
        # so an updated app shows up without a hard refresh.
        if request.path == "/" or request.path.startswith(("/static/", "/read/")):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.before_request
    def require_login():
        if not password or session.get("auth") == password_tag:
            return None
        if request.path in ("/login", "/static/style.css"):
            return None
        if request.path.startswith("/api/"):
            return jsonify(error="Please log in again"), 401
        return redirect("/login")

    @app.get("/login")
    def login_page():
        if not password:
            return redirect("/")
        return send_from_directory(app.static_folder, "login.html")

    @app.post("/login")
    def login():
        given = request.form.get("password", "")
        if password and hmac.compare_digest(given.encode(), password.encode()):
            session.clear()
            session["auth"] = password_tag
            session.permanent = True
            return redirect("/")
        time.sleep(1)  # slows down guessing
        return redirect("/login?wrong=1")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect("/login" if password else "/")

    @app.get("/api/config")
    def config():
        return jsonify(password=bool(password), open_in_app=open_in_app_enabled)

    # ----- Software update (Settings > Software update) -----
    in_docker = os.path.exists("/.dockerenv")

    @app.get("/api/update")
    def update_status():
        return jsonify(installed=updater.installed_version(), can_install=updater.can_install(),
                       docker=in_docker, repo=updater.REPO)

    @app.post("/api/update/check")
    def update_check():
        try:
            return jsonify(updater.check())
        except updater.UpdateError as e:
            return jsonify(error=str(e)), 502

    @app.post("/api/update/install")
    def update_install():
        ref = str((request.get_json(silent=True) or {}).get("ref", "")).strip()
        if not re.fullmatch(r"[\w.\-]{1,50}", ref):
            return jsonify(error="Unknown version"), 400
        try:
            result = updater.install(ref)
        except updater.UpdateError as e:
            return jsonify(error=str(e)), 409
        except OSError as e:
            return jsonify(error="The update stopped halfway (%s). The old files are in %s."
                           % (e, updater.BACKUP_DIR_NAME)), 500
        # Restart to load the new code: Docker starts the container again by itself, and
        # start.bat starts the app again when it ends with code 3.
        result["restart"] = bool(result["changed"]) and app.config.get("UPDATE_RESTART", True)
        if result["restart"]:
            threading.Timer(1.5, os._exit, args=(3,)).start()
        return jsonify(result)

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/api/books")
    def list_books():
        where, args = [], []
        q = request.args.get("q", "").strip()
        if q:
            where.append("(title LIKE ? OR author LIKE ? OR category LIKE ?)")
            args += ["%" + q + "%"] * 3
        for field in ("category", "author"):
            if field in request.args:
                where.append(field + " = ?")
                args.append(request.args[field])
        fmt = request.args.get("format", "")
        if "." + fmt in FORMATS:
            where.append("lower(file_name) LIKE ?")
            args.append("%." + fmt)
        if request.args.get("todo") == "1":
            where.append("in_todo = 1")
        sort = request.args.get("sort", "uploaded_at")
        order = "ASC" if request.args.get("order") == "asc" else "DESC"
        order_sql = SORTS.get(sort, SORTS["uploaded_at"]).format(order=order)
        sql = "SELECT * FROM books"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY " + order_sql
        return jsonify([book_json(r) for r in db().execute(sql, args)])

    @app.get("/api/facets")
    def facets():
        # With ?format=epub or ?format=pdf the sidebar counts only books of that type.
        fmt = request.args.get("format", "")
        cond, cargs = ("lower(file_name) LIKE ?", ["%." + fmt]) if "." + fmt in FORMATS else ("1", [])

        def counts(field, extra="", extra_args=()):
            rows = db().execute(
                f"SELECT {field} AS name, COUNT(*) AS count FROM books WHERE {cond}{extra} "
                f"GROUP BY {field} ORDER BY {field} COLLATE NOCASE", [*cargs, *extra_args]
            )
            return [dict(r) for r in rows]
        # With ?category=... the author list only has the authors in that category.
        author_filter = (" AND category = ?", (request.args["category"],)) if "category" in request.args else ("", ())
        total = db().execute(f"SELECT COUNT(*) FROM books WHERE {cond}", cargs).fetchone()[0]
        todo = db().execute(f"SELECT COUNT(*), SUM(todo_done) FROM books WHERE in_todo = 1 AND {cond}", cargs).fetchone()
        return jsonify(
            total=total,
            todo=todo[0],
            todo_done=todo[1] or 0,
            categories=counts("category"),
            authors=sorted(
                ({**a, "display": last_first(a["name"])} for a in counts("author", *author_filter)),
                key=lambda a: (a["display"].casefold(), a["name"]),
            ),
        )

    @app.post("/api/books")
    def upload_books():
        files = request.files.getlist("files")
        if not files:
            return jsonify(error="No files were sent"), 400
        added, skipped = [], []
        for f in files:
            name = f.filename or "book.epub"
            ext = file_ext(name)
            if ext not in FORMATS:
                skipped.append({"name": name, "reason": "not an .epub or .pdf file"})
                continue
            fd, tmp = tempfile.mkstemp(suffix=ext, dir=books_dir)
            os.close(fd)
            try:
                f.save(tmp)
                with open(tmp, "rb") as fh:
                    digest = hashlib.file_digest(fh, "sha256").hexdigest()
                dup = db().execute("SELECT id, title FROM books WHERE sha256 = ?", (digest,)).fetchone()
                if dup:
                    skipped.append({"name": name, "reason": "already in the library as \"%s\"" % dup["title"]})
                    continue
                try:
                    meta = FORMATS[ext][1](tmp)
                except (EpubError, Exception) as e:  # noqa: BLE001 - any broken file is skipped
                    skipped.append({"name": name, "reason": "could not read it (%s)" % e})
                    continue
                stem = uuid.uuid4().hex
                file_title = " ".join(os.path.splitext(os.path.basename(name))[0].split())
                # A PDF is titled after its file name (PDF title fields are often empty or
                # meaningless); an EPUB uses its own title, or the file name if it has none.
                title = file_title if ext == ".pdf" else (meta["title"] or file_title)
                file_name = unique_file_name(books_dir, book_base_name(meta["author"], meta["pub_date"], title),
                                             ext=ext)
                os.replace(tmp, os.path.join(books_dir, file_name))
                tmp = None
                cover_name = None
                if meta["cover"]:
                    cover_name = stem + meta["cover_ext"]
                    with open(os.path.join(covers_dir, cover_name), "wb") as cf:
                        cf.write(meta["cover"])
                cur = db().execute(
                    """INSERT INTO books (title, author, category, pub_date, uploaded_at, language,
                       publisher, description, original_name, file_name, cover_name, file_size, sha256)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (title, meta["author"], category_from_subjects(meta["subjects"]), meta["pub_date"], now_iso(),
                     meta["language"], meta["publisher"], meta["description"], name, file_name,
                     cover_name, os.path.getsize(os.path.join(books_dir, file_name)), digest),
                )
                db().commit()
                added.append(book_json(get_book(cur.lastrowid)))
            finally:
                if tmp and os.path.exists(tmp):
                    os.remove(tmp)
        return jsonify(added=added, skipped=skipped)

    @app.get("/api/books/<int:book_id>")
    def show_book(book_id):
        return jsonify(book_json(get_book(book_id)))

    @app.patch("/api/books/<int:book_id>")
    def update_book(book_id):
        book = get_book(book_id)
        data = request.get_json(silent=True) or {}
        sets, args = [], []
        for field in EDITABLE_TEXT:
            if field in data:
                value = str(data[field] or "").strip()
                if field == "category" and value:
                    value = existing_category(value)
                    if not value:
                        return jsonify(error="Choose a category from the list (add new ones in Settings)"), 400
                if field == "title" and not value:
                    return jsonify(error="Title cannot be empty"), 400
                sets.append(field + " = ?")
                args.append(value)
        if "rating" in data:
            try:
                rating = int(data["rating"] or 0)
            except (TypeError, ValueError):
                rating = -1
            if not 0 <= rating <= 5:
                return jsonify(error="Rating must be 0 to 5 stars"), 400
            sets.append("rating = ?")
            args.append(rating)
        if "in_todo" in data:
            in_todo = bool(data["in_todo"])
            sets.append("in_todo = ?")
            args.append(int(in_todo))
            if in_todo and not book["in_todo"]:
                sets += ["todo_added_at = ?", "todo_done = 0"]
                args.append(now_iso())
            if not in_todo:
                sets += ["todo_added_at = NULL", "todo_done = 0"]
        if "todo_done" in data:
            sets.append("todo_done = ?")
            args.append(int(bool(data["todo_done"])))
        if sets:
            db().execute("UPDATE books SET " + ", ".join(sets) + " WHERE id = ?", args + [book_id])
            db().commit()
            rename_book_file(db(), books_dir, get_book(book_id))
        return jsonify(book_json(get_book(book_id)))

    @app.delete("/api/books/<int:book_id>")
    def delete_book(book_id):
        book = get_book(book_id)
        db().execute("DELETE FROM books WHERE id = ?", (book_id,))
        db().commit()
        # The book leaves the library, but its file is kept in the "deleted" folder.
        moved_to = None
        src = os.path.join(books_dir, book["file_name"])
        if os.path.exists(src):
            os.makedirs(deleted_dir, exist_ok=True)
            base, ext = os.path.splitext(book["file_name"])
            moved_to = unique_file_name(deleted_dir, base, ext=ext)
            os.replace(src, os.path.join(deleted_dir, moved_to))
        if book["cover_name"] and os.path.exists(os.path.join(covers_dir, book["cover_name"])):
            os.remove(os.path.join(covers_dir, book["cover_name"]))
        return jsonify(deleted=book_id, moved_to=moved_to and os.path.join(deleted_dir, moved_to))

    @app.get("/api/books/<int:book_id>/cover")
    def cover(book_id):
        book = get_book(book_id)
        if not book["cover_name"]:
            abort(404)
        return send_from_directory(covers_dir, book["cover_name"], max_age=86400)

    @app.get("/read/<int:book_id>")
    def reader(book_id):
        get_book(book_id)
        return send_from_directory(app.static_folder, "reader.html")

    @app.get("/api/books/<int:book_id>/file")
    def book_file(book_id):
        """The book file itself, for the reader in the browser (a PDF is shown by the browser's own viewer)."""
        book = get_book(book_id)
        return send_from_directory(books_dir, book["file_name"], mimetype=FORMATS[file_ext(book["file_name"])][0])

    @app.post("/api/books/<int:book_id>/open")
    def open_in_app(book_id):
        """Open the book in the computer's default program for its file type."""
        book = get_book(book_id)
        if not open_in_app_enabled:
            return jsonify(error="Open in app isn't available here. Use Download instead."), 409
        path = os.path.join(books_dir, book["file_name"])
        try:
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606 - the app only listens on this computer
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
        except OSError as e:
            # Windows says "no application is associated" when nothing handles the file type.
            return jsonify(error="No program is set up to open %s files on this computer (%s)"
                           % (file_ext(book["file_name"]), e.strerror)), 409
        return jsonify(opened=book_id)

    @app.get("/api/books/<int:book_id>/download")
    def download(book_id):
        book = get_book(book_id)
        return send_from_directory(books_dir, book["file_name"], as_attachment=True,
                                   download_name=book["file_name"], mimetype=FORMATS[file_ext(book["file_name"])][0])

    return app


if __name__ == "__main__":
    port = int(os.environ.get("EPUBLIB_PORT", "5000"))
    app = create_app()
    print("ePubLib is running at http://127.0.0.1:%d  (library folder: %s)" % (port, app.config["DATA_DIR"]))
    print("Close this window or press Ctrl+C to stop.")
    # The browser isn't opened automatically; set EPUBLIB_OPEN_BROWSER=1 to have it opened.
    if os.environ.get("EPUBLIB_OPEN_BROWSER") == "1":
        import webbrowser
        webbrowser.open("http://127.0.0.1:%d" % port)
    # Only this computer can reach the app, unless EPUBLIB_HOST says otherwise.
    app.run(host=os.environ.get("EPUBLIB_HOST", "127.0.0.1"), port=port)
