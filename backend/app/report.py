from io import BytesIO
from collections import defaultdict
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from PIL import Image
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
    rows_for_ids,
)
from . import ad_intelligence, storage


def cm(value):
    return round(float(value or 0) * ad_intelligence.PT_TO_CM, 1)


def ad_color(c, crop_id, stored=None):
    if stored in ("Color", "Black and White"):
        return stored
    if not crop_id:
        return ""
    try:
        image = Image.open(BytesIO(storage.read(one(c, assets, assets.c.id == crop_id)))).convert("RGB")
        mode, _ = ad_intelligence.classify_color(image)
        return mode or ""
    except (OSError, KeyError, TypeError):
        return ""


def label(value):
    return (str(value).replace("_", " ").strip().title() if value else "")


AD_HEADERS = (
    "Sr. No.|Publication|Edition|Issue Date|Page|"
    "Ad Size (W x H / Sq. cm)|Ad Height|Ad Width|Area (sq. cm)|"
    "Client Name|Color or Black and White|Primary Ad Category|"
    "Sub Ad Category|Notice / Ad Type|Actual Ad Size"
)


def ad_position(ad):
    box = ad.get("bbox") or [0, 0]
    return (box[1], box[0], ad["id"])


def ad_row(serial, paper, page, ad, company=None, color=""):
    width_cm = ad.get("width_cm")
    height_cm = ad.get("height_cm")
    area_cm = ad.get("area_sq_cm")
    if width_cm is None or height_cm is None:
        width_cm = cm(ad.get("width"))
        height_cm = cm(ad.get("height"))
        area_cm = round(width_cm * height_cm, 1)
    size = ad.get("ad_size_display") or (
        f"{width_cm:g} × {height_cm:g} / {area_cm:g} sq. cm" if width_cm or height_cm else ""
    )
    client = (
        ad.get("advertiser")
        or (company["name"] if company else None)
        or ad.get("advertiser_raw")
        or "Needs review"
    )
    primary = ad.get("primary_category") or (
        company["industry"] if company and company.get("industry") else ""
    ) or label(ad.get("ad_type"))
    subcategory = ad.get("sub_category") or label(
        ad.get("product") or ad.get("offer") or ad.get("section")
    )
    notice = ad_intelligence.notice_label(ad.get("ad_type"))
    actual = ad.get("actual_ad_size") or (
        f"{width_cm:g} × {height_cm:g}" if width_cm or height_cm else ""
    )
    day = paper.get("publication_date")
    return [
        serial,
        paper.get("name") or "",
        paper.get("edition") or "Needs review",
        day.strftime("%d-%b-%Y") if hasattr(day, "strftime") else (day or "Needs review"),
        page.get("number") if page else "",
        size,
        height_cm if height_cm is not None else "",
        width_cm if width_cm is not None else "",
        area_cm if area_cm is not None else "",
        client,
        color,
        primary,
        subcategory,
        notice,
        actual,
    ]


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
    adverts = sheet("Advertisement Details", AD_HEADERS)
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

    selected_papers = rows(c, papers, papers.c.org_id == oid, papers.c.id.in_(ids))
    paper_ids = [p["id"] for p in selected_papers]
    pgs_all = rows_for_ids(c, pages, pages.c.paper_id, paper_ids)
    articles_all = rows_for_ids(c, articles, articles.c.paper_id, paper_ids)
    ads_all = rows_for_ids(c, ads, ads.c.paper_id, paper_ids, ads.c.status != "deleted")
    page_ids = [pg["id"] for pg in pgs_all]
    article_ids = [a["id"] for a in articles_all]
    ad_ids = [a["id"] for a in ads_all]
    blocks_all = rows_for_ids(c, blocks, blocks.c.page_id, page_ids)
    paragraphs_all = rows_for_ids(c, paragraphs, paragraphs.c.article_id, article_ids)
    contacts_all = rows_for_ids(c, contacts, contacts.c.ad_id, ad_ids)
    job_rows = rows_for_ids(c, jobs, jobs.c.paper_id, paper_ids)
    job_ids = [j["id"] for j in job_rows]
    errors_all = rows_for_ids(c, errors, errors.c.job_id, job_ids)
    company_ids = sorted({a["company_id"] for a in ads_all if a.get("company_id")})
    company_rows = rows_for_ids(c, companies, companies.c.id, company_ids, companies.c.org_id == oid)
    company_by_id = {co["id"]: co for co in company_rows}

    pages_by_paper = defaultdict(list)
    articles_by_paper = defaultdict(list)
    ads_by_paper = defaultdict(list)
    blocks_by_page = defaultdict(list)
    paragraphs_by_article = defaultdict(list)
    contacts_by_ad = defaultdict(list)
    jobs_by_paper = defaultdict(list)
    errors_by_job = defaultdict(list)
    for pg in pgs_all:
        pages_by_paper[pg["paper_id"]].append(pg)
    for a in articles_all:
        articles_by_paper[a["paper_id"]].append(a)
    for a in ads_all:
        ads_by_paper[a["paper_id"]].append(a)
    for b in blocks_all:
        blocks_by_page[b["page_id"]].append(b)
    for p in paragraphs_all:
        paragraphs_by_article[p["article_id"]].append(p)
    for ct in contacts_all:
        contacts_by_ad[ct["ad_id"]].append(ct)
    for j in job_rows:
        jobs_by_paper[j["paper_id"]].append(j)
    for err in errors_all:
        errors_by_job[err["job_id"]].append(err)

    ad_serial = 0
    for p in selected_papers:
        day = p["publication_date"]
        pgs = sorted(pages_by_paper[p["id"]], key=lambda pg: pg["number"])
        aa = articles_by_paper[p["id"]]
        ad = ads_by_paper[p["id"]]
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
            bs = blocks_by_page[pg["id"]]
            selected.update(b["id"] for b in bs)
            source = base + "/api/assets/" + pg["image_id"] if pg["image_id"] else ""
            art = [a for a in aa if a["page_id"] == pg["id"]]
            adv = sorted(
                [a for a in ad if a["page_id"] == pg["id"]],
                key=ad_position,
            )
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
                    sum((a["page_share"] or 0) for a in adv),
                    pg["status"],
                ],
            )
            for a in art:
                selected.add(a["id"])
                text = "\n".join(
                    v["text"]
                    for v in sorted(paragraphs_by_article[a["id"]], key=lambda v: v["number"])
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
            for a in adv:
                selected.add(a["id"])
                ct = contacts_by_ad[a["id"]]
                cttext = ", ".join(v["value"] for v in ct)
                if a["company_id"]:
                    counted[a["company_id"]].append(cttext)
                company = company_by_id.get(a["company_id"])
                color = ad_color(c, a["crop_id"], a.get("color_mode"))
                ad_serial += 1
                append(adverts, ad_row(ad_serial, p, pg, a, company=company, color=color))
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
                        a.get("area_sq_cm") if a.get("area_sq_cm") is not None else a["area"],
                        a["unit"],
                        a["placement"],
                        a["ad_type"],
                    ],
                )
        for job in jobs_by_paper[p["id"]]:
            for err in errors_by_job[job["id"]]:
                append(review, [err["id"], err["stage"], err["message"], job["status"]])

    alias_rows = rows_for_ids(c, aliases, aliases.c.company_id, list(counted))
    aliases_by_company = defaultdict(list)
    for alias in alias_rows:
        aliases_by_company[alias["company_id"]].append(alias["name"])
    for cid, values in counted.items():
        co = company_by_id[cid]
        names = ", ".join(aliases_by_company[cid])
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
    for r in rows_for_ids(c, reviews, reviews.c.entity_id, selected, reviews.c.org_id == oid):
        append(review, [r["id"], r["entity_type"], r["reason"], r["status"]])
    for ws in wb:
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for cell in ws[1]:
            cell.font = Font(bold=True, color="165D67")
            ws.column_dimensions[get_column_letter(cell.column)].width = max(16, len(cell.value) + 3)
        ws.sheet_view.showGridLines = False

    ws = adverts
    navy = "17365D"
    yellow = "FFF200"
    light = "F3F6FA"
    thin = Side(style="thin", color="D9E2F3")
    ws.freeze_panes = "A2"
    ws.sheet_view.showGridLines = False
    ws.row_dimensions[1].height = 32
    widths = {
        "A": 9, "B": 22, "C": 16, "D": 14, "E": 8, "F": 28, "G": 12,
        "H": 12, "I": 14, "J": 30, "K": 18, "L": 22, "M": 26, "N": 20, "O": 16,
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
        for index in (1, 4, 5, 7, 8, 9):
            row[index - 1].alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        row[14].fill = PatternFill("solid", fgColor=yellow)
        row[14].font = Font(name="Calibri", size=10, bold=True, color="000000")
        row[6].number_format = "0.0"
        row[7].number_format = "0.0"
        row[8].number_format = "0.0"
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
