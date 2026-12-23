# ePubLib

A small library app for your EPUB and PDF ebooks. It runs on your own computer and you use it in your browser.

## Features

- **Add ebooks** with the *Add eBook* button or by dropping `.epub` or `.pdf` files on the page. Title, author, publication date and cover are read from the file. For a PDF the date is the PDF's creation date and the cover is its first page; PDFs carry a red *PDF* label in the list. The same file is never added twice.
- **Categories** are managed in *Settings* (the ⚙ button): add, rename, merge (rename one to the name of another) or delete them. In *Edit* you pick a book's category from that list. When you add an ebook, it gets the first of its subjects that is already in your list, otherwise no category.
- **Browse by category or author** from the sidebar, or group the whole library by category or author.
- **Sort** by upload date or publication date (newest or oldest first), and also by title or stars.
- **To Read list**: click *+ To Read* on a book. The *To Read* view lets you tick books off as read or remove them.
- **Stars**: click 1 to 5 stars on any book. Click the same star again to clear the rating.
- **Read**: click a book to open it in the reader in your browser. Use the arrows, the arrow keys or the mouse wheel to turn pages, the *Contents* menu to jump to a chapter, A− / A+ for the text size, and the page-width menu (Narrow, Medium or Wide) to make the page fit your screen, and choose 1 or 2 pages side by side. Your place is remembered. A PDF opens in your browser's own PDF viewer. *Open in app* opens the book in the program Windows uses for .epub or .pdf files instead.
- **Edit** title, author, category, publication date and description, **download** it, or **delete** it. Deleting removes the book from the library but keeps its file in the `deleted` folder inside the library folder.
- **Search** by title, author or category.

## Running it on Windows

1. Install Python 3.11 or newer from <https://www.python.org/downloads/> (tick *Add python.exe to PATH*).
2. Double-click `start.bat`. The first time it sets things up, which takes a minute.
3. Open <http://127.0.0.1:5000> in your browser (the app doesn't open it for you; set `EPUBLIB_OPEN_BROWSER=1` if you want it to). Keep the black window open while you use the app; close it to stop.

## Running it on a Synology NAS

