import unittest

from app.article_segmenter import split_block, validate_no_transitive_merge


class ArticleSegmenterTest(unittest.TestCase):
    def test_three_independent_articles_in_one_oversized_region_split(self):
        text = "\n".join([
            "First major headline announces a new city administration plan",
            "Officials said implementation work will begin shortly across the district",
            "Residents welcomed the decision and submitted several recommendations",
            "Representatives from every department attended the meeting",
            "",
            "Second independent headline reports a new market committee arrangement",
            "Traders said the arrangement will make services easier for customers",
            "The committee asked every shopkeeper to follow the new rules",
            "Officials also shared details of the inspection schedule",
            "",
            "Third important headline announces an order for local schools",
            "The education department sent instructions to all principals",
            "The new timetable will be implemented from next week",
            "Teachers will notify parents about the changes",
        ])
        parts = split_block(
            {"id": "source-1", "kind": "text", "bbox": [0, 0, 600, 900], "text": text},
            {"width": 600, "height": 1000},
        )
        self.assertEqual(len(parts), 3)
        self.assertTrue(all(p["split_from"] == "source-1" for p in parts))
        self.assertIn("Second independent headline", parts[1]["text"])
        self.assertIn("Third important headline", parts[2]["text"])

    def test_compact_article_is_not_over_split(self):
        block = {
            "id": "short",
            "kind": "text",
            "bbox": [0, 0, 300, 200],
            "text": "Headline\nThis is a short article with only a few lines.\nMore information follows below.",
        }
        self.assertEqual(split_block(block, {"width": 600, "height": 1000}), [block])

    def test_diagnostic_flags_multiple_headline_candidates(self):
        regions = [{"text": (
            "First detailed headline gives enough information\n"
            "A long news description with officials and complete details\n"
            "Second detailed headline is an independent report"
        )}]
        diagnostics = validate_no_transitive_merge(regions)
        self.assertEqual(diagnostics[0]["reason"], "multiple_headline_candidates")


if __name__ == "__main__":
    unittest.main()
