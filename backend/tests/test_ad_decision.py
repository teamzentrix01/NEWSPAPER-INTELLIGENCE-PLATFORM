import unittest
from app import ad_decision, intelligence


class PageLayoutTests(unittest.TestCase):
    def test_photo_and_editorial_rejected_even_with_high_model_scores(self):
        finding = intelligence.Finding(blocks=[0], category="advertisement",
                                       headline="Model proposal", confidence=.99)
        page = {"width": 1000, "height": 1500}
        for text in ("", "रामपुर घाट पर उमड़ी भीड़", "संपादक 9988776655",
                     "आजम खान की घर वापसी पर जताई खुशी, दी शुभकामनाएं",
                     "अस्पताल के बाहर पुलिस ने बताया कि हेल्पलाइन 9000012345 है",
                     "Call 9988776655", "RNI No. 12345 Hospital 9988776655",
                     "The police team shared an image on WhatsApp",
                     "Staff reporter: Hospital offer. Apply now. Call 9988776655"):
            for signals in ([], ["color_panel", "page_layout"], ["yolo_advertisement"]):
                region = dict(kind="image", text=text, bbox=[0, 0, 120, 170],
                              visual_score=.99, visual_signals=signals)
                self.assertNotEqual(intelligence.enforce_advertisement_gate(
                    finding, region, page=page).category, "advertisement", (text, signals))

    def test_paid_notice_and_ad_survive_the_final_check(self):
        for text in ("आवश्यक सूचना\nमैंने अपना नाम सीमा से बदलकर रीमा रख लिया है। भविष्य में इसी नाम से जाना जाए।",
                     "City Diagnostic Centre\nMBBS, DMRD\nSenior Consultant Radiologist\n9876543210",
                     "Public Notice\nAuction of immovable property by the secured creditor."):
            region = dict(kind="image", text=text, visual_score=.8, visual_signals=["page_layout"])
            findings, *_ = intelligence.local_classify([region])
            self.assertEqual(intelligence.enforce_advertisement_gate(
                findings[0], region).category, "advertisement", text)

    def test_color_photos_are_not_ads_without_commercial_evidence(self):
        for text in ("", "Senior minister said the hospital will reopen",
                     "रामपुर। उन्होंने कहा कि स्कूल में बैठक हुई।", "RNI No. 12345 Call 9988776655"):
            result = ad_decision.is_advertisement_candidate(
                text, kind="image", visual_score=.92, visual_signals=["page_layout", "color_panel"])
            self.assertFalse(result["is_advertisement"], text)

    def test_embedded_service_and_contact_are_an_ad(self):
        result = ad_decision.is_advertisement_candidate(
            "City Diagnostic Centre\nRadiologist\nCall 9876543210",
            kind="image", visual_score=.8, visual_signals=["page_layout"])
        self.assertTrue(result["is_advertisement"])



