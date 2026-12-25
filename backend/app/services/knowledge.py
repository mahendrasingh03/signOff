"""Documents, text extraction, chunking, semantic search and workspace memory."""

import io
import re
import uuid
import zipfile
from dataclasses import dataclass

import docx
import pypdf
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.engine.llm import embed, embedding_model
from app.errors import invalid
from app.models import Document, DocumentChunk, Memory, StoredFile

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TXT = "text/plain"
MAX_UNZIPPED = 60 * 1024 * 1024
MAX_CHUNKS = 2000
CHUNK_SIZE, OVERLAP = 1000, 150


def detect_type(content: bytes) -> str:
    """Decide the format from the bytes. File names and browser types can lie."""
    if content.startswith(b"%PDF-"):
        return PDF
    if content.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                files = archive.infolist()
        except zipfile.BadZipFile as error:
            raise invalid("The file is damaged") from error
        if sum(f.file_size for f in files) > MAX_UNZIPPED:
            raise invalid("The document is too large once unpacked")
        if any(f.filename == "word/document.xml" for f in files):
            return DOCX
        raise invalid("Only PDF, DOCX and TXT files are supported")
    try:
        if "\x00" not in content.decode("utf-8"):
            return TXT
    except UnicodeDecodeError:
        pass
    raise invalid("Only PDF, DOCX and TXT (UTF-8) files are supported")


def extract_text(content: bytes, content_type: str) -> list[tuple[int | None, str]]:
    """Return (page number, text) pairs. Only PDFs have page numbers."""
    if content_type == PDF:
        reader = pypdf.PdfReader(io.BytesIO(content))
        return [(i, page.extract_text() or "") for i, page in enumerate(reader.pages, start=1)]
    if content_type == DOCX:
        document = docx.Document(io.BytesIO(content))
        parts = [p.text for p in document.paragraphs]
        for table in document.tables:
            parts += [" | ".join(cell.text for cell in row.cells) for row in table.rows]
        return [(None, "\n".join(parts))]
    return [(None, content.decode("utf-8"))]


def split_text(text: str) -> list[str]:
    """Split at sentence ends where possible, overlapping so no idea is cut off at an edge."""
    text = re.sub(r"[ \t]+", " ", text.replace("\x00", "")).strip()
    chunks, start = [], 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        if end < len(text):
            window = text[start + CHUNK_SIZE // 2 : end]
            breaks = [m.end() for m in re.finditer(r"[.!?]\s|\n", window)]
            if breaks:
                end = start + CHUNK_SIZE // 2 + breaks[-1]
        if chunk := text[start:end].strip():
            chunks.append(chunk)
        if end == len(text):
            break
        start = end - OVERLAP
    return chunks


def index_document(db: Session, document: Document, file: StoredFile) -> None:
    pieces = [
        (page, chunk)
        for page, text in extract_text(file.content, file.content_type)
        for chunk in split_text(text)
    ]
    if not pieces:
        raise ValueError("No text was found. Scanned documents need OCR first.")
    if len(pieces) > MAX_CHUNKS:
        raise ValueError("The document is too long to index")
    vectors = embed([chunk for _, chunk in pieces])
    # Makes a redelivered task replace its earlier work instead of doubling it.
    db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
    for position, ((page, chunk), vector) in enumerate(zip(pieces, vectors, strict=True)):
        db.add(
            DocumentChunk(
                workspace_id=document.workspace_id,
                document_id=document.id,
                position=position,
                page=page,
                content=chunk,
                embedding_model=embedding_model(),
                embedding=vector,
            )
        )
    document.chunk_count, document.status, document.error = len(pieces), "READY", None


@dataclass
class Passage:
    document_id: uuid.UUID
    document_name: str
    page: int | None
    content: str
    score: float


def search_documents(
    db: Session, workspace_id: uuid.UUID, query: str, limit: int = 5, min_score: float = 0.05
) -> list[Passage]:
    distance = DocumentChunk.embedding.cosine_distance(embed([query])[0])
    rows = db.execute(
        select(
            DocumentChunk.document_id,
            Document.name,
            DocumentChunk.page,
            DocumentChunk.content,
            distance.label("distance"),
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            DocumentChunk.workspace_id == workspace_id,
            DocumentChunk.embedding_model == embedding_model(),
            Document.status == "READY",
        )
        .order_by(distance)
        .limit(limit)
    ).all()
    passages = [Passage(r[0], r[1], r[2], r[3], 1 - float(r[4])) for r in rows]
    return [p for p in passages if p.score >= min_score]


def remember(
    db: Session,
    workspace_id: uuid.UUID,
    content: str,
    kind: str = "fact",
    execution_id: uuid.UUID | None = None,
) -> Memory:
    memory = Memory(
        workspace_id=workspace_id,
        execution_id=execution_id,
        kind=kind,
        content=content,
        embedding_model=embedding_model(),
        embedding=embed([content])[0],
    )
    db.add(memory)
    db.flush()
    return memory


def recall(
    db: Session, workspace_id: uuid.UUID, query: str, limit: int = 3, min_score: float = 0.15
) -> list[str]:
    distance = Memory.embedding.cosine_distance(embed([query])[0])
    rows = db.execute(
        select(Memory.content, distance.label("distance"))
        .where(Memory.workspace_id == workspace_id, Memory.embedding_model == embedding_model())
        .order_by(distance)
        .limit(limit)
    ).all()
    return [r[0] for r in rows if 1 - float(r[1]) >= min_score]
