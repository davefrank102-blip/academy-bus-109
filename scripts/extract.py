"""Extract Exit 109 trips from an Academy Parkway to Port Authority PDF.

Academy publishes these as one-page Excel PDFs. Stop names are rotated, and
PM times are bold ("BOLD TYPE = PM"). Positions come from the PDF text, not OCR.
"""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf

TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
GATE_RE = re.compile(r"^(\d{1,2})(\*?)$")
DASHES = {"—", "–", "-", "−"}
DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
MD_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})\b")
WHITE = 0xFFFFFF


def extract_pdf(path: str | Path) -> dict:
    path = Path(path)
    doc = pymupdf.open(path)
    try:
        if doc.page_count == 0:
            raise ValueError(f"{path.name}: PDF has no pages")
        # The commuter sheet is a single landscape-ish legal page. Use the page
        # that actually contains an Exit 109 header if a file ever grows.
        page = max(doc, key=lambda p: p.get_text("text").lower().count("exit 109"))
        meta = doc.metadata or {}
        extracted = _extract_page(page)
    finally:
        doc.close()

    extracted["filename"] = path.name
    extracted["pdfCreated"] = _pdf_date(meta.get("creationDate"))
    return extracted


def _pdf_date(raw: str | None) -> str | None:
    if not raw:
        return None
    match = re.search(r"(\d{4})(\d{2})(\d{2})", raw)
    if not match:
        return None
    return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"


def _extract_page(page) -> dict:
    spans = _spans(page)
    title = _line_text(spans, lambda s: "Commuter Service" in s["text"])
    north_y, south_x = _section_split(spans)
    operates = _subtitle(spans, north_y)
    printed = _printed_date(spans, north_y)
    columns, warnings = _columns(spans, south_x)
    highlights = _yellow_cells(page)
    table_top = _table_top(spans, columns)
    notes = _footer_notes(spans, table_top)
    phone = next((s["text"] for s in spans if re.fullmatch(r"\d{3}-\d{3}-\d{4}", s["text"])), None)
    website = next((s["text"] for s in spans if "academybus.com" in s["text"].lower()), None)
    glossary = _glossary(notes)

    rows = _rows(spans, table_top)
    to_nyc = _trips(rows, columns.get("nb") or [], "toNyc", highlights) if columns.get("nb") else []
    from_nyc = _trips(rows, columns.get("sb") or [], "fromNyc", highlights) if columns.get("sb") else []

    if not columns.get("nb") or not columns.get("sb"):
        warnings.append("Could not find both northbound and southbound tables")
    exit_count = sum(1 for side in columns.values() for col in side if col["id"] == "exit109")
    if exit_count < 2:
        warnings.append(f"Expected Exit 109 in both directions, found {exit_count}")

    return {
        "title": title,
        "operates": operates,
        "printedDate": printed,
        "notes": notes,
        "glossary": glossary,
        "phone": phone,
        "website": website,
        "columns": {
            side: [
                {"id": col["id"], "name": col["name"], "fareZone": col.get("fareZone")}
                for col in cols
            ]
            for side, cols in columns.items()
        },
        "toNyc": to_nyc,
        "fromNyc": from_nyc,
        "warnings": warnings,
    }


def _spans(page) -> list[dict]:
    spans = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            direction = line.get("dir") or (1, 0)
            for span in line["spans"]:
                text = (span.get("text") or "").strip()
                if not text:
                    continue
                x0, y0, x1, y1 = span["bbox"]
                spans.append(
                    {
                        "text": text,
                        "x0": x0,
                        "y0": y0,
                        "x1": x1,
                        "y1": y1,
                        "xc": (x0 + x1) / 2,
                        "yc": (y0 + y1) / 2,
                        "font": span.get("font") or "",
                        "color": span.get("color", 0),
                        "dir": direction,
                        "origin": span.get("origin") or (x0, y1),
                    }
                )
    return spans


def _line_text(spans, pred) -> str | None:
    hits = [s for s in spans if pred(s)]
    if not hits:
        return None
    hits.sort(key=lambda s: s["x0"])
    return " ".join(s["text"] for s in hits)


def _section_split(spans) -> tuple[float, float]:
    # Some sheets put "Northbound to Port Authority" in one span, others split it.
    north = [s for s in spans if s["text"] == "Northbound" or s["text"].startswith("Northbound ")]
    south = [s for s in spans if s["text"] == "Southbound" or s["text"].startswith("Southbound ")]
    north_y = min((s["y0"] for s in north), default=160)
    south_x = min((s["x0"] for s in south), default=360)
    return north_y, south_x


