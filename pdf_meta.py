"""Read metadata (title, author, date, category) and a cover image from a PDF file.

Uses pypdfium2 (the PDF engine of Chrome) to read the document information and to
draw the first page as the cover.
"""
import io

import pypdfium2 as pdfium

from epub_meta import EpubError, normalize_date


class PdfError(EpubError):
    pass


def read_pdf(path):
    try:
        pdf = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as e:
        raise PdfError("Not a readable PDF file (%s)" % e) from e
    try:
        meta = pdf.get_metadata_dict(skip_empty=True)
        # PDF dates look like "D:20010512120000+01'00'".
        raw_date = (meta.get("CreationDate") or meta.get("ModDate") or "").replace("D:", "", 1)
        date = normalize_date(raw_date[:4] + ("-" + raw_date[4:6] if len(raw_date) >= 6 else "")
                              + ("-" + raw_date[6:8] if len(raw_date) >= 8 else "")) if raw_date[:4].isdigit() else ""
        subject = meta.get("Subject", "") or meta.get("Keywords", "")
        category = subject.replace(";", ",").split(",")[0].strip() if subject else ""
        info = {
            "title": " ".join(meta.get("Title", "").split()),
            "author": " ".join(meta.get("Author", "").split()),
            "category": category[:80],
            "subjects": [category] if category else [],
            "pub_date": date,
            "language": "",
            "publisher": "",
            "description": "",
            "cover": None,
            "cover_ext": None,
        }
        if len(pdf) > 0:
            try:
                page = pdf[0]
                width = page.get_width() or 1
                image = page.render(scale=400 / width).to_pil()
                buf = io.BytesIO()
                image.convert("RGB").save(buf, "JPEG", quality=82)
                info["cover"] = buf.getvalue()
                info["cover_ext"] = ".jpg"
            except Exception:  # noqa: BLE001 - a PDF without a drawable first page has no cover
                pass
        return info
    finally:
        pdf.close()
