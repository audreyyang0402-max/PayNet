import io
import unittest
from datetime import datetime

from PIL import Image, ImageDraw

from receipt_check import assess, fingerprint, normalize_reference


def _receipt(amount: str, reference: str, software: str | None = None,
             taken: str | None = None, fmt: str = "PNG", quality: int = 90) -> bytes:
    image = Image.new("RGB", (540, 1170), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 50, 540, 190], fill=(0, 90, 170))
    draw.text((40, 400), f"RM {amount}", fill="black")
    draw.text((40, 600), f"Reference {reference}", fill="black")
    exif = Image.Exif()
    if software:
        exif[0x0131] = software
    if taken:
        exif[0x0132] = taken
    buffer = io.BytesIO()
    kwargs = {"exif": exif} if (software or taken) else {}
    if fmt == "JPEG":
        kwargs["quality"] = quality
    image.save(buffer, fmt, **kwargs)
    return buffer.getvalue()


def _earlier(data: bytes, reference: str | None, label="order EX-0001", same_customer=False):
    return {"order_label": label, "sha256": fingerprint(data)["sha256"],
            "reference": normalize_reference(reference), "same_customer": same_customer}


class NormalizeReferenceTests(unittest.TestCase):
    def test_separators_and_case_do_not_hide_reuse(self):
        self.assertEqual(normalize_reference(" m10 2938-4756 "), "M1029384756")
        self.assertEqual(normalize_reference("M1029384756"), normalize_reference("m-1029 384 756"))

    def test_too_short_is_not_a_reference(self):
        self.assertIsNone(normalize_reference("12"))
        self.assertIsNone(normalize_reference(""))
        self.assertIsNone(normalize_reference(None))


class AssessTests(unittest.TestCase):
    def test_clean_receipt_is_low_risk(self):
        result = assess(fingerprint(_receipt("12.50", "M1")), "M1029384756", [])
        self.assertEqual(result["risk"], "low")
        self.assertIsNone(result["matched_order"])

    def test_same_file_for_a_second_order_is_high_risk(self):
        data = _receipt("12.50", "M1")
        result = assess(fingerprint(data), "M9999999999", [_earlier(data, "M1111111111")])
        self.assertEqual(result["risk"], "high")
        self.assertEqual(result["matched_order"], "order EX-0001")
        self.assertIn("exact image", result["reasons"][0])

    def test_reused_reference_is_caught_even_after_recompression(self):
        original = _receipt("12.50", "M1029384756")
        forwarded = _receipt("12.50", "M1029384756", fmt="JPEG", quality=55)  # e.g. sent through WhatsApp
        current = fingerprint(forwarded)
        self.assertNotEqual(current["sha256"], fingerprint(original)["sha256"])
        result = assess(current, normalize_reference("M10293 84756"), [_earlier(original, "M1029384756", same_customer=True)])
        self.assertEqual(result["risk"], "high")
        self.assertIn("by the same customer", result["reasons"][0])

    def test_editing_app_is_flagged(self):
        result = assess(fingerprint(_receipt("12.50", "M1", software="Adobe Photoshop 25.0")), "M1029384756", [])
        self.assertEqual(result["risk"], "medium")
        self.assertTrue(any("editing app" in reason for reason in result["reasons"]))

    def test_old_photo_is_flagged(self):
        result = assess(fingerprint(_receipt("12.50", "M1", taken="2026:11:20 12:00:00")), "M1029384756", [],
                        order_created_local=datetime(2026, 12, 2, 12, 30))
        self.assertEqual(result["risk"], "medium")
        self.assertTrue(any("12 days before" in reason for reason in result["reasons"]))

    def test_payment_history_raises_risk_but_is_capped(self):
        one = assess(fingerprint(_receipt("1", "M")), "M1029384756", [], invalid_payment_rejections=1)
        many = assess(fingerprint(_receipt("1", "M")), "M1029384756", [], invalid_payment_rejections=9)
        self.assertEqual(one["risk"], "low")
        self.assertEqual(many["score"], 50)
        self.assertEqual(many["risk"], "medium")

    def test_missing_reference_is_noted_but_low_risk_alone(self):
        result = assess(fingerprint(_receipt("12.50", "M1")), None, [])
        self.assertEqual(result["risk"], "low")
        self.assertTrue(any("did not enter a reference" in reason for reason in result["reasons"]))

    def test_unreadable_image_bytes_do_not_crash(self):
        result = assess(fingerprint(b"not an image"), "M1029384756", [])
        self.assertEqual(result["risk"], "low")


if __name__ == "__main__":
    unittest.main()
