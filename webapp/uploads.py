"""Bound multipart uploads while receiving them, before writing oversized files."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import HTTPException, Request
from starlette.formparsers import MultiPartException, MultiPartParser


class UploadTooLarge(MultiPartException):
    pass


class LimitedMultipartParser(MultiPartParser):
    def __init__(self, *args, max_file_bytes: int, max_total_bytes: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes
        self.total_file_bytes = 0
        self.part_bytes = 0
        self.header_bytes = 0

    def on_part_begin(self) -> None:
        super().on_part_begin()
        self.part_bytes = 0
        self.header_bytes = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._current_part.file is not None:
            size = end - start
            self.part_bytes += size
            self.total_file_bytes += size
            # Count every attachment, including ones the importer will ignore.
            limit = min(self.max_file_bytes, 64 * 1024) if self._current_part.field_name == "config" else self.max_file_bytes
            if self.part_bytes > limit or self.total_file_bytes > self.max_total_bytes:
                raise UploadTooLarge("上传超过大小限制：单文件 256 MB，合计 2 GB；配置文件 64 KB")
        super().on_part_data(data, start, end)

    def _count_header(self, size: int) -> None:
        self.header_bytes += size
        if self.header_bytes > 16 * 1024:
            raise UploadTooLarge("上传文件的头信息过长")

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._count_header(end - start)
        super().on_header_field(data, start, end)

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._count_header(end - start)
        super().on_header_value(data, start, end)


@asynccontextmanager
async def upload_form(request: Request, *, max_file_bytes: int, max_total_bytes: int,
                      max_metadata_bytes: int):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        raise HTTPException(400, "请使用文件夹上传表单")
    # Allow bounded form/header overhead in addition to the actual file budget.
    max_request_bytes = max_total_bytes + 8 * max_metadata_bytes + 64 * 1024**2

    async def bounded_stream():
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > max_request_bytes:
                raise UploadTooLarge("上传请求超过大小限制")
            yield chunk

    parser = LimitedMultipartParser(
        request.headers, bounded_stream(), max_files=20001, max_fields=8,
        max_part_size=max_metadata_bytes, max_file_bytes=max_file_bytes,
        max_total_bytes=max_total_bytes,
    )
    form = None
    try:
        form = await parser.parse()
        yield form
    except UploadTooLarge as exc:
        raise HTTPException(413, exc.message) from None
    except MultiPartException as exc:
        raise HTTPException(400, exc.message) from None
    finally:
        if form is not None:
            await form.close()
