"""Download the current Parkway to Port Authority PDFs and rebuild data/schedule.json.

The commuter page is scraped for the real PDF links. A guessed filename is used
only when that page has no Parkway to Port Authority link at all.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import traceback
import urllib.error
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.extract import extract_pdf, specific_dates, validate_extraction

DATA_PATH = ROOT / "data" / "schedule.json"
PDF_DIR = ROOT / "source" / "pdfs"
FAILURE_PATH = ROOT / "refresh-failure.md"
PAGE_URL = "https://academybus.com/commuter"
ORIGIN = "https://academybus.com/"
FALLBACK_PDF = ORIGIN + "Uploads/CommuterPDFs/ParkwaytoPort_Oct8_2026.pdf"
NY = ZoneInfo("America/New_York")
UA = "Mozilla/5.0 (compatible; academy-bus-109/1.0; +https://github.com/davefrank102-blip/academy-bus-109)"

MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lists = []
        self._depth = 0
        self._links = []
        self._href = None
        self._chunks = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "li":
            if self._depth == 0:
                self._links = []
            self._depth += 1
        elif tag == "a" and self._depth and self._chunks is None:
            self._href = attrs.get("href") or ""
            self._chunks = []

    def handle_endtag(self, tag):
        if tag == "a" and self._chunks is not None:
            text = " ".join("".join(self._chunks).split())
            self._links.append({"href": self._href, "text": text})
            self._chunks = None
            self._href = None
        elif tag == "li" and self._depth:
            self._depth -= 1
            if self._depth == 0:
                self.lists.append(self._links)
                self._links = []

    def handle_data(self, data):
        if self._chunks is not None:
            self._chunks.append(data)


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def absolute_url(href: str) -> str:
    if href.startswith("http://") or href.startswith("https://"):
        return href
    return ORIGIN + href.lstrip("/")


def is_parkway_port(text: str) -> bool:
    folded = " ".join(text.split()).lower()
    return "parkway to port authority" in folded and "wall" not in folded


def parse_parkway_links(html: str) -> list[dict]:
    """Return the Parkway to Port Authority files linked on the commuter page."""
    parser = _LinkParser()
    parser.feed(html)
    found = []
    for links in parser.lists:
        title = next((link for link in links if is_parkway_port(link["text"])), None)
        if not title or not title["href"].lower().endswith(".pdf"):
            continue
        kind = "friday" if "friday" in title["text"].lower() else "weekday"
        found.append(
            {
                "kind": kind,
                "role": "current",
                "href": title["href"],
                "url": absolute_url(title["href"]),
                "text": title["text"],
                "effective": None,
            }
        )
        for link in links:
            if link["href"] == title["href"] or not link["href"].lower().endswith(".pdf"):
                continue
            if "wall" in link["text"].lower():
                continue
            effective = effective_date(link["text"])
            if effective:
                found.append(
                    {
                        "kind": kind,
                        "role": "upcoming",
                        "href": link["href"],
                        "url": absolute_url(link["href"]),
                        "text": link["text"],
                        "effective": effective,
                    }
                )
                continue
            if "holiday" in link["text"].lower():
                found.append(
                    {
                        "kind": "holiday",
                        "role": "holiday",
                        "href": link["href"],
                        "url": absolute_url(link["href"]),
                        "text": link["text"],
                        "effective": None,
                    }
                )
    return found


def holiday_notice_url(html: str) -> str | None:
    parser = _LinkParser()
    parser.feed(html)
    for links in parser.lists:
        if any(is_parkway_port(link["text"]) for link in links):
            continue
        for link in links:
            text = link["text"].lower()
            href = link["href"].lower()
            if not href.endswith(".pdf"):
                continue
            if "holiday" in text and "schedule" not in text:
                return absolute_url(link["href"])
    return None


def effective_date(text: str) -> str | None:
    match = re.search(
        r"(January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+(\d{1,2}),\s*(\d{4})",
        text,
        re.I,
    )
    if not match:
        return None
    month = MONTHS[match.group(1)[:3].lower()]
    return f"{int(match.group(3)):04d}-{month:02d}-{int(match.group(2)):02d}"


def dates_from_label(text: str, year: int) -> list[str]:
    """Backup date parse for labels like 'Dec. 21 & 22' or '12/24 & 12/31'."""
    if re.search(r"\d{1,2}/\d{1,2}", text):
        return specific_dates(text, year)
    month_re = re.compile(
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?",
        re.I,
    )
    found = []
    matches = list(month_re.finditer(text))
    for index, match in enumerate(matches):
        month = MONTHS[match.group(1).lower()[:3]]
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        chunk = text[match.end() : end]
        for start_day, end_day in re.findall(r"(\d{1,2})\s*[-–]\s*(\d{1,2})", chunk):
            for day in range(int(start_day), int(end_day) + 1):
                found.append(f"{year:04d}-{month:02d}-{day:02d}")
        without_ranges = re.sub(r"\d{1,2}\s*[-–]\s*\d{1,2}", " ", chunk)
        for day in re.findall(r"\d{1,2}", without_ranges):
            found.append(f"{year:04d}-{month:02d}-{int(day):02d}")
    return sorted(set(found))


def year_from_name(name: str, fallback: int) -> int:
    match = re.search(r"(20\d{2})", name)
    return int(match.group(1)) if match else fallback


def load_previous() -> dict | None:
    if not DATA_PATH.exists():
        return None
    return json.loads(DATA_PATH.read_text())


def choose_version(document: dict, iso_date: str, weekday: str):
    """Pick the timetable for a New York calendar day.

    weekday is mon..sun. Specific holiday dates win over the regular weekday
    or Friday sheet. A version whose validFrom is still in the future stays
    off until that morning. Saturday and Sunday have no sheet.
    """
    if weekday not in WEEKDAYS:
        raise ValueError(weekday)
    for entry in document.get("noService") or []:
        if entry.get("date") == iso_date:
            return None, entry.get("reason") or "No service"
    specific = [
        version
        for version in document.get("versions") or []
        if iso_date in (version.get("specificDates") or [])
    ]
    if specific:
        return specific[0], None
    if weekday in ("sat", "sun"):
        return None, "No weekend service is listed for Parkway to Port Authority."
    candidates = []
    for version in document.get("versions") or []:
        if weekday not in (version.get("days") or []):
            continue
        if version.get("specificDates"):
            continue
        start = version.get("validFrom")
        end = version.get("validThrough")
        if start and iso_date < start:
            continue
        if end and iso_date > end:
            continue
        candidates.append(version)
    if not candidates:
        return None, "No schedule is on file for this day."
    candidates.sort(key=lambda version: version.get("validFrom") or "")
    return candidates[-1], None


def _version_id(item: dict, extracted: dict, dates: list[str], valid_from: str | None) -> str:
    filename = extracted["filename"]
    if item["kind"] == "holiday":
        letter = re.search(r"Schedule([A-C])", filename, re.I)
        token = letter.group(1).lower() if letter else "day"
        year = dates[0][:4] if dates else str(year_from_name(filename, 0) or "undated")
        return f"holiday-{token}-{year}"
    kind = "friday" if item["kind"] == "friday" else "weekday"
    return f"{kind}-{valid_from or filename}"


def build_version(item: dict, extracted: dict, pdf_bytes: bytes, now_year: int) -> dict:
    filename = item["url"].rstrip("/").split("/")[-1]
    file_year = year_from_name(filename, now_year)
    dates = specific_dates(extracted.get("operates"), file_year)
    if item["kind"] == "holiday" and not dates:
        dates = dates_from_label(item["text"], file_year)
    valid_from = item.get("effective") or extracted.get("printedDate")
    if item["kind"] == "holiday":
        days = []
        valid_from = dates[0] if dates else valid_from
    elif item["kind"] == "friday":
        days = ["fri"]
    else:
        days = ["mon", "tue", "wed", "thu"]
    label = {
        "weekday": "Monday–Thursday",
        "friday": "Friday",
        "holiday": extracted.get("operates") or item["text"],
    }[item["kind"]]
    return {
        "id": _version_id(item, {**extracted, "filename": filename}, dates, valid_from),
        "label": label,
        "kind": item["kind"],
        "role": item["role"],
        "linkText": item["text"],
        "days": days,
        "specificDates": dates,
        "validFrom": valid_from,
        "validThrough": None,
        "operates": extracted.get("operates"),
        "printedDate": extracted.get("printedDate"),
        "pdfCreated": extracted.get("pdfCreated"),
        "pdfFilename": filename,
        "pdfUrl": item["url"],
        "sha256": hashlib.sha256(pdf_bytes).hexdigest(),
        "notes": extracted.get("notes") or [],
        "glossary": extracted.get("glossary") or {},
        "phone": extracted.get("phone"),
        "toNyc": extracted["toNyc"],
        "fromNyc": extracted["fromNyc"],
    }


def parse_notice(text: str, operating_dates: set[str]) -> tuple[list[dict], list[str]]:
    """Turn the customer-notice PDF into no-service dates and conflict notes."""
    english = re.split(r"Academy operar", text, maxsplit=1)[0]
    year_match = re.search(
        r"(January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+\d{1,2},\s*(20\d{2})",
        english,
        re.I,
    )
    year = int(year_match.group(2)) if year_match else datetime.now(NY).year
    notice_label = year_match.group(0) if year_match else "the holiday notice"
    block_match = re.search(r"NO SERVICE:\s*(.+)", english, re.I | re.S)
    entries = []
    notes = []
    if not block_match:
        return entries, notes
    block = block_match.group(1).strip().split("\n")[0]
    for match in re.finditer(
        r"([A-Za-z][A-Za-z'’ ]*Day)\s+(\d{1,2})/(\d{1,2})",
        block,
    ):
        name = re.sub(r"^and\s+", "", " ".join(match.group(1).split()), flags=re.I)
        month = int(match.group(2))
        day = int(match.group(3))
        iso = f"{year:04d}-{month:02d}-{day:02d}"
        if iso in operating_dates and "new year" in name.lower() and (month, day) != (1, 1):
            new_years = f"{year + 1:04d}-01-01"
            notes.append(
                f"Academy's customer notice dated {notice_label} lists no service on "
                f"{name} {month}/{day}, but a Parkway to Port timetable operates that day "
                f"(Schedule C is New Year's Eve). This app keeps that timetable and treats "
                f"{new_years} (New Year's Day) as no service, matching Academy's major-holiday policy."
            )
            if new_years not in operating_dates:
                entries.append(
                    {
                        "date": new_years,
                        "reason": (
                            "New Year's Day. Academy does not run major holidays. "
                            f"The {notice_label} notice calls {month}/{day} New Year's Day, "
                            "which conflicts with the New Year's Eve timetable, so January 1 is used."
                        ),
                    }
                )
            continue
        if iso in operating_dates:
            notes.append(
                f"The holiday notice lists {name} {iso} under no service, but a Parkway to Port "
                "timetable covers that date. The timetable is shown."
            )
            continue
        entries.append(
            {
                "date": iso,
                "reason": f"{name}. Academy's customer notice ({notice_label}) says no service.",
            }
        )
    if re.search(r"NO SERVICE\s+to Jersey City or Shore Points", english, re.I):
        notes.append(
            "The holiday notice says Schedule C has no service to Jersey City or Shore Points. "
            "The Parkway to Port Schedule C PDF still lists Exit 109 trips, and those trips are shown."
        )
    return entries, notes


def build_uncertainties(versions: list[dict], notice_notes: list[str]) -> list[str]:
    notes = list(notice_notes)
    glossaries = {}
    for version in versions:
        for code, meaning in (version.get("glossary") or {}).items():
            glossaries.setdefault(code, meaning)
    undefined = []
    for version in versions:
        glossary = version.get("glossary") or {}
        labels = {
            label
            for trip in version["toNyc"] + version["fromNyc"]
            for label in trip.get("labels") or []
        }
        for label in sorted(labels):
            if label not in glossary and label in glossaries:
                undefined.append((version["label"], version.get("pdfFilename") or "", glossaries[label]))
    if undefined:
        where = ", ".join(sorted({f"{label} ({filename})" for label, filename, _meaning in undefined}))
        meaning = undefined[0][2].title()
        notes.append(
            f"{where} prints CL on a trip without defining it. Another sheet in this set "
            f"defines CL as {meaning}."
        )
    sheets_with_star = []
    legend = None
    for version in versions:
        has_star = any(
            stop.get("asterisk")
            for trip in version["toNyc"] + version["fromNyc"]
            for stop in trip.get("stops") or []
        )
        if has_star:
            sheets_with_star.append(version["label"])
        for note in version.get("notes") or []:
            if "cheesequake" in note.lower():
                legend = note
    if sheets_with_star and legend:
        bare = [
            version["label"]
            for version in versions
            if version["label"] in sheets_with_star
            and not any("cheesequake" in note.lower() for note in version.get("notes") or [])
        ]
        if bare:
            notes.append(
                f"{', '.join(dict.fromkeys(bare))} marks Jon Bon Jovi Service Area and Arrive Port Authority "
                f"with an asterisk but does not define it. A sheet in this set says: {legend.rstrip('.')}. "
                "That legend does not give a separate meaning for the asterisk on Arrive Port Authority."
            )
    highlighted = []
    for version in versions:
        for trip in version["toNyc"] + version["fromNyc"]:
            if trip.get("highlightedStops"):
                highlighted.append(version["label"])
                break
    if highlighted:
        notes.append(
            "At least one stop time is highlighted yellow on "
            + ", ".join(highlighted)
            + ". The same yellow marks GATE CHANGE rows. The PDF does not say what a yellow "
            "time means when the row is not a gate change."
        )
    return notes


def _slot_key(version: dict) -> tuple:
    if version.get("kind") == "holiday":
        return ("holiday", tuple(version.get("specificDates") or ()), version.get("pdfFilename"))
    return (version.get("kind"), version.get("role"), version.get("validFrom"))


def write_document(document: dict) -> None:
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(json.dumps(document, indent=2) + "\n")


def main() -> int:
    now = datetime.now(NY).isoformat(timespec="seconds")
    previous = load_previous()
    failures = []
    try:
        html = fetch(PAGE_URL).decode("utf-8", "replace")
        items = parse_parkway_links(html)
        notice_href = holiday_notice_url(html)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        FAILURE_PATH.write_text(
            f"Could not read {PAGE_URL}.\n\n```\n{error}\n```\n\nThe published schedule was left unchanged.\n"
        )
        print(f"Failed to fetch the commuter page: {error}", file=sys.stderr)
        return 1

    if not items:
        # Last resort only: the page listed no Parkway to Port PDF.
        items = [
            {
                "kind": "weekday",
                "role": "current",
                "href": FALLBACK_PDF,
                "url": FALLBACK_PDF,
                "text": "Fallback Parkway to Port Authority PDF",
                "effective": None,
            }
        ]
        failures.append(
            {
                "url": PAGE_URL,
                "summary": "The commuter page had no Parkway to Port Authority PDF link. Tried the known file as a fallback.",
            }
        )

    versions = []
    for item in items:
        filename = item["url"].rstrip("/").split("/")[-1]
        try:
            pdf_bytes = fetch(item["url"])
            if not pdf_bytes.startswith(b"%PDF"):
                raise ValueError(f"{filename} is not a PDF ({len(pdf_bytes)} bytes)")
            PDF_DIR.mkdir(parents=True, exist_ok=True)
            target = PDF_DIR / filename
            temporary = PDF_DIR / f".{filename}.part"
            temporary.write_bytes(pdf_bytes)
            try:
                extracted = extract_pdf(temporary)
                problems = validate_extraction(extracted)
                if problems:
                    raise ValueError("; ".join(problems))
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            versions.append(build_version(item, extracted, pdf_bytes, datetime.now(NY).year))
        except Exception as error:
            traceback.print_exc()
            failures.append(
                {
                    "url": item["url"],
                    "label": item["text"],
                    "summary": f"Could not import {filename}: {error}",
                }
            )

    if failures and previous:
        # Keep every previously validated timetable. Successful imports replace
        # the same slot; a PDF that failed validation does not erase it.
        merged = {_slot_key(version): version for version in previous.get("versions") or []}
        for version in versions:
            merged[_slot_key(version)] = version
        versions = list(merged.values())

    if not versions:
        FAILURE_PATH.write_text(_failure_body(failures, now))
        print("No usable timetable. Left the published file untouched.", file=sys.stderr)
        return 1 if previous is None else 2

    operating = {date for version in versions for date in version.get("specificDates") or []}
    notice_notes = []
    no_service = []
    if notice_href:
        try:
            notice_pdf = fetch(notice_href)
            notice_path = PDF_DIR / notice_href.rstrip("/").split("/")[-1]
            notice_path.write_bytes(notice_pdf)
            import pymupdf

            doc = pymupdf.open(notice_path)
            notice_text = "\n".join(page.get_text("text") for page in doc)
            doc.close()
            no_service, notice_notes = parse_notice(notice_text, operating)
        except Exception as error:
            notice_notes.append(f"The holiday notice PDF could not be read ({error}).")
    elif previous:
        no_service = previous.get("noService") or []

    # Drop duplicate versions (a kept previous copy of a file we also imported).
    unique = []
    seen = set()
    for version in versions:
        if version["id"] in seen:
            continue
        seen.add(version["id"])
        unique.append(version)
    kind_order = {"weekday": 0, "friday": 1, "holiday": 2}
    versions = sorted(
        unique,
        key=lambda version: (
            version.get("validFrom") or "",
            kind_order.get(version.get("kind"), 9),
            version["id"],
        ),
    )

    document = {
        "stop": {
            "name": "Exit 109 Lincroft",
            "fareZone": "29",
            "road": "Garden State Parkway",
            "area": "Red Bank / Lincroft",
            "route": "Parkway to Port Authority",
        },
        "timezone": "America/New_York",
        "lastChecked": now,
        "sourcePage": PAGE_URL,
        "phone": next((version.get("phone") for version in versions if version.get("phone")), "732-291-1300"),
        "pendingUpdate": None,
        "noService": no_service,
        "uncertainties": build_uncertainties(versions, notice_notes),
        "versions": versions,
    }
    if failures:
        document["pendingUpdate"] = {
            "detectedAt": now,
            "pdfUrl": failures[0]["url"],
            "pdfUrls": [failure["url"] for failure in failures],
            "summary": "A newer Parkway to Port schedule was found but could not be imported. Times below are the last good copy.",
            "details": [failure["summary"] for failure in failures],
        }
        FAILURE_PATH.write_text(_failure_body(failures, now))
    elif FAILURE_PATH.exists():
        FAILURE_PATH.unlink()

    referenced = {version["pdfFilename"] for version in versions}
    if notice_href:
        referenced.add(notice_href.rstrip("/").split("/")[-1])
    if PDF_DIR.exists() and not failures:
        for path in PDF_DIR.glob("*.pdf"):
            if path.name not in referenced:
                path.unlink()

    write_document(document)
    print(f"Wrote {DATA_PATH} with {len(versions)} schedule versions at {now}")
    for version in versions:
        print(
            f"  {version['id']}: {len(version['toNyc'])} to NYC, "
            f"{len(version['fromNyc'])} from NYC, {version['pdfFilename']}"
        )
    if failures:
        print(f"{len(failures)} import failure(s). Previous trips were kept.", file=sys.stderr)
        return 2
    return 0


def _failure_body(failures: list[dict], now: str) -> str:
    lines = [
        f"The scheduled refresh at {now} could not import at least one Academy PDF.",
        "",
        "The site was left on the last timetable that validated. A banner on the app points at the new file.",
        "",
    ]
    for failure in failures:
        lines.append(f"- {failure.get('label') or 'PDF'}: {failure['summary']}")
        lines.append(f"  {failure['url']}")
    lines.append("")
    lines.append(f"Commuter page: {PAGE_URL}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
