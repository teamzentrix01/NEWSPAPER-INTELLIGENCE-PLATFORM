"""Self-contained API-to-worker integration. Optional isolated PostgreSQL test database."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from alembic import command
from alembic.config import Config
import pymupdf
from openpyxl import load_workbook
from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = os.getenv(
    "NEWSPAPER_TEST_DB", "sqlite:///" + str(Path(tmp.name) / "test.sqlite")
)
os.environ.update(
    LOCAL_ASSET_ROOT=str(Path(tmp.name) / "assets"),
    SIGNING_SECRET="test-" * 10,
    AI_BASE_URL="",
    LOCAL_INLINE_PROCESSING="0",
    LOCAL_WORKER_ENABLED="0",
)
from app.api import app
from app.bootstrap import create
from app.worker import process
from app.intelligence import Finding
from app.db import engine, one, jobs, steps, rows


def pdf():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((40, 60), "Example Books: order today at sales@example.org")
    page = doc.new_page()
    page.insert_text((40, 60), "The city council approved the water budget today.")
    data = doc.tobytes()
    doc.close()
    return data


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config("alembic.ini"), "head")
        cls.password = "local-test-password"
        import sys
        import asyncio

        options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
        cls.client = cls.enterClassContext(TestClient(app, backend_options=options))
        cls.oid = create("Sample News", str(uuid4()) + "@local", cls.password)
        from app.db import members, users

        with engine.connect() as c:
            member = one(c, members, members.c.org_id == cls.oid)
            email = one(c, users, users.c.id == member["user_id"])["email"]
        cls.headers = cls.login(email, cls.oid)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def login(cls, email, oid):
        r = cls.client.post(
            "/api/auth/login", json=dict(email=email, password=cls.password, organization_id=oid)
        )
        assert r.status_code == 200, r.text
        return {"Authorization": "Bearer " + r.json()["access_token"]}

    def req(self, method, url, **kw):
        r = self.client.request(method, "/api/" + url, headers=kw.pop("headers", self.headers), **kw)
        self.assertLess(r.status_code, 400, r.text[:300] if r.status_code >= 400 else "")
        return r

    def upload(self, data):
        return self.req(
            "POST",
            "newspapers/upload",
            files={"file": ("paper.pdf", data, "application/pdf")},
            data={"name": "Example Daily", "publication_date": "2026-10-15"},
        ).json()

    def test_abandoned_processing_resumes_after_lease(self):
        from datetime import datetime, timezone, timedelta
        from app.worker import prepare, dispatch
        from app.db import change

        jid = self.upload(pdf())["job_id"]
        with engine.begin() as c:
            _, doc = prepare(c, one(c, jobs, jobs.c.id == jid))
            doc.close()
        with patch("app.worker.process") as run:
            dispatch()
            run.assert_not_called()
        with engine.begin() as c:
            change(c, jobs, jid, dispatch_lease=datetime.now(timezone.utc) - timedelta(minutes=1))
        with patch("app.intelligence.classify", return_value=([], "manual-review", "none", {})):
            dispatch()
        state = self.req("GET", "jobs/" + jid).json()
        self.assertEqual((state["status"], state["done"]), ("completed", 2), state)

    def test_resume_after_page_worker_exit(self):
        from concurrent.futures.process import BrokenProcessPool
        from app.worker import _page_task

        def crash_after_first(jid, paper, pages, source, workers):
            self.assertIsNone(_page_task(jid, paper, pages[0], source))
            raise BrokenProcessPool("worker exited")

        jid = self.upload(pdf())["job_id"]
        with patch("app.worker._page_count_limit", return_value=2), patch(
            "app.worker._parallel_pages", side_effect=crash_after_first
        ) as pool, patch("app.intelligence.classify", return_value=([], "manual-review", "none", {})):
            process(jid)
        pool.assert_called_once()
        state = self.req("GET", "jobs/" + jid).json()
        self.assertEqual((state["status"], state["done"]), ("completed", 2), state)
        with engine.connect() as c:
            self.assertEqual([s["attempts"] for s in rows(c, steps, steps.c.job_id == jid)], [1] * 4)

    def test_upload_review_export(self):
        data = pdf()
        first = self.upload(data)
        intake = self.upload(data)
        self.assertNotEqual(first["job_id"], intake["job_id"])
        process(first["job_id"])
        self.assertEqual(self.req("GET", "jobs/" + first["job_id"]).json()["status"], "cancelled")
        pid, jid = intake["newspaper_id"], intake["job_id"]
        calls = []

        def fail_once(regions, page=None):
            calls.append(1)
            if len(calls) == 2:
                raise ValueError("Test provider unavailable")
            return [], "manual-review", "none", {}

        with patch("app.intelligence.classify", side_effect=fail_once):
            process(jid)
        state = self.req("GET", "jobs/" + jid).json()
        self.assertEqual((state["status"], state["done"]), ("failed", 1), state)
        self.assertEqual(state["extracted"], 2)
        self.req("POST", "jobs/" + jid + "/retry")
        # Keep this scenario in manual-review mode after retry so the test can
        # exercise the review-to-finding workflow on both source pages.
        with patch("app.intelligence.classify", return_value=([], "manual-review", "none", {})):
            process(jid)
        process(jid)
        state = self.req("GET", "jobs/" + jid).json()
        self.assertEqual((state["status"], state["done"]), ("completed", 2), state)
        self.assertEqual(state["extracted"], 2)
        metrics = self.req("GET", f"jobs/{jid}/metrics").json()
        self.assertEqual(metrics["summary"]["successfully_processed_pages"], 2)
        self.assertEqual(metrics["summary"]["native_text_pages"], 2)
        self.assertEqual(len(metrics["pages"]), 2)
        pages = self.req("GET", f"newspapers/{pid}/pages").json()
        self.assertEqual(len(pages), 2)
        tasks = self.req("GET", "review-tasks").json()
        for page in pages:
            block = self.req("GET", f"pages/{page['id']}/blocks").json()["blocks"][0]
            self.assertEqual(page["method"], "native")
            task = next((t for t in tasks if t["entity_id"] == block["id"]), None)
            self.assertIsNotNone(task, {"page": page["number"], "block_id": block["id"], "tasks": tasks})
            if page["number"] == 1:
                f = dict(
                    blocks=[0],
                    category="advertisement",
                    headline="Order today",
                    advertiser="Example Books",
                    ad_type="display",
                    contacts=[dict(kind="email", value="sales@example.org")],
                    confidence=1,
                )
            else:
                f = dict(
                    blocks=[0],
                    category="important_news",
                    headline="Water budget approved",
                    reason="City water funding",
                    score=80,
                    confidence=1,
                )
            self.req("PATCH", "review-tasks/" + task["id"], json={"finding": f})
        ads = self.req("GET", "advertisements?newspaper_id=" + pid).json()
        self.assertEqual(self.req("GET", f"newspapers/{pid}/categories").json(), {
            "regular_news": 0, "important_news": 1, "advertisement": 1,
            "editorial": 0, "sponsored": 0,
        })
        self.assertEqual(len(ads), 1)
        compact = self.req("GET", f"newspapers/{pid}/pages?compact=true").json()
        self.assertNotIn("text", compact[0])
        view = self.req("GET", f"pages/{compact[0]['id']}/viewer").json()
        self.assertEqual([item["id"] for item in view["advertisements"]], [ads[0]["id"]])
        self.assertNotIn("blocks", view)
        co = self.req("GET", "companies/" + ads[0]["company_id"]).json()
        second = self.req("POST", "companies", json={"name": "Parent Books"}).json()["id"]
        merge = self.req("POST", "companies/" + co["id"] + "/merge", json={"target_id": second}).json()
        self.assertEqual(
            self.req("GET", "companies/" + second).json()["advertisements"][0]["id"], ads[0]["id"]
        )
        self.req("POST", "company-merges/" + merge["merge_id"] + "/undo")
        self.assertEqual(
            self.req("GET", "companies/" + co["id"]).json()["contacts"][0]["ad_id"], ads[0]["id"]
        )
        ev = self.req("GET", "evidence/" + co["contacts"][0]["id"]).json()
        self.assertEqual(ev[0]["quote"], "sales@example.org")
        r = self.req("POST", "reports/export", json={"newspaper_ids": [pid]}).json()
        process(r["job_id"])
        report = self.req("GET", "reports/" + r["export_id"] + "/download")
        wb = load_workbook(io.BytesIO(report.content))
        self.assertEqual(len(wb.sheetnames), 8)
        for sheet, count in {
            "Overview": 1,
            "Important News": 1,
            "Advertisement Details": 1,
            "Page Analysis": 2,
            "Company Directory": 1,
            "All News": 1,
        }.items():
            self.assertEqual(wb[sheet].max_row, count + 1)
        other = str(uuid4()) + "@local"
        oid = create("Other newsroom", other, self.password)
        headers = self.login(other, oid)
        for path in [
            f"newspapers/{pid}/categories",
            "newspapers/" + pid,
            "jobs/" + jid,
            "assets/" + ads[0]["crop_id"],
            "companies/" + co["id"],
            "reports/" + r["export_id"] + "/download",
        ]:
            self.assertEqual(self.client.get("/api/" + path, headers=headers).status_code, 404)

    def test_scheduled_authorized_source(self):
        from app.worker import schedule

        data = pdf()
        source = self.req(
            "POST",
            "sources",
            json={
                "name": "Authorized daily",
                "url": "https://news.example/daily.pdf",
                "interval_hours": 24,
            },
        ).json()
        schedule()
        history = self.req("GET", "sources/" + source["id"] + "/runs").json()
        self.assertEqual(len(history), 1)
        with patch("app.ingest.fetch_url", return_value=data):
            process(history[0]["id"])
        self.assertEqual(self.req("GET", "jobs/" + history[0]["id"]).json()["status"], "completed")
        self.req("PATCH", "sources/" + source["id"], json={"enabled": False})
        schedule()
        self.assertEqual(len(self.req("GET", "sources/" + source["id"] + "/runs").json()), 1)

    def test_viewer_permissions(self):
        email = str(uuid4()) + "@local"
        self.req("POST", "users", json={"email": email, "password": self.password, "role": "viewer"})
        viewer = self.login(email, self.oid)
        self.req("GET", "newspapers", headers=viewer)
        self.assertEqual(self.req("GET", "me/uploads", headers=viewer).json()["items"], [])
        self.assertEqual(
            self.client.post("/api/companies", headers=viewer, json={"name": "Viewer edit"}).status_code,
            403,
        )

    def test_page_batch_ads_and_evidence(self):
        intake = self.upload(pdf())
        finding = Finding(blocks=[0], category="advertisement", headline="Order today",
                          advertiser="Example Books", confidence=.92)
        with patch("app.intelligence.classify", return_value=([finding], "local", "test", {})), \
             patch("app.intelligence.enforce_advertisement_gate", return_value=finding), \
             patch("app.ad_decision.looks_like_ocr_line_fragment", return_value=False):
            process(intake["job_id"])
        state = self.req("GET", "jobs/" + intake["job_id"]).json()
        self.assertEqual(state["status"], "completed", state)
        pid = intake["newspaper_id"]
        ids = []
        for page in self.req("GET", f"newspapers/{pid}/pages").json():
            sheet = self.req("GET", f"pages/{page['id']}/blocks").json()
            ad = sheet["advertisements"][0]
            ids.append(ad["id"])
            self.assertTrue(ad["crop_id"])
            self.assertEqual(ad["block_id"], sheet["blocks"][0]["id"])
            self.assertEqual(sheet["blocks"][0]["kind"], "advertisement")
        result = self.req("POST", "advertisements/bulk-delete", json={"ids": ids}).json()
        self.assertEqual(result["deleted"], 2)
        self.assertEqual(len(self.req("GET", f"newspapers/{pid}/pages").json()), 2)

    def test_recheck_hides_only_unedited_automatic_boxes(self):
        from app.db import add, ads, articles, audit, reviews
        from tools.recheck_ads import recheck

        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((20, 50), "City Bank Limited\nHome loan offer. Apply now. Call 9876543210")
            page.insert_text((20, 250), "The minister said the local council has approved the budget.")
            accepted = self.upload(doc.tobytes())
        process(accepted["job_id"])
        pid = accepted["newspaper_id"]
        pg = self.req("GET", f"newspapers/{pid}/pages").json()[0]
        with engine.begin() as c:
            def box(y, source="visual_grid"):
                return add(c, ads, org_id=self.oid, paper_id=pid, page_id=pg["id"],
                           detection_source=source, bbox=[10, y, 100, y+50], status="needs_review")
            false = box(200)
            edited = box(300)
            manual = box(400, None)
            add(c, audit, org_id=self.oid, action="advertisement.update", entity_id=edited)
            task = add(c, reviews, org_id=self.oid, entity_type="advertisement", entity_id=false,
                       status="needs_review")
            news = rows(c, articles, articles.c.paper_id == pid)
            self.assertEqual(recheck(c, pid), (2, 1))
            self.assertEqual(one(c, ads, ads.c.id == false)["status"], "needs_review")
            with self.assertRaises(ValueError):
                recheck(c, pid, apply=True, expected=(1, 0))
            recheck(c, pid, apply=True, expected=(2, 1))
            self.assertEqual(one(c, reviews, reviews.c.id == task)["status"], "superseded")
            self.assertEqual(one(c, ads, ads.c.id == false)["status"], "deleted")
            self.assertEqual(rows(c, articles, articles.c.paper_id == pid), news)
        active = self.req("GET", f"advertisements?newspaper_id={pid}").json()
        self.assertEqual(len(active), 3)
        self.assertTrue({edited, manual} <= {a["id"] for a in active})
        self.assertEqual(self.req("GET", f"newspapers/{pid}/categories").json()["advertisement"], 3)
        view = self.req("GET", f"pages/{pg['id']}/viewer").json()
        self.assertEqual(len(view["advertisements"]), 3)
        self.assertEqual(len(view["advertisements"][0]["register"]), 15)

    def test_topic_library_and_multi_topic_upload(self):
        library = self.req("GET", "ad-categories").json()
        self.assertEqual(library["total"], 143)
        self.assertEqual(len(library["topics"]), 10)
        self.assertIn("अस्पताल", library["topics"][0]["subcategories"]["Hospitals & Clinics"])
        self.assertEqual(library["ad_types"]["political"], "Political Ad")
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((20, 60), "Sunrise Jewellers\nDiamond jewellery at 20% off. Shop now. Call 9876543210")
            page.insert_text((20, 270), "The minister visited City Hospital and said the emergency ward is ready.")
            page.insert_text((20, 500), "Vote for candidate Arun Kumar\nElection campaign. Issued by the district committee")
            intake = self.upload(doc.tobytes())
        process(intake["job_id"])
        pid = intake["newspaper_id"]
        page = self.req("GET", f"newspapers/{pid}/pages?compact=true").json()[0]
        self.assertEqual(page["ad_count"], 2)
        view = self.req("GET", f"pages/{page['id']}/viewer").json()
        register = [ad["register"] for ad in view["advertisements"]]
        self.assertEqual([row[11] for row in register], ["Jewellery", "Political"])
        self.assertEqual([row[13] for row in register], ["Display Ad", "Political Ad"])
        listing = self.req("GET", f"advertisements?newspaper_id={pid}").json()
        self.assertEqual({a["notice_label"] for a in listing}, {"Display Ad", "Political Ad"})
        export = self.req("POST", "reports/export", json={"newspaper_ids": [pid]}).json()
        process(export["job_id"])
        data = self.req("GET", "reports/" + export["export_id"] + "/download").content
        sheet = load_workbook(io.BytesIO(data))["Advertisement Details"]
        self.assertEqual(sheet.max_column, 15)
        self.assertEqual(list(sheet.values)[1:], [tuple(row) for row in register])

    def test_category_master_pages_and_server_search(self):
        first = self.req("GET", "ad-categories?limit=10").json()
        second = self.req("GET", "ad-categories?limit=10&offset=10").json()
        last = self.req("GET", "ad-categories?limit=10&offset=140").json()
        self.assertEqual([r["id"] for r in first["topics"] + second["topics"]], list(range(1, 21)))
        self.assertEqual([r["id"] for r in last["topics"]], [141, 142, 143])
        self.assertEqual(last["total"], 143)
        for query, topic in (("अस्पताल", 1), ("JEWELLERS", 16), ("TradingMissing", None),
                             ("Political Ad", 105), ("वोट दें", 105), ("%", None), ("_", None)):
            data = self.req("GET", "ad-categories", params={"q":query, "limit":100}).json()
            if topic:
                self.assertIn(topic, [value["id"] for value in data["topics"]])
            else:
                self.assertEqual(data["total"], 0)
        data = self.req("GET", "ad-categories?q=healthcare&limit=1&offset=1").json()
        self.assertEqual(len(data["topics"]), 1)
        self.assertGreater(data["total"], 1)
        self.assertEqual(data["offset"], 1)
        for bad in ("limit=0", "limit=101", "offset=-1"):
            self.assertEqual(self.client.get("/api/ad-categories?"+bad, headers=self.headers).status_code, 422)

    def test_custom_topic_scope_validation_and_upload(self):
        from app import ad_master
        email = str(uuid4()) + "@local"
        oid = create("Independent workspace", email, self.password)
        other = self.login(email, oid)
        path = "/api/ad-categories"
        payload = dict(topic="Hearing Aids", primary="Hearing Care", ad_type="display",
                       subcategories={"Hearing Devices": ["hearing aid", "श्रवण यंत्र"],
                                      "Testing": ["audiometry", "श्रवण जांच"]})
        created = self.req("POST", "ad-categories", headers=other, json=payload).json()
        self.assertTrue(created["custom"])
        page = self.req("GET", "ad-categories?limit=1", headers=other).json()
        self.assertEqual(page["total"], 144)
        self.assertEqual(page["topics"], [created])
        for word in ("श्रवण जांच", "HEARING CARE", "Testing", "hearing aids"):
            hits = self.req("GET", "ad-categories", params={"q":word}, headers=other).json()
            self.assertIn(created["id"], [v["id"] for v in hits["topics"]])
        self.assertEqual(self.req("GET", "ad-categories?q=audiometry").json()["total"], 0)
        for title in ("   hearing  aids ", "HEALTHCARE & MEDICAL"):
            duplicate = self.client.post(path, json={**payload, "topic": title}, headers=other)
            self.assertEqual(duplicate.status_code, 409)
        for invalid in (dict(topic=" "), dict(primary=" "), dict(ad_type="invalid"),
                        dict(subcategories={}), dict(subcategories={"devices":["!!!"]}),
                        dict(subcategories={"devices":["Aid","aid"]})):
            self.assertEqual(self.client.post(path, json={**payload, **invalid}, headers=other).status_code, 422)

        with pymupdf.open() as doc:
            paper = doc.new_page()
            paper.insert_text((20, 60), "North Audiometry\nHearing aid services. Call 9876543210")
            paper.insert_text((20, 270), "The hospital said its audiometry department will reopen tomorrow.")
            data = doc.tobytes()
        for headers, count in ((other, 1), (self.headers, 0)):
            accepted = self.req("POST", "newspapers/upload", headers=headers,
                                files={"file": ("test.pdf", data, "application/pdf")},
                                data={"name": "Morning Post"}).json()
            process(accepted["job_id"])
            pid = accepted["newspaper_id"]
            page = self.req("GET", f"newspapers/{pid}/pages?compact=true", headers=headers).json()[0]
            self.assertEqual(page["ad_count"], count)
            if count:
                view = self.req("GET", f"pages/{page['id']}/viewer", headers=headers).json()
                register = view["advertisements"][0]["register"]
                self.assertEqual(len(register), 15)
                self.assertEqual(register[11:14], ["Hearing Care", "Hearing Devices", "Display Ad"])
        self.assertIsNone(ad_master.match("audiometry"))
        viewer_email = str(uuid4()) + "@local"
        self.req("POST", "users", json={"email":viewer_email, "password":self.password, "role":"viewer"})
        viewer = self.login(viewer_email, self.oid)
        self.req("GET", "ad-categories", headers=viewer)
        self.assertEqual(self.client.post(path, headers=viewer, json=payload).status_code, 403)

    def test_automatic_ad_register_from_upload(self):
        from app.report import AD_HEADERS
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((20, 50), "City Bank Limited\nHome loan offer. Apply now. Call 9876543210")
            page.insert_text((20, 250), "The minister said the local council has approved the budget.")
            data = doc.tobytes()
        accepted = self.req("POST", "newspapers/upload",
            files={"file": ("paper.pdf", data, "application/pdf")},
            data={"name": "Morning Post", "edition": "Delhi", "publication_date": "2026-11-27"}).json()
        process(accepted["job_id"])
        pid = accepted["newspaper_id"]
        page = self.req("GET", f"newspapers/{pid}/pages?compact=true").json()[0]
        self.assertEqual(page["ad_count"], 1)
        view = self.req("GET", f"pages/{page['id']}/viewer").json()
        self.assertEqual(view["columns"], AD_HEADERS.split("|"))
        ad = view["advertisements"][0]
        self.assertLess(ad["bbox"][3], 240)
        self.assertEqual(ad["register"][:5], [1, "Morning Post", "Delhi", "27-Nov-2026", 1])
        self.assertEqual(ad["register"][9], "City Bank Limited")
        self.assertEqual(len(ad["register"]), 15)
        self.assertTrue(all(ad["register"]))
        job = self.req("POST", "reports/export", json={"newspaper_ids": [pid]}).json()
        process(job["job_id"])
        data = self.req("GET", "reports/" + job["export_id"] + "/download").content
        workbook = load_workbook(io.BytesIO(data))
        self.assertEqual(list(workbook["Advertisement Details"].values),
                         [tuple(view["columns"]), tuple(ad["register"])])

    def test_parallel_page_tasks(self):
        from app.worker import _page_task
        from app.db import papers, assets, pages
        intake = self.upload(pdf())
        jid = intake["job_id"]
        with patch("app.worker._page_count_limit", return_value=2), \
             patch("app.worker._parallel_pages") as submit:
            # Exercise the same transaction boundaries on SQLite's single writer.
            def execute(job, paper, pending, source, workers):
                self.assertEqual(workers, 2)
                for page in reversed(pending):
                    self.assertIsNone(_page_task(job, paper, page, source))
                self.assertIsNone(_page_task(job, paper, pending[0], source))
            submit.side_effect = execute
            process(jid)
            submit.assert_called_once()
        state = self.req("GET", "jobs/" + jid).json()
        self.assertEqual((state["status"], state["done"]), ("completed", 2), state)

    def test_manual_extract_persists_selected_crop(self):
        from app.db import assets
        from app import storage
        intake = self.upload(pdf())
        process(intake["job_id"])
        page = self.req("GET", f"newspapers/{intake['newspaper_id']}/pages").json()[0]
        url = f"pages/{page['id']}/manual-extract"
        lines = [dict(text="Example Books", bbox=[2, 3, 130, 26], confidence=None)]
        with patch("app.ad_ocr._fast_crop", return_value=lines), \
             patch("app.ad_ocr._run_paddle_on_image") as paddle:
            result = self.req("POST", url, json={"regions": [[25, 25, 380, 100]]}).json()["results"][0]
        paddle.assert_not_called()
        self.assertIn("Example Books", result["text"])
        self.assertEqual(result["bbox"], [25, 25, 380, 100])
        with engine.connect() as c:
            asset = one(c, assets, assets.c.id == result["crop_id"])
            self.assertTrue(storage.read(asset).startswith(b"\x89PNG"))

    def test_news_batch(self):
        intake = self.upload(pdf())
        finding = Finding(blocks=[0], category="regular_news", headline="Article", confidence=.75)
        with patch("app.intelligence.classify", return_value=([finding], "local", "test", {})):
            process(intake["job_id"])
        pid = intake["newspaper_id"]
        for page in self.req("GET", f"newspapers/{pid}/pages").json():
            sheet = self.req("GET", f"pages/{page['id']}/blocks").json()
            self.assertEqual(sheet["blocks"][0]["kind"], "regular_news")
            self.assertEqual(sheet["articles"][0]["block_id"], sheet["blocks"][0]["id"])

    def test_ten_identical_uploads_run_independently(self):
        from app.worker import extract_page, analyze_page

        data = pdf()
        papers_seen, jobs_seen, pages_seen = set(), set(), set()
        with patch("app.worker.extract_page", wraps=extract_page) as extract, \
             patch("app.worker.analyze_page", wraps=analyze_page) as analyze, \
             patch("app.intelligence.classify", return_value=([], "manual-review", "none", {})):
            for _ in range(10):
                result = self.upload(data)
                pid, jid = result["newspaper_id"], result["job_id"]
                papers_seen.add(pid)
                jobs_seen.add(jid)
                process(jid)
                self.assertEqual(self.req("GET", "jobs/" + jid).json()["status"], "completed")
                pages = self.req("GET", f"newspapers/{pid}/pages").json()
                self.assertEqual(len(pages), 2)
                for page, expected in zip(pages, ("Example Books", "city council")):
                    pages_seen.add(page["id"])
                    sheet = self.req("GET", f"pages/{page['id']}/blocks").json()
                    self.assertIn(expected, sheet["blocks"][0]["text"])
                    self.assertEqual(sheet["page"]["paper_id"], pid)
            self.assertEqual((len(papers_seen), len(jobs_seen), len(pages_seen)), (10, 10, 20))
            self.assertEqual((extract.call_count, analyze.call_count), (20, 20))

    def test_twenty_scans_reuse_only_matching_ocr_and_analyze_every_page(self):
        from app import worker
        from PIL import Image

        def scan(count):
            stream = io.BytesIO()
            Image.new("RGB", (120, 160), "white").save(stream, "PNG")
            with pymupdf.open() as doc:
                for _ in range(count):
                    page = doc.new_page(width=120, height=160)
                    page.insert_image(page.rect, stream=stream.getvalue())
                return doc.tobytes()

        source = [([5, 5, 113, 25], "Example Books order today", .94)]
        with patch("app.extract.ocr_regions", side_effect=lambda *a, **kw: list(source)) as ocr, \
             patch("app.worker.analyze_page", wraps=worker.analyze_page) as analyze, \
             patch.dict(os.environ, {"OCR_REUSE": "1", "OCR_DET_MAX_PX": "2048"}):
            job = self.upload(scan(20))
            process(job["job_id"])
            state = self.req("GET", "jobs/" + job["job_id"]).json()
            self.assertEqual((state["status"], state["extracted"], state["done"]),
                             ("completed", 20, 20), state)
            self.assertEqual(ocr.call_count, 1)
            self.assertEqual(analyze.call_count, 20)
            first = self.req("GET", "jobs/" + job["job_id"] + "/metrics").json()["pages"]
            self.assertEqual(sum(bool(p.get("ocr_reused")) for p in first), 19)
            repeated = self.upload(scan(1))
            process(repeated["job_id"])
            self.assertEqual(ocr.call_count, 1)
            self.assertEqual(analyze.call_count, 21)
            with patch.dict(os.environ, {"OCR_DET_MAX_PX": "1600"}):
                process(self.upload(scan(1))["job_id"])
            self.assertEqual(ocr.call_count, 2)

    def test_personal_upload_history(self):
        data = pdf()
        paper = self.upload(data)["newspaper_id"]
        email = str(uuid4()) + "@local"
        self.req("POST", "users", json={"email": email, "password": self.password, "role": "analyst"})
        other = self.login(email, self.oid)
        self.assertEqual(self.req("GET", "me/uploads", headers=other).json()["items"], [])
        for title in ("Morning edition", "Reading copy"):
            result = self.req("POST", "newspapers/upload", headers=other,
                              files={"file": ("paper.pdf", data)}, data={"name": title}).json()
            self.assertNotEqual(result["newspaper_id"], paper)
        self.req("POST", "auth/logout", headers=other)
        other = self.login(email, self.oid)
        history = self.req("GET", "me/uploads", headers=other).json()["items"]
        self.assertEqual({r["name"] for r in history}, {"Morning edition", "Reading copy"})
        self.assertEqual(len(history), 2)
        self.assertTrue(self.req("GET", "me/uploads?limit=1", headers=other).json()["has_more"])
        with engine.connect() as c:
            self.assertEqual(one(c, jobs, jobs.c.paper_id == paper)["status"], "queued")

    def test_new_upload_stops_running_children_and_cannot_be_resumed(self):
        import multiprocessing
        from app.db import papers

        old = self.upload(pdf())
        jid = old["job_id"]
        children = set(multiprocessing.active_children())
        replacement = {}

        def replace_while_running(readers, timeout):
            self.assertEqual(len(readers), 2)
            self.assertTrue(set(multiprocessing.active_children()) - children)
            replacement.update(self.upload(pdf()))
            return []

        with patch("app.worker._page_count_limit", return_value=2), \
             patch("app.worker.wait", side_effect=replace_while_running) as wait:
            process(jid, interruptible=True)
        wait.assert_called_once()
        self.assertFalse(set(multiprocessing.active_children()) - children)
        process(jid)
        with engine.connect() as c:
            self.assertEqual(one(c, papers, papers.c.id == old["newspaper_id"])["status"], "cancelled")
            self.assertEqual(one(c, jobs, jobs.c.id == jid)["status"], "cancelled")
        response = self.client.post("/api/jobs/" + jid + "/retry", headers=self.headers)
        self.assertEqual(response.status_code, 409)
        process(replacement["job_id"])
        self.assertEqual(self.req("GET", "jobs/" + replacement["job_id"]).json()["status"], "completed")

    def test_rejected_upload_keeps_previous_job(self):
        old = self.upload(pdf())
        response = self.client.post("/api/newspapers/upload", headers=self.headers,
                                    files={"file": ("invalid.pdf", b"invalid")}, data={"name": "Invalid"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.req("GET", "jobs/" + old["job_id"]).json()["status"], "queued")

    def test_invalid_pdf(self):
        r = self.client.post(
            "/api/newspapers/upload",
            headers=self.headers,
            files={"file": ("bad.pdf", b"bad")},
            data={"name": "Invalid"},
        )
        self.assertEqual(r.status_code, 422)

    def test_encrypted_pdf(self):
        d = pymupdf.open(stream=pdf(), filetype="pdf")
        data = d.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="reader")
        d.close()
        j = self.upload(data)["job_id"]
        process(j)
        state = self.req("GET", "jobs/" + j).json()
        self.assertEqual(state["status"], "failed")
        self.assertIn("Encrypted", state["errors"][0]["message"])


if __name__ == "__main__":
    unittest.main()


class NativeLayoutTest(unittest.TestCase):
    def test_pdf_columns(self):
        import pymupdf
        from app.extract import regions
        with pymupdf.open() as doc:
            page = doc.new_page()
            for x, label in [(20,"City Care Clinic"),(200,"Local news report"),(400,"Hospital notice")]:
                page.insert_text((x,100), label)
            items, method = regions(page, page.get_pixmap())
            self.assertEqual(method, "native")
            self.assertEqual(len(items), 3)
