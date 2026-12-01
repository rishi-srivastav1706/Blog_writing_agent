
from pathlib import Path
from pypdf import PdfReader
from docx import Document


def extract_text(file_path):
    file_path = Path(file_path)
    extension = file_path.suffix.lower()

    if extension == ".pdf":
        reader = PdfReader(str(file_path))
        text = "\n".join(
            page.extract_text() or ""
            for page in reader.pages
        )

    elif extension == ".docx":
        document = Document(str(file_path))
        text = "\n".join(
            paragraph.text
            for paragraph in document.paragraphs
        )

    elif extension == ".txt":
        text = file_path.read_text(encoding="utf-8")

    else:
        raise ValueError(
            f"Unsupported file format: {extension}"
        )

    if not text.strip():
        raise ValueError(
            "No readable text found in the uploaded document."
        )

    return text

import re
import uuid

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "data" / "uploads"


def save_uploaded_file(uploaded_file, thread_id):
    thread_dir = UPLOAD_DIR / thread_id
    thread_dir.mkdir(parents=True, exist_ok=True)

    safe_name = re.sub(
        r"[^a-zA-Z0-9._-]",
        "_",
        uploaded_file.name
    )

    filename = f"{uuid.uuid4().hex[:8]}_{safe_name}"
    file_path = thread_dir / filename

    file_path.write_bytes(uploaded_file.getvalue())

    text = extract_text(file_path)

    return {
        "filename": uploaded_file.name,
        "file_path": str(file_path),
        "text": text
    }


from database import get_thread_uploads


def load_thread_documents(thread_id, max_chars=30000):
    uploads = get_thread_uploads(thread_id)
    documents = []

    for upload in uploads:
        file_path = Path(upload["file_path"])

        if file_path.exists():
            text = extract_text(file_path)

            documents.append(
                f"DOCUMENT: {upload['filename']}\n{text}"
            )

    return "\n\n".join(documents)[:max_chars]