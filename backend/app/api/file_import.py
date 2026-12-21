"""PostgreSQL single-file upload and original download routes."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import ValidationError
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.responses import FileResponse

from app.dto import FileImportFields, NoteDetail
from app.errors import ProcessingError
from app.services.file_import import FileImportService
from app.services.notes import NoteError

router = APIRouter(prefix="/api/v1", tags=["files"])


def file_service(request: Request):
    service = request.app.state.files
    if service is None:
        raise NoteError("database_unavailable", "База данных не настроена.")
    return service


Service = Annotated[FileImportService, Depends(file_service)]


async def single_upload(request: Request):
    form = await request.form()
    uploads = [value for _, value in form.multi_items() if isinstance(value, StarletteUploadFile)]
    if len(uploads) != 1 or len(form.getlist("file")) != 1:
        raise ProcessingError("invalid_upload", "Загрузите ровно один файл в поле file.")


@router.post(
    "/notes/import",
    status_code=202,
    response_model=NoteDetail,
    dependencies=[Depends(single_upload)],
)
def import_note(
    service: Service,
    file: Annotated[UploadFile, File()],
    source_type: Annotated[Literal["text_file", "audio", "pdf", "image"], Form()],
    title: Annotated[str | None, Form(max_length=200, min_length=1)] = None,
):
    # FileImportFields also rejects whitespace-only titles.
    try:
        fields = FileImportFields(source_type=source_type, title=title)
    except ValidationError:
        raise ProcessingError("invalid_title", "Некорректный заголовок.") from None
    return service.import_file(file.file, file.filename, fields)


def inline_mime(path, source_type):
    with path.open("rb") as file:
        head = file.read(12)
    if source_type == "image":
        if head.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if head.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        return None
    if source_type != "audio":
        return None
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "audio/wav"
    if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "audio/mpeg"
    return None


@router.get("/attachments/{attachment_id}/download")
def download(attachment_id: UUID, service: Service, inline: bool = False):
    path, record = service.download_path(attachment_id)
    headers = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'"}
    mime = record["mime_type"]
    if inline:
        detected = inline_mime(path, record["source_type"])
        if detected is not None:
            # Only sniffed audio and images are shown inline; FileResponse serves Range requests.
            return FileResponse(
                path,
                filename=record["original_name"],
                media_type=detected,
                content_disposition_type="inline",
                headers=headers,
            )
    return FileResponse(path, filename=record["original_name"], media_type=mime, headers=headers)
