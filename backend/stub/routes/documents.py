"""Upload, listagem, detalhe, arquivo e exclusão de documentos (seção 7.4).

O PDF fica em memória, não em `/data/pdfs`. A versão de verdade é a #67.
"""

import logging
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile

from stub.deps import current_user, get_state, paging
from stub.errors import api_error, validation_error
from stub.pdf import count_pdf_pages, has_pdf_signature, is_encrypted_pdf
from stub.schemas import DocumentDetail, DocumentEnvelope, DocumentPage, ErrorOut
from stub.state import (
    CHARS_PER_PAGE,
    UPLOAD_MAX_BYTES,
    USER_QUOTA_BYTES,
    StoredDocument,
    StoredUser,
    StubState,
)
from stub.validation import sanitize_file_name

logger = logging.getLogger(__name__)

CHUNK = 1024 * 1024

router = APIRouter(prefix="/api/documents", tags=["documentos"])

ERROS_DOCUMENTO = {
    401: {"model": ErrorOut, "description": "unauthenticated"},
    404: {"model": ErrorOut, "description": "document_not_found"},
}


async def read_upload(upload: UploadFile) -> bytes:
    """Lê em blocos e para um byte depois do limite, para um arquivo grande
    demais não ocupar memória à toa."""
    partes: list[bytes] = []
    total = 0
    while True:
        bloco = await upload.read(CHUNK)
        if not bloco:
            break
        partes.append(bloco)
        total += len(bloco)
        if total > UPLOAD_MAX_BYTES:
            raise api_error(413, "file_too_large")
    return b"".join(partes)


@router.post(
    "",
    status_code=201,
    response_model=DocumentEnvelope,
    summary="Enviar um PDF",
    responses={
        401: {"model": ErrorOut, "description": "unauthenticated"},
        409: {"model": ErrorOut, "description": "quota_exceeded"},
        413: {"model": ErrorOut, "description": "file_too_large"},
        415: {"model": ErrorOut, "description": "unsupported_file"},
        422: {"model": ErrorOut, "description": "pdf_encrypted ou invalid_request"},
    },
)
async def upload_document(
    file: UploadFile | None = File(None),
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> dict:
    if file is None:
        raise validation_error({"file": "Escolha um arquivo PDF."})
    data = await read_upload(file)
    if state.storage_used(user.id) + len(data) > USER_QUOTA_BYTES:
        raise api_error(409, "quota_exceeded")

    name = sanitize_file_name(file.filename or "")
    if not name.lower().endswith(".pdf") or not has_pdf_signature(data):
        logger.info("document_rejected user=%s code=unsupported_file", user.username)
        raise api_error(415, "unsupported_file")
    if is_encrypted_pdf(data):
        logger.info("document_rejected user=%s code=pdf_encrypted", user.username)
        raise api_error(422, "pdf_encrypted")

    page_count = count_pdf_pages(data)
    # No stub, "scan" no nome é o que marca um PDF sem texto extraível.
    has_text = "scan" not in name.lower()
    document = StoredDocument(
        id=str(uuid4()),
        user_id=user.id,
        name=name,
        data=data,
        page_count=page_count,
        text_chars=page_count * CHARS_PER_PAGE if has_text else 0,
        has_text=has_text,
        created_at=state.now(),
    )
    state.documents[document.id] = document
    logger.info("document_uploaded user=%s pages=%d", user.username, page_count)
    return {"document": state.document_json(document)}


@router.get(
    "",
    response_model=DocumentPage,
    summary="Listar documentos",
    responses={
        401: {"model": ErrorOut, "description": "unauthenticated"},
        422: {"model": ErrorOut, "description": "invalid_request"},
    },
)
async def list_documents(
    q: str = Query("", description="Filtra pelo nome do arquivo."),
    limite_offset: tuple[int, int] = Depends(paging),
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> dict:
    limit, offset = limite_offset
    busca = q.strip().lower()
    encontrados = [
        document
        for document in state.user_documents(user.id)
        if not busca or busca in document.name.lower()
    ]
    pagina = encontrados[offset : offset + limit]
    return {
        "items": [state.document_json(d) for d in pagina],
        "total": len(encontrados),
    }


@router.get(
    "/{document_id}",
    response_model=DocumentDetail,
    summary="Documento e os resumos que o usam",
    responses=ERROS_DOCUMENTO,
)
async def get_document(
    document_id: str,
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> dict:
    document = state.owned_document(user, document_id)
    relacionados = state.newest_first(state.summaries_using(document.id))
    return {
        "document": state.document_json(document),
        "summaries": [state.summary_json(s, False) for s in relacionados],
    }


@router.get(
    "/{document_id}/file",
    summary="Abrir ou baixar o PDF",
    response_class=Response,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "O PDF enviado."},
        **ERROS_DOCUMENTO,
    },
)
async def get_document_file(
    document_id: str,
    download: str = Query("", description="`1` baixa em vez de abrir."),
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> Response:
    document = state.owned_document(user, document_id)
    disposicao = "attachment" if download == "1" else "inline"
    return Response(
        content=document.data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"{disposicao}; filename*=UTF-8''{quote(document.name)}"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete(
    "/{document_id}",
    status_code=204,
    summary="Excluir o documento",
    responses={
        **ERROS_DOCUMENTO,
        409: {"model": ErrorOut, "description": "document_in_use"},
    },
)
async def delete_document(
    document_id: str,
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> Response:
    document = state.owned_document(user, document_id)
    if any(state.is_active(s) for s in state.summaries_using(document.id)):
        raise api_error(409, "document_in_use")
    del state.documents[document.id]
    # Os resumos continuam, mas perdem o link para o documento excluído.
    for summary in state.summaries.values():
        for source in summary.sources:
            if source.document_id == document.id:
                source.document_id = None
    return Response(status_code=204)
