import os
import io
import re
import time
import random
import string
import zipfile
import mimetypes
import urllib.parse
from fastapi import FastAPI, UploadFile, Form, File, HTTPException, Request, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse, PlainTextResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from mangum import Mangum
from typing import List, Optional

from storage import get_storage_backend
from storage.vercel_blob import VercelBlobStorage

app = FastAPI(title="SecureTransfer")
storage = get_storage_backend()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 24 hours in milliseconds
EXPIRATION_MS = 24 * 60 * 60 * 1000
CUSTOM_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,23}$")
INLINE_PREVIEW_MIMES = {
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "image/avif",
    "image/bmp",
    "application/pdf",
}

def generate_code() -> str:
    chars = string.ascii_lowercase + string.digits
    return "".join(random.choices(chars, k=3))

def is_code_active(code: str) -> bool:
    meta = storage.get_transfer(code)
    if not meta:
        return False
    return not cleanup_if_expired(code, meta)

def generate_unique_code() -> str:
    for _ in range(15):
        candidate = generate_code()
        if not is_code_active(candidate):
            return candidate
    return generate_code()

def guess_mime_type(filename: Optional[str]) -> str:
    if not filename:
        return "application/octet-stream"
    mime, _ = mimetypes.guess_type(filename)
    return mime or "application/octet-stream"

def describe_file_type(filename: Optional[str], mime_type: str, file_count: int = 1) -> str:
    if file_count > 1 or (filename and filename.lower().endswith(".zip")):
        return f"ZIP Archive ({file_count} files)" if file_count > 1 else "ZIP Archive"
    ext = os.path.splitext(filename or "")[1].lstrip(".").upper()
    if mime_type == "application/pdf":
        return "PDF Document"
    if mime_type.startswith("image/"):
        return f"{ext or 'Image'} Image"
    if mime_type.startswith("video/"):
        return f"{ext or 'Video'} Video"
    if mime_type.startswith("audio/"):
        return f"{ext or 'Audio'} Audio"
    if mime_type.startswith("text/"):
        return f"{ext or 'Text'} File"
    return f"{ext} File" if ext else "Binary File"

def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.2f} KB"
    else:
        return f"{size_bytes / (1024 * 1024):.2f} MB"

def cleanup_if_expired(code: str, meta: dict) -> bool:
    """Returns True if the transfer has expired (and was deleted), False otherwise."""
    expires_at = meta.get("expiresAt", 0)
    if time.time() * 1000 > expires_at:
        storage.delete_transfer(code)
        return True
    return False

# ── Debug / Health Check endpoint ────────────────────────────────────────────
@app.get("/api/debug")
async def debug_info():
    """
    Diagnostic endpoint — visit /api/debug on Vercel to check your setup.
    Shows storage backend, env vars, and does a live blob test.
    """
    backend_type = os.environ.get("STORAGE_BACKEND", "local (default)")
    has_token    = bool(os.environ.get("BLOB_READ_WRITE_TOKEN"))
    raw_token    = os.environ.get("BLOB_READ_WRITE_TOKEN", "")
    token_prefix = raw_token[:20] + "..." if has_token else "NOT SET"

    result = {
        "storage_backend": backend_type,
        "blob_token_set": has_token,
        "blob_token_preview": token_prefix,
        "blob_token_length": len(raw_token),
        "blob_write_test": None,
        "blob_read_test": None,
        "blob_list_test": None,
        "error": None,
    }

    # Only run blob test if backend is vercel_blob
    if backend_type == "vercel_blob" and has_token and isinstance(storage, VercelBlobStorage):
        test_code = "__debug_test__"
        test_data = b'{"ok": true}'
        try:
            # Test PUT
            put_resp = storage._put(f"st/{test_code}/meta.json", test_data, "application/json")
            if put_resp and put_resp.get("url"):
                result["blob_write_test"] = "OK"
            else:
                result["blob_write_test"] = f"FAILED"
                result["error"] = storage.last_put_error or "Unknown PUT error"

            # Test LIST
            if put_resp and put_resp.get("url"):
                blobs = storage._list(f"st/{test_code}/")
                result["blob_list_test"] = f"OK — found {len(blobs)} blob(s)"

                # Test READ (fetch the URL directly)
                raw = storage._fetch(put_resp["url"])
                result["blob_read_test"] = "OK" if raw == test_data else f"FAILED: got {raw}"

                # Cleanup test blob
                storage._delete_urls([put_resp["url"]])

        except Exception as e:
            result["error"] = str(e)
    elif backend_type != "vercel_blob":
        result["blob_write_test"] = "SKIPPED (not using vercel_blob backend)"
        result["blob_read_test"]  = "SKIPPED"
        result["blob_list_test"]  = "SKIPPED"
        result["error"] = (
            "⚠️ STORAGE_BACKEND is not set to 'vercel_blob'. "
            "Data is stored on ephemeral filesystem and will NOT persist between requests on Vercel. "
            "Set STORAGE_BACKEND=vercel_blob in Vercel Environment Variables."
        )
    elif not has_token:
        result["error"] = "⚠️ BLOB_READ_WRITE_TOKEN is not set. Set it in Vercel Environment Variables."

    return result

