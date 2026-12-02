"""Independent, disposable archives; no request rewrites another download."""
from __future__ import annotations

from pathlib import Path
import json
import tempfile
import zipfile

from fastapi.responses import FileResponse


class DownloadResponse(FileResponse):
    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Also clean up if the client disconnects or sending fails.
            Path(self.path).unlink(missing_ok=True)


def result_archive(folder: Path, names: tuple[str, ...], *, results: list[dict] | None = None) -> DownloadResponse:
    with tempfile.NamedTemporaryFile(prefix="ta-results-", suffix=".zip", delete=False) as stream:
        target = Path(stream.name)
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in names:
                if name == "analysis_results.json" and results is not None:
                    archive.writestr(name, json.dumps(results, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
                    continue
                path = folder / name
                if path.is_file():
                    archive.write(path, name)
        return DownloadResponse(target, filename="analysis_results.zip", media_type="application/zip")
    except BaseException:
        target.unlink(missing_ok=True)
        raise
