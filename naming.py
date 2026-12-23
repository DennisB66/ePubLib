"""How book files are named: '<last name> (<prefix>), <first name> (<year>) <title>.epub'."""
import os

INVALID_CHARS = '\\/:*?"<>|'
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *("COM%d" % i for i in range(1, 10)), *("LPT%d" % i for i in range(1, 10))}
NAME_PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "di", "da", "du", "le", "la", "ten", "ter", "te", "'t", "op", "het", "in"}
NAME_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}


def file_ext(file_name):
    return os.path.splitext(file_name)[1].lower()


def _fmt(last, prefix, first):
    text = " ".join(last) + (" (%s)" % " ".join(prefix) if prefix else "")
    return text + (", " + " ".join(first) if first else "")


def _turn_around(name):
    """One author, already with single spaces: see last_first."""
    if "," in name:
        last, first = (p.split() for p in name.split(",", 1))
        prefix = []
        while len(last) > 1 and last[0] in NAME_PARTICLES:      # 'van der Berg, Jan'
            prefix.append(last.pop(0))
        tail = []
        while len(first) > 1 and first[-1] in NAME_PARTICLES:   # 'Berg, Jan van der'
            tail.insert(0, first.pop())
        return _fmt(last, prefix + tail, first)
    words = name.split()
    suffix = []
    while len(words) > 2 and words[-1].lower() in NAME_SUFFIXES:
        suffix.insert(0, words.pop())
    if len(words) < 2:
        return " ".join(words + suffix)
    i = len(words) - 1
    while i > 1 and words[i - 1].lower() in NAME_PARTICLES:
        i -= 1
    particles = words[i:-1]
    prefix = [w for w in particles if w in NAME_PARTICLES]
    last = [w for w in particles if w not in NAME_PARTICLES] + words[-1:]
    return _fmt(last, prefix, words[:i] + suffix)


def last_first(author):
    """'Jan van der Berg' -> 'Berg (van der), Jan'. Several authors joined by '&' are each turned around.

    Lowercase name prefixes (van, der, de...) go in brackets after the last name, Dutch style.
    A capitalised one, as in 'Ursula K. Le Guin', is part of the last name. A name that already
    holds a comma ('Herbert, Frank', 'Berg, Jan van der') keeps its order, and a single word
    ('Homer') is kept as it is.
    """
    names = (" ".join(name.split()) for name in author.split("&"))
    return " & ".join(_turn_around(name) for name in names if name)


def _clean(text):
    text = "".join(" " if c in INVALID_CHARS or ord(c) < 32 else c for c in text or "")
    return " ".join(text.split())


def book_base_name(author, pub_date, title):
    """'<last name>, <first name> (<year>) <title>', made safe for Windows file names.

    The year part is left out when the publication date is unknown.
    """
    author = _clean(last_first(author or "")) or "Unknown author"
    year = (pub_date or "")[:4]
    name = author + (" (%s)" % year if year.isdigit() else "") + " " + (_clean(title) or "Untitled")
    name = name[:150].rstrip(" .")
    if name.upper() in RESERVED_NAMES:
        name += "_"
    return name


def unique_file_name(folder, base, current=None, ext=".epub"):
    """Return base + ext, adding ' (2)', ' (3)'... if another file already has that name.

    `current` is the book's own file name, which never counts as taken (also not when only
    its capitals differ, since Windows file names are case-insensitive)."""
    n = 1
    while True:
        candidate = base + (" (%d)" % n if n > 1 else "") + ext
        if (current and candidate.lower() == current.lower()) or not os.path.exists(os.path.join(folder, candidate)):
            return candidate
        n += 1
