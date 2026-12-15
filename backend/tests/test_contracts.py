import os
import unittest
from unittest.mock import patch
from app import intelligence


class ContractTest(unittest.TestCase):
    def test_scan_fast_path_uses_full_render_and_preserves_display_coordinates(self):
        import pymupdf
        from types import SimpleNamespace
        from app import extract

        with pymupdf.open() as doc:
            page = doc.new_page(width=120, height=180)
            blank = page.get_pixmap()
            page.insert_image(page.rect, pixmap=blank)
            page.set_rotation(90)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2))
            with patch("app.scan_ocr.enabled", return_value=True), \
                 patch("app.scan_ocr.reader") as reader, \
                 patch("app.extract.get_paddle_ocr") as fallback:
                reader.return_value.return_value = SimpleNamespace(
                    boxes=[[[40, 20], [110, 20], [110, 70], [40, 70]]],
                    txts=("नाम परिवर्तन",), scores=(.95,),
                )
                items, method = extract.regions(page, pix)
                self.assertEqual(method, "ocr")
                self.assertEqual(items, [([20, 10, 55, 35], "नाम परिवर्तन", .95)])
                self.assertEqual(reader.return_value.call_args.args[0].shape, (240, 360, 3))
                fallback.assert_not_called()
                reader.return_value.return_value = SimpleNamespace(txts=None)
                fallback.return_value.predict.return_value = [{"rec_texts": ["recovered"],
                    "rec_scores": [.9], "rec_polys": [[[8, 8], [48, 8], [48, 24], [8, 24]]]}]
                self.assertEqual(extract.regions(page, pix)[0], [([4, 4, 24, 12], "recovered", .9)])

    def test_low_memory_bounds_scanned_workers_without_disabling_native_parallelism(self):
        from unittest.mock import Mock
        from app.worker import _scan_workers

        pdf = [Mock(), Mock()]
        pdf[0].get_text.return_value = "Searchable"
        pdf[1].get_text.return_value = ""
        pages = [{"number": 1}, {"number": 2}]
        with patch.dict(os.environ, {"PAGE_WORKERS": ""}), patch("psutil.virtual_memory") as memory:
            memory.return_value.available = 1024**3
            self.assertEqual(_scan_workers(pdf, pages, 2), 1)
            memory.return_value.available = 6 * 1024**3
            self.assertEqual(_scan_workers(pdf, pages, 2), 2)
            pdf[1].get_text.return_value = "Also searchable"
            memory.return_value.available = 1024**3
            self.assertEqual(_scan_workers(pdf, pages, 2), 2)

    def test_offline_ad_evidence(self):
        regions = [
            {"kind": "image", "text": "", "bbox": [0, 0, 40, 40]},
            {
                "kind": "text",
                "text": "The hospital and school held a public meeting.",
                "bbox": [0, 50, 200, 120],
            },
            {
                "kind": "text",
                "text": "विशेष ऑफर — अभी खरीदें",
                "bbox": [0, 130, 180, 190],
            },
            {
                "kind": "text",
                "text": "Book now for a free trial",
                "bbox": [0, 200, 180, 250],
            },
        ]
        findings, *_ = intelligence.local_classify(regions)
        self.assertEqual(
            [(f.blocks, f.category) for f in findings],
            [
                ([0], "regular_news"),
                ([1], "regular_news"),
                ([2], "advertisement"),
                ([3], "advertisement"),
            ],
        )

    def test_findings_are_split_per_source_block(self):
        regions = [
            {"text": "पहला समाचार भाग", "bbox": [0, 0, 10, 10]},
            {"text": "दूसरा समाचार भाग", "bbox": [10, 0, 20, 10]},
        ]
        grouped = intelligence.Finding(
            blocks=[0, 1], category="regular_news", headline="combined", confidence=0.9
        )
        split = intelligence.split_findings([grouped], regions)
        self.assertEqual([finding.blocks for finding in split], [[0], [1]])
        self.assertEqual([finding.headline for finding in split], ["पहला समाचार भाग", "दूसरा समाचार भाग"])

    @patch.dict(
        os.environ,
        {
            "AI_BASE_URL": "https://provider.invalid/v1",
            "AI_MODEL": "test-model",
            "AI_API_KEY": "test-key",
        },
    )
    def test_provider_evidence_and_retry(self):
        from unittest.mock import Mock
        import json

        resp = Mock()
        source = [
            {
                "text": "Acme Retail. Special offer today. Buy now. Call 9876543210",
                "bbox": [1, 1, 120, 80],
            }
        ]
        f = {
            "blocks": [0],
            "category": "advertisement",
            "advertiser": "Acme Retail",
            "headline": "Special offer today",
            "confidence": 0.95,
        }

        def reply(value):
            return {"choices": [{"message": {"content": json.dumps({"items": [value]})}}]}

        resp.json.side_effect = [reply({**f, "advertiser": "Other company"}), reply(f)]
        with patch("app.intelligence.httpx.post", return_value=resp) as send:
            out, provider, model, _ = intelligence.classify(source)
        self.assertEqual((send.call_count, provider, model), (2, "cloud", "test-model"))
        self.assertEqual(out[0].advertiser, "Acme Retail")

    def test_scan_routes_to_ocr_with_display_coordinates(self):
        import pymupdf
        from app.extract import regions

        doc = pymupdf.open()
        page = doc.new_page(width=200, height=100)
        page.set_rotation(90)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2))
        from unittest.mock import Mock

        result = Mock()
        result.json = {
            "res": {
                "rec_texts": ["sample text"],
                "rec_scores": [0.96],
                "rec_polys": [[[10, 20], [50, 20], [50, 30], [10, 30]]],
            }
        }
        engine = Mock()
        engine.predict.return_value = [result]
        with patch("app.extract.get_paddle_ocr", return_value=engine):
            items, method = regions(page, pix)
        self.assertEqual(method, "ocr")
        self.assertEqual(items, [([5, 10, 25, 15], "sample text", 0.96)])
        import numpy as np

        passed_pixels = engine.predict.call_args.args[0]
        rendered_pixels = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(
            (pix.height, pix.width, pix.n)
        )
        self.assertTrue(np.array_equal(passed_pixels, rendered_pixels))
        doc.close()

    def test_pdf_text_repair_preserves_hindi_and_rejects_glyph_garbage(self):
        from app.extract import corrupted_text, repair_text, usable_text

        mojibake = "à¤®à¥‚à¤² à¤ªà¤¾à¤ "
        self.assertIn("मूल", repair_text(mojibake))
        self.assertFalse(corrupted_text(mojibake))
        self.assertFalse(usable_text("WXÛƒXYZÛƒ text " * 4))
        self.assertTrue(usable_text("The city council approved the budget today. " * 2))

    def test_reading_order(self):
        from app.extract import reading_order

        data = [
            ([150, 10, 200, 20], "right top", 1),
            ([10, 50, 100, 60], "left bottom", 1),
            ([10, 10, 100, 20], "left top", 1),
            ([150, 50, 200, 60], "right bottom", 1),
        ]
        self.assertEqual(
            [x[1] for x in reading_order(data, 220)],
            ["left top", "left bottom", "right top", "right bottom"],
        )
