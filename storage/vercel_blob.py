import os
import json
import io
from typing import Optional, Dict, Any, Tuple
from .base import StorageBackend

# vercel_blob is the official community SDK for Vercel Blob Storage
# pip install vercel_blob
import vercel_blob


class VercelBlobStorage(StorageBackend):
    """
    Production storage using Vercel Blob Storage via the vercel_blob SDK.
    Requires BLOB_READ_WRITE_TOKEN environment variable.

    Vercel Serverless Functions have an ephemeral filesystem — this backend
    persists all data in Vercel Blob so it survives across function invocations.

    File layout in blob store:
      {code}-metadata.json  →  transfer metadata dict
      {code}-message.txt    →  plaintext message (if any)
      {code}-{filename}     →  uploaded file bytes (if any)
    """

    def __init__(self):
        token = os.environ.get("BLOB_READ_WRITE_TOKEN")
        if not token:
            print("WARNING: BLOB_READ_WRITE_TOKEN not set! Vercel Blob Storage will fail.")

    # ── Internal helpers ────────────────────────────────────────────────────

    def _meta_key(self, code: str) -> str:
        return f"securetransfer/{code}-metadata.json"

    def _msg_key(self, code: str) -> str:
        return f"securetransfer/{code}-message.txt"

    def _file_key(self, code: str, filename: str) -> str:
        return f"securetransfer/{code}-{filename}"

    def _put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> Optional[str]:
        """Upload bytes to Vercel Blob. Returns the public URL or None on failure."""
        try:
            resp = vercel_blob.put(key, data, {"access": "public", "contentType": content_type})
            # resp is a dict with 'url' key
            return resp.get("url")
        except Exception as e:
            print(f"[VercelBlob] PUT error for {key}: {e}")
            return None

    def _get_bytes(self, url: str) -> Optional[bytes]:
        """Download bytes from a blob URL."""
        try:
            return vercel_blob.get(url)
        except Exception as e:
            print(f"[VercelBlob] GET error for {url}: {e}")
            return None

    def _delete_url(self, url: str) -> None:
        """Delete a blob by its URL."""
        try:
            vercel_blob.delete(url)
        except Exception as e:
            print(f"[VercelBlob] DELETE error for {url}: {e}")

    # ── StorageBackend interface ─────────────────────────────────────────────

    def save_transfer(
        self,
        code: str,
        metadata: Dict[str, Any],
        message: Optional[str] = None,
        file_content: Optional[bytes] = None,
    ) -> None:
        # 1. Upload message (if any)
        if message:
            msg_url = self._put(self._msg_key(code), message.encode("utf-8"), "text/plain")
            if msg_url:
                metadata["messageBlobUrl"] = msg_url

        # 2. Upload file (if any)
        if file_content and metadata.get("uploadFile"):
            file_url = self._put(
                self._file_key(code, metadata["uploadFile"]),
                file_content,
                "application/octet-stream",
            )
            if file_url:
                metadata["fileBlobUrl"] = file_url

        # 3. Upload metadata JSON (must be last so URLs are included)
        meta_bytes = json.dumps(metadata).encode("utf-8")
        meta_url = self._put(self._meta_key(code), meta_bytes, "application/json")
        if meta_url:
            # Store the metadata URL inside the metadata itself so we can delete it later
            metadata["metaBlobUrl"] = meta_url
            # Re-upload with the self-reference included
            meta_bytes = json.dumps(metadata).encode("utf-8")
            self._put(self._meta_key(code), meta_bytes, "application/json")

    def get_transfer(self, code: str) -> Optional[Dict[str, Any]]:
        # We need to find the metadata blob URL.
        # Because vercel_blob uses content-addressable URLs, we use `list` to find the blob.
        try:
            result = vercel_blob.list({"prefix": f"securetransfer/{code}-metadata.json"})
            blobs = result.get("blobs", [])
            if not blobs:
                return None
            meta_url = blobs[0]["url"]
        except Exception as e:
            print(f"[VercelBlob] LIST error for {code}: {e}")
            return None

        raw = self._get_bytes(meta_url)
        if not raw:
            return None

        try:
            meta = json.loads(raw.decode("utf-8"))
            # Keep the URL in the meta for future operations
            meta["metaBlobUrl"] = meta_url
            return meta
        except Exception as e:
            print(f"[VercelBlob] JSON decode error: {e}")
            return None

    def delete_transfer(self, code: str) -> None:
        meta = self.get_transfer(code)
        if not meta:
            return

        urls_to_delete = []

        if meta.get("metaBlobUrl"):
            urls_to_delete.append(meta["metaBlobUrl"])
        if meta.get("messageBlobUrl"):
            urls_to_delete.append(meta["messageBlobUrl"])
        if meta.get("fileBlobUrl"):
            urls_to_delete.append(meta["fileBlobUrl"])

        for url in urls_to_delete:
            self._delete_url(url)

    def get_file_stream(self, code: str) -> Optional[Tuple[Any, str, str]]:
        meta = self.get_transfer(code)
        if not meta:
            return None

        file_url = meta.get("fileBlobUrl")
        if not file_url:
            return None

        raw = self._get_bytes(file_url)
        if not raw:
            return None

        filename = meta.get("originalName", "download")
        # Wrap in a generator so FastAPI StreamingResponse works
        def stream():
            yield raw

        return stream(), "application/octet-stream", filename

    def get_message(self, code: str) -> Optional[str]:
        meta = self.get_transfer(code)
        if not meta:
            return None

        msg_url = meta.get("messageBlobUrl")
        if not msg_url:
            return None

        raw = self._get_bytes(msg_url)
        if not raw:
            return None

        return raw.decode("utf-8")