@app.get("/api/check-code/{code}")
async def check_code_availability(code: str):
    clean = code.strip().lower()
    if not CUSTOM_CODE_RE.match(clean):
        return {
            "valid": False,
            "available": False,
            "reason": "Use 3–24 chars: lowercase letters, numbers, '-' or '_' (start with letter/number)."
        }
    if is_code_active(clean):
        return {
            "valid": True,
            "available": False,
            "reason": "This code is currently in use."
        }
    return {"valid": True, "available": True, "reason": None}

@app.post("/api/send")
async def send_transfer(
    message: str = Form(None),
    customCode: Optional[str] = Form(None),
    files: List[UploadFile] = File(default=[])
):
    if customCode and customCode.strip():
        code = customCode.strip().lower()
        if not CUSTOM_CODE_RE.match(code):
            raise HTTPException(
                status_code=400,
                detail="Custom code must be 3–24 characters (a-z, 0-9, -, _) and start with a letter or number."
            )
        if is_code_active(code):
            raise HTTPException(
                status_code=409,
                detail="That custom code is already in use. Choose another or leave blank."
            )
    else:
        code = generate_unique_code()

    file_bytes = None
    upload_file_name = None
    original_name = None
    file_size_str = "0 B"
    file_count = 0
    file_names: List[str] = []
    mime_type = "application/octet-stream"

    # Filter out empty file entries (browser sends empty file when no file selected)
    valid_files = [f for f in files if f and f.filename]

    if valid_files:
        if len(valid_files) == 1:
            # Single file — store as-is
            f = valid_files[0]
            file_bytes = await f.read()
            if len(file_bytes) > 100 * 1024 * 1024:
                raise HTTPException(status_code=413, detail="File too large (limit 100MB total)")
            original_name = os.path.basename(f.filename)
            upload_file_name = f"{code}-{original_name}"
            file_size_str = format_size(len(file_bytes))
            file_count = 1
            file_names = [original_name]
            mime_type = guess_mime_type(original_name)
        else:
            # Multiple files — zip them together
            zip_buffer = io.BytesIO()
            total_size = 0
            with zipfile.ZipFile(zip_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                for f in valid_files:
                    content = await f.read()
                    total_size += len(content)
                    if total_size > 100 * 1024 * 1024:
                        raise HTTPException(status_code=413, detail="Total file size too large (limit 100MB)")
                    safe_name = os.path.basename(f.filename)
                    file_names.append(safe_name)
                    zf.writestr(safe_name, content)
            file_bytes = zip_buffer.getvalue()
            original_name = f"transfer-{code}.zip"
            upload_file_name = f"{code}-{original_name}"
            file_size_str = format_size(len(file_bytes))
            file_count = len(valid_files)
            mime_type = "application/zip"

    metadata = {
        "expiresAt": int(time.time() * 1000) + EXPIRATION_MS
    }

    if original_name:
        metadata["originalName"] = original_name
        metadata["uploadFile"] = upload_file_name
        metadata["fileSize"] = file_size_str
        metadata["fileCount"] = file_count
        metadata["fileNames"] = file_names
        metadata["mimeType"] = mime_type

    storage.save_transfer(code, metadata, message=message, file_content=file_bytes)

    return {"transferCode": code}

@app.get("/api/receive/{code}")
async def receive_transfer(code: str):
    code = code.lower()
    meta = storage.get_transfer(code)

    if not meta:
        return JSONResponse(status_code=404, content={"error": "Invalid code"})

    if cleanup_if_expired(code, meta):
        return JSONResponse(status_code=410, content={"error": "Code expired"})

    if meta.get("type") == "chat":
        return JSONResponse(
            status_code=400,
            content={"error": "This code is for a Chat Room. Go to the Chat page to join.", "isChat": True}
        )

    response_data = {}

    message = storage.get_message(code)
    if message:
        response_data["message"] = message

    if meta.get("uploadFile") or meta.get("originalName"):
        orig_name = meta.get("originalName")
        file_count = meta.get("fileCount", 1)
        mime_type = meta.get("mimeType") or guess_mime_type(orig_name)
        response_data["hasFile"] = True
        response_data["fileName"] = orig_name
        response_data["fileSize"] = meta.get("fileSize")
        response_data["fileCount"] = file_count
        response_data["fileNames"] = meta.get("fileNames", [orig_name] if orig_name else [])
        response_data["mimeType"] = mime_type
        response_data["fileType"] = describe_file_type(orig_name, mime_type, file_count)
        response_data["previewable"] = file_count == 1 and mime_type in INLINE_PREVIEW_MIMES
        response_data["downloadUrl"] = f"/api/download/{code}"
        response_data["previewUrl"] = f"/api/download/{code}?inline=1"
    else:
        response_data["hasFile"] = False

    return response_data

@app.get("/api/download/{code}")
async def download_file(code: str, inline: bool = Query(False)):
    code = code.lower()
    meta = storage.get_transfer(code)

    if not meta:
        return PlainTextResponse("File not found", status_code=404)

    if cleanup_if_expired(code, meta):
        return PlainTextResponse("Code expired", status_code=410)

    stream_data = storage.get_file_stream(code)
    if not stream_data:
        return PlainTextResponse("File not found", status_code=404)

    stream_or_bytes, content_type, filename = stream_data
    detected_mime = meta.get("mimeType") or guess_mime_type(filename)
    if detected_mime and content_type == "application/octet-stream":
        content_type = detected_mime

    use_inline = inline and detected_mime in INLINE_PREVIEW_MIMES
    disposition = "inline" if use_inline else "attachment"
    encoded_name = urllib.parse.quote(filename)

    headers = {
        "Content-Disposition": f"{disposition}; filename=\"{filename}\"; filename*=UTF-8''{encoded_name}",
        "X-Content-Type-Options": "nosniff",
    }

    return StreamingResponse(stream_or_bytes, media_type=content_type, headers=headers)

# ── Temporary Real-Time Chat Rooms Endpoints ─────────────────────────────────

@app.post("/api/chat/create")
async def create_chat_room():
    code = generate_unique_code()
    metadata = {
        "expiresAt": int(time.time() * 1000) + EXPIRATION_MS,
        "type": "chat"
    }
    storage.save_transfer(code, metadata)
    return {"code": code}

@app.get("/api/chat/{code}/messages")
async def get_chat_messages(code: str):
    code = code.lower()
    meta = storage.get_transfer(code)

    if not meta:
        raise HTTPException(status_code=404, detail="Chat room not found")

    if meta.get("type") != "chat":
        raise HTTPException(status_code=400, detail="This code is not for a chat room")

    if cleanup_if_expired(code, meta):
        raise HTTPException(status_code=410, detail="Chat room expired")

    messages = storage.get_chat_messages(code)
    return {"messages": messages}

@app.post("/api/chat/{code}/send")
async def send_chat_message(
    code: str,
    sender: str = Form(...),
    text: str = Form(...)
):
    code = code.lower()
    meta = storage.get_transfer(code)

    if not meta:
        raise HTTPException(status_code=404, detail="Chat room not found")

    if meta.get("type") != "chat":
        raise HTTPException(status_code=400, detail="This code is not for a chat room")

    if cleanup_if_expired(code, meta):
        raise HTTPException(status_code=410, detail="Chat room expired")

    messages = storage.save_chat_message(code, sender, text)
    return {"messages": messages}


# Create static directory if it doesn't exist for local development
os.makedirs("static", exist_ok=True)

# Clean extensionless page routes (/send, /receive, /chat)
def _make_page_handler(filename: str):
    async def _serve_page():
        return FileResponse(os.path.join("static", filename))
    return _serve_page

for _page in ("send", "receive", "chat"):
    app.add_api_route(
        f"/{_page}",
        _make_page_handler(f"{_page}.html"),
        methods=["GET"],
        include_in_schema=False,
    )

app.mount("/", StaticFiles(directory="static", html=True), name="static")

# Handler for Vercel Serverless
handler = Mangum(app)
