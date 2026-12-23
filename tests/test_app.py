import io
import os
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app  # noqa: E402
from epub_meta import normalize_date, read_epub  # noqa: E402

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
       b"\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def fixed_writestr(z, name, data):
    # A fixed date makes the same book give the same bytes, whatever the clock says.
    z.writestr(zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0)), data)



def make_epub(title="A Book", author="Jane Doe", subject="Fiction", date="2001-05-12", cover=True, epub3=True):
    meta_cover = "" if epub3 else '<meta name="cover" content="cov"/>'
    props = ' properties="cover-image"' if epub3 else ""
    cover_item = f'<item id="cov" href="images/cover.png" media-type="image/png"{props}/>' if cover else ""
    opf = f"""<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>{title}</dc:title>
    <dc:creator opf:role="aut">{author}</dc:creator>
    {"<dc:subject>%s</dc:subject>" % subject if subject else ""}
    <dc:date opf:event="modification">2020-01-01</dc:date>
    <dc:date opf:event="publication">{date}</dc:date>
    <dc:language>en</dc:language>
    {meta_cover}
  </metadata>
  <manifest>{cover_item}<item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>
  <spine><itemref idref="c1"/></spine>
</package>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        fixed_writestr(z, "mimetype", "application/epub+zip")
        fixed_writestr(z, "META-INF/container.xml", """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>""")
        fixed_writestr(z, "OEBPS/content.opf", opf)
        fixed_writestr(z, "OEBPS/c1.xhtml", "<html><body><p>Hi</p></body></html>")
        if cover:
            fixed_writestr(z, "OEBPS/images/cover.png", PNG)
    return buf.getvalue()


def make_pdf(title="A Paper", author="Ann Smith", date="D:20190304120000+01'00'", subject="Science"):
    """A one-page PDF with a document information dictionary."""
    content = b"0 0 1 rg 20 20 100 100 re f"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        ("<< /Title (%s) /Author (%s) /CreationDate (%s) /Subject (%s) >>" % (title, author, date, subject)).encode(),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info 5 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


@pytest.fixture
def client(tmp_path):
    return create_app(str(tmp_path)).test_client()


def upload(client, *books):
    data = {"files": [(io.BytesIO(b), name) for name, b in books]}
    return client.post("/api/books", data=data, content_type="multipart/form-data").get_json()


def test_normalize_date():
    assert normalize_date("2001") == "2001"
    assert normalize_date("2001-5") == "2001-05"
    assert normalize_date("2001-05-12T00:00:00Z") == "2001-05-12"
    assert normalize_date("unknown") == ""


@pytest.mark.parametrize("epub3", [True, False])
def test_read_epub(tmp_path, epub3):
    p = tmp_path / "b.epub"
    p.write_bytes(make_epub(epub3=epub3))
    info = read_epub(str(p))
    assert info["title"] == "A Book"
    assert info["author"] == "Jane Doe"
    assert info["category"] == "Fiction"
    assert info["pub_date"] == "2001-05-12"  # publication date wins over modification
    assert info["cover"] == PNG and info["cover_ext"] == ".png"


def test_upload_skips_duplicates_and_bad_files(client):
    r = upload(client, ("a.epub", make_epub()), ("notes.txt", b"x"), ("broken.epub", b"not a zip"),
               ("broken.pdf", b"not a pdf"))
    assert len(r["added"]) == 1
    assert {s["name"] for s in r["skipped"]} == {"notes.txt", "broken.epub", "broken.pdf"}
    r = upload(client, ("again.epub", make_epub()))
    assert r["added"] == [] and "already in the library" in r["skipped"][0]["reason"]


def test_cover_and_download(client):
    book = upload(client, ("a.epub", make_epub()))["added"][0]
    assert book["has_cover"]
    assert client.get(f"/api/books/{book['id']}/cover").data == PNG
    resp = client.get(f"/api/books/{book['id']}/download")
    assert resp.status_code == 200 and resp.data[:2] == b"PK"
    assert "A Book.epub" in resp.headers["Content-Disposition"]


def test_filter_sort_and_facets(client):
    for name in ("History", "Fiction"):
        add_cat(client, name)
    upload(client,
           ("1.epub", make_epub("Old", "Ann", "History", "1950")),
           ("2.epub", make_epub("New", "Bob", "Fiction", "2020-03-01")),
           ("3.epub", make_epub("Mid", "Ann", "Fiction", "1999-07")),
           ("4.epub", make_epub("Undated", "Cy", "", "")))
    titles = lambda **kw: [b["title"] for b in client.get("/api/books", query_string=kw).get_json()]  # noqa: E731
    assert titles(sort="pub_date", order="asc") == ["Old", "Mid", "New", "Undated"]
    assert titles(sort="pub_date", order="desc") == ["New", "Mid", "Old", "Undated"]  # undated always last
    assert titles(sort="uploaded_at", order="asc") == ["Old", "New", "Mid", "Undated"]
    assert titles(sort="uploaded_at", order="desc") == ["Undated", "Mid", "New", "Old"]
    assert titles(category="Fiction", sort="title", order="asc") == ["Mid", "New"]
    assert titles(author="Ann", sort="title", order="asc") == ["Mid", "Old"]
    assert titles(q="und") == ["Undated"]
    f = client.get("/api/facets").get_json()
    assert f["total"] == 4
    assert {c["name"]: c["count"] for c in f["categories"]} == {"": 1, "Fiction": 2, "History": 1}
    assert {a["name"]: a["count"] for a in f["authors"]} == {"Ann": 2, "Bob": 1, "Cy": 1}


def test_rating_and_todo(client):
    book = upload(client, ("a.epub", make_epub()))["added"][0]
    bid = book["id"]
    patch = lambda body: client.patch(f"/api/books/{bid}", json=body)  # noqa: E731
    assert patch({"rating": 4}).get_json()["rating"] == 4
    assert patch({"rating": 6}).status_code == 400
    assert patch({"rating": 0}).get_json()["rating"] == 0
    b = patch({"in_todo": True}).get_json()
    assert b["in_todo"] and b["todo_added_at"] and not b["todo_done"]
    assert patch({"todo_done": True}).get_json()["todo_done"]
    f = client.get("/api/facets").get_json()
    assert (f["todo"], f["todo_done"]) == (1, 1)
    assert len(client.get("/api/books?todo=1").get_json()) == 1
    b = patch({"in_todo": False}).get_json()
    assert not b["in_todo"] and not b["todo_done"]
    assert client.get("/api/books?todo=1").get_json() == []


def test_edit_and_delete(client, tmp_path):
    add_cat(client, "Sci-fi")
    bid = upload(client, ("a.epub", make_epub()))["added"][0]["id"]
    b = client.patch(f"/api/books/{bid}", json={"category": "Sci-fi", "author": "J. Doe"}).get_json()
    assert (b["category"], b["author"]) == ("Sci-fi", "J. Doe")
    assert client.patch(f"/api/books/{bid}", json={"title": " "}).status_code == 400
    assert client.delete(f"/api/books/{bid}").status_code == 200
    assert client.get(f"/api/books/{bid}").status_code == 404
    assert os.listdir(tmp_path / "books") == [] and os.listdir(tmp_path / "covers") == []
    assert os.listdir(tmp_path / "deleted") == ["Doe, J. (2001) A Book.epub"]
    # Deleting the same book again after adding it back keeps both copies in "deleted".
    bid = upload(client, ("a.epub", make_epub()))["added"][0]["id"]
    client.patch(f"/api/books/{bid}", json={"author": "J. Doe"})
    client.delete(f"/api/books/{bid}")
    assert sorted(os.listdir(tmp_path / "deleted")) == ["Doe, J. (2001) A Book (2).epub", "Doe, J. (2001) A Book.epub"]


def test_stored_file_names(client, tmp_path):
    from naming import book_base_name
    assert book_base_name("Frank Herbert", "1965-08-01", "Dune") == "Herbert, Frank (1965) Dune"
    assert book_base_name("", "", "What? Why: Now/Then") == "Unknown author What Why Now Then"
    files = lambda: sorted(os.listdir(tmp_path / "books"))  # noqa: E731
    bid = upload(client, ("x.epub", make_epub("Dune", "Frank Herbert", date="1965-08-01")))["added"][0]["id"]
    assert files() == ["Herbert, Frank (1965) Dune.epub"]
    # A different file that gets the same name is numbered instead of overwriting.
    upload(client, ("y.epub", make_epub("Dune", "Frank Herbert", subject="Other", date="1965")))
    assert files() == ["Herbert, Frank (1965) Dune (2).epub", "Herbert, Frank (1965) Dune.epub"]
    # Editing the details renames the stored file, and downloads use that name.
    client.patch(f"/api/books/{bid}", json={"title": "Dune Messiah", "pub_date": "1969"})
    assert "Herbert, Frank (1969) Dune Messiah.epub" in files()
    resp = client.get(f"/api/books/{bid}/download")
    assert "Dune Messiah.epub" in resp.headers["Content-Disposition"]


def test_last_first():
    from naming import last_first
    assert last_first("Frank Herbert") == "Herbert, Frank"
    assert last_first("Ursula K. Le Guin") == "Le Guin, Ursula K."
    assert last_first("Jan van der Berg") == "Berg (van der), Jan"
    assert last_first("van der Berg, Jan") == "Berg (van der), Jan"
    assert last_first("Berg, Jan van der") == "Berg (van der), Jan"
    assert last_first("Berg (van der), Jan") == "Berg (van der), Jan"
    assert last_first("Ludwig van Beethoven") == "Beethoven (van), Ludwig"
    assert last_first("Herbert, Frank") == "Herbert, Frank"
    assert last_first("Homer") == "Homer"
    assert last_first("Martin Luther King Jr.") == "King, Martin Luther Jr."
    assert last_first("Terry Pratchett & Neil Gaiman") == "Pratchett, Terry & Gaiman, Neil"


def test_file_name_edge_cases(tmp_path):
    from naming import book_base_name, unique_file_name
    # Characters Windows doesn't allow become spaces; no year without a date; empty parts get a stand-in.
    assert book_base_name("Jane Doe", "", 'What? A "Book": 1/2') == "Doe, Jane What A Book 1 2"
    assert book_base_name("", "n.d.", "") == "Unknown author Untitled"
    assert len(book_base_name("A B", "2001", "x" * 300)) == 150
    (tmp_path / "Doe, Jane (2001) Book.epub").write_text("")
    (tmp_path / "Doe, Jane (2001) Book (2).epub").write_text("")
    assert unique_file_name(str(tmp_path), "Doe, Jane (2001) Book") == "Doe, Jane (2001) Book (3).epub"
    # A book's own file never counts as taken, also when only its capitals differ.
    assert unique_file_name(str(tmp_path), "Doe, Jane (2001) Book", "doe, jane (2001) book.epub") == "Doe, Jane (2001) Book.epub"
    assert unique_file_name(str(tmp_path), "Other", ext=".pdf") == "Other.pdf"


def test_pdf_dates():
    from pdf_meta import pdf_date
    assert pdf_date("D:20010512120000+01'00'") == "2001-05-12"
    assert (pdf_date("D:200105"), pdf_date("D:2001"), pdf_date("20010512")) == ("2001-05", "2001", "2001-05-12")
    assert pdf_date("") == pdf_date("D:abc") == pdf_date("D:19") == ""


def test_old_file_names_are_renamed_on_start(tmp_path):
    client = create_app(str(tmp_path)).test_client()
    bid = upload(client, ("x.epub", make_epub("Emma", "Jane Austen", date="1815")))["added"][0]["id"]
    import sqlite3
    os.rename(tmp_path / "books" / "Austen, Jane (1815) Emma.epub", tmp_path / "books" / "abc123.epub")
    with sqlite3.connect(tmp_path / "library.db") as conn:
        conn.execute("UPDATE books SET file_name = 'abc123.epub' WHERE id = ?", (bid,))
    create_app(str(tmp_path))
    assert os.listdir(tmp_path / "books") == ["Austen, Jane (1815) Emma.epub"]


def test_authors_shown_last_name_first(client):
    upload(client, ("1.epub", make_epub("A", "Jan van der Berg")), ("2.epub", make_epub("B", "Frank Herbert")),
           ("3.epub", make_epub("C", "Isaac Asimov")))
    books = client.get("/api/books").get_json()
    assert {b["author_display"] for b in books} == {"Berg (van der), Jan", "Herbert, Frank", "Asimov, Isaac"}
    authors = client.get("/api/facets").get_json()["authors"]
    assert [a["display"] for a in authors] == ["Asimov, Isaac", "Berg (van der), Jan", "Herbert, Frank"]
    assert authors[1]["name"] == "Jan van der Berg"  # the filter still uses the stored name


def test_reader_and_open_in_app(client, monkeypatch):
    import app as app_module
    bid = upload(client, ("a.epub", make_epub()))["added"][0]["id"]
    assert b"reader.js" in client.get(f"/read/{bid}").data
    assert client.get("/read/999").status_code == 404
    assert client.get(f"/api/books/{bid}/file").data[:2] == b"PK"
    opened = []
    monkeypatch.setattr(app_module.subprocess, "Popen", lambda args: opened.append(args))
    monkeypatch.setattr(app_module.os, "startfile", lambda p: opened.append(p), raising=False)
    assert client.post(f"/api/books/{bid}/open").status_code == 200
    path = opened[0] if isinstance(opened[0], str) else opened[0][-1]
    assert path.endswith("Doe, Jane (2001) A Book.epub")


def test_pdf_upload(client, tmp_path):
    add_cat(client, "Science")
    book = upload(client, ("A Paper.PDF", make_pdf(title="Title inside the PDF")))["added"][0]
    # The title comes from the file name, the other details from the PDF.
    assert (book["title"], book["author"], book["category"], book["pub_date"]) == ("A Paper", "Ann Smith", "Science", "2019-03-04")
    assert book["format"] == "pdf" and book["has_cover"]
    assert os.listdir(tmp_path / "books") == ["Smith, Ann (2019) A Paper.pdf"]
    cover = client.get(f"/api/books/{book['id']}/cover").data
    assert cover[:3] == b"\xff\xd8\xff"  # a JPEG of the first page
    resp = client.get(f"/api/books/{book['id']}/file")
    assert resp.mimetype == "application/pdf" and resp.data[:5] == b"%PDF-"
    resp.close()
    resp = client.get(f"/api/books/{book['id']}/download")
    assert "A Paper.pdf" in resp.headers["Content-Disposition"]
    resp.close()  # Windows can't rename a file that is still open
    # Editing renames the file and keeps it a .pdf
    client.patch(f"/api/books/{book['id']}", json={"title": "Better Title"})
    assert os.listdir(tmp_path / "books") == ["Smith, Ann (2019) Better Title.pdf"]


def test_pdf_without_metadata_uses_file_name(client):
    book = upload(client, ("My Notes.pdf", make_pdf(title="", author="", date="", subject="")))["added"][0]
    assert (book["title"], book["author"], book["pub_date"]) == ("My Notes", "", "")


def add_cat(client, name):
    return client.post("/api/categories", json={"name": name})


def test_categories_are_managed(client):
    assert add_cat(client, "Science Fiction").status_code == 200
    assert add_cat(client, " science  fiction ").status_code == 409
    assert add_cat(client, "").status_code == 400
    # On upload, a subject that matches a category (apart from capitals and spaces) is used ...
    a = upload(client, ("a.epub", make_epub("A", subject="science  fiction")))["added"][0]
    assert a["category"] == "Science Fiction"
    # ... and a subject that isn't a category leaves the book without one.
    b = upload(client, ("b.epub", make_epub("B", subject="History")))["added"][0]
    assert b["category"] == ""
    patch = lambda bid, cat: client.patch(f"/api/books/{bid}", json={"category": cat})  # noqa: E731
    assert patch(b["id"], "History").status_code == 400  # not in the list
    assert patch(b["id"], "SCIENCE FICTION").get_json()["category"] == "Science Fiction"
    assert patch(b["id"], "").get_json()["category"] == ""
    cats = lambda: {c["name"]: c["count"] for c in client.get("/api/categories").get_json()}  # noqa: E731
    add_cat(client, "Poetry")
    assert cats() == {"Science Fiction": 1, "Poetry": 0}


def test_rename_merge_and_delete_category(client):
    for name in ("SF", "Science Fiction", "Poetry"):
        add_cat(client, name)
    a = upload(client, ("a.epub", make_epub("A", subject="SF")))["added"][0]
    b = upload(client, ("b.epub", make_epub("B", subject="Science Fiction")))["added"][0]
    c = upload(client, ("c.epub", make_epub("C", subject="Poetry")))["added"][0]
    cats = lambda: {x["name"]: x["count"] for x in client.get("/api/categories").get_json()}  # noqa: E731
    book = lambda x: client.get(f"/api/books/{x['id']}").get_json()["category"]  # noqa: E731
    # Rename
    client.post("/api/categories/rename", json={"name": "Poetry", "new_name": "Poems"})
    assert book(c) == "Poems" and "Poetry" not in cats()
    # Renaming to an existing name merges
    client.post("/api/categories/rename", json={"name": "SF", "new_name": "science fiction"})
    assert cats() == {"Science Fiction": 2, "Poems": 1}
    assert book(a) == book(b) == "Science Fiction"
    # Delete: the books stay, without a category
    client.post("/api/categories/delete", json={"name": "Poems"})
    assert cats() == {"Science Fiction": 2} and book(c) == ""


def test_existing_book_categories_join_the_list(tmp_path):
    import sqlite3
    client = create_app(str(tmp_path)).test_client()
    bid = upload(client, ("a.epub", make_epub()))["added"][0]["id"]
    with sqlite3.connect(tmp_path / "library.db") as conn:
        conn.execute("UPDATE books SET category = 'Old Category' WHERE id = ?", (bid,))
    client = create_app(str(tmp_path)).test_client()
    assert client.get("/api/categories").get_json() == [{"name": "Old Category", "count": 1}]


def test_filter_by_type(client):
    upload(client, ("a.epub", make_epub("Book")), ("Paper.pdf", make_pdf("Title inside")))
    titles = lambda **kw: sorted(b["title"] for b in client.get("/api/books", query_string=kw).get_json())  # noqa: E731
    assert titles() == ["Book", "Paper"]
    assert titles(format="epub") == ["Book"]
    assert titles(format="pdf") == ["Paper"]
    assert titles(format="nonsense") == ["Book", "Paper"]


def test_sidebar_follows_type(client):
    upload(client, ("a.epub", make_epub("Book", "Ann Lee")), ("b.pdf", make_pdf("Paper", "Bob Ray")))
    facets = lambda **kw: client.get("/api/facets", query_string=kw).get_json()  # noqa: E731
    assert [a["name"] for a in facets()["authors"]] == ["Ann Lee", "Bob Ray"]
    f = facets(format="pdf")
    assert f["total"] == 1 and [a["name"] for a in f["authors"]] == ["Bob Ray"]
    assert [a["name"] for a in facets(format="epub")["authors"]] == ["Ann Lee"]


def test_authors_limited_to_category(client):
    add_cat(client, "Poetry")
    upload(client, ("a.epub", make_epub("A", "Ann Lee", subject="Poetry")), ("b.epub", make_epub("B", "Bob Ray", subject="")))
    names = lambda **kw: [a["name"] for a in client.get("/api/facets", query_string=kw).get_json()["authors"]]  # noqa: E731
    assert names() == ["Ann Lee", "Bob Ray"]
    assert names(category="Poetry") == ["Ann Lee"]
    assert names(category="") == ["Bob Ray"]  # Uncategorized
    # The category list itself stays complete.
    cats = [c["name"] for c in client.get("/api/facets", query_string={"category": "Poetry"}).get_json()["categories"]]
    assert cats == ["", "Poetry"]
    books = client.get("/api/books", query_string={"category": "Poetry", "author": "Ann Lee"}).get_json()
    assert [b["title"] for b in books] == ["A"]


def test_password(tmp_path, monkeypatch):
    monkeypatch.setenv("EPUBLIB_PASSWORD", "s3cret")
    client = create_app(str(tmp_path)).test_client()
    assert client.get("/").status_code == 302 and client.get("/").location.endswith("/login")
    assert client.get("/api/books").status_code == 401
    assert client.get("/login").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/app.js").status_code == 302
    r = client.post("/login", data={"password": "wrong"})
    assert r.location.endswith("/login?wrong=1") and client.get("/api/books").status_code == 401
    r = client.post("/login", data={"password": "s3cret"})
    assert r.location.endswith("/") and client.get("/api/books").status_code == 200
    assert client.get("/api/config").get_json()["password"] is True
    # A new password logs everyone out.
    monkeypatch.setenv("EPUBLIB_PASSWORD", "other")
    client2 = create_app(str(tmp_path)).test_client()
    client2.set_cookie("epublib_session", client.get_cookie("epublib_session").value)
    assert client2.get("/api/books").status_code == 401
    client.post("/logout")
    assert client.get("/api/books").status_code == 401


def test_no_password_on_pc(client):
    assert client.get("/api/books").status_code == 200
    assert client.get("/login").location.endswith("/")
    assert client.get("/api/config").get_json() == {"password": False, "open_in_app": True}


def test_container_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("EPUBLIB_REQUIRE_PASSWORD", "1")
    with pytest.raises(SystemExit):
        create_app(str(tmp_path))
    monkeypatch.setenv("EPUBLIB_PASSWORD", "pw")
    monkeypatch.setenv("EPUBLIB_OPEN_IN_APP", "0")
    client = create_app(str(tmp_path)).test_client()
    client.post("/login", data={"password": "pw"})
    bid = upload(client, ("a.epub", make_epub()))["added"][0]["id"]
    assert client.post(f"/api/books/{bid}/open").status_code == 409
    assert client.get("/api/config").get_json()["open_in_app"] is False


def test_login_survives_other_apps_cookies(tmp_path, monkeypatch):
    # Another web app on the same NAS (other port) setting a "session" cookie must not log us out.
    monkeypatch.setenv("EPUBLIB_PASSWORD", "pw")
    client = create_app(str(tmp_path)).test_client()
    client.post("/login", data={"password": "pw"})
    client.set_cookie("session", "something-from-another-app")
    for _ in range(3):
        assert client.get("/api/books").status_code == 200



def test_reupload_pdf_is_skipped(client):
    pdf = make_pdf(title="Inside")
    book = upload(client, ("First Name.pdf", pdf))["added"][0]
    r = upload(client, ("Better Name.pdf", pdf))
    assert r["added"] == [] and "already in the library" in r["skipped"][0]["reason"]
    assert client.get(f"/api/books/{book['id']}").get_json()["title"] == "First Name"


def test_separate_folders(tmp_path, monkeypatch, capsys):
    for name in ("books", "covers", "deleted"):
        monkeypatch.setenv("EPUBLIB_%s_DIR" % name.upper(), str(tmp_path / ("elsewhere_" + name)))
    client = create_app(str(tmp_path / "data")).test_client()
    bid = upload(client, ("a.epub", make_epub()))["added"][0]["id"]
    assert os.listdir(tmp_path / "elsewhere_books") == ["Doe, Jane (2001) A Book.epub"]
    assert len(os.listdir(tmp_path / "elsewhere_covers")) == 1
    assert sorted(os.listdir(tmp_path / "data")) == ["library.db", "secret_key"]
    assert client.get(f"/api/books/{bid}/cover").status_code == 200
    client.delete(f"/api/books/{bid}")
    assert os.listdir(tmp_path / "elsewhere_deleted") == ["Doe, Jane (2001) A Book.epub"]
    # Pointing the books folder at a wrong place only warns; nothing is changed.
    bid = upload(client, ("b.epub", make_epub("B")))["added"][0]["id"]
    monkeypatch.setenv("EPUBLIB_BOOKS_DIR", str(tmp_path / "wrong"))
    create_app(str(tmp_path / "data"))
    assert "1 of 1 book files are not in" in capsys.readouterr().out
    monkeypatch.setenv("EPUBLIB_BOOKS_DIR", str(tmp_path / "elsewhere_books"))
    client = create_app(str(tmp_path / "data")).test_client()
    assert client.get(f"/api/books/{bid}/download").status_code == 200


def test_default_library_moves_database_into_data(tmp_path, monkeypatch):
    import app as app_module
    monkeypatch.delenv("EPUBLIB_DATA", raising=False)
    monkeypatch.setattr(app_module, "BASE_DIR", str(tmp_path))
    old = tmp_path / "library"
    # An old-style library: database and key straight in library, books in library/books.
    client = create_app(str(old)).test_client()
    upload(client, ("a.epub", make_epub()))
    key = (old / "secret_key").read_text()
    client = create_app().test_client()
    assert sorted(os.listdir(old / "data")) == ["library.db", "secret_key"]
    assert not (old / "library.db").exists() and (old / "data" / "secret_key").read_text() == key
    books = client.get("/api/books").get_json()
    books = books["books"] if isinstance(books, dict) else books
    assert len(books) == 1
    assert client.get("/api/books/%s/download" % books[0]["id"]).status_code == 200
    # A second database in the old place is never silently picked or replaced.
    (old / "library.db").write_bytes(b"x")
    with pytest.raises(SystemExit, match="both"):
        create_app()
    assert (old / "library.db").read_bytes() == b"x"


def fake_github(files, releases=(), tags=(), exists=True):
    """A stand-in for the GitHub API: `releases` is a list of release dicts, `tags` tag names."""
    import json
    import updater
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr("DennisB66-ePubLib-abc123/" + name, content)

    def get(url, timeout=20):
        if url == updater.API:
            return b"{}" if exists else None
        if "/releases" in url:
            return json.dumps(list(releases)).encode()
        if "/tags" in url:
            return json.dumps([{"name": t} for t in tags]).encode()
        if "/zipball/" in url:
            return buf.getvalue()
        return None
    return get


def test_update_check_and_install(tmp_path):
    import updater
    (tmp_path / "VERSION").write_text("0.2\n")
    (tmp_path / "app.py").write_text("old app")
    (tmp_path / "docker-compose.yml").write_text('EPUBLIB_PASSWORD: "secret"')
    (tmp_path / "library").mkdir()
    (tmp_path / "library" / "library.db").write_text("db")
    get = fake_github({}, releases=[{"tag_name": "v0.3", "body": "New things", "html_url": "u"}])
    info = updater.check(str(tmp_path), get)
    assert info["newer"] and info["latest"] == "v0.3" and info["notes"] == "New things"
    assert info["releases_url"] == "https://github.com/%s/releases" % updater.REPO
    assert not updater.check(str(tmp_path), fake_github({}, tags=["v0.1", "v0.2"]))["newer"]
    assert updater.check(str(tmp_path), fake_github({}, tags=["v0.1", "v0.10", "v0.9"]))["latest"] == "v0.10"
    with pytest.raises(updater.UpdateError, match="private"):
        updater.check(str(tmp_path), fake_github({}, exists=False))
    with pytest.raises(updater.UpdateError, match="No version"):
        updater.check(str(tmp_path), fake_github({}))

    get = fake_github({
        "VERSION": "0.3\n", "app.py": "new app", "static/app.js": "js", "requirements.txt": "flask",
        "docker-compose.yml": 'EPUBLIB_PASSWORD: ""', "library/library.db": "empty",
        "start.bat": "new bat", "../evil.py": "x", "other/thing.txt": "x",
    })
    result = updater.install("v0.3", str(tmp_path), get)
    assert (tmp_path / "app.py").read_text() == "new app"
    assert (tmp_path / "static" / "app.js").read_text() == "js"
    assert updater.installed_version(str(tmp_path)) == "0.3" and result["new"] == "0.3"
    assert result["needs_build"]
    # Never touched: the password file, the library, start.bat, unknown folders.
    assert (tmp_path / "docker-compose.yml").read_text() == 'EPUBLIB_PASSWORD: "secret"'
    assert (tmp_path / "library" / "library.db").read_text() == "db"
    assert not (tmp_path / "start.bat").exists() and not (tmp_path / "other").exists()
    assert not (tmp_path.parent / "evil.py").exists()
    backup = result["backup"]
    assert open(os.path.join(backup, "app.py")).read() == "old app"
    # Something that isn't ePubLib is refused without changing anything.
    with pytest.raises(updater.UpdateError, match="doesn't look like"):
        updater.install("v9", str(tmp_path), fake_github({"README.md": "hi"}))
    assert (tmp_path / "app.py").read_text() == "new app"


def test_update_versions_list():
    import updater
    releases = [
        {"tag_name": "v0.2", "name": "v0.2", "body": " Update page \n", "html_url": "u2",
         "published_at": "2026-12-23T14:27:01Z"},
        {"tag_name": "v0.10", "name": "", "body": None, "published_at": "2027-02-01T08:00:00Z"},
        {"tag_name": "v0.4", "draft": True, "body": "not yet"},
        {"tag_name": "", "body": "no tag"},
    ]
    vs = updater.versions(fake_github({}, releases=releases, tags=["v0.2", "v0.1", "latest"]))
    # Newest first by number (0.10 after 0.9), drafts and tags without a number left out.
    assert [v["tag"] for v in vs] == ["v0.10", "v0.2", "v0.1"]
    v010, v02, v01 = vs
    assert v010["name"] == "v0.10" and v010["notes"] == "" and v010["date"] == "2027-02-01"
    assert (v02["notes"], v02["date"], v02["url"]) == ("Update page", "2026-12-23", "u2")
    # A tag without a release still shows, with a link to its files.
    assert v01["date"] == "" and v01["url"].endswith("/tree/v0.1")
    # Only versions from 0.2 on have the update page, so they can update themselves later.
    assert [v["self_updating"] for v in vs] == [True, True, False]
    assert updater.versions(fake_github({})) == []


def test_update_check_marks_each_version(tmp_path):
    import updater
    (tmp_path / "VERSION").write_text("0.2\n")
    info = updater.check(str(tmp_path), fake_github({}, tags=["v0.1", "v0.2", "v0.2.1"]))
    assert info["installed"] == "0.2" and info["latest"] == info["ref"] == "v0.2.1" and info["newer"]
    assert [(v["tag"], v["state"]) for v in info["versions"]] == [
        ("v0.2.1", "newer"), ("v0.2", "installed"), ("v0.1", "older")]
    (tmp_path / "VERSION").write_text("0.2.1\n")
    info = updater.check(str(tmp_path), fake_github({}, tags=["v0.1", "v0.2", "v0.2.1"]))
    assert not info["newer"] and info["versions"][0]["state"] == "installed"


def test_update_install_old_version_without_version_file(tmp_path):
    import updater
    (tmp_path / "VERSION").write_text("0.2\n")
    (tmp_path / "app.py").write_text("0.2 app")
    result = updater.install("v0.1", str(tmp_path), fake_github({"app.py": "0.1 app"}))
    # v0.1 had no VERSION file: the version installed is taken from the tag.
    assert updater.installed_version(str(tmp_path)) == "0.1" and result["old"] == "0.2"
    assert sorted(result["changed"]) == ["VERSION", "app.py"] and not result["needs_build"]
    # Installing the same version again changes nothing and makes no backup.
    again = updater.install("v0.1", str(tmp_path), fake_github({"app.py": "0.1 app"}))
    assert again["changed"] == [] and again["backup"] == ""


def test_update_api(client, monkeypatch):
    import updater
    assert client.get("/api/update").get_json()["installed"]
    monkeypatch.setattr(updater, "check", lambda: (_ for _ in ()).throw(updater.UpdateError("offline")))
    res = client.post("/api/update/check")
    assert res.status_code == 502 and res.get_json()["error"] == "offline"
    assert client.post("/api/update/install", json={"ref": "../x"}).status_code == 400
    monkeypatch.setattr(updater, "install", lambda ref: dict(old="0.2", new="0.3", changed=[], backup="", needs_build=False))
    assert client.post("/api/update/install", json={"ref": "v0.3"}).get_json()["restart"] is False