class AdDecisionTest(unittest.TestCase):
    def test_wide_dense_region_is_not_persisted_as_one_ad(self):
        from app import intelligence

        text = "\n".join([
            "First headline and ordinary report details from local officials",
            "The article continues with statements from residents and departments",
            "Second headline reports a separate event in the same newspaper page",
            "That story contains another paragraph and additional background details",
        ])
        finding = intelligence.Finding(
            blocks=[0], category="advertisement", headline="merged", confidence=0.9
        )
        result = intelligence.enforce_advertisement_gate(
            finding,
            {"text": text, "bbox": [0, 0, 900, 300], "visual_signals": ["visual_panel"]},
            page={"width": 1000, "height": 1500},
        )
        self.assertEqual(result.category, "regular_news")

    def test_editorial_with_phone_is_not_ad(self):
        text = (
            "NEW DELHI: The minister said the committee would meet tomorrow. "
            "For queries the department can be reached at 9876543210, according to sources."
        )
        decision = ad_decision.is_advertisement_candidate(text)
        self.assertFalse(decision["is_advertisement"])

    def test_headline_with_offer_word_is_not_ad(self):
        text = "Government offer to opposition sparks debate in Parliament"
        decision = ad_decision.is_advertisement_candidate(text)
        self.assertFalse(decision["is_advertisement"])

    def test_market_news_discount_is_not_ad(self):
        text = (
            "Mumbai: Brokers said the discount in futures narrowed as Sensex recovered. "
            "Analysts reported buying in banking stocks."
        )
        decision = ad_decision.is_advertisement_candidate(text)
        self.assertFalse(decision["is_advertisement"])

    def test_recruitment_advertisement(self):
        text = (
            "State Bank of India\n"
            "Recruitment of Specialist Cadre Officers\n"
            "Vacancies available. Apply online at www.sbi.co.in\n"
            "Call 1800112211"
        )
        decision = ad_decision.is_advertisement_candidate(text)
        self.assertTrue(decision["is_advertisement"])

    def test_education_admission_advertisement(self):
        text = (
            "IMT Ghaziabad\n"
            "Admissions Open for MBA Programme\n"
            "Apply now. Visit www.imt.edu or call 01204608000"
        )
        decision = ad_decision.is_advertisement_candidate(text)
        self.assertTrue(decision["is_advertisement"])

    def test_bank_public_notice(self):
        text = (
            "State Bank of India\n"
            "SARFAESI Demand Notice\n"
            "Immovable Property Auction under secured creditor rights.\n"
            "Contact the authorised officer."
        )
        decision = ad_decision.is_advertisement_candidate(text)
        self.assertTrue(decision["is_advertisement"])

    def test_property_auction_advertisement(self):
        text = (
            "Sale Notice\n"
            "Auction of residential flat at Noida. Sq. ft details available.\n"
            "Apply online before the auction date. Call 9988776655"
        )
        decision = ad_decision.is_advertisement_candidate(text)
        self.assertTrue(decision["is_advertisement"])

    def test_display_promotional_advertisement(self):
        text = (
            "HDFC Bank Limited\n"
            "Home Loan Offer\n"
            "Special EMI discount. Book now. Call 9999999999"
        )
        decision = ad_decision.is_advertisement_candidate(text)
        self.assertTrue(decision["is_advertisement"])

    def test_small_classified_advertisement(self):
        text = "Toyota Innova for sale. Excellent condition. Call 9123456789"
        decision = ad_decision.is_advertisement_candidate(text)
        self.assertTrue(decision["is_advertisement"])

    def test_empty_image_region_is_not_ad(self):
        decision = ad_decision.is_advertisement_candidate("", kind="image")
        self.assertFalse(decision["is_advertisement"])

    def test_image_heavy_limited_text_public_notice(self):
        text = "Mumbai Port Authority\nPublic Notice\nTender notice for berth operations"
        decision = ad_decision.is_advertisement_candidate(
            text, bbox=[10, 10, 400, 500], page={"width": 600, "height": 800}
        )
        self.assertTrue(decision["is_advertisement"])

    def test_ocr_line_fragment_without_signals_rejected(self):
        text = "Contact office today"
        decision = ad_decision.is_advertisement_candidate(
            text, bbox=[10, 40, 200, 52], page={"width": 600, "height": 800}
        )
        self.assertFalse(decision["is_advertisement"])

    def test_duplicate_candidate_boxes_downgraded(self):
        regions = [
            {"text": "Buy now special offer Call 9876543210", "bbox": [0, 0, 100, 80]},
            {"text": "Buy now special offer Call 9876543210", "bbox": [2, 2, 98, 78]},
        ]
        findings = [
            intelligence.Finding(
                blocks=[0],
                category="advertisement",
                headline="a",
                confidence=0.9,
            ),
            intelligence.Finding(
                blocks=[1],
                category="advertisement",
                headline="b",
                confidence=0.9,
            ),
        ]
        filtered = ad_decision.filter_duplicate_ad_findings(findings, regions)
        self.assertEqual(filtered[0].category, "advertisement")
        self.assertEqual(filtered[1].category, "regular_news")

    def test_neighboring_ads_remain_separate(self):
        regions = [
            {
                "text": "IMT Ghaziabad Admissions Open Apply now Call 01204608000",
                "bbox": [0, 0, 120, 100],
            },
            {
                "text": "Toyota Innova for sale Call 9123456789",
                "bbox": [200, 0, 320, 90],
            },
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

    def test_local_classify_skips_empty_and_news_phone(self):
        findings, provider, model, _ = intelligence.local_classify(
            [
                {"kind": "image", "text": "", "bbox": [0, 0, 50, 50]},
                {
                    "kind": "text",
                    "text": "The hospital and school held a public meeting. Call 9876543210 said the official.",
                    "bbox": [0, 60, 200, 180],
                },
                {
                    "kind": "text",
                    "text": "विशेष ऑफर — अभी खरीदें",
                    "bbox": [0, 200, 180, 260],
                },
                {
                    "kind": "text",
                    "text": "Book now for a free trial",
                    "bbox": [0, 270, 180, 320],
                },
            ]
        )
        self.assertEqual(provider, "local")
        self.assertEqual(model, "rules-v5")
        self.assertEqual(
            [(f.blocks[0], f.category) for f in findings],
            [
                (0, "regular_news"),
                (1, "regular_news"),
                (2, "advertisement"),
                (3, "advertisement"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
