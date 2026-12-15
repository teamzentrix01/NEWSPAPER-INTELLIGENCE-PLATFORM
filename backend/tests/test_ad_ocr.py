import unittest
from PIL import Image, ImageDraw

from app import ad_ocr


class AdOcrTest(unittest.TestCase):
    def test_embedded_ocr_without_cli_runs_once_even_for_blank_crops(self):
        from unittest.mock import patch
        from pathlib import Path
        with patch.object(Path, "is_file", return_value=True), \
             patch.object(ad_ocr.shutil, "which", return_value=None), \
             patch.object(ad_ocr, "_embedded_crop", return_value=[]) as embedded, \
             patch.object(ad_ocr, "_run_paddle_on_image") as paddle:
            result = ad_ocr.ocr_advertisement_crop(Image.new("RGB", (120, 60)), engine="auto")
        embedded.assert_called_once()
        paddle.assert_not_called()
        self.assertEqual(result["ocr_raw"], "")
        self.assertIsNone(result["ocr_confidence"])

    def test_noise_line_filters_masthead_and_rni(self):
        self.assertTrue(ad_ocr.is_noise_line("RNI NO. UPHIN/2021/80497"))
        self.assertTrue(ad_ocr.is_noise_line("Financial Express Delhi Edition"))
        self.assertFalse(ad_ocr.is_noise_line("सुराही मटके तवा हांडी"))

    def test_clean_hindi_spacing_preserves_devanagari(self):
        raw = "सुराहीमटके  spare   मौ0 रिजवान"
        cleaned = ad_ocr.clean_hindi_spacing(raw)
        self.assertIn("सुराहीमटके", cleaned)
        self.assertIn("spare", cleaned)
        self.assertNotIn("  ", cleaned.replace("\n", " "))

    def test_script_boundary_spacing(self):
        cleaned = ad_ocr.clean_hindi_spacing("बाजारABC123उपलब्ध")
        self.assertIn("बाजार ABC123 उपलब्ध", cleaned)

    def test_reading_order_two_columns(self):
        items = [
            {"text": "B1", "bbox": [120, 10, 180, 30], "confidence": 0.9},
            {"text": "A1", "bbox": [10, 10, 60, 30], "confidence": 0.9},
            {"text": "B2", "bbox": [120, 40, 180, 60], "confidence": 0.9},
            {"text": "A2", "bbox": [10, 40, 60, 60], "confidence": 0.9},
        ]
        ordered = ad_ocr.reading_order_lines(items, width=200)
        self.assertEqual([i["text"] for i in ordered], ["A1", "A2", "B1", "B2"])

    def test_text_from_blocks_inside_bbox_excludes_neighbors(self):
        blocks = [
            {"text": "Ad body text here", "bbox": [10, 10, 90, 90]},
            {"text": "RNI NO. UPHIN/2021/80497", "bbox": [5, 5, 200, 25]},
            {"text": "Neighbor news column said market rose", "bbox": [120, 10, 220, 180]},
        ]
        text = ad_ocr.text_from_blocks_inside_bbox(blocks, [10, 10, 100, 100])
        self.assertIn("Ad body", text)
        self.assertNotIn("RNI", text)
        self.assertNotIn("Neighbor", text)

    def test_fast_crop_keeps_line_evidence_without_loading_paddle(self):
        from unittest.mock import patch
        lines = [dict(text="Call 9876543210", confidence=.94, bbox=[4, 5, 100, 40])]
        with patch.dict(ad_ocr.os.environ, AD_OCR_ENGINE="auto"), \
             patch.object(ad_ocr, "_fast_crop", return_value=lines), \
             patch.object(ad_ocr, "_run_paddle_on_image") as paddle:
            result = ad_ocr.ocr_advertisement_crop(Image.new("RGB", (120, 60)))
        paddle.assert_not_called()
        self.assertEqual(result["ocr_lines"], lines)
        self.assertEqual(result["ocr_clean"], "Call 9876543210")

    def test_ocr_advertisement_crop_uses_mocked_engine(self):
        from unittest.mock import patch

        image = Image.new("RGB", (240, 120), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.text((20, 40), "TEST AD 9876543210", fill=(0, 0, 0))
        fake_lines = [
            {
                "text": "सुराही मटके",
                "confidence": 0.91,
                "bbox": [10, 10, 100, 40],
            },
            {
                "text": "RNI NO. UPHIN/2021/80497",
                "confidence": 0.88,
                "bbox": [10, 50, 200, 70],
            },
            {
                "text": "Call 9876543210",
                "confidence": 0.93,
                "bbox": [10, 80, 140, 100],
            },
        ]
        with patch.object(ad_ocr, "_fast_crop", return_value=None), \
             patch.object(ad_ocr, "_run_paddle_on_image", return_value=fake_lines):
            result = ad_ocr.ocr_advertisement_crop(image)
        self.assertIn("सुराही मटके", result["ocr_raw"])
        self.assertIn("9876543210", result["ocr_clean"])
        self.assertNotIn("RNI", result["ocr_clean"])
        self.assertGreaterEqual(result["ocr_confidence"], 0.9)


if __name__ == "__main__":
    unittest.main()
