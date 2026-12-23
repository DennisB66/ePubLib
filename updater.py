"""Software update: compare this copy of ePubLib with the newest version on GitHub and install it.

Only the app's own files are replaced. The library (database, books, covers), docker-compose.yml
(which holds the NAS password), the Python environment and any other file are never touched.
Replaced files are first copied to update-backup/<old version>-<time>/ so an update can be undone.
"""
import io
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
import zipfile

REPO = "DennisB66/ePubLib"
API = "https://api.github.com/repos/" + REPO
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKUP_DIR_NAME = "update-backup"

# What an update may write: the app's own files, nothing else.
# start.bat is left alone: Windows reads it while it runs, so replacing it mid-run breaks it.
TOP_LEVEL_FILES = {"VERSION", "Dockerfile", "requirements.txt", "README.md", ".dockerignore", ".gitignore"}
FOLDERS = ("static/", "tests/")
NEVER = {"docker-compose.yml"}
# A change to these needs a rebuild of the container (Action > Build) on the NAS.
BUILD_FILES = {"requirements.txt", "Dockerfile"}


class UpdateError(Exception):
    pass


def installed_version(base_dir=BASE_DIR):
    try:
        with open(os.path.join(base_dir, "VERSION"), encoding="utf-8") as fh:
            return fh.read().strip() or "unknown"
    except OSError:
        return "unknown"


def version_key(text):
    """'v0.10' -> (0, 10); text without numbers sorts lowest."""
    return tuple(int(n) for n in re.findall(r"\d+", text or "")) or (-1,)


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "ePubLib-updater",
                                               "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code == 403:
            raise UpdateError("GitHub refused the request (too many checks?). Try again in an hour.")
        raise UpdateError("GitHub answered with error %d." % e.code)
    except (urllib.error.URLError, OSError) as e:
        raise UpdateError("Could not reach GitHub (%s). Is this device online?" % getattr(e, "reason", e))


# Versions before this one have no update page, so they can't update themselves afterwards.
SELF_UPDATING_FROM = (0, 2)


def versions(get=_get):
    """All published versions, newest first: releases (with their notes and date) and any tag
    without a release. Each is dict(tag, name, date, notes, url)."""
    if get(API) is None:
        raise UpdateError("The repository %s can't be found. If it was made private, the app "
                          "can't check for updates; make it public again or update by hand." % REPO)
    found = {}
    data = get(API + "/releases?per_page=100")
    for rel in json.loads(data) if data else []:
        if rel.get("draft") or not rel.get("tag_name"):
            continue
        tag = rel["tag_name"]
        found[tag] = dict(tag=tag, name=rel.get("name") or tag, date=(rel.get("published_at") or "")[:10],
                          notes=(rel.get("body") or "").strip(), url=rel.get("html_url", ""))
    data = get(API + "/tags?per_page=100")
    for t in json.loads(data) if data else []:
        found.setdefault(t["name"], dict(tag=t["name"], name=t["name"], date="", notes="",
                                         url="https://github.com/%s/tree/%s" % (REPO, t["name"])))
    out = [v for v in found.values() if re.search(r"\d", v["tag"])]
    for v in out:
        v["self_updating"] = version_key(v["tag"]) >= SELF_UPDATING_FROM
    return sorted(out, key=lambda v: version_key(v["tag"]), reverse=True)


def check(base_dir=BASE_DIR, get=_get):
    mine = installed_version(base_dir)
    vs = versions(get)
    if not vs:
        raise UpdateError("No version has been published on GitHub yet.")
    for v in vs:
        cmp = (version_key(v["tag"]) > version_key(mine)) - (version_key(v["tag"]) < version_key(mine))
        v["state"] = {1: "newer", 0: "installed", -1: "older"}[cmp]
    newest = vs[0]
    return dict(installed=mine, latest=newest["tag"], ref=newest["tag"], notes=newest["notes"],
                url=newest["url"], newer=newest["state"] == "newer", versions=vs,
                releases_url="https://github.com/%s/releases" % REPO)


def _allowed(rel):
    if rel in NEVER or rel.startswith("/") or ".." in rel.split("/") or "\\" in rel:
        return False
    if "/" not in rel:
        return rel in TOP_LEVEL_FILES or rel.endswith(".py")
    return rel.startswith(FOLDERS)


def can_install(base_dir=BASE_DIR):
    return os.access(base_dir, os.W_OK)


def install(ref, base_dir=BASE_DIR, get=_get):
    """Download version `ref` and put its app files in place. Returns a summary dict."""
    if not can_install(base_dir):
        raise UpdateError("The app folder is read-only here, so the update can't be installed "
                          "from this page.")
    data = get(API + "/zipball/" + ref, timeout=120)
    if not data:
        raise UpdateError("Version %s could not be downloaded." % ref)
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise UpdateError("The download was damaged. Nothing was changed; try again.")
    # GitHub puts everything in one folder named <owner>-<repo>-<commit>/.
    files = {}
    for info in zf.infolist():
        if info.is_dir() or "/" not in info.filename:
            continue
        rel = info.filename.split("/", 1)[1]
        if _allowed(rel):
            files[rel] = zf.read(info)
    if "app.py" not in files:
        raise UpdateError("The download doesn't look like ePubLib. Nothing was changed.")
    if "VERSION" not in files:
        # Versions before 0.2 had no VERSION file: record which one this is.
        files["VERSION"] = (ref.lstrip("vV") + "\n").encode()
    old_version = installed_version(base_dir)
    changed = [rel for rel, content in sorted(files.items()) if _differs(base_dir, rel, content)]
    backup = os.path.join(base_dir, BACKUP_DIR_NAME,
                          "%s-%s" % (re.sub(r"[^\w.-]", "_", old_version), time.strftime("%Y%m%d-%H%M%S")))
    for rel in changed:
        target = os.path.join(base_dir, *rel.split("/"))
        if os.path.exists(target):
            dest = os.path.join(backup, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy2(target, dest)
    for rel in changed:
        target = os.path.join(base_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".updating"
        with open(tmp, "wb") as fh:
            fh.write(files[rel])
        os.replace(tmp, target)
    return dict(old=old_version, new=installed_version(base_dir), changed=changed,
                backup=backup if changed else "",
                needs_build=any(rel in BUILD_FILES for rel in changed))


def _differs(base_dir, rel, content):
    path = os.path.join(base_dir, *rel.split("/"))
    try:
        with open(path, "rb") as fh:
            return fh.read() != content
    except OSError:
        return True
