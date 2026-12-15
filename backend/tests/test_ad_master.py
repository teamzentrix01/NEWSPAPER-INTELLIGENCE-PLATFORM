import unittest

from app import ad_master, ad_decision, ad_intelligence, intelligence, report


class MasterCategoryTests(unittest.TestCase):
    def test_dealership_footer_does_not_replace_a_display_ad_product(self):
        footer = "Dealership enquiry for furniture 9876543210"
        self.assertEqual(ad_master.match(footer).primary, "Business Opportunity")
        copy = "Office furniture\n25% off\n" + footer
        self.assertEqual(ad_master.match(copy).primary, "Furniture & Furnishing")

    def test_keywords_alone_are_not_ads_but_supported_topics_can_be_detected(self):
        for topic in ad_master.TOPICS:
            for aliases in topic["subcategories"].values():
                for word in aliases:
                    self.assertFalse(ad_decision.commercial_evidence(word, visual_score=.95), word)
                for hindi in (True, False):
                    candidates = [a for a in aliases if (ord(a[0]) > 127) == hindi]
                    contact = "\nसंपर्क करें 9876543210" if hindi else "\nCall now 9876543210"
                    self.assertTrue(any(ad_decision.commercial_evidence(a + contact, visual_score=.8)
                                        for a in candidates), (topic["id"], candidates))

    def test_address_landmarks_are_not_clients_and_signatures_can_identify_sponsors(self):
        school = "निकट गाँधी नगर पब्लिक स्कूल, मुरादाबाद"
        self.assertIsNone(ad_intelligence.extract_client_name(school)[0])
        self.assertEqual(ad_intelligence.extract_client_name(
            "सनशाइन हॉस्पिटल\n" + school)[0], "सनशाइन हॉस्पिटल")
        self.assertEqual(ad_intelligence.extract_client_name(
            "नववर्ष की हार्दिक शुभकामनाएं\nनिवेदक: राजेश कुमार, विधायक")[0], "राजेश कुमार")

    def test_all_topics_and_subcategories_are_reachable_in_both_languages(self):
        self.assertEqual([t["id"] for t in ad_master.TOPICS], list(range(1, 144)))
        self.assertEqual(len({t["topic"] for t in ad_master.TOPICS}), 143)
        for topic in ad_master.TOPICS:
            self.assertIn(topic["ad_type"], ad_intelligence.AD_TYPE_LABELS)
            for sub, aliases in topic["subcategories"].items():
                for hindi in (True, False):
                    with self.subTest(topic=topic["topic"], sub=sub, hindi=hindi):
                        results = [ad_master.match(a) for a in aliases if (ord(a[0]) > 127) == hindi]
                        self.assertIn((topic["id"], sub), [(m.topic_id, m.subcategory) for m in results])
            # Validate every type against the extraction contract, including notices.
            intelligence.Finding(blocks=[0], category="advertisement", headline=topic["topic"],
                                 confidence=.9, ad_type=topic["ad_type"])

    def test_keyword_boundaries_and_ocr(self):
        for non_match in ("hospitality", "planetarium", "carpet", "banker", "newsroom"):
            self.assertIsNone(ad_master.match(non_match))
        self.assertEqual(ad_master.match("नामपरिवर्तन").topic_id, 65)
        self.assertEqual(ad_master.match("E–TENDER").topic_id, 90)
        self.assertEqual(ad_master.match("एमबीबीएस\nअल्ट्रासाउंड").subcategory, "Diagnostics & Imaging")

    def test_topics_without_intent_and_news_never_become_saved_ads(self):
        proposal = intelligence.Finding(blocks=[0], category="advertisement",
                                        headline="Candidate", confidence=.99)
        for text in (
            "", "Community Hospital", "नगर निगम", "भाजपा", "शिक्षा और स्वास्थ्य", "Election campaign",
            "City Hospital press meeting. Call 9876543210",
            "The minister visited the hospital and announced free consultation. Call 9876543210",
            "रैली में विधायक ने कहा कि हमें वोट दें। संपर्क करें 9876543210",
            "भाजपा कार्यकर्ताओं ने जन्मदिन पर बधाई दी।", "आजम खान की घर वापसी पर जताई खुशी, दी शुभकामनाएं",
            "जिला अस्पताल में घायल को भर्ती कराया गया। संपर्क 9876543210",
            "संवाददाता ने बताया कि टेंडर की अंतिम तिथि बदल गई।",
            "School admissions open, the principal said at a press conference.",
            "RNI NO. UPHIN/2021/80497\nPrinted and published by Example\nCall 9876543210",
        ):
            with self.subTest(text=text):
                region = dict(kind="image", text=text, bbox=[20, 10, 150, 200],
                              visual_score=.99, visual_signals=["yolo_advertisement", "color_panel"])
                result = intelligence.enforce_advertisement_gate(proposal, region)
                self.assertNotEqual(result.category, "advertisement")

    def test_commercial_and_notice_evidence_across_families(self):
        cases = [
            ("Vision Diagnostic Centre\nMBBS, DMRD\nSenior Consultant Radiologist\n9876543210", 1),
            ("Sunrise Hospital\nBook your appointment 9123456789", 1),
            ("Bright Public School\nAdmissions open. Apply now 9988776655", 3),
            ("NEET Coaching\nRegister now 9876543210", 4),
            ("नगर निगम\nई-निविदा सूचना\nनिविदाएं आमंत्रित हैं। अंतिम तिथि 20/12/2026", 75),
            ("SBI\nE-auction notice\nReserve price Rs. 300000. Last date 21/12/2026", 87),
            ("राज ज्वेलर्स\nसोने के आभूषण पर 20% छूट\nसंपर्क करें 9876543210", 16),
            ("Solar panels\nGet 25% off. Book now", 27),
            ("City Hospital\nStaff required. Send resume to jobs@example.org", 51),
            ("विवाह योग्य वर चाहिए। संपर्क करें 9876543210", 53),
            ("मकान किराये पर उपलब्ध। संपर्क 9876543210", 55),
            ("नाम परिवर्तन\nमैंने अपना नाम राम से बदलकर श्याम रख लिया है।", 65),
            ("सार्वजनिक सूचना\nसर्वसाधारण को सूचित किया जाता है", 83),
            ("भाजपा प्रत्याशी को वोट दें और विजयी बनाएं", 105),
            ("दीपावली की हार्दिक शुभकामनाएं\nनिवेदक राजेश कुमार, विधायक", 106),
            ("भावभीनी श्रद्धांजलि\nशोकाकुल समस्त परिवार", 113),
            ("आप सभी को होली की शुभकामनाएं\nनिवेदक शर्मा परिवार", 121),
            ("भागवत कथा\nदिनांक 12/12/2026\nआयोजक सेवा समिति", 124),
            ("निःशुल्क चिकित्सा शिविर\nदिनांक 12/12/2026\nनगर अस्पताल", 130),
            ("Sponsored content\nA new perspective on local development", 142),
        ]
        for text, key in cases:
            with self.subTest(text=text):
                region = dict(kind="text", text=text, bbox=[0, 0, 200, 120],
                              visual_score=.1, visual_signals=["page_layout"])
                findings, *_ = intelligence.local_classify([region])
                finding = intelligence.enforce_advertisement_gate(findings[0], region)
                self.assertEqual(finding.category, "advertisement", finding.reason)
                self.assertEqual(ad_master.match(text).topic_id, key)
                master = ad_master.BY_ID[key]
                ad = ad_intelligence.enrich_advertisement(text, 200, 120, finding=finding)
                row = report.ad_row(1, {"name": "Test"}, {"number": 1}, ad)
                self.assertEqual(len(row), 15)
                self.assertEqual(row[11], master["primary"])
                self.assertIn(row[12], master["subcategories"])
                self.assertEqual(row[13], ad_intelligence.notice_label(master["ad_type"]))

    def test_cloud_result_uses_local_master_fields(self):
        cloud = intelligence.Finding(blocks=[0], category="advertisement", headline="Sale",
                                     industry="Other", subcategory="Other", ad_type="other", confidence=.95)
        region = dict(text="City Jewellers\nDiamond jewellery. Flat 40% off. Shop now.", kind="text")
        actual = intelligence.enforce_advertisement_gate(cloud, region)
        self.assertEqual((actual.industry, actual.subcategory, actual.ad_type),
                         ("Jewellery", "Gold Silver & Diamonds", "display"))
