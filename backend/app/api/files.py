from __future__ import annotations
from fastapi import APIRouter, File, UploadFile
from fastapi.responses import FileResponse
from app.api.deps import api_error
from app.files.manager import files
from app.schemas import FileOperationRequest, FileWriteRequest

router = APIRouter(prefix="/api/files", tags=["files"])


@router.get("")
def list_files(path: str = ""):
    try:
        return {"files": files.list_dir(path)}
    except Exception as e:
        raise api_error(e)


@router.get("/read")
def read_file(path: str):
    try:
        return files.read(path)
    except Exception as e:
        raise api_error(e)


@router.get("/search")
def search_files(q: str, path: str = ""):
    try:
        return {"files": files.search(q, path)}
    except Exception as e:
        raise api_error(e)


@router.post("/write")
def write_file(req: FileWriteRequest):
    try:
        return files.write(req.path, req.content)
    except Exception as e:
        raise api_error(e)


@router.post("/mkdir")
def mkdir(path: str):
    try:
        return files.create_dir(path)
    except Exception as e:
        raise api_error(e)


@router.post("/upload")
async def upload_file(file: UploadFile = File(...), subdir: str = "uploads"):
    try:
        data = await file.read()
        return files.upload(file.filename or "upload.bin", data, subdir)
    except Exception as e:
        raise api_error(e)


@router.get("/download")
def download_file(path: str):
    try:
        p = files.resolve(path, must_exist=True)
        if not p.is_file():
            raise api_error(ValueError("Not a file"))
        return FileResponse(str(p), filename=p.name)
    except Exception as e:
        raise api_error(e)


@router.post("/rename")
def rename(req: FileOperationRequest):
    try:
        return files.rename(req.source, req.destination)
    except Exception as e:
        raise api_error(e)


@router.post("/copy")
def copy(req: FileOperationRequest):
    try:
        return files.copy(req.source, req.destination)
    except Exception as e:
        raise api_error(e)


@router.post("/move")
def move(req: FileOperationRequest):
    try:
        return files.move(req.source, req.destination)
    except Exception as e:
        raise api_error(e)


@router.delete("")
def delete(path: str):
    try:
        return files.delete(path)
    except Exception as e:
        raise api_error(e)


@router.post("/compress")
def compress(source: str, archive_path: str):
    try:
        return files.compress(source, archive_path)
    except Exception as e:
        raise api_error(e)


@router.post("/extract")
def extract(archive_path: str, dest_dir: str):
    try:
        return files.extract(archive_path, dest_dir)
    except Exception as e:
        raise api_error(e)


@router.post("/generate")
def generate(kind: str, filename: str, content: str, title: str = ""):
    try:
        return files.generate_document(kind, filename, content, title=title)
    except Exception as e:
        raise api_error(e)
