import unittest
from io import BytesIO
from datetime import date

from PIL import Image
from openpyxl import Workbook

from app import ad_intelligence, report


class AdIntelligenceTest(unittest.TestCase):
    def test_issue_fields_from_masthead_only_when_missing(self):
        from app.ingest import issue_metadata
        header = "हिन्दी समाचार पत्र\nअंक\n: 40 मुरादाबाद\nशुक्रवार27 नवम्बर2026"
        self.assertEqual(issue_metadata({}, header), {
            "edition": "मुरादाबाद", "publication_date": date(2026, 11, 27)})
        self.assertEqual(issue_metadata({"edition": "Delhi", "publication_date": date.today()}, header), {})
        self.assertEqual(issue_metadata({"name": "Daily 31 Feb 2026"}, ""), {})

    def test_diagnostic_client_not_qualification(self):
        info = ad_intelligence.enrich_advertisement(
            "MBBS, DMRD\nSenior Consultant Radiologist\nVISION DIAGNOSTIC CENTRE", 180, 220)
        self.assertEqual(info["advertiser"], "VISION DIAGNOSTIC CENTRE")
        self.assertEqual(info["primary_category"], "Healthcare")
        self.assertEqual(info["sub_category"], "Diagnostics & Imaging")

    def test_client_and_category_from_bank_notice(self):
        text = (
            "State Bank of India\n"
            "SARFAESI Demand Notice\n"
            "Immovable Property Auction\n"
            "Contact 9876543210"
        )
        client, score = ad_intelligence.extract_client_name(text)
        taxonomy = ad_intelligence.classify_ad_content(text)
        self.assertEqual(client, "State Bank of India")
        self.assertGreaterEqual(score, 0.7)
        self.assertEqual(taxonomy["primary_category"], "Banking & Finance")
        self.assertEqual(taxonomy["ad_type"], "public_notice")

    def test_booking_size_and_dimensions(self):
        self.assertEqual(ad_intelligence.parse_booking_size("Size 10 x 2 Col"), "10 × 2")
        dims = ad_intelligence.physical_dimensions(72, 72)
        self.assertEqual(dims["width_cm"], 2.5)
        self.assertEqual(dims["height_cm"], 2.5)
        self.assertEqual(dims["area_sq_cm"], 6.2)
        self.assertEqual(dims["dimension_source"], "pdf_points_estimate")

    def test_color_classification(self):
        color = Image.new("RGB", (40, 40), (220, 40, 40))
        bw = Image.new("RGB", (40, 40), (180, 180, 180))
        self.assertEqual(ad_intelligence.classify_color(color)[0], "Color")
        self.assertEqual(ad_intelligence.classify_color(bw)[0], "Black and White")

    def test_excel_column_order(self):
        headers = report.AD_HEADERS.split("|")
        self.assertEqual(
            headers,
            [
                "Sr. No.",
                "Publication",
                "Edition",
                "Issue Date",
                "Page",
                "Ad Size (W x H / Sq. cm)",
                "Ad Height",
                "Ad Width",
                "Area (sq. cm)",
                "Client Name",
                "Color or Black and White",
                "Primary Ad Category",
                "Sub Ad Category",
                "Notice / Ad Type",
                "Actual Ad Size",
            ],
        )
        row = report.ad_row(
            1,
            {"name": "Financial Express", "edition": "Delhi", "publication_date": date(2026, 11, 23)},
            {"number": 3},
            {
                "advertiser": "Mumbai Port Authority",
                "width_cm": 16,
                "height_cm": 16,
                "area_sq_cm": 256,
                "ad_size_display": "16 × 16 / 256 sq. cm",
                "primary_category": "Government / PSU",
                "sub_category": "Public Announcement",
                "ad_type": "public_notice",
                "actual_ad_size": "16 × 16",
            },
            color="Black and White",
        )
        self.assertEqual(row[0], 1)
        self.assertEqual(row[1], "Financial Express")
        self.assertEqual(row[3], "23-Nov-2026")
        self.assertEqual(row[9], "Mumbai Port Authority")
        self.assertEqual(row[10], "Black and White")
        self.assertEqual(row[13], "Public Notice")
        wb = Workbook()
        ws = wb.active
        ws.append(headers)
        ws.append(row)
        self.assertEqual(ws.max_column, 15)
        buf = BytesIO()
        wb.save(buf)
        self.assertGreater(buf.tell(), 0)

    def test_offline_classifier_fills_advertiser(self):
        from app import intelligence

        findings, provider, model, raw = intelligence.local_classify(
            [
                {
                    "text": "HDFC Bank\nHome Loan Offer\nSpecial EMI discount. Call now 9999999999",
                    "bbox": [0, 0, 100, 80],
                }
            ]
        )
        self.assertEqual(provider, "local")
        self.assertEqual(findings[0].category, "advertisement")
        self.assertTrue(findings[0].advertiser)
        self.assertEqual(findings[0].industry, "Banking & Finance")


if __name__ == "__main__":
    unittest.main()
