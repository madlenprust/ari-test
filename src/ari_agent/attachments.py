from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Callable, Optional


@dataclass
class AttachmentExtraction:
    text: str
    kind: str

    @property
    def preview(self) -> str:
        compact = " ".join(self.text.strip().split())
        return compact[:180] + ("..." if len(compact) > 180 else "")


class AttachmentExtractor:
    TEXT_EXTENSIONS = {
        ".txt",
        ".md",
        ".markdown",
        ".rst",
        ".json",
        ".jsonl",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".csv",
        ".tsv",
        ".log",
        ".py",
        ".sh",
        ".bash",
        ".zsh",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".html",
        ".css",
        ".xml",
        ".sql",
        ".env",
    }
    IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
    TEXT_MIME_PREFIXES = ("text/",)
    TEXT_MIME_EXACT = {
        "application/json",
        "application/x-yaml",
        "application/yaml",
        "application/xml",
        "application/javascript",
        "application/x-sh",
        "application/sql",
    }
    DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    def __init__(
        self,
        tesseract_cmd: str = "",
        tesseract_lang: str = "",
        subprocess_run: Optional[Callable[..., object]] = None,
    ) -> None:
        self.tesseract_cmd = tesseract_cmd.strip() or os.getenv("ARI_AGENT_TESSERACT_CMD", "tesseract")
        self.tesseract_lang = tesseract_lang.strip() or os.getenv("ARI_AGENT_TESSERACT_LANG", "eng+rus")
        self.subprocess_run = subprocess_run or subprocess.run

    def supported_kind(self, file_name: str, mime_type: str = "", *, is_photo: bool = False) -> Optional[str]:
        if is_photo:
            return "image"
        suffix = Path(file_name or "").suffix.lower()
        normalized_mime = str(mime_type or "").strip().lower()
        if suffix in self.TEXT_EXTENSIONS:
            return "text"
        if any(normalized_mime.startswith(prefix) for prefix in self.TEXT_MIME_PREFIXES) or normalized_mime in self.TEXT_MIME_EXACT:
            return "text"
        if suffix == ".pdf" or normalized_mime == "application/pdf":
            return "pdf"
        if suffix == ".docx" or normalized_mime == self.DOCX_MIME:
            return "docx"
        if suffix in self.IMAGE_EXTENSIONS or normalized_mime.startswith("image/"):
            return "image"
        return None

    def extract(self, file_name: str, mime_type: str, content: bytes, *, is_photo: bool = False) -> AttachmentExtraction:
        kind = self.supported_kind(file_name, mime_type, is_photo=is_photo)
        if kind == "text":
            return AttachmentExtraction(text=self._decode_text_bytes(content), kind="text")
        if kind == "pdf":
            return AttachmentExtraction(text=self._extract_pdf_text(content), kind="pdf")
        if kind == "docx":
            return AttachmentExtraction(text=self._extract_docx_text(content), kind="docx")
        if kind == "image":
            return AttachmentExtraction(text=self._extract_image_text(content, file_name=file_name), kind="image")
        raise ValueError("unsupported attachment type")

    @staticmethod
    def _decode_text_bytes(content: bytes) -> str:
        for encoding in ("utf-8-sig", "utf-16", "cp1251", "latin-1"):
            try:
                text = content.decode(encoding)
            except UnicodeDecodeError:
                continue
            normalized = AttachmentExtractor._normalize_text(text)
            if normalized:
                return normalized
        raise ValueError("unsupported text encoding")

    def _extract_pdf_text(self, content: bytes) -> str:
        try:
            from pypdf import PdfReader
        except Exception as exc:  # noqa: BLE001
            raise ValueError("PDF support is not installed: {0}".format(exc)) from exc
        reader = PdfReader(BytesIO(content))
        pages = [self._normalize_text(page.extract_text() or "") for page in reader.pages]
        text = "\n\n".join(page for page in pages if page).strip()
        if text:
            return text
        if self._ocr_ready(require_pdftoppm=True):
            return self._ocr_pdf_bytes(content)
        raise ValueError("PDF has no extractable text and OCR is not configured")

    def _extract_docx_text(self, content: bytes) -> str:
        try:
            from docx import Document
        except Exception as exc:  # noqa: BLE001
            raise ValueError("DOCX support is not installed: {0}".format(exc)) from exc
        document = Document(BytesIO(content))
        parts = []
        for paragraph in document.paragraphs:
            text = self._normalize_text(paragraph.text)
            if text:
                parts.append(text)
        for table in document.tables:
            for row in table.rows:
                cells = [self._normalize_text(cell.text) for cell in row.cells]
                line = " | ".join(cell for cell in cells if cell)
                if line:
                    parts.append(line)
        text = "\n".join(parts).strip()
        if not text:
            raise ValueError("DOCX is empty")
        return text

    def _extract_image_text(self, content: bytes, *, file_name: str = "image.png") -> str:
        if not self._ocr_ready():
            raise ValueError("image OCR is not configured")
        suffix = Path(file_name or "image.png").suffix or ".png"
        with tempfile.TemporaryDirectory(prefix="ari-image-ocr-") as temp_dir:
            image_path = Path(temp_dir) / ("input{0}".format(suffix))
            image_path.write_bytes(content)
            return self._run_tesseract(image_path)

    def _ocr_pdf_bytes(self, content: bytes) -> str:
        pdftoppm_cmd = shutil.which("pdftoppm")
        if not pdftoppm_cmd:
            raise ValueError("pdftoppm is not available for OCR fallback")
        with tempfile.TemporaryDirectory(prefix="ari-pdf-ocr-") as temp_dir:
            pdf_path = Path(temp_dir) / "input.pdf"
            output_prefix = Path(temp_dir) / "page"
            pdf_path.write_bytes(content)
            result = self.subprocess_run(
                [pdftoppm_cmd, "-png", str(pdf_path), str(output_prefix)],
                capture_output=True,
                text=True,
                check=False,
            )
            if int(getattr(result, "returncode", 1)) != 0:
                stderr = str(getattr(result, "stderr", "") or "").strip()
                raise ValueError("PDF OCR preparation failed: {0}".format(stderr or "pdftoppm error"))
            pages = sorted(Path(temp_dir).glob("page-*.png"))
            if not pages:
                raise ValueError("PDF OCR produced no images")
            blocks = [self._run_tesseract(page) for page in pages]
            text = "\n\n".join(block for block in blocks if block.strip()).strip()
            if not text:
                raise ValueError("OCR found no text in PDF")
            return text

    def _run_tesseract(self, file_path: Path) -> str:
        command = self._resolve_tesseract_command()
        if not command:
            raise ValueError("tesseract is not installed")
        languages = [self.tesseract_lang]
        if self.tesseract_lang != "eng":
            languages.append("eng")
        last_error = "tesseract OCR failed"
        for language in languages:
            result = self.subprocess_run(
                [command, str(file_path), "stdout", "-l", language],
                capture_output=True,
                text=True,
                check=False,
            )
            if int(getattr(result, "returncode", 1)) == 0:
                text = self._normalize_text(str(getattr(result, "stdout", "") or ""))
                if text:
                    return text
                last_error = "OCR found no text"
                continue
            stderr = self._normalize_text(str(getattr(result, "stderr", "") or ""))
            if stderr:
                last_error = stderr
        raise ValueError(last_error)

    def _ocr_ready(self, *, require_pdftoppm: bool = False) -> bool:
        if not self._resolve_tesseract_command():
            return False
        if require_pdftoppm and not shutil.which("pdftoppm"):
            return False
        return True

    def _resolve_tesseract_command(self) -> str:
        if Path(self.tesseract_cmd).exists():
            return self.tesseract_cmd
        return shutil.which(self.tesseract_cmd) or ""

    @staticmethod
    def _normalize_text(text: str) -> str:
        without_nulls = text.replace("\x00", " ")
        compact_spaces = re.sub(r"[ \t]+", " ", without_nulls)
        compact_lines = re.sub(r"\n{3,}", "\n\n", compact_spaces)
        return compact_lines.strip()
