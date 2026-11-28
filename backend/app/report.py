from io import BytesIO
from collections import defaultdict
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment
from openpyxl.utils import get_column_letter
import os
from .db import (
    ads,
    aliases,
    articles,
    blocks,
    companies,
    contacts,
    errors,
    jobs,
    pages,
    papers,
    paragraphs,
    reviews,
    rows,
)
from . import storage


def rows_for_ids(c, table, column, ids, *where):
    """Fetch a large ID set in portable chunks below SQLite bind limits."""
    values = list(ids)
    result = []
    for start in range(0, len(values), 500):
        result.extend(rows(c, table, *where, column.in_(values[start : start + 500])))
    return result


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
        "Ad ID|Headline|Company|Type|Date|Page|Position|Width|Height|Area|Unit|Page %|Contacts (extracted)|Full text|Confidence|Crop|Source",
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

    selected_papers = rows(c, papers, papers.c.org_id == oid, papers.c.id.in_(ids))
    paper_ids = [p["id"] for p in selected_papers]
    # Load report inputs in bounded queries. The old nested loops queried blocks,
    # paragraphs, contacts, jobs and errors once per page/record (N+1).
    pgs_all = rows_for_ids(c, pages, pages.c.paper_id, paper_ids)
    articles_all = rows_for_ids(c, articles, articles.c.paper_id, paper_ids)
    ads_all = rows_for_ids(c, ads, ads.c.paper_id, paper_ids)
    page_ids = [pg["id"] for pg in pgs_all]
    article_ids = [a["id"] for a in articles_all]
    ad_ids = [a["id"] for a in ads_all]
    blocks_all = rows_for_ids(c, blocks, blocks.c.page_id, page_ids)
    paragraphs_all = rows_for_ids(c, paragraphs, paragraphs.c.article_id, article_ids)
    contacts_all = rows_for_ids(c, contacts, contacts.c.ad_id, ad_ids)
    job_rows = rows_for_ids(c, jobs, jobs.c.paper_id, paper_ids)
    job_ids = [j["id"] for j in job_rows]
    errors_all = rows_for_ids(c, errors, errors.c.job_id, job_ids)
    pages_by_paper = defaultdict(list)
    articles_by_paper = defaultdict(list)
    ads_by_paper = defaultdict(list)
    blocks_by_page = defaultdict(list)
    paragraphs_by_article = defaultdict(list)
    contacts_by_ad = defaultdict(list)
    jobs_by_paper = defaultdict(list)
    errors_by_job = defaultdict(list)
    for pg in pgs_all: pages_by_paper[pg["paper_id"]].append(pg)
    for a in articles_all: articles_by_paper[a["paper_id"]].append(a)
    for a in ads_all: ads_by_paper[a["paper_id"]].append(a)
    for b in blocks_all: blocks_by_page[b["page_id"]].append(b)
    for p in paragraphs_all: paragraphs_by_article[p["article_id"]].append(p)
    for ct in contacts_all: contacts_by_ad[ct["ad_id"]].append(ct)
    for j in job_rows: jobs_by_paper[j["paper_id"]].append(j)
    for err in errors_all: errors_by_job[err["job_id"]].append(err)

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
                append(
                    adverts,
                    [
                        a["id"],
                        a["headline"],
                        a["advertiser"],
                        a["ad_type"],
                        day,
                        pg["number"],
                        a["placement"],
                        a["width"],
                        a["height"],
                        a["area"],
                        a["unit"],
                        a["page_share"],
                        cttext,
                        a["text"],
                        a["confidence"],
                        base + "/api/assets/" + a["crop_id"],
                        source,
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
        for job in jobs_by_paper[p["id"]]:
            for err in errors_by_job[job["id"]]:
                append(review, [err["id"], err["stage"], err["message"], job["status"]])
    company_ids = list(counted)
    company_rows = rows_for_ids(c, companies, companies.c.id, company_ids, companies.c.org_id == oid)
    alias_rows = rows_for_ids(c, aliases, aliases.c.company_id, company_ids)
    company_by_id = {co["id"]: co for co in company_rows}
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
    out = BytesIO()
    wb.save(out)
    return storage.put(
        c, oid, out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
