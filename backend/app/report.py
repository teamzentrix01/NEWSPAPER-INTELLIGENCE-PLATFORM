from io import BytesIO
from collections import defaultdict
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from PIL import Image, ImageStat
import os
from .db import (
    ads,
    aliases,
    articles,
    assets,
    blocks,
    companies,
    contacts,
    errors,
    jobs,
    one,
    pages,
    papers,
    paragraphs,
    reviews,
    rows,
)
from . import storage


PT_TO_CM = 0.0352777778


def cm(value):
    return round(float(value or 0) * PT_TO_CM, 1)


def ad_color(c, crop_id):
    if not crop_id:
        return "Unknown"
    try:
        image = Image.open(BytesIO(storage.read(one(c, assets, assets.c.id == crop_id)))).convert("RGB")
        image.thumbnail((160, 160))
        hsv = image.convert("HSV")
        saturation = ImageStat.Stat(hsv).mean[1]
        colorful = sum(1 for pixel in hsv.getdata() if pixel[1] > 55) / max(1, image.width * image.height)
        return "Color" if saturation > 30 and colorful > 0.08 else "Black and White"
    except (OSError, KeyError, TypeError):
        return "Unknown"


def label(value):
    return (str(value).replace("_", " ").strip().title() if value else "")


def workbook(c, export):
    oid = export["org_id"]
    ids = export["filters"]["newspaper_ids"]
    wb = Workbook()
    wb.remove(wb.active)

    def sheet(name, headers):
        ws = wb.create_sheet(name)
        ws.append(headers.split("|"))
        return ws

    def append(ws, values):
        from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

        ws.append(
            [ILLEGAL_CHARACTERS_RE.sub("", v[:32767]) if isinstance(v, str) else v for v in values]
        )
        for cell in ws[ws.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if cell.value.startswith(base + "/api/"):
                    cell.hyperlink = cell.value

    base = os.getenv("PUBLIC_API_URL", "http://localhost:8000").rstrip("/")
    overview = sheet(
        "Overview", "Newspaper ID|Publication|Edition|Date|Languages|Pages|Articles|Ads|Status"
    )
    news = sheet(
        "All News",
        "Article ID|Headline|Category|Subcategory|Section|AI summary|Language|Page|Original text|Importance|Confidence|Source",
    )
    important = sheet("Important News", "Article ID|Headline|Score|Reason|Page|Source")
    adverts = sheet(
        "Advertisement Details",
        "Sr. No.|Publication|Edition|Issue Date|Page|Ad Size (W x H / Sq. cm)|Ad Height (cm)|Ad Width (cm)|Area (sq. cm)|Client Name|Color|Primary Ad Category|Sub Ad Category|Notice / Ad Type|Actual Ad Size|Contacts|Ad Text|Confidence|Source Page|Crop",
    )
    directory = sheet(
        "Company Directory",
        "Company ID|Name|Aliases|Industry|City|State|Website|Contacts|Verification|Ad count",
    )
    history = sheet(
        "Company Ad History",
        "Ad ID|Company|Newspaper|Date|Edition|Page|Headline|Area|Unit|Position|Type",
    )
    analysis = sheet(
        "Page Analysis",
        "Page ID|Newspaper|Page|Width pt|Height pt|Language|Blocks|Articles|Ads|Ad area %|Status",
    )
    review = sheet("Extraction Review", "Record ID|Type|Reason|Status")
    counted = defaultdict(list)
    selected = set(ids)
    from datetime import date

    for p in rows(c, papers, papers.c.org_id == oid, papers.c.id.in_(ids)):
        day = p["publication_date"]
        pgs = sorted(rows(c, pages, pages.c.paper_id == p["id"]), key=lambda pg: pg["number"])
        aa = rows(c, articles, articles.c.paper_id == p["id"])
        ad = rows(c, ads, ads.c.paper_id == p["id"])
        append(
            overview,
            [
                p["id"],
                p["name"],
                p["edition"],
                day,
                ", ".join(sorted({pg["language"] or "und" for pg in pgs})),
                len(pgs),
                len(aa),
                len(ad),
                p["status"],
            ],
        )
        for pg in pgs:
            selected.add(pg["id"])
            bs = rows(c, blocks, blocks.c.page_id == pg["id"])
            selected.update(b["id"] for b in bs)
            source = base + "/api/assets/" + pg["image_id"] if pg["image_id"] else ""
            art = [a for a in aa if a["page_id"] == pg["id"]]
            adv = [a for a in ad if a["page_id"] == pg["id"]]
            append(
                analysis,
                [
                    pg["id"],
                    p["name"],
                    pg["number"],
                    pg["width"],
                    pg["height"],
                    pg["language"],
                    len(bs),
                    len(art),
                    len(adv),
                    sum(a["page_share"] for a in adv),
                    pg["status"],
                ],
            )
            for a in art:
                selected.add(a["id"])
                text = "\n".join(
                    v["text"]
                    for v in sorted(
                        rows(c, paragraphs, paragraphs.c.article_id == a["id"]),
                        key=lambda v: v["number"],
                    )
                )
                append(
                    news,
                    [
                        a["id"],
                        a["headline"],
                        a["category"],
                        a["subcategory"],
                        a["section"],
                        a["summary"],
                        a["language"],
                        pg["number"],
                        text,
                        a["score"],
                        a["confidence"],
                        source,
                    ],
                )
                if a["category"] == "important_news":
                    append(
                        important,
                        [a["id"], a["headline"], a["score"], a["reason"], pg["number"], source],
                    )
            for serial, a in enumerate(adv, 1):
                selected.add(a["id"])
                ct = rows(c, contacts, contacts.c.ad_id == a["id"])
                cttext = ", ".join(v["value"] for v in ct)
                if a["company_id"]:
                    counted[a["company_id"]].append(cttext)
                width_cm = cm(a["width"])
                height_cm = cm(a["height"])
                area_cm = round(width_cm * height_cm, 1)
                size = f"{width_cm:g} x {height_cm:g} / {area_cm:g} sq. cm"
                company = one(c, companies, companies.c.id == a["company_id"]) if a["company_id"] else None
                primary = label(company["industry"] if company else a["ad_type"]) or "Unclassified"
                subcategory = label(a["product"] or a["offer"] or a["section"])
                append(
                    adverts,
                    [
                        serial,
                        p["name"],
                        p["edition"],
                        day,
                        pg["number"],
                        size,
                        height_cm,
                        width_cm,
                        area_cm,
                        a["advertiser"] or (company["name"] if company else "Unidentified"),
                        ad_color(c, a["crop_id"]),
                        primary,
                        subcategory,
                        label(a["ad_type"]),
                        f"{width_cm:g} x {height_cm:g}",
                        cttext,
                        a["text"],
                        a["confidence"],
                        source,
                        base + "/api/assets/" + a["crop_id"] if a["crop_id"] else "",
                    ],
                )
                append(
                    history,
                    [
                        a["id"],
                        a["advertiser"],
                        p["name"],
                        day,
                        p["edition"],
                        pg["number"],
                        a["headline"],
                        a["area"],
                        a["unit"],
                        a["placement"],
                        a["ad_type"],
                    ],
                )
        for job in rows(c, jobs, jobs.c.paper_id == p["id"]):
            for err in rows(c, errors, errors.c.job_id == job["id"]):
                append(review, [err["id"], err["stage"], err["message"], job["status"]])
    for cid, values in counted.items():
        co = one(c, companies, companies.c.id == cid)
        names = ", ".join(a["name"] for a in rows(c, aliases, aliases.c.company_id == cid))
        append(
            directory,
            [
                cid,
                co["name"],
                names,
                co["industry"],
                co["city"],
                co["state"],
                co["website"],
                ", ".join(sorted(set(filter(None, values)))),
                co["status"],
                len(values),
            ],
        )
    for r in rows(c, reviews, reviews.c.org_id == oid, reviews.c.entity_id.in_(selected)):
        append(review, [r["id"], r["entity_type"], r["reason"], r["status"]])
    for ws in wb:
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for cell in ws[1]:
            cell.font = Font(bold=True, color="165D67")
            ws.column_dimensions[get_column_letter(cell.column)].width = max(16, len(cell.value) + 3)
        ws.sheet_view.showGridLines = False

    # Advertisement Details is the primary deliverable. Format it as a
    # readable register with a dark header, wrapped fields, filters, and a
    # highlighted actual-size column.
    ws = adverts
    navy = "17365D"
    yellow = "FFF200"
    light = "F3F6FA"
    thin = Side(style="thin", color="D9E2F3")
    ws.freeze_panes = "A2"
    ws.sheet_view.showGridLines = False
    ws.row_dimensions[1].height = 32
    widths = {
        "A": 9, "B": 22, "C": 16, "D": 14, "E": 8, "F": 26, "G": 14,
        "H": 14, "I": 15, "J": 30, "K": 16, "L": 22, "M": 24, "N": 20,
        "O": 17, "P": 26, "Q": 48, "R": 12, "S": 22, "T": 22,
    }
    for column, width in widths.items():
        ws.column_dimensions[column].width = width
    for cell in ws[1]:
        cell.fill = PatternFill("solid", fgColor=navy)
        cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=Side(style="medium", color="FFFFFF"))
    for row in ws.iter_rows(min_row=2):
        ws.row_dimensions[row[0].row].height = 34
        for cell in row:
            cell.font = Font(name="Calibri", size=10, color="1F2937")
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = Border(bottom=thin)
            if cell.row % 2 == 0:
                cell.fill = PatternFill("solid", fgColor=light)
        for index in (1, 4, 5, 7, 8, 9, 18):
            row[index - 1].alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        row[14].fill = PatternFill("solid", fgColor=yellow)
        row[14].font = Font(name="Calibri", size=10, bold=True, color="000000")
        row[6].number_format = "0.0"
        row[7].number_format = "0.0"
        row[8].number_format = "0.0"
        row[17].number_format = "0%"
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "A2"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:1"
    ws.page_margins.left = 0.25
    ws.page_margins.right = 0.25
    ws.page_margins.top = 0.35
    ws.page_margins.bottom = 0.35
    out = BytesIO()
    wb.save(out)
    return storage.put(
        c, oid, out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
