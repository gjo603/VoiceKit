"""Which of these phrases occur in this PDF? — helper for macros\\SortFiles.ahk.

Usage:  python pdf_match.py <file.pdf> <phrases.txt>

<phrases.txt> is UTF-8 (a BOM is fine), one phrase per line; a line ends at
"\n" only (a "\r" before it is white space). The text layer of
the first 5 pages is searched for each phrase: case ignored, and every run of
white space (line breaks and non-breaking spaces too) treated as one space on
both sides. There is no OCR, so a scanned page without a text layer matches
nothing.

Prints exactly one status line and exits 0:
    PDF_MATCH_OK: 1 3     the line numbers (1-based) of the phrases found;
                          nothing after the colon when none was found
    NEEDS_PYPDF           the pypdf library is missing (the caller offers the
                          one-time install)
    PDF_MATCH_FAILED      the PDF couldn't be read (damaged, password, not a PDF)
Exits 2 with a usage line when the arguments are wrong.

It never prints the PDF's text, the phrases or the file's name: file names,
phrases and document text are client data. Offline, standard library + pypdf.
"""
import logging
import sys

PAGES = 5


def norm(s: str) -> str:
    """Case folded, every run of white space made one space, ends trimmed."""
    return " ".join(s.split()).casefold()


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: pdf_match.py <file.pdf> <phrases.txt>")
        return 2
    try:
        from pypdf import PdfReader
    except ImportError:
        print("NEEDS_PYPDF")          # the caller recognises this and offers the install
        return 0
    # pypdf reports damaged-but-readable files through logging (stderr); keep
    # that quiet so only the status line is said.
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    src, phrases_file = sys.argv[1], sys.argv[2]
    try:
        # Lines end at "\n" only. splitlines() would also break at U+2028,
        # U+0085, 1C-1F ..., so phrase N here would no longer be the Nth
        # phrase the caller wrote, and a different rule would get the match.
        with open(phrases_file, encoding="utf-8-sig", newline="") as f:
            phrases = [norm(line) for line in f.read().split("\n")]
        reader = PdfReader(src)
        if reader.is_encrypted:
            # Scans are sometimes "encrypted" with an empty owner password.
            reader.decrypt("")
        parts = []
        for i, page in enumerate(reader.pages):
            if i >= PAGES:
                break
            try:
                parts.append(page.extract_text() or "")
            except Exception:
                parts.append("")      # one unreadable page doesn't spoil the rest
        text = norm(" ".join(parts))
        found = [str(n) for n, p in enumerate(phrases, 1) if p and p in text]
        print("PDF_MATCH_OK: " + " ".join(found))
        return 0
    except Exception:
        # No detail: an exception's message can quote the file's name or text.
        print("PDF_MATCH_FAILED")
        return 0


if __name__ == "__main__":
    sys.exit(main())
