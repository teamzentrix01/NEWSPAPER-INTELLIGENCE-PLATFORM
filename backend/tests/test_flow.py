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

    def test_upload_review_export(self):
        data = pdf()
        intake = self.upload(data)
        self.assertNotEqual(intake["job_id"], self.upload(data)["job_id"])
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
        self.req("POST", "jobs/" + jid + "/retry")
        # Keep this scenario in manual-review mode after retry so the test can
        # exercise the review-to-finding workflow on both source pages.
        with patch("app.intelligence.classify", return_value=([], "manual-review", "none", {})):
            process(jid)
        process(jid)
        state = self.req("GET", "jobs/" + jid).json()
        self.assertEqual((state["status"], state["done"]), ("completed", 2), state)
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
        for page in self.req("GET", f"newspapers/{pid}/pages").json():
            sheet = self.req("GET", f"pages/{page['id']}/blocks").json()
            ad = sheet["advertisements"][0]
            self.assertTrue(ad["crop_id"])
            self.assertEqual(ad["block_id"], sheet["blocks"][0]["id"])
            self.assertEqual(sheet["blocks"][0]["kind"], "advertisement")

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
