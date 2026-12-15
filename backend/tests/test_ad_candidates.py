import unittest
from PIL import Image, ImageDraw

from app import ad_candidates, ad_decision, intelligence


class AdCandidatesTest(unittest.TestCase):
    def test_scan_display_requires_commercial_copy_and_keeps_footer(self):
        from app.extract import _panel_ads
        from app.ad_intelligence import extract_client_name

        image = Image.new("RGB", (600, 800), "white")
        ImageDraw.Draw(image).rectangle((30, 95, 570, 670), fill="#bb3322")
        meta = {"width": 600, "height": 800}
        blocks = [
            dict(bbox=[45, 12, 550, 40], text="Daily publication", kind="text", confidence=.9),
            dict(bbox=[310, 140, 470, 190], text="Furniture", kind="text", confidence=.9),
            dict(bbox=[58, 720, 540, 770], text="Woodcraft\nby Local\nwww.woodcraft.com\n9876543210",
                 kind="text", confidence=.9),
            dict(bbox=[420, 190, 460, 275], text="%", kind="text", confidence=.9),
            dict(bbox=[330, 200, 418, 300], text="25", kind="text", confidence=.9),
            dict(bbox=[310, 310, 500, 360], text="तक की छूट", kind="text", confidence=.9),
        ]
        pg = dict(method="ocr")
        ads = list(_panel_ads(None, {}, pg, image, blocks, meta))
        self.assertEqual(len(ads), 1)
        self.assertNotIn("Daily publication", ads[0]["text"])
        self.assertEqual(extract_client_name(ads[0]["text"])[0], "Woodcraft")
        self.assertGreater(ads[0]["bbox"][3], 760)
        self.assertEqual(list(_panel_ads(None, {}, pg, image, blocks[:2] + blocks[3:], meta)), [])
        blocks[1]["text"] = "A reporter said furniture prices rose 25% after a discount"
        self.assertEqual(list(_panel_ads(None, {}, pg, image, blocks, meta)), [])

    def test_image_heavy_visual_candidate_becomes_ad(self):
        decision = ad_decision.is_advertisement_candidate(
            "",
            kind="image",
            visual_score=0.55,
            visual_signals=["color_panel", "embedded_image"],
        )
        self.assertTrue(decision["is_advertisement"])

    def test_empty_image_without_visual_not_ad(self):
        decision = ad_decision.is_advertisement_candidate("", kind="image", visual_score=0.05)
        self.assertFalse(decision["is_advertisement"])

    def test_medical_promo_with_moderate_visual(self):
        text = "City Care Clinic\nAdvanced dental care for families"
        decision = ad_decision.is_advertisement_candidate(
            text,
            kind="image",
            visual_score=0.52,
            visual_signals=["color_panel"],
        )
        self.assertTrue(decision["is_advertisement"])

    def test_split_large_mixed_column(self):
        block = {
            "id": "b1",
            "kind": "text",
            "bbox": [10, 10, 200, 500],
            "text": "\n".join(
                [
                    "NEW DELHI: Ministers said the bill was discussed.",
                    "According to sources the debate continued.",
                    "Market reports noted Sensex gains.",
                    "Political parties exchanged statements.",
                    "Analysts reported buying interest.",
                    "",
                    "City Care Clinic",
                    "Book now for dental care",
                    "Call 9876543210",
                ]
            ),
        }
        parts = ad_candidates.split_large_text_block(block, {"width": 400, "height": 600})
        self.assertGreaterEqual(len(parts), 2)
        self.assertIn("Clinic", parts[-1]["text"])

    def test_refine_bbox_shrinks_whitespace(self):
        image = Image.new("RGB", (200, 200), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle((40, 40, 120, 100), fill=(220, 40, 40))
        page = {"width": 200, "height": 200}
        refined = ad_candidates.refine_bbox_to_content(image, page, [10, 10, 180, 180])
        self.assertGreater(refined[0], 10)
        self.assertLess(refined[2], 180)

    def test_neighbor_ads_not_duplicate(self):
        regions = [
            {"text": "left ad", "bbox": [0, 400, 150, 520]},
            {"text": "right ad", "bbox": [200, 400, 350, 520]},
        ]
        findings = [
            intelligence.Finding(
                blocks=[0], category="advertisement", headline="a", confidence=0.9
            ),
            intelligence.Finding(
                blocks=[1], category="advertisement", headline="b", confidence=0.9
            ),
        ]
        filtered = ad_decision.filter_duplicate_ad_findings(findings, regions)
        self.assertEqual([f.category for f in filtered], ["advertisement", "advertisement"])

    def test_generate_visual_candidates_finds_color_panel(self):
        image = Image.new("RGB", (300, 400), (250, 250, 250))
        draw = ImageDraw.Draw(image)
        draw.rectangle((160, 260, 280, 380), fill=(230, 60, 120))
        blocks = [
            {
                "id": "img1",
                "kind": "image",
                "bbox": [160, 260, 280, 380],
                "text": "",
            }
        ]
        page = {"width": 300, "height": 400}
        cands = ad_candidates.generate_visual_candidates(image, blocks, page)
        self.assertTrue(any(c["visual_score"] >= 0.28 for c in cands))

    def test_local_classify_promotes_visual_empty_image(self):
        findings, _, model, _ = intelligence.local_classify(
            [
                {
                    "kind": "image",
                    "text": "",
                    "bbox": [100, 300, 250, 450],
                    "visual_score": 0.6,
                    "visual_signals": ["color_panel", "embedded_image"],
                }
            ]
        )
        self.assertEqual(model, "rules-v5")
        self.assertEqual(findings[0].category, "advertisement")

    def test_grid_does_not_bridge_editorial_gutter(self):
        """Left imprint + right portraits must not fuse across white news columns."""
        image = Image.new("RGB", (600, 500), (252, 252, 252))
        draw = ImageDraw.Draw(image)
        # Left bordered imprint-like panel.
        draw.rectangle((20, 320, 150, 470), fill=(235, 235, 235), outline=(20, 20, 20), width=3)
        draw.rectangle((30, 330, 140, 355), fill=(30, 30, 30))
        # Right portrait/color panel.
        draw.rectangle((430, 320, 580, 470), fill=(40, 140, 90))
        draw.rectangle((440, 330, 500, 390), fill=(180, 140, 120))
        draw.rectangle((510, 330, 570, 390), fill=(160, 130, 110))
        page = {"width": 600, "height": 500}
        blocks = []
        cands = ad_candidates.generate_visual_candidates(image, blocks, page)
        grid = [c for c in cands if c.get("candidate_source") == "visual_grid"]
        self.assertTrue(grid)
        # No single candidate should span almost the full bottom width.
        for cand in grid:
            width_frac = (cand["bbox"][2] - cand["bbox"][0]) / 600
            self.assertLess(width_frac, 0.62, msg=cand["bbox"])

    def test_wide_dense_visual_panel_is_rejected_as_merged_editorial_text(self):
        text = "\n".join(
            [
                "Independent headline one and its ordinary news report continues here",
                "The report contains details from officials and local residents",
                "A second headline appears beside the first article on this page",
                "That separate report contains additional statements and background",
            ]
        )
        self.assertTrue(
            ad_candidates._looks_like_editorial_column_fill(
                text, [0, 0, 900, 300], {"width": 1000, "height": 1500}
            )
        )

    def test_stacked_color_panels_stay_separate(self):
        """Hospital-style color ad above RNI imprint → two candidates, not one mega box."""
        image = Image.new("RGB", (400, 600), (250, 250, 250))
        draw = ImageDraw.Draw(image)
        # Upper hospital-like creative.
        draw.rectangle((40, 200, 360, 360), fill=(220, 40, 40))
        draw.rectangle((40, 340, 360, 360), fill=(20, 80, 180))
        # Lower imprint-like gray box with a clear white gutter between.
        draw.rectangle((40, 420, 180, 560), fill=(230, 230, 230), outline=(10, 10, 10), width=2)
        draw.rectangle((50, 430, 170, 455), fill=(20, 20, 20))
        page = {"width": 400, "height": 600}
        blocks = [
            {
                "id": "rni1",
                "kind": "text",
                "bbox": [40, 420, 180, 560],
                "text": (
                    "RNI NO. UPHIN/2021/80497\n"
                    "Printed and published by Mau. Rizwan\n"
                    "Call 9045331234\nbulandaajtak@gmail.com"
                ),
            }
        ]
        cands = ad_candidates.generate_visual_candidates(image, blocks, page)
        # At least two non-overlapping visual regions in the lower/mid page.
        mid = [c for c in cands if c["bbox"][1] >= 150]
        self.assertGreaterEqual(len(mid), 2)
        # Hospital and imprint must not share one fused bbox.
        tops = sorted(mid, key=lambda c: c["bbox"][1])
        upper, lower = tops[0], tops[-1]
        self.assertLess(upper["bbox"][3], lower["bbox"][1] + 40)
        self.assertTrue(any(c.get("candidate_source") == "imprint_box" for c in mid))
        # No candidate should swallow both the red hospital and the imprint.
        for cand in mid:
            height = cand["bbox"][3] - cand["bbox"][1]
            self.assertLess(height, 300, msg=cand)

    def test_imprint_rni_becomes_own_candidate(self):
        image = Image.new("RGB", (400, 500), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle((20, 360, 160, 480), fill=(240, 240, 240), outline=(0, 0, 0), width=2)
        page = {"width": 400, "height": 500}
        blocks = [
            {
                "id": "rni1",
                "kind": "text",
                "bbox": [20, 360, 160, 480],
                "text": (
                    "RNI NO. UPHIN/2021/80497\n"
                    "Printed and published by Mau. Rizwan\n"
                    "Call 9045331234 9058012102\n"
                    "bulandaajtak@gmail.com"
                ),
            }
        ]
        cands = ad_candidates.generate_visual_candidates(image, blocks, page)
        imprint = [c for c in cands if c.get("candidate_source") == "imprint_box"]
        self.assertEqual(len(imprint), 1)
        self.assertLess(imprint[0]["bbox"][2] - imprint[0]["bbox"][0], 200)
        decision = ad_decision.is_advertisement_candidate(
            imprint[0]["text"],
            kind="image",
            visual_score=imprint[0]["visual_score"],
            visual_signals=imprint[0]["visual_signals"],
        )
        self.assertTrue(decision["is_advertisement"])

    def test_hospital_display_ad_still_promotes(self):
        text = (
            "सनशाइन हॉस्पिटल एंड ट्रॉमा सेंटर\n"
            "डॉ. नजमुल हुदा MBBS\n"
            "अपॉइंटमेंट: 7607999385"
        )
        decision = ad_decision.is_advertisement_candidate(
            text,
            kind="image",
            visual_score=0.62,
            visual_signals=["color_panel", "grid_panel"],
        )
        self.assertTrue(decision["is_advertisement"])


if __name__ == "__main__":
    unittest.main()

class LayoutIsolationTest(unittest.TestCase):
    def test_three_columns_and_stacked_panels(self):
        image = Image.new("RGB", (600, 800), "white")
        draw = ImageDraw.Draw(image)
        for rect in [(0,600,144,690),(0,700,144,799),(155,600,444,799),(455,600,599,799)]:
            draw.rectangle(rect, fill="red")
        draw.line((0,600,599,600), fill="black", width=4)
        draw.line((0,799,599,799), fill="black", width=4)
        pieces = ad_candidates.panel_boxes(image, [0,600,600,800])
        self.assertEqual(len(pieces), 4)
        self.assertTrue(all(r-l < 310 for l,t,r,b in pieces))

    def test_exclude_cross_column_text(self):
        blocks = [{"text":"Clinic","bbox":[5,5,95,20]},
                  {"text":"News","bbox":[5,25,160,55]}]
        self.assertEqual(ad_candidates.collect_text_for_box([0,0,100,60], blocks), "Clinic")