def _subtitle(spans, north_y: float) -> str | None:
    title_y = min((s["y0"] for s in spans if "Commuter Service" in s["text"]), default=0)
    lines: dict[int, list] = {}
    for span in spans:
        if span["y0"] <= title_y + 4 or span["y0"] >= north_y - 2:
            continue
        if abs(span["dir"][0]) < 0.9:
            continue
        if DATE_RE.fullmatch(span["text"]):
            continue
        if span["text"] in {"Northbound", "Southbound", "to", "from", "Port", "Authority"}:
            continue
        key = round(span["y0"])
        lines.setdefault(key, []).append(span)
    parts = []
    for key in sorted(lines):
        row = sorted(lines[key], key=lambda s: s["x0"])
        text = " ".join(s["text"] for s in row).strip()
        if text:
            parts.append(text)
    return " ".join(parts) or None


def _printed_date(spans, north_y: float) -> str | None:
    for span in spans:
        if span["y0"] > north_y:
            continue
        match = DATE_RE.search(span["text"])
        if match:
            month, day, year = (int(part) for part in match.groups())
            return f"{year:04d}-{month:02d}-{day:02d}"
    return None


def _headers(spans) -> list[dict]:
    headers = []
    for span in spans:
        if abs(span["dir"][1]) < 0.4:
            continue
        stop_id = _stop_id(span["text"])
        if stop_id == "other":
            continue
        headers.append({**span, "name": span["text"].strip(), "id": stop_id})
    headers.sort(key=lambda header: header["origin"][0])
    return headers


def _stop_id(name: str) -> str:
    normalized = name.lower().replace("*", "")
    if "exit 109" in normalized or "lincroft" in normalized:
        return "exit109"
    if "monmouth" in normalized:
        return "monmouth"
    if "pnc" in normalized:
        return "pnc"
    if "jovi" in normalized or "cheesequake" in normalized:
        return "jbj"
    if "gate" in normalized:
        return "gate"
    if "port authority" in normalized:
        return "portAuthority"
    return "other"


def _columns(spans, south_x: float) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    headers = _headers(spans)
    centers = _column_centers(spans)
    if len(centers) < 8:
        warnings.append(f"Only found {len(centers)} timetable columns")
        return {}, warnings

    split_at = _largest_gap(centers)
    nb_centers = [c for c in centers if c < split_at]
    sb_centers = [c for c in centers if c >= split_at]
    nb_headers = [h for h in headers if h["origin"][0] < south_x]
    sb_headers = [h for h in headers if h["origin"][0] >= south_x]

    columns = {}
    for side, side_headers, side_centers in (
        ("nb", nb_headers, nb_centers),
        ("sb", sb_headers, sb_centers),
    ):
        paired = _pair_columns(side_headers, side_centers, spans)
        if not paired:
            warnings.append(
                f"{side}: {len(side_headers)} headers and {len(side_centers)} columns could not be paired"
            )
            continue
        columns[side] = paired
        if not any(col["id"] == "exit109" for col in paired):
            warnings.append(f"{side}: Exit 109 column not found")
        if not any(col["id"] == "portAuthority" for col in paired):
            warnings.append(f"{side}: Port Authority column not found")
    return columns, warnings


def _column_centers(spans) -> list[float]:
    xs = []
    for span in spans:
        if span["color"] == WHITE or abs(span["dir"][0]) < 0.9:
            continue
        text = span["text"]
        if TIME_RE.match(text) or text in DASHES or GATE_RE.fullmatch(text):
            xs.append(span["xc"])
    if not xs:
        return []
    xs.sort()
    clusters = [[xs[0]]]
    for x in xs[1:]:
        if x - clusters[-1][-1] <= 14:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    return [sum(cluster) / len(cluster) for cluster in clusters if len(cluster) >= 3]


def _largest_gap(centers: list[float]) -> float:
    gap_index = max(range(len(centers) - 1), key=lambda i: centers[i + 1] - centers[i])
    return (centers[gap_index] + centers[gap_index + 1]) / 2


def _pair_columns(headers, centers, spans) -> list[dict]:
    if not headers or not centers or len(headers) != len(centers):
        return []
    bounds = _bounds(centers)
    columns = []
    for header, (left, right), center in zip(headers, bounds, centers):
        columns.append(
            {
                "id": header["id"],
                "name": header["name"],
                "x0": left,
                "x1": right,
                "xc": center,
                "fareZone": None if header["id"] == "gate" else _fare_zone(spans, center),
            }
        )
    return columns


