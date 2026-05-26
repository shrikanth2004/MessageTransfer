import os
import json
import urllib.request
import urllib.parse
import urllib.error
from typing import Optional, Dict, Any, Tuple, List
from .base import StorageBackend


class VercelBlobStorage(StorageBackend):
    """
    Production storage using Vercel Blob REST API directly via urllib.
    No external SDK needed — uses the BLOB_READ_WRITE_TOKEN env var.

    Blob layout (all paths under "st/" prefix):
        st/{code}/meta.json   → transfer metadata (includes urls of msg & file blobs)
        st/{code}/msg.txt     → message text (if any)
        st/{code}/file        → uploaded file bytes (if any)

    Put uses addRandomSuffix=0 so the URL is deterministic per store.
    We discover the store base URL on first put and cache it in the metadata.
    """

    BLOB_API = "https://blob.vercel-storage.com"

    def __init__(self):
        self.token = os.environ.get("BLOB_READ_WRITE_TOKEN", "")
        self.last_put_error: Optional[str] = None
        if not self.token:
            print("[BlobStorage] WARNING: BLOB_READ_WRITE_TOKEN is not set!")

    # ── Low-level helpers ────────────────────────────────────────────────────

    def _put(self, pathname: str, data: bytes, content_type: str = "application/octet-stream") -> Optional[dict]:
        """
        Upload bytes to Vercel Blob.
        Returns the full response dict (includes 'url', 'pathname') or None.

        Per the official @vercel/blob SDK (put-helpers.ts), options are sent as headers:
          x-add-random-suffix  →  addRandomSuffix
          x-vercel-blob-access →  access ('public' | 'private')
          x-content-type       →  content type
        """
        url = f"{self.BLOB_API}/{urllib.parse.quote(pathname, safe='/')}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "x-content-type": content_type,
            "x-add-random-suffix": "0",
            "x-vercel-blob-access": "private",
            "x-allow-overwrite": "1",
        }
        req = urllib.request.Request(url, data=data, headers=headers, method="PUT")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8")
                return json.loads(body)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            self.last_put_error = f"HTTP {e.code}: {body}"
            print(f"[BlobStorage] PUT HTTPError {e.code} for '{pathname}': {body}")
            return None
        except Exception as e:
            self.last_put_error = str(e)
            print(f"[BlobStorage] PUT error for '{pathname}': {e}")
            return None

    def _fetch(self, url: str) -> Optional[bytes]:
        """Download bytes from a Vercel Blob URL (private blobs need auth)."""
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "SecureTransfer/1.0",
                "Authorization": f"Bearer {self.token}",
            }
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            print(f"[BlobStorage] FETCH HTTPError {e.code} for '{url}'")
            return None
        except Exception as e:
            print(f"[BlobStorage] FETCH error for '{url}': {e}")
            return None

    def _list(self, prefix: str) -> list:
        """List blobs by pathname prefix. Returns list of blob dicts."""
        params = urllib.parse.urlencode({"prefix": prefix, "limit": "10"})
        url = f"{self.BLOB_API}?{params}"
        headers = {"Authorization": f"Bearer {self.token}"}
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("blobs", [])
        except Exception as e:
            print(f"[BlobStorage] LIST error for prefix '{prefix}': {e}")
            return []

    def _delete_urls(self, urls: list) -> None:
        """Delete one or more blobs by their full CDN URLs."""
        if not urls:
            return
        payload = json.dumps({"urls": urls}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.BLOB_API}/delete",
            data=payload,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            method="DELETE",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                resp.read()
        except Exception as e:
            print(f"[BlobStorage] DELETE error: {e}")

    # ── StorageBackend interface ─────────────────────────────────────────────

    def save_transfer(
        self,
        code: str,
        metadata: Dict[str, Any],
        message: Optional[str] = None,
        file_content: Optional[bytes] = None,
    ) -> None:

        # 1. Upload message
        if message:
            r = self._put(f"st/{code}/msg.txt", message.encode("utf-8"), "text/plain")
            if r and r.get("url"):
                metadata["msgUrl"] = r["url"]
            else:
                print(f"[BlobStorage] Failed to upload message for code={code}")

        # 2. Upload file
        if file_content and metadata.get("uploadFile"):
            r = self._put(f"st/{code}/file", file_content, "application/octet-stream")
            if r and r.get("url"):
                metadata["fileUrl"] = r["url"]
            else:
                print(f"[BlobStorage] Failed to upload file for code={code}")

        # 3. Upload metadata (must be last — contains urls from steps 1+2)
        meta_bytes = json.dumps(metadata).encode("utf-8")
        r = self._put(f"st/{code}/meta.json", meta_bytes, "application/json")
        if r and r.get("url"):
            # Store the meta blob URL in a tiny pointer blob for fast lookup
            ptr_result = self._put(
                f"st-ptr/{code}",
                r["url"].encode("utf-8"),
                "text/plain",
            )
            if not ptr_result:
                print(f"[BlobStorage] WARNING: Failed to write pointer for code={code}. Fallback will use list().")
        else:
            print(f"[BlobStorage] CRITICAL: Failed to upload metadata for code={code}")

    def get_transfer(self, code: str) -> Optional[Dict[str, Any]]:
        meta_url = None

        # Strategy 1: Read the pointer blob (fastest)
        ptr_blobs = self._list(f"st-ptr/{code}")
        if ptr_blobs:
            ptr_url = ptr_blobs[0].get("url")
            if ptr_url:
                raw = self._fetch(ptr_url)
                if raw:
                    meta_url = raw.decode("utf-8").strip()

        # Strategy 2: Fallback — list under st/{code}/ and find meta.json
        if not meta_url:
            blobs = self._list(f"st/{code}/")
            for b in blobs:
                if b.get("pathname", "").endswith("/meta.json"):
                    meta_url = b.get("url")
                    break

        if not meta_url:
            print(f"[BlobStorage] Could not find metadata for code={code}")
            return None

        raw = self._fetch(meta_url)
        if not raw:
            return None

        try:
            return json.loads(raw.decode("utf-8"))
        except Exception as e:
            print(f"[BlobStorage] JSON decode error: {e}")
            return None

    def delete_transfer(self, code: str) -> None:
        meta = self.get_transfer(code)
        urls = []

        if meta:
            for key in ("msgUrl", "fileUrl"):
                if meta.get(key):
                    urls.append(meta[key])

        # Also find and delete meta blob + pointer blob
        meta_blobs = self._list(f"st/{code}/")
        for b in meta_blobs:
            u = b.get("url")
            if u and u not in urls:
                urls.append(u)

        ptr_blobs = self._list(f"st-ptr/{code}")
        for b in ptr_blobs:
            u = b.get("url")
            if u and u not in urls:
                urls.append(u)

        self._delete_urls(urls)

    def get_file_stream(self, code: str) -> Optional[Tuple[Any, str, str]]:
        meta = self.get_transfer(code)
        if not meta:
            return None

        file_url = meta.get("fileUrl")
        if not file_url:
            return None

        raw = self._fetch(file_url)
        if not raw:
            return None

        filename = meta.get("originalName", "download")

        def stream():
            yield raw

        return stream(), "application/octet-stream", filename

    def get_message(self, code: str) -> Optional[str]:
        meta = self.get_transfer(code)
        if not meta:
            return None

        msg_url = meta.get("msgUrl")
        if not msg_url:
            return None

        raw = self._fetch(msg_url)
        return raw.decode("utf-8") if raw else None

    def save_chat_message(self, code: str, sender: str, text: str) -> Optional[List[Dict[str, Any]]]:
        import time
        import uuid
        
        messages = self.get_chat_messages(code)
        
        msg_id = f"msg_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
        new_msg = {
            "id": msg_id,
            "sender": sender,
            "text": text,
            "timestamp": time.time()
        }
        messages.append(new_msg)
        
        data = json.dumps(messages).encode("utf-8")
        r = self._put(f"st/{code}/chat.json", data, "application/json")
        if not r or not r.get("url"):
            print(f"[BlobStorage] Failed to save chat messages for code={code}")
            
        return messages

    def get_chat_messages(self, code: str) -> List[Dict[str, Any]]:
        chat_url = None
        blobs = self._list(f"st/{code}/")
        for b in blobs:
            if b.get("pathname", "").endswith("/chat.json"):
                chat_url = b.get("url")
                break
                
        if not chat_url:
            return []
            
        raw = self._fetch(chat_url)
        if not raw:
            return []
            
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception as e:
            print(f"[BlobStorage] JSON decode error for chat history: {e}")
            return []

