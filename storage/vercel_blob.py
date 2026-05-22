import os
import json
import urllib.request
from typing import Optional, Dict, Any, Tuple
from .base import StorageBackend

class VercelBlobStorage(StorageBackend):
    """
    Production storage using Vercel Blob API.
    Since Vercel Serverless Functions have an ephemeral filesystem, we must use Blob Storage.
    Requires BLOB_READ_WRITE_TOKEN environment variable.
    """
    def __init__(self):
        self.token = os.environ.get("BLOB_READ_WRITE_TOKEN")
        if not self.token:
            print("WARNING: BLOB_READ_WRITE_TOKEN not set! Vercel Blob Storage will fail.")

    def _api_request(self, method: str, url: str, data: Optional[bytes] = None, headers: Optional[Dict] = None) -> Any:
        req_headers = {"Authorization": f"Bearer {self.token}"}
        if headers:
            req_headers.update(headers)
        
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req) as response:
                return json.loads(response.read().decode())
        except Exception as e:
            print(f"Vercel Blob API error: {e}")
            return None

    def save_transfer(self, code: str, metadata: Dict[str, Any], message: Optional[str] = None, file_content: Optional[bytes] = None) -> None:
        # Save message
        if message:
            self._api_request("PUT", f"https://blob.vercel-storage.com/{code}-message.txt", data=message.encode())
            metadata["messageBlob"] = f"{code}-message.txt"
            
        # Save file
        if file_content and metadata.get("uploadFile"):
            self._api_request("PUT", f"https://blob.vercel-storage.com/{metadata['uploadFile']}", data=file_content)
            
        # Save metadata (overwrite a single json file is tricky due to race conditions, but for simplicity we save an individual metadata blob)
        meta_json = json.dumps(metadata).encode()
        self._api_request("PUT", f"https://blob.vercel-storage.com/{code}-metadata.json", data=meta_json)

    def get_transfer(self, code: str) -> Optional[Dict[str, Any]]:
        # Fetch metadata blob
        req = urllib.request.Request(f"https://blob.vercel-storage.com/{code}-metadata.json", headers={"Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(req) as response:
                return json.loads(response.read().decode())
        except Exception:
            return None

    def delete_transfer(self, code: str) -> None:
        meta = self.get_transfer(code)
        if not meta:
            return
            
        urls = [f"https://blob.vercel-storage.com/{code}-metadata.json"]
        if meta.get("messageBlob"):
            urls.append(f"https://blob.vercel-storage.com/{meta['messageBlob']}")
        if meta.get("uploadFile"):
            urls.append(f"https://blob.vercel-storage.com/{meta['uploadFile']}")
            
        payload = json.dumps({"urls": urls}).encode()
        self._api_request("POST", "https://blob.vercel-storage.com/delete", data=payload, headers={"Content-Type": "application/json"})

    def get_file_stream(self, code: str) -> Optional[Tuple[Any, str, str]]:
        meta = self.get_transfer(code)
        if not meta or not meta.get("uploadFile"):
            return None
            
        req = urllib.request.Request(f"https://blob.vercel-storage.com/{meta['uploadFile']}", headers={"Authorization": f"Bearer {self.token}"})
        try:
            response = urllib.request.urlopen(req)
            # return response directly as stream
            return response, "application/octet-stream", meta.get("originalName", "download")
        except Exception:
            return None

    def get_message(self, code: str) -> Optional[str]:
        meta = self.get_transfer(code)
        if not meta or not meta.get("messageBlob"):
            return None
            
        req = urllib.request.Request(f"https://blob.vercel-storage.com/{meta['messageBlob']}", headers={"Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(req) as response:
                return response.read().decode()
        except Exception:
            return None