def _bounds(centers: list[float]) -> list[tuple[float, float]]:
    bounds = []
    for index, center in enumerate(centers):
        if index == 0:
            step = centers[1] - centers[0]
            left = center - step / 2
        else:
            left = (centers[index - 1] + center) / 2
        if index == len(centers) - 1:
            step = centers[-1] - centers[-2]
            right = center + step / 2
        else:
            right = (center + centers[index + 1]) / 2
        bounds.append((left, right))
    return bounds


def _fare_zone(spans, center: float) -> str | None:
    candidates = [
        span
        for span in spans
        if re.fullmatch(r"\d{2}", span["text"]) and abs(span["xc"] - center) <= 8
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda span: span["y0"])["text"]


def _table_top(spans, columns) -> float:
    """Y just above the first data row, below the rotated headers and fare-zone row."""
    header_bottom = max((span["y1"] for span in spans if abs(span["dir"][1]) > 0.4), default=260)
    fare_rows = [span["y1"] for span in spans if span["text"] in {"Fare Zone", "Zone"}]
    floor = max([header_bottom, *fare_rows], default=header_bottom)
    return floor + 1


def _yellow_cells(page) -> list[tuple[float, float, float, float]]:
    cells = []
    for drawing in page.get_drawings():
        fill = drawing.get("fill")
        rect = drawing.get("rect")
        if not fill or rect is None:
            continue
        red, green, blue = fill[:3]
        if red > 0.95 and green > 0.95 and blue < 0.25 and rect.width > 15 and rect.height > 8:
            cells.append((rect.x0, rect.y0, rect.x1, rect.y1))
    return cells


def _highlighted(highlights, x: float, y: float) -> bool:
    return any(x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1 for x0, y0, x1, y1 in highlights)


def _rows(spans, min_y: float) -> list[list[dict]]:
    body = []
    for span in spans:
        if span["y0"] < min_y or span["color"] == WHITE or abs(span["dir"][0]) < 0.9:
            continue
        body.append(span)
    body.sort(key=lambda span: (span["y0"], span["x0"]))
    rows: list[list[dict]] = []
    for span in body:
        if not rows or abs(span["y0"] - rows[-1][0]["y0"]) > 7:
            rows.append([span])
        else:
            rows[-1].append(span)
    return rows


def _trips(rows, columns, direction: str, highlights) -> list[dict]:
    if not columns:
        return []
    label_left = columns[0]["x0"] - 90
    label_right = columns[0]["x0"]
    table_right = columns[-1]["x1"] + 4
    trips = []
    for row in rows:
        labels = []
        gate_change = False
        values: dict[str, dict] = {}
        for span in row:
            text = span["text"].strip()
            upper = re.sub(r"\s+", " ", text.upper())
            if upper in {"GATE CHANGE", "GATE"} or "GATE CHANGE" in upper:
                if label_left - 40 <= span["x0"] <= table_right:
                    gate_change = True
                continue
            if span["xc"] < label_left or span["xc"] > table_right:
                continue
            if span["xc"] < label_right:
                if text.upper() in {"EXPRESS", "CL", "COASTLINER"} or (
                    text.isalpha() and text.upper() not in {"M", "J"}
                ):
                    labels.append(text)
                continue
            column = _column_at(columns, span["xc"])
            if column is None:
                continue
            if column["id"] == "gate":
                match = GATE_RE.fullmatch(text)
                if match:
                    values["gate"] = {
                        "text": match.group(1),
                        "asterisk": match.group(2) == "*",
                        "highlight": _highlighted(highlights, span["xc"], span["yc"]),
                    }
                continue
            if text in DASHES:
                values[column["id"]] = {"time": None, "highlight": False}
                continue
            if TIME_RE.match(text):
                values[column["id"]] = {
                    "time": _to_24h(text, _is_bold(span)),
                    "highlight": _highlighted(highlights, span["xc"], span["yc"]),
                }
        exit_cell = values.get("exit109")
        if not exit_cell or not exit_cell.get("time"):
            continue
        port = values.get("portAuthority") or {}
        stops = []
        highlighted_stops = []
        for column in columns:
            if column["id"] == "gate":
                continue
            cell = values.get(column["id"]) or {"time": None, "highlight": False}
            stops.append(
                {
                    "id": column["id"],
                    "name": column["name"].replace("*", "").strip(),
                    "asterisk": "*" in column["name"],
                    "fareZone": column.get("fareZone"),
                    "time": cell.get("time"),
                    "highlighted": bool(cell.get("highlight")),
                }
            )
            if cell.get("highlight") and cell.get("time"):
                highlighted_stops.append(column["id"])
        express = any(label.upper() == "EXPRESS" for label in labels)
        other = []
        for label in labels:
            if label.upper() == "EXPRESS":
                continue
            if label.upper() == "COASTLINER":
                other.append("CL")
                continue
            other.append(label)
        gate = values.get("gate") or {}
        trips.append(
            {
                "direction": direction,
                "exit109": exit_cell["time"],
                "portAuthority": port.get("time"),
                "express": express,
                "labels": other,
                "gate": gate.get("text"),
                "gateAsterisk": bool(gate.get("asterisk")),
                "gateChange": gate_change or bool(gate.get("highlight")),
                "highlightedStops": highlighted_stops,
                "stops": stops,
            }
        )
    if direction == "fromNyc":
        trips.sort(key=lambda trip: (_minutes(trip.get("portAuthority")), _minutes(trip["exit109"])))
    else:
        trips.sort(key=lambda trip: (_minutes(trip["exit109"]), _minutes(trip.get("portAuthority"))))
    return trips