This uses **Container Manager** (Synology's Docker app). It works on Synology models that offer Container Manager in Package Center, with an Intel/AMD or an ARM (64-bit) processor.

1. In DSM, open **Package Center** and install **Container Manager**.
2. Stop the app on your PC. In File Station, create the folder `docker/epublib` (the `docker` shared folder is made by Container Manager) and copy into it everything from your ePubLib folder **except** `.venv`. Include the `library` folder, so your books, stars, categories and To Read list come along.
3. Open `docker-compose.yml` in that folder (for example with the Text Editor package, or edit it on your PC before copying) and fill in your own password between the quotes after `EPUBLIB_PASSWORD:`. The app won't start without one.
4. In Container Manager, go to **Project > Create**. Give it the name `epublib`, choose the `docker/epublib` folder as its path, and pick **Use existing docker-compose.yml**. Click through to **Done**; the first start builds the app, which takes a few minutes.
5. Open `http://<NAS address>:5050` from any device at home and log in with your password.

Good to know:
- The port is 5050 because DSM itself uses 5000. To change it, edit the `5050:5000` line in `docker-compose.yml` (only the first number).
- *Open in app* is hidden on the NAS, because it would open the book on the NAS itself. Read in the browser or use *Download*.
- To change the password, edit `docker-compose.yml` and in Container Manager choose the project, **Action > Build** (or Stop and Start). Everyone is logged out after a change.
- After an update of the app, copy the new files over the old ones on the NAS (never the `library` folder or `docker-compose.yml`, which holds your password). Files in `static` show up after a page refresh; for a changed `.py` file choose **Action > Stop** and then **Action > Start**. Only a changed `requirements.txt` or `Dockerfile` needs **Action > Build**.
- Keep the app on your home network: don't forward its port in your router to the internet.
- On the PC nothing changes: `start.bat` runs without a password. You can set one there too with `$env:EPUBLIB_PASSWORD = "..."` before starting.

### Keeping books, covers and deleted books in other NAS folders

By default everything is in `docker/epublib/library`. You can give the book files, the covers and the deleted books each their own NAS folder; the database (`library.db`) and `secret_key` stay in `library`. To move them safely:

1. In Container Manager, select **epublib** and choose **Action > Stop**.
2. In File Station, create the new folders, for example `eBooks/books`, `eBooks/covers` and `eBooks/deleted` in a shared folder `eBooks`.
3. **Copy** (don't move) the contents of `docker/epublib/library/books`, `.../covers` and `.../deleted` into the new folders.
4. Open `docker/epublib/docker-compose.yml` on the NAS and add these lines. Under `volumes:` (below `- ./:/app:ro`, same indentation):

   ```
         - /volume1/eBooks/books:/books
         - /volume1/eBooks/covers:/covers
         - /volume1/eBooks/deleted:/deleted
   ```

   and under `environment:` (below `EPUBLIB_PASSWORD: ...`, same indentation):

   ```
         EPUBLIB_BOOKS_DIR: /books
         EPUBLIB_COVERS_DIR: /covers
         EPUBLIB_DELETED_DIR: /deleted
   ```

   Change `/volume1/eBooks/...` to your folders (File Station shows the volume under the folder's *Properties*). Leave out the pairs of lines for folders you don't want to move.
5. Choose **Action > Build**. The project starts again with the new folders.
6. Check that books open and covers show. In Container Manager, the container's **Log** lists the folders in use and shows a WARNING if book files can't be found; nothing is changed or removed when that happens.
7. Only when everything works, delete the old copies in `docker/epublib/library/books`, `covers` and `deleted`.

On the PC the same settings work as environment variables (`$env:EPUBLIB_BOOKS_DIR = "D:\Books"` and so on) before starting the app.

## Where your books are kept

Everything lives in the `library` folder next to the app. On the PC, `library\data` holds `library.db` (the catalogue, ratings, categories and To Read list), `secret_key` (signs the login cookie when a password is set), and next to `data` are `books/` (the EPUB files, named `<last name> (<prefix>), <first name> (<year>) <title>.epub`, for example `Herbert, Frank (1965) Dune.epub` or `Berg (van der), Jan (2001) Title.epub`; the year is left out when unknown, and the file is renamed when you edit those details) and `covers/`. Back up that folder to back up your library. (Older versions kept those two files straight in `library`; the app moves them into `library\data` by itself.) To keep it somewhere else, set the `EPUBLIB_DATA` environment variable to another folder before starting; that folder then holds `library.db` and `secret_key` itself, as on the NAS. `EPUBLIB_PORT` changes the port (default 5000).

## Software update

**Settings > Software update** shows the installed version (from the `VERSION` file) and checks
the DennisB66/ePubLib repository on GitHub for a newer release (or tag). Nothing is fetched until
you click **Check for updates**.

**Install** downloads that version and replaces only the app's own files (`*.py`, `static/`,
`tests/`, `VERSION`, `requirements.txt`, `Dockerfile`, `README.md`). It never touches the
library, `docker-compose.yml`, `.venv` or `start.bat`. The replaced files are first copied to
`update-backup/<old version>-<time>/`. Then the app restarts by itself: `start.bat` starts it
again (and installs new requirements), and Docker restarts the container.

On the NAS the app folder is mounted read-only (`./:/app:ro`), so the page shows the steps to
update by hand. To install from the page there too, change that line to `- ./:/app` and choose
Action > Build once. If an update changes `requirements.txt` or the `Dockerfile`, choose
Action > Build afterwards. If the repository is made private, the check says so and you update
by hand.

The page also lists **all versions** (releases and tags) with their release notes. Any of them can be installed, also an older one to go back; versions before 0.2 have no update page, so after going back to one of those you update by hand.

To publish a new version: raise the number in `VERSION`, push, and create a GitHub release
named `v<number>`.

## For developers

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt pytest
.venv\Scripts\python -m pytest
```

`app.py` is the Flask server and JSON API, `naming.py` holds the rules for book file names, `epub_meta.py` and `pdf_meta.py` read EPUB and PDF metadata, `updater.py` is the software update, and `static/` holds the pages (`reader.html` / `reader.js` is the reader). `static/vendor/` contains [epub.js](https://github.com/futurepress/epub.js) 0.3.93 and [JSZip](https://stuk.github.io/jszip/) 3.10.1, with their licences.
