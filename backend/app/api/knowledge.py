import re
import uuid
from typing import Any

from fastapi import APIRouter, UploadFile
from pydantic import Field
from sqlalchemy import select

from app.api.auth import Body
from app.api.deps import Db, Member, Paging, Viewer, enforce_rate, owned, paginate
from app.config import get_settings
from app.errors import AppError, invalid
from app.models import Document, Memory, StoredFile
from app.services import knowledge, queue
from app.services.events import audit

router = APIRouter(prefix="/workspaces/{workspace_id}/knowledge", tags=["knowledge"])


class QueryBody(Body):
    query: str = Field(min_length=2, max_length=300)


class MemoryBody(Body):
    content: str = Field(min_length=3, max_length=1000)


def document_dict(d: Document) -> dict[str, Any]:
    return {
        "id": d.id, "name": d.name, "status": d.status, "error": d.error,
        "chunk_count": d.chunk_count, "created_at": d.created_at,
    }  # fmt: skip


def memory_dict(m: Memory) -> dict[str, Any]:
    return {"id": m.id, "kind": m.kind, "content": m.content, "created_at": m.created_at}


@router.post("/upload", status_code=202)
def upload_document(file: UploadFile, access: Member, db: Db) -> dict[str, Any]:
    enforce_rate(f"upload:{access.workspace_id}", 30)
    limit = get_settings().max_upload_mb * 1024 * 1024
    content = file.file.read(limit + 1)
    if len(content) > limit:
        raise AppError(413, "too_large", f"Files can be at most {limit // 1024 // 1024} MB")
    if not content.strip():
        raise invalid("The file is empty")
    content_type = knowledge.detect_type(content)
    name = re.sub(r"[\x00-\x1f/\\]", "_", file.filename or "document")[-200:]
    stored = StoredFile(
        workspace_id=access.workspace_id, name=name, content_type=content_type,
        size=len(content), content=content,
    )  # fmt: skip
    db.add(stored)
    db.flush()
    document = Document(
        workspace_id=access.workspace_id, file_id=stored.id, name=name, status="PROCESSING"
    )
    db.add(document)
    audit(db, access.workspace_id, access.user.id, "document.uploaded", name)
    db.commit()
    queue.index_document(document.id)
    return document_dict(document)


@router.get("/documents")
def list_documents(access: Viewer, paging: Paging, db: Db) -> dict[str, Any]:
    query = (
        select(Document)
        .where(Document.workspace_id == access.workspace_id)
        .order_by(Document.created_at.desc())
    )
    return paginate(db, query, paging, document_dict)


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: uuid.UUID, access: Member, db: Db) -> None:
    document = owned(db, Document, document_id, access)
    file = owned(db, StoredFile, document.file_id, access)
    audit(db, access.workspace_id, access.user.id, "document.deleted", document.name)
    db.delete(file)  # the document and its chunks go with it (ON DELETE CASCADE)
    db.commit()


@router.post("/search")
def search_knowledge(body: QueryBody, access: Viewer, db: Db) -> list[dict[str, Any]]:
    return [
        {"document_name": p.document_name, "page": p.page, "content": p.content,
         "score": round(p.score, 3)}
        for p in knowledge.search_documents(db, access.workspace_id, body.query)
    ]  # fmt: skip


@router.get("/memories")
def list_memories(access: Viewer, paging: Paging, db: Db) -> dict[str, Any]:
    query = (
        select(Memory)
        .where(Memory.workspace_id == access.workspace_id)
        .order_by(Memory.created_at.desc())
    )
    return paginate(db, query, paging, memory_dict)


@router.post("/memories", status_code=201)
def add_memory(body: MemoryBody, access: Member, db: Db) -> dict[str, Any]:
    memory = knowledge.remember(db, access.workspace_id, body.content)
    db.commit()
    return memory_dict(memory)


@router.delete("/memories/{memory_id}", status_code=204)
def delete_memory(memory_id: uuid.UUID, access: Member, db: Db) -> None:
    db.delete(owned(db, Memory, memory_id, access))
    db.commit()