def _column_at(columns, x: float) -> dict | None:
    for column in columns:
        if column["x0"] - 1 <= x <= column["x1"] + 1:
            return column
    return None


def _is_bold(span) -> bool:
    font = span["font"]
    return "Bold" in font or "Black" in font


def _to_24h(text: str, bold: bool) -> str:
    """Bold type is PM, per the sheet. 12:xx bold is noon; 12:xx regular is midnight."""
    hour, minute = (int(part) for part in text.split(":"))
    if bold and hour < 12:
        hour += 12
    if not bold and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute:02d}"


def _minutes(value: str | None) -> int:
    if not value:
        return 99 * 60
    hour, minute = (int(part) for part in value.split(":"))
    return hour * 60 + minute


def _footer_notes(spans, table_top: float) -> list[str]:
    timed = [span["y1"] for span in spans if TIME_RE.match(span["text"]) and span["y0"] > table_top]
    if not timed:
        return []
    start = max(timed) + 4
    lines: dict[int, list] = {}
    for span in spans:
        if span["y0"] < start or abs(span["dir"][0]) < 0.9:
            continue
        if "academybus" in span["text"].lower() or re.fullmatch(r"\d{3}-\d{3}-\d{4}", span["text"]):
            continue
        key = round(span["y0"])
        lines.setdefault(key, []).append(span)
    notes = []
    for key in sorted(lines):
        row = sorted(lines[key], key=lambda span: span["x0"])
        text = " ".join(span["text"] for span in row).strip()
        if text:
            notes.append(re.sub(r"\s+", " ", text))
    return notes


def _glossary(notes: list[str]) -> dict:
    glossary = {}
    for note in notes:
        match = re.fullmatch(r"(CL)\s+([A-Za-z][A-Za-z ]*)", note.strip())
        if match:
            glossary[match.group(1)] = match.group(2).strip()
    return glossary


