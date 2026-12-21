"""
REDPULSE - Document Processing & AI-Assisted Evaluation Service
Secure upload validation, PDF/image OCR, and AI-assisted document analysis.
Identity and medical documents always require authorized human review.
"""

import json
import os
import re
import uuid
from datetime import datetime
from werkzeug.utils import secure_filename

ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg"}
MAX_FILE_SIZE = 5 * 1024 * 1024
UPLOAD_FOLDER = os.path.join(
    os.path.dirname(os.path.dirname(__file__)),
    "uploads",
    "documents"
)

TESSERACT_PATH = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

os.makedirs(UPLOAD_FOLDER, exist_ok=True)


class DocumentService:

    @staticmethod
    def is_allowed_file(filename):
        return (
            "." in filename
            and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
        )

    @staticmethod
    def validate_file_content(file_stream, filename):
        """Validate actual file signature."""
        header = file_stream.read(1024)
        file_stream.seek(0)

        ext = filename.rsplit(".", 1)[1].lower() if "." in filename else ""

        if ext == "pdf":
            return header.startswith(b"%PDF")
        elif ext in ("jpg", "jpeg"):
            return header.startswith(b"\xff\xd8\xff")
        elif ext == "png":
            return header.startswith(b"\x89PNG\r\n\x1a\n")

        return False

    @classmethod
    def save_document(cls, file, donor_id, document_type, document_category=None):
        """Validate and securely store an uploaded document."""

        if not file or not file.filename:
            raise ValueError("No file provided.")

        if not cls.is_allowed_file(file.filename):
            raise ValueError(
                "File type not allowed. Supported formats: PDF, PNG, JPG, JPEG."
            )

        file.seek(0, os.SEEK_END)
        file_size = file.tell()
        file.seek(0)

        if file_size > MAX_FILE_SIZE:
            raise ValueError("File size exceeds 5 MB limit.")

        if file_size == 0:
            raise ValueError("File is empty.")

        if not cls.validate_file_content(file, file.filename):
            raise ValueError(
                "File content does not match its declared extension."
            )

        orig_filename = secure_filename(file.filename)
        ext = (
            orig_filename.rsplit(".", 1)[1].lower()
            if "." in orig_filename else "bin"
        )

        unique_filename = f"donor_{donor_id}_{uuid.uuid4().hex[:12]}.{ext}"
        save_path = os.path.join(UPLOAD_FOLDER, unique_filename)

        file.save(save_path)

        mime_type = (
            "application/pdf"
            if ext == "pdf"
            else f"image/{ext}"
        )

        return {
            "filename": unique_filename,
            "original_filename": orig_filename,
            "file_path": save_path,
            "file_size": file_size,
            "mime_type": mime_type,
        }

    @staticmethod
    def _configure_ocr():
        """Configure the installed Tesseract executable."""
        import pytesseract

        if os.path.isfile(TESSERACT_PATH):
            pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH

        return pytesseract

    @classmethod
    def _ocr_image(cls, image):
        """Extract English text from a PIL image."""
        try:
            from PIL import ImageOps, ImageFilter

            pytesseract = cls._configure_ocr()

            image = image.convert("RGB")
            image = ImageOps.grayscale(image)
            image = ImageOps.autocontrast(image)
            image = image.filter(ImageFilter.SHARPEN)

            return pytesseract.image_to_string(
                image,
                lang="eng",
                config="--psm 6"
            ).strip()

        except Exception:
            return ""

    @classmethod
    def _extract_scanned_pdf(cls, file_path):
        """Render scanned PDF pages and run OCR."""
        extracted_pages = []

        try:
            try:
                import pymupdf as pdf_module
            except ImportError:
                import fitz as pdf_module

            from PIL import Image

            pdf = pdf_module.open(file_path)

            try:
                for page_number in range(min(len(pdf), 20)):
                    page = pdf.load_page(page_number)

                    matrix = pdf_module.Matrix(250 / 72, 250 / 72)
                    pix = page.get_pixmap(matrix=matrix, alpha=False)

                    image = Image.frombytes(
                        "RGB",
                        (pix.width, pix.height),
                        pix.samples
                    )

                    page_text = cls._ocr_image(image)

                    if page_text:
                        extracted_pages.append(page_text)

            finally:
                pdf.close()

        except Exception as exc:
            print(
                "PDF OCR processing error:",
                type(exc).__name__
            )
            return ""

        return "\\n".join(extracted_pages).strip()

    @classmethod
    def extract_text(cls, file_path):
        """
        Extract text from:
        - Searchable PDFs using pypdf.
        - Scanned PDFs using PyMuPDF + Tesseract.
        - PNG/JPG/JPEG using Tesseract.
        """
        text = ""
        ext = (
            file_path.rsplit(".", 1)[1].lower()
            if "." in file_path else ""
        )

        if ext == "pdf":
            # First try normal PDF text extraction.
            try:
                import pypdf

                reader = pypdf.PdfReader(file_path)
                pages = []

                for page in reader.pages:
                    page_text = page.extract_text() or ""
                    if page_text.strip():
                        pages.append(page_text.strip())

                text = "\n".join(pages).strip()

            except Exception:
                text = ""

            # Scanned PDFs contain images rather than selectable text.
            # OCR them when normal extraction produces little text.
            if len(text) < 40:
                ocr_text = cls._extract_scanned_pdf(file_path)

                if ocr_text:
                    text = (
                        text + "\n" + ocr_text
                        if text else ocr_text
                    ).strip()

        elif ext in ("png", "jpg", "jpeg"):
            try:
                from PIL import Image

                with Image.open(file_path) as image:
                    text = cls._ocr_image(image)

            except Exception:
                text = ""

        # Last-resort extraction for embedded readable ASCII text.
        if not text:
            try:
                with open(file_path, "rb") as f:
                    raw = f.read()

                matches = re.findall(rb"[\x20-\x7E]{4,}", raw)

                text = " ".join(
                    item.decode("ascii", errors="ignore")
                    for item in matches[:50]
                )

            except Exception:
                text = ""

        return text.strip()

    @classmethod
    def analyze_document_with_ai(
        cls,
        text,
        document_type,
        donor_blood_group=None
    ):
        """
        AI-assisted document analysis.

        IMPORTANT:
        AI never approves identity documents or certifies medical fitness.
        Authorized human verification remains mandatory.
        """

        flags = []
        extracted = {}
        confidence = 0.85

        upper_text = text.upper() if text else ""

        # Optional Gemini integration.
        gemini_api_key = os.environ.get("GEMINI_API_KEY")

        if gemini_api_key and text:
            try:
                from google import genai

                client = genai.Client(api_key=gemini_api_key)

                prompt = (
                    "Analyze this document for a blood donation system. "
                    "Return JSON with keys: document_category, detected_name, "
                    "blood_group, document_id_masked, confidence, flags. "
                    "Never return complete private identity numbers. "
                    "Do not approve documents or certify medical fitness. "
                    "Uncertain findings must be sent for human review.\n\n"
                    f"Document text:\n{text[:2000]}"
                )

                response = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=prompt
                )

                if response and response.text:
                    cleaned = (
                        response.text.strip()
                        .removeprefix("```json")
                        .removesuffix("```")
                        .strip()
                    )

                    parsed = json.loads(cleaned)

                    parsed_confidence = float(
                        parsed.get("confidence", 0.8)
                    )

                    parsed_confidence = max(
                        0.0,
                        min(1.0, parsed_confidence)
                    )

                    # Gemini can never approve a document.
                    return {
                        "review_status": (
                            "needs_human_review"
                            if document_type == "medical"
                            else "pending_review"
                        ),
                        "extracted_data": json.dumps(parsed),
                        "ai_flags": json.dumps(
                            parsed.get("flags", [])
                        ),
                        "ai_confidence": parsed_confidence,
                    }

            except Exception:
                # Continue with the local evaluator.
                pass

        if not gemini_api_key:
            extracted["ai_service_status"] = (
                "Local rule-based evaluator active"
            )
        else:
            extracted["ai_service_status"] = (
                "External AI unavailable or local fallback active"
            )

        # OCR status.
        if not text:
            flags.append(
                "OCR could not reliably extract document text. "
                "Authorized reviewer must inspect the original upload."
            )
            extracted["ocr_status"] = "Text extraction unavailable"
            confidence = min(confidence, 0.4)
        else:
            extracted["ocr_status"] = "Text extracted"

        # Blood group detection.
        bg_pattern = (
            r"\b(AB\+|AB\-|A\+|A\-|B\+|B\-|O\+|O\-)\b"
        )

        found_bgs = re.findall(bg_pattern, upper_text)
        detected_bg = found_bgs[0] if found_bgs else None

        if detected_bg:
            extracted["detected_blood_group"] = detected_bg

            if (
                donor_blood_group
                and detected_bg != donor_blood_group.upper()
            ):
                flags.append(
                    "Blood group mismatch detected. "
                    "Human verification is required."
                )
                confidence = min(confidence, 0.6)

        elif document_type == "medical":
            flags.append(
                "Blood group or Rh factor was not clearly detected "
                "in the medical report."
            )

        # Identity document analysis.
        if document_type == "identity":

            category = "government_id"

            if (
                "AADHAAR" in upper_text
                or "UNIQUE IDENTIFICATION" in upper_text
                or re.search(r"\b\d{4}\s\d{4}\s\d{4}\b", text)
            ):
                category = "aadhaar"

                id_match = re.search(
                    r"\b\d{4}\s\d{4}\s(\d{4})\b",
                    text
                )

                if id_match:
                    extracted["id_masked"] = (
                        f"XXXX-XXXX-{id_match.group(1)}"
                    )

            elif (
                "DRIVING" in upper_text
                or "LICENCE" in upper_text
                or "LICENSE" in upper_text
            ):
                category = "driving_license"

            elif (
                "PASSPORT" in upper_text
                or "REPUBLIC OF INDIA" in upper_text
            ):
                category = "passport"

            elif (
                "ELECTION" in upper_text
                or "VOTER" in upper_text
            ):
                category = "voter_id"

            extracted["category"] = category

            if text and category == "government_id":
                flags.append(
                    "Document category could not be confidently "
                    "identified from extracted text. Human review required."
                )
                confidence = min(confidence, 0.7)

            # Best-effort name extraction.
            name_match = re.search(
                r"\bNAME\s*[:\-]?\s*([A-Z][A-Z\s]{2,40})",
                upper_text
            )

            if name_match:
                extracted["detected_name"] = (
                    name_match.group(1).strip()
                )

            # DOB is optional across identity-document formats.
            # Missing DOB alone must not be treated as evidence of invalidity.
            dob_patterns = [
                r"\bDOB\s*[:\-]?\s*"
                r"([0-9]{1,2}[\/\-\.][0-9]{1,2}[\/\-\.][0-9]{2,4})",
                r"\bDATE OF BIRTH\s*[:\-]?\s*"
                r"([0-9]{1,2}[\/\-\.][0-9]{1,2}[\/\-\.][0-9]{2,4})",
                r"\bYEAR OF BIRTH\s*[:\-]?\s*(19\d{2}|20\d{2})",
            ]

            for pattern in dob_patterns:
                dob_match = re.search(pattern, upper_text)

                if dob_match:
                    extracted["dob"] = dob_match.group(1)
                    break

            # An identity document is never automatically approved.
            review_status = (
                "needs_human_review"
                if flags
                else "pending_review"
            )

        else:
            extracted["category"] = "medical_report"

            flags.append(
                "Medical documents always require verification "
                "by qualified medical personnel."
            )

            if any(
                keyword in upper_text
                for keyword in ["HEMOGLOBIN", "CBC"]
            ):
                extracted["test_type"] = "complete_blood_count"

            elif any(
                keyword in upper_text
                for keyword in ["HIV", "HBSAG", "HCV", "VDRL"]
            ):
                extracted["test_type"] = (
                    "infectious_disease_screening"
                )

            else:
                extracted["test_type"] = "general_medical_report"

            review_status = "needs_human_review"

        disclaimer = (
            "AI-assisted extraction is advisory decision support only. "
            "It does not constitute a medical diagnosis, clinical fitness "
            "assessment, or final donor eligibility certification. "
            "Authorized medical personnel must perform human verification and approval."
        )

        extracted["medical_disclaimer"] = disclaimer

        return {
            "review_status": review_status,
            "extracted_data": json.dumps(extracted),
            "ai_flags": json.dumps(flags),
            "ai_confidence": round(confidence, 2),
            "medical_disclaimer": disclaimer,
        }
