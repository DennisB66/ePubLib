"""Read metadata (title, author, category, date, cover) from an EPUB file.

Uses only the Python standard library. An EPUB is a zip archive; the file
META-INF/container.xml points at the OPF package document, which holds the
Dublin Core metadata and the manifest that names the cover image.
"""
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET

NS = {
    "c": "urn:oasis:names:tc:opendocument:xmlns:container",
    "opf": "http://www.idpf.org/2007/opf",
    "dc": "http://purl.org/dc/elements/1.1/",
}
OPF_NS = "{http://www.idpf.org/2007/opf}"


class EpubError(Exception):
    pass


def _text(el):
    return " ".join((el.text or "").split()) if el is not None else ""


def normalize_date(raw):
    """Turn '2001', '2001-05' or '2001-05-12T00:00:00Z' into a sortable ISO prefix."""
    if not raw:
        return ""
    m = re.match(r"\s*(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?", raw)
    if not m:
        return ""
    year, month, day = m.groups()
    out = year
    if month:
        out += "-%02d" % int(month)
        if day:
            out += "-%02d" % int(day)
    return out


def _pick_date(metadata):
    """Prefer a publication date over modification/creation dates."""
    dates = metadata.findall("dc:date", NS)
    if not dates:
        return ""
    for d in dates:
        event = d.get(OPF_NS + "event", "").lower()
        if event in ("publication", "original-publication", "published"):
            return normalize_date(_text(d))
    for d in dates:
        if not d.get(OPF_NS + "event"):
            return normalize_date(_text(d))
    return normalize_date(_text(dates[0]))


def _find_cover(root, opf_dir, names):
    manifest = root.find("opf:manifest", NS)
    if manifest is None:
        return None
    items = manifest.findall("opf:item", NS)
    by_id = {i.get("id"): i for i in items}
    candidates = []
    # EPUB 3: properties="cover-image"
    candidates += [i for i in items if "cover-image" in (i.get("properties") or "").split()]
    # EPUB 2: <meta name="cover" content="item-id"/>
    for meta in root.iter(OPF_NS + "meta"):
        if meta.get("name") == "cover" and meta.get("content") in by_id:
            candidates.append(by_id[meta.get("content")])
    # Fallback: an image whose id or file name mentions "cover"
    candidates += [
        i for i in items
        if (i.get("media-type") or "").startswith("image/")
        and "cover" in ((i.get("id") or "") + (i.get("href") or "")).lower()
    ]
    for item in candidates:
        if not (item.get("media-type") or "").startswith("image/"):
            continue
        path = posixpath.normpath(posixpath.join(opf_dir, item.get("href", "")))
        if path in names:
            return path, item.get("media-type")
    return None


def read_epub(path):
    """Return a dict with the book's metadata and, if found, its cover bytes."""
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise EpubError("Not a valid EPUB (zip) file") from e
    with zf:
        names = set(zf.namelist())
        if "META-INF/container.xml" not in names:
            raise EpubError("Missing META-INF/container.xml")
        container = ET.fromstring(zf.read("META-INF/container.xml"))
        rootfile = container.find(".//c:rootfile", NS)
        if rootfile is None or not rootfile.get("full-path"):
            raise EpubError("container.xml names no package document")
        opf_path = rootfile.get("full-path")
        if opf_path not in names:
            raise EpubError("Package document %s is missing" % opf_path)
        root = ET.fromstring(zf.read(opf_path))
        metadata = root.find("opf:metadata", NS)
        if metadata is None:
            raise EpubError("Package document has no metadata")

        creators = metadata.findall("dc:creator", NS)
        authors = [c for c in creators if c.get(OPF_NS + "role") in (None, "aut")] or creators
        subjects = [_text(s) for s in metadata.findall("dc:subject", NS) if _text(s)]

        info = {
            "title": _text(metadata.find("dc:title", NS)),
            "author": " & ".join(_text(a) for a in authors if _text(a)),
            "category": subjects[0] if subjects else "",
            "subjects": subjects,
            "pub_date": _pick_date(metadata),
            "language": _text(metadata.find("dc:language", NS)),
            "publisher": _text(metadata.find("dc:publisher", NS)),
            "description": re.sub(r"<[^>]+>", " ", _text(metadata.find("dc:description", NS))).strip(),
            "cover": None,
            "cover_ext": None,
        }
        cover = _find_cover(root, posixpath.dirname(opf_path), names)
        if cover:
            cpath, mtype = cover
            info["cover"] = zf.read(cpath)
            info["cover_ext"] = {
                "image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif",
                "image/webp": ".webp", "image/svg+xml": ".svg",
            }.get(mtype, ".img")
        return info