def validate_extraction(data: dict, *, min_trips: int | None = None) -> list[str]:
    """Return problems. An empty list means the extraction looks usable."""
    errors = list(data.get("warnings") or [])
    columns = data.get("columns") or {}
    for side in ("nb", "sb"):
        side_cols = columns.get(side) or []
        if not any(col["id"] == "exit109" for col in side_cols):
            errors.append(f"{side}: Exit 109 column not found")
        if not any(col["id"] == "portAuthority" for col in side_cols):
            errors.append(f"{side}: Port Authority column not found")
        zones = [col.get("fareZone") for col in side_cols if col["id"] == "exit109"]
        if zones and zones[0] not in (None, "29"):
            errors.append(f"{side}: Exit 109 fare zone is {zones[0]}, expected 29")

    operates = (data.get("operates") or "").lower()
    holiday = any(word in operates for word in ("holiday", "christmas", "new year", "eve"))
    if min_trips is None:
        min_trips = 4 if holiday else 8

    for key in ("toNyc", "fromNyc"):
        trips = data.get(key) or []
        if len(trips) < min_trips:
            errors.append(f"{key}: only {len(trips)} Exit 109 trips (expected at least {min_trips})")
        if len(trips) > 80:
            errors.append(f"{key}: {len(trips)} trips is more than a one-page commuter schedule")
        last = -1
        for index, trip in enumerate(trips, start=1):
            for field in ("exit109", "portAuthority"):
                value = trip.get(field)
                if value is None:
                    errors.append(f"{key} #{index}: missing {field}")
                    continue
                if not re.fullmatch(r"\d{2}:\d{2}", value):
                    errors.append(f"{key} #{index}: bad {field} {value!r}")
                    continue
                minutes = _minutes(value)
                if minutes < 3 * 60 or minutes > 23 * 60 + 59:
                    errors.append(f"{key} #{index}: {field} {value} is outside 03:00–23:59")
            depart = trip["exit109"] if key == "toNyc" else trip.get("portAuthority")
            arrive = trip.get("portAuthority") if key == "toNyc" else trip["exit109"]
            if depart and arrive and _minutes(arrive) <= _minutes(depart):
                errors.append(f"{key} #{index}: arrival {arrive} is not after departure {depart}")
            sort_key = _minutes(trip["exit109"] if key == "toNyc" else trip.get("portAuthority"))
            if sort_key < last:
                errors.append(f"{key}: trips are not sorted at #{index}")
            last = max(last, sort_key)
            if not any(stop["id"] == "exit109" and stop.get("time") for stop in trip.get("stops") or []):
                errors.append(f"{key} #{index}: stop list lost the Exit 109 time")
    return errors


def specific_dates(operates: str | None, year: int) -> list[str]:
    """Expand holiday subtitles such as '12/23 and 12/28-12/30' into ISO dates."""
    if not operates or not re.search(r"\d{1,2}/\d{1,2}", operates):
        return []
    # A single effective date like 1/4/2027 belongs on the version, not a one-day override.
    if re.search(r"OPERATES|MONDAY|FRIDAY", operates, re.I) and not re.search(
        r"holiday|christmas|eve|schedule [a-c]", operates, re.I
    ):
        return []
    dates: list[str] = []
    range_re = re.compile(r"(\d{1,2})/(\d{1,2})\s*[-–]\s*(\d{1,2})/(\d{1,2})")

    def expand(match: re.Match) -> str:
        month1, day1, month2, day2 = (int(part) for part in match.groups())
        if month1 == month2 and day1 <= day2:
            for day in range(day1, day2 + 1):
                dates.append(f"{year:04d}-{month1:02d}-{day:02d}")
        else:
            dates.append(f"{year:04d}-{month1:02d}-{day1:02d}")
            dates.append(f"{year:04d}-{month2:02d}-{day2:02d}")
        return " "

    stripped = range_re.sub(expand, operates)
    for month, day in MD_RE.findall(stripped):
        dates.append(f"{year:04d}-{int(month):02d}-{int(day):02d}")
    return sorted(set(dates))


if __name__ == "__main__":
    import json
    import sys

    target = Path(sys.argv[1])
    extracted = extract_pdf(target)
    problems = validate_extraction(extracted)
    summary = {
        "filename": extracted["filename"],
        "operates": extracted["operates"],
        "printedDate": extracted["printedDate"],
        "toNyc": len(extracted["toNyc"]),
        "fromNyc": len(extracted["fromNyc"]),
        "problems": problems,
        "columns": extracted["columns"],
        "notes": extracted["notes"],
        "glossary": extracted["glossary"],
    }
    print(json.dumps(summary, indent=2))
    if "--trips" in sys.argv:
        for key in ("toNyc", "fromNyc"):
            print(f"\n== {key} ==")
            for trip in extracted[key]:
                flags = []
                if trip["express"]:
                    flags.append("EXPRESS")
                flags.extend(trip["labels"])
                if trip["gateChange"]:
                    flags.append("GATE CHANGE")
                if trip["gate"]:
                    flags.append("gate " + trip["gate"] + ("*" if trip["gateAsterisk"] else ""))
                if trip["highlightedStops"]:
                    flags.append("yellow:" + ",".join(trip["highlightedStops"]))
                stops = " ".join(
                    f"{stop['id']}={stop['time'] or '—'}" for stop in trip["stops"]
                )
                print(f"  109 {trip['exit109']}  PA {trip['portAuthority']}  {stops}  {' '.join(flags)}")
    if problems:
        sys.exit(1)
