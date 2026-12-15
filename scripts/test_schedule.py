"""Accuracy checks for the Exit 109 extraction and the day picker.

The Monday–Thursday cases below were read off the October 8, 2026 PDF
(printed date 9/1/2026), not copied from the parser's own output.
A second check collects every time sitting in the fare-zone 29 column
and requires the parser's Exit 109 list to match it.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.extract import TIME_RE, _is_bold, _to_24h, extract_pdf, specific_dates, validate_extraction
from scripts.refresh import (
    choose_version,
    dates_from_label,
    parse_notice,
    parse_parkway_links,
)

PDF_DIR = ROOT / "source" / "pdfs"
DATA_PATH = ROOT / "data" / "schedule.json"
FIXTURE = ROOT / "fixtures" / "commuter.html"

NOTICE = """Academy will operate the following schedules over the
upcoming holidays:
Schedule A - Monday 12/21 & Tuesday 12/22
Schedule B - Wed. 12/23, Mon. 12/28 - Wed. 12/30
Schedule C - Thursday 12/24 & Thursday 12/31 (NO SERVICE
to Jersey City or Shore Points)
NO SERVICE:
Christmas Day 12/25 and New Year’s Day 12/31
Wishing you a wonderful holiday season!
CUSTOMER NOTICE
December 14, 2026
"""


def raw_zone29_times(path: Path) -> dict[str, list[str]]:
    """Exit 109 clock times from fare-zone 29, without using the row parser."""
    doc = pymupdf.open(path)
    page = doc[0]
    spans = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                text = (span.get("text") or "").strip()
                if not text:
                    continue
                x0, y0, x1, y1 = span["bbox"]
                spans.append(
                    {
                        "text": text,
                        "y0": y0,
                        "xc": (x0 + x1) / 2,
                        "font": span.get("font") or "",
                    }
                )
    doc.close()
    anchors = []
    for span in spans:
        if span["text"] != "29":
            continue
        near_header = any(
            abs(span["y0"] - other["y0"]) < 20 and other["text"] in {"Fare Zone", "Zone", "98", "97", "96"}
            for other in spans
        )
        if near_header:
            anchors.append(span["xc"])
    anchors = sorted(set(round(anchor, 1) for anchor in anchors))
    # Collapse anchors that are the same column.
    columns = []
    for anchor in anchors:
        if not columns or anchor - columns[-1] > 8:
            columns.append(anchor)
    if len(columns) != 2:
        raise AssertionError(f"{path.name}: expected two zone-29 columns, found {columns}")
    header_y = min(span["y0"] for span in spans if span["text"] in {"Fare Zone", "Zone"})
    found = {"nb": [], "sb": []}
    for span in spans:
        if not TIME_RE.match(span["text"]) or span["y0"] <= header_y:
            continue
        for index, column in enumerate(columns):
            if abs(span["xc"] - column) <= 8:
                found["nb" if index == 0 else "sb"].append(_to_24h(span["text"], _is_bold(span)))
    return found


class ExtractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.weekday_path = PDF_DIR / "ParkwaytoPort_Oct8_2026.pdf"
        cls.weekday = extract_pdf(cls.weekday_path)

    def test_weekday_pdf_validates(self):
        self.assertEqual(validate_extraction(self.weekday), [])
        self.assertEqual(self.weekday["operates"], "OPERATES MONDAY THRU THURSDAY")
        self.assertEqual(self.weekday["printedDate"], "2026-09-01")
        self.assertEqual(self.weekday["columns"]["nb"][1]["id"], "exit109")
        self.assertEqual(self.weekday["columns"]["nb"][1]["fareZone"], "29")
        self.assertEqual(self.weekday["columns"]["sb"][4]["fareZone"], "29")

    def test_weekday_matches_zone_29_column(self):
        raw = raw_zone29_times(self.weekday_path)
        self.assertEqual([trip["exit109"] for trip in self.weekday["toNyc"]], raw["nb"])
        self.assertEqual([trip["exit109"] for trip in self.weekday["fromNyc"]], raw["sb"])
        self.assertEqual(len(raw["nb"]), 18)
        self.assertEqual(len(raw["sb"]), 29)

    def test_weekday_spot_checks_from_the_pdf(self):
        first = self.weekday["toNyc"][0]
        self.assertEqual(first["exit109"], "04:30")
        self.assertEqual(first["portAuthority"], "05:35")
        self.assertEqual(_stop(first, "monmouth"), "04:15")
        self.assertEqual(_stop(first, "pnc"), "04:40")
        self.assertIsNone(_stop(first, "jbj"))
        self.assertFalse(first["express"])

        express = _find(self.weekday["toNyc"], "06:00")
        self.assertTrue(express["express"])
        self.assertEqual(express["portAuthority"], "07:00")
        self.assertIsNone(_stop(express, "monmouth"))
        self.assertIsNone(_stop(express, "pnc"))
        self.assertIsNone(_stop(express, "jbj"))

        highlighted = _find(self.weekday["toNyc"], "06:50")
        self.assertTrue(highlighted["express"])
        self.assertEqual(highlighted["portAuthority"], "07:50")
        self.assertEqual(_stop(highlighted, "jbj"), "07:05")
        self.assertIn("jbj", highlighted["highlightedStops"])

        last = self.weekday["toNyc"][-1]
        self.assertEqual(last["exit109"], "09:16")
        self.assertEqual(last["portAuthority"], "10:26")
        self.assertEqual(_stop(last, "monmouth"), "09:01")
        self.assertEqual(_stop(last, "pnc"), "09:26")
        self.assertEqual(_stop(last, "jbj"), "09:36")

        home = self.weekday["fromNyc"][0]
        self.assertEqual(home["portAuthority"], "13:30")
        self.assertEqual(home["exit109"], "14:40")
        self.assertEqual(home["gate"], "11")
        self.assertTrue(home["gateChange"])
        self.assertEqual(_stop(home, "jbj"), "14:20")
        self.assertEqual(_stop(home, "pnc"), "14:30")
        self.assertEqual(_stop(home, "monmouth"), "14:55")

        second = self.weekday["fromNyc"][1]
        self.assertEqual(second["portAuthority"], "14:30")
        self.assertEqual(second["exit109"], "15:35")
        self.assertIsNone(_stop(second, "jbj"))
        self.assertEqual(_stop(second, "pnc"), "15:25")
        self.assertEqual(_stop(second, "monmouth"), "15:50")

        coast = _find(self.weekday["fromNyc"], "18:35", port="17:30")
        self.assertEqual(coast["labels"], ["CL"])
        self.assertEqual(coast["gate"], "5")
        self.assertEqual(_stop(coast, "pnc"), "18:25")
        self.assertEqual(_stop(coast, "monmouth"), "18:50")
        self.assertIsNone(_stop(coast, "jbj"))

        closing = self.weekday["fromNyc"][-1]
        self.assertEqual(closing["portAuthority"], "21:30")
        self.assertEqual(closing["exit109"], "22:35")
        self.assertEqual(_stop(closing, "jbj"), "22:15")
        self.assertEqual(_stop(closing, "pnc"), "22:25")
        self.assertEqual(_stop(closing, "monmouth"), "22:50")
        self.assertEqual(closing["gate"], "5")

    def test_every_saved_pdf_matches_its_zone_29_column(self):
        pdfs = sorted(PDF_DIR.glob("ParkwaytoPort*.pdf"))
        self.assertGreaterEqual(len(pdfs), 6)
        for path in pdfs:
            extracted = extract_pdf(path)
            holiday = "holiday" in (extracted.get("operates") or "").lower() or "eve" in (
                extracted.get("operates") or ""
            ).lower()
            self.assertEqual(validate_extraction(extracted), [], path.name)
            raw = raw_zone29_times(path)
            self.assertEqual(
                [trip["exit109"] for trip in extracted["toNyc"]],
                raw["nb"],
                path.name,
            )
            self.assertEqual(
                [trip["exit109"] for trip in extracted["fromNyc"]],
                raw["sb"],
                path.name,
            )
            self.assertGreaterEqual(len(raw["nb"]), 4 if holiday else 8, path.name)
            self.assertGreaterEqual(len(raw["sb"]), 4 if holiday else 8, path.name)

    def test_published_json_matches_the_pdfs(self):
        document = json.loads(DATA_PATH.read_text())
        self.assertIsNone(document["pendingUpdate"])
        self.assertGreaterEqual(len(document["versions"]), 6)
        for version in document["versions"]:
            extracted = extract_pdf(PDF_DIR / version["pdfFilename"])
            self.assertEqual(
                [(trip["exit109"], trip["portAuthority"]) for trip in extracted["toNyc"]],
                [(trip["exit109"], trip["portAuthority"]) for trip in version["toNyc"]],
                version["id"],
            )
            self.assertEqual(
                [(trip["exit109"], trip["portAuthority"], trip["gate"]) for trip in extracted["fromNyc"]],
                [(trip["exit109"], trip["portAuthority"], trip["gate"]) for trip in version["fromNyc"]],
                version["id"],
            )


class ScheduleRulesTests(unittest.TestCase):
    def test_specific_dates(self):
        self.assertEqual(
            specific_dates("Holiday Week Schedule A 12/21-12/22", 2026),
            ["2026-12-21", "2026-12-22"],
        )
        self.assertEqual(
            specific_dates("Holiday Week Schedule B 12/23 and 12/28-12/30", 2026),
            ["2026-12-23", "2026-12-28", "2026-12-29", "2026-12-30"],
        )
        self.assertEqual(
            specific_dates("Christmas Eve 12/24 and New Year's Eve 12/31", 2026),
            ["2026-12-24", "2026-12-31"],
        )
        self.assertEqual(specific_dates("OPERATES FRIDAY", 2026), [])
        self.assertEqual(
            dates_from_label("Holiday Schedule A - Dec. 21 & 22", 2026),
            ["2026-12-21", "2026-12-22"],
        )
        self.assertEqual(
            dates_from_label("Holiday Schedule B - Dec. 23, 28-30", 2026),
            ["2026-12-23", "2026-12-28", "2026-12-29", "2026-12-30"],
        )

    def test_notice_resolves_the_new_years_conflict(self):
        operating = {"2026-12-24", "2026-12-31"}
        closed, notes = parse_notice(NOTICE, operating)
        self.assertEqual([entry["date"] for entry in closed], ["2026-12-25", "2027-01-01"])
        self.assertTrue(any("12/31" in note or "New Year" in note for note in notes))
        self.assertTrue(any("Jersey City" in note for note in notes))

    def test_scraper_reads_the_commuter_page_fixture(self):
        html = FIXTURE.read_text()
        links = parse_parkway_links(html)
        urls = [link["url"] for link in links]
        self.assertIn(
            "https://academybus.com/Uploads/CommuterPDFs/ParkwaytoPort_Oct8_2026.pdf",
            urls,
        )
        for name in (
            "ParkwaytoPort_Friday_Sept1_2026_2.pdf",
            "ParkwaytoPort_Jan4_2027.pdf",
            "ParkwaytoPort_Friday_Jan4_2027.pdf",
            "ParkwaytoPort_ScheduleA_2026.pdf",
            "ParkwaytoPort_ScheduleB_2026.pdf",
            "ParkwaytoPort_ScheduleC_2026.pdf",
        ):
            self.assertTrue(any(url.endswith(name) for url in urls), name)
        self.assertFalse(any("wall" in url.lower() for url in urls))
        self.assertFalse(any("wall" in link["text"].lower() for link in links))

    def test_day_picker(self):
        document = json.loads(DATA_PATH.read_text())
        cases = {
            ("2026-12-15", "tue"): "weekday-2026-09-01",
            ("2026-12-18", "fri"): "friday-2026-09-01",
            ("2026-12-21", "mon"): "holiday-a-2026",
            ("2026-12-23", "wed"): "holiday-b-2026",
            ("2026-12-29", "tue"): "holiday-b-2026",
            ("2026-12-24", "thu"): "holiday-c-2026",
            ("2026-12-31", "thu"): "holiday-c-2026",
            ("2027-01-04", "mon"): "weekday-2027-01-04",
            ("2027-01-08", "fri"): "friday-2027-01-04",
        }
        for (day, weekday), expected in cases.items():
            version, reason = choose_version(document, day, weekday)
            self.assertIsNotNone(version, day)
            self.assertEqual(version["id"], expected, day)
            self.assertIsNone(reason)
        for day, weekday in (("2026-12-25", "fri"), ("2027-01-01", "fri")):
            version, reason = choose_version(document, day, weekday)
            self.assertIsNone(version, day)
            self.assertTrue(reason)
        version, reason = choose_version(document, "2026-12-26", "sat")
        self.assertIsNone(version)
        self.assertIn("weekend", reason.lower())


def _stop(trip: dict, stop_id: str):
    for stop in trip["stops"]:
        if stop["id"] == stop_id:
            return stop["time"]
    raise KeyError(stop_id)


def _find(trips: list[dict], exit109: str, port: str | None = None) -> dict:
    matches = [
        trip
        for trip in trips
        if trip["exit109"] == exit109 and (port is None or trip["portAuthority"] == port)
    ]
    if len(matches) != 1:
        raise AssertionError(f"expected one {exit109} / {port}, found {len(matches)}")
    return matches[0]


if __name__ == "__main__":
    unittest.main()
