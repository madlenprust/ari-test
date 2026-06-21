from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ari_agent.attachments import AttachmentExtractor


class AttachmentExtractorTest(unittest.TestCase):
    def test_supported_kind_detects_text_pdf_docx_and_images(self) -> None:
        extractor = AttachmentExtractor()

        self.assertEqual(extractor.supported_kind("note.md", "text/markdown"), "text")
        self.assertEqual(extractor.supported_kind("report.pdf", "application/pdf"), "pdf")
        self.assertEqual(
            extractor.supported_kind(
                "guide.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
            "docx",
        )
        self.assertEqual(extractor.supported_kind("screen.png", "image/png"), "image")
        self.assertEqual(extractor.supported_kind("telegram-photo.jpg", "", is_photo=True), "image")

    def test_extract_decodes_text_bytes(self) -> None:
        extractor = AttachmentExtractor()

        result = extractor.extract("note.txt", "text/plain", "Привет\nмир".encode("utf-8"))

        self.assertEqual(result.kind, "text")
        self.assertIn("Привет", result.text)

    def test_extract_image_requires_ocr_runtime(self) -> None:
        extractor = AttachmentExtractor(tesseract_cmd="definitely-missing-tesseract")

        with self.assertRaisesRegex(ValueError, "image OCR is not configured"):
            extractor.extract("screen.png", "image/png", b"fake-image")


if __name__ == "__main__":
    unittest.main()
