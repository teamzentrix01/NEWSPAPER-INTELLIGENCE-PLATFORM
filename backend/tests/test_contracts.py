import os
import unittest
from unittest.mock import patch
from app import intelligence


class ContractTest(unittest.TestCase):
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
