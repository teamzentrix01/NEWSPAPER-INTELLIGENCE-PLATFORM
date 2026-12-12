import os
import unittest
from io import BytesIO
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

from app import ad_decision, ad_yolo, ingest


class _FakeProbs:
    def __init__(self, top1, conf):
        self.top1 = top1
        self.top1conf = conf


class _FakeBoxes:
    def __init__(self, xyxy, conf):
        self.xyxy = MagicMock()
        self.xyxy.cpu.return_value.tolist.return_value = xyxy
        self.conf = MagicMock()
        self.conf.cpu.return_value.tolist.return_value = conf


class _FakeResult:
    def __init__(self, *, boxes=None, probs=None, names=None):
        self.boxes = boxes
        self.probs = probs
        self.names = names or {}


class AdYoloTest(unittest.TestCase):
    def setUp(self):
        ad_yolo.reset_models_for_tests()
        self._env = os.environ.copy()
        os.environ["AD_YOLO_ENABLED"] = "1"
        os.environ["AD_YOLO_DEVICE"] = "cpu"
        os.environ["AD_YOLO_HALF"] = "0"
        os.environ.pop("AD_YOLO_SEGMENTER_PATH", None)
        os.environ.pop("AD_YOLO_CLASSIFIER_PATH", None)

    def tearDown(self):
        ad_yolo.reset_models_for_tests()
        os.environ.clear()
        os.environ.update(self._env)

    def test_disabled_by_default_flag(self):
        os.environ["AD_YOLO_ENABLED"] = "0"
        self.assertFalse(ad_yolo.is_enabled())

    def test_cpu_device_never_forces_half(self):
        self.assertEqual(ad_yolo.detect_device(), "cpu")
        self.assertFalse(ad_yolo.use_half_precision("cpu"))

    def test_clip_box_at_edges(self):
        self.assertEqual(ad_yolo._clip_box(-10, -5, 500, 400, 200, 100), [0, 0, 200, 100])
        self.assertEqual(ad_yolo._clip_box(10, 10, 12, 12, 200, 100), [10, 10, 12, 12])

    def test_detect_advertisements_filters_non_ads(self):
        image = Image.new("RGB", (200, 300), (250, 250, 250))
        draw = ImageDraw.Draw(image)
        draw.rectangle((20, 40, 100, 120), fill=(200, 40, 40))
        draw.rectangle((110, 40, 180, 120), fill=(40, 40, 200))

        segmenter = MagicMock()
        classifier = MagicMock()
        segmenter.predict.return_value = [
            _FakeResult(
                boxes=_FakeBoxes(
                    xyxy=[[20, 40, 100, 120], [110, 40, 180, 120]],
                    conf=[0.9, 0.88],
                )
            )
        ]

        def classify(source=None, **kwargs):
            # First crop red → Advertisement; second → Content
            box = source.getbbox() if hasattr(source, "getbbox") else None
            # Use average color heuristic via crop size position encoded in call order
            if not hasattr(classify, "n"):
                classify.n = 0
            classify.n += 1
            if classify.n == 1:
                return [
                    _FakeResult(
                        probs=_FakeProbs(0, 0.93),
                        names={0: "Advertisement", 1: "Content"},
                    )
                ]
            return [
                _FakeResult(
                    probs=_FakeProbs(1, 0.91),
                    names={0: "Advertisement", 1: "Content"},
                )
            ]

        classifier.predict.side_effect = classify

        with patch.object(ad_yolo, "ensure_models_loaded", return_value=(segmenter, classifier)):
            ads = ad_yolo.detect_advertisements(image, {"width": 200, "height": 300})

        self.assertEqual(len(ads), 1)
        self.assertEqual(ads[0]["candidate_source"], "yolo_ad")
        self.assertIn("yolo_advertisement", ads[0]["visual_signals"])
        self.assertGreaterEqual(ads[0]["bbox"][0], 0)
        self.assertLessEqual(ads[0]["bbox"][2], 200)

    def test_no_advertisements_returns_empty(self):
        image = Image.new("RGB", (100, 100), (255, 255, 255))
        segmenter = MagicMock()
        classifier = MagicMock()
        segmenter.predict.return_value = [
            _FakeResult(boxes=_FakeBoxes(xyxy=[[10, 10, 50, 50]], conf=[0.8]))
        ]
        classifier.predict.return_value = [
            _FakeResult(probs=_FakeProbs(1, 0.99), names={0: "Advertisement", 1: "Content"})
        ]
        with patch.object(ad_yolo, "ensure_models_loaded", return_value=(segmenter, classifier)):
            self.assertEqual(ad_yolo.detect_advertisements(image, {"width": 100, "height": 100}), [])

    def test_model_unavailable_surfaces_error(self):
        with patch.object(
            ad_yolo,
            "ensure_models_loaded",
            side_effect=ad_yolo.AdYoloError("weights missing"),
        ):
            status = ad_yolo.model_status()
        self.assertTrue(status["enabled"])
        self.assertFalse(status["loaded"])
        self.assertIn("weights missing", status["error"])

    def test_yolo_signal_accepted_by_decision_layer(self):
        decision = ad_decision.is_advertisement_candidate(
            "",
            kind="image",
            visual_score=0.9,
            visual_signals=["yolo_advertisement", "yolo_classifier"],
        )
        self.assertTrue(decision["is_advertisement"])

    def test_image_upload_normalizes_to_pdf(self):
        buf = BytesIO()
        Image.new("RGB", (40, 60), (12, 34, 56)).save(buf, format="PNG")
        pdf_bytes, mime = ingest.normalize_upload(buf.getvalue())
        self.assertEqual(mime, "application/pdf")
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))

    def test_corrupt_image_rejected(self):
        with self.assertRaises(ValueError):
            ingest.normalize_upload(b"not-an-image-or-pdf")


if __name__ == "__main__":
    unittest.main()
