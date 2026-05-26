import os
import io
import time
import random
import string
import zipfile
from fastapi import FastAPI, UploadFile, Form, File, HTTPException, Request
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

def generate_code() -> str:
    chars = string.ascii_lowercase + string.digits
    return "".join(random.choices(chars, k=3))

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

@app.post("/api/send")
async def send_transfer(
    message: str = Form(None),
    files: List[UploadFile] = File(default=[])
):
    code = generate_code()

    file_bytes = None
    upload_file_name = None
    original_name = None
    file_size_str = "0 B"
    file_count = 0

    # Filter out empty file entries (browser sends empty file when no file selected)
    valid_files = [f for f in files if f and f.filename]

    if valid_files:
        if len(valid_files) == 1:
            # Single file — store as-is
            f = valid_files[0]
            file_bytes = await f.read()
            if len(file_bytes) > 100 * 1024 * 1024:
                raise HTTPException(status_code=413, detail="File too large (limit 100MB total)")
            original_name = f.filename
            upload_file_name = f"{code}-{original_name}"
            file_size_str = format_size(len(file_bytes))
            file_count = 1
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
                    zf.writestr(f.filename, content)
            file_bytes = zip_buffer.getvalue()
            original_name = f"transfer-{code}.zip"
            upload_file_name = f"{code}-{original_name}"
            file_size_str = format_size(len(file_bytes))
            file_count = len(valid_files)

    metadata = {
        "expiresAt": int(time.time() * 1000) + EXPIRATION_MS
    }

    if original_name:
        metadata["originalName"] = original_name
        metadata["uploadFile"] = upload_file_name
        metadata["fileSize"] = file_size_str
        metadata["fileCount"] = file_count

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
        response_data["hasFile"] = True
        response_data["fileName"] = meta.get("originalName")
        response_data["fileSize"] = meta.get("fileSize")
        response_data["fileCount"] = meta.get("fileCount", 1)
        response_data["downloadUrl"] = f"/api/download/{code}"
    else:
        response_data["hasFile"] = False

    return response_data

@app.get("/api/download/{code}")
async def download_file(code: str):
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

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"'
    }

    return StreamingResponse(stream_or_bytes, media_type=content_type, headers=headers)

# ── Temporary Real-Time Chat Rooms Endpoints ─────────────────────────────────

@app.post("/api/chat/create")
async def create_chat_room():
    code = generate_code()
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
app.mount("/", StaticFiles(directory="static", html=True), name="static")

# Handler for Vercel Serverless
handler = Mangum(app)
