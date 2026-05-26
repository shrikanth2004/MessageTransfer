import os
import json
from typing import Optional, Dict, Any, Tuple, List
from .base import StorageBackend

DATA_DIR = "data"
METADATA_FILE = os.path.join(DATA_DIR, "metadata.json")
MESSAGES_DIR = "messages"
UPLOADS_DIR = "uploads"

class LocalFilesystemStorage(StorageBackend):
    def __init__(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(MESSAGES_DIR, exist_ok=True)
        os.makedirs(UPLOADS_DIR, exist_ok=True)
        
        if not os.path.exists(METADATA_FILE):
            with open(METADATA_FILE, 'w') as f:
                json.dump({}, f)

    def _read_metadata(self) -> Dict[str, Any]:
        with open(METADATA_FILE, 'r') as f:
            return json.load(f)

    def _write_metadata(self, data: Dict[str, Any]) -> None:
        with open(METADATA_FILE, 'w') as f:
            json.dump(data, f)

    def save_transfer(self, code: str, metadata: Dict[str, Any], message: Optional[str] = None, file_content: Optional[bytes] = None) -> None:
        if message:
            with open(os.path.join(MESSAGES_DIR, f"{code}.txt"), 'w') as f:
                f.write(message)
                
        if file_content and metadata.get("uploadFile"):
            with open(os.path.join(UPLOADS_DIR, metadata["uploadFile"]), 'wb') as f:
                f.write(file_content)

        all_metadata = self._read_metadata()
        all_metadata[code] = metadata
        self._write_metadata(all_metadata)

    def get_transfer(self, code: str) -> Optional[Dict[str, Any]]:
        return self._read_metadata().get(code)

    def delete_transfer(self, code: str) -> None:
        all_metadata = self._read_metadata()
        if code in all_metadata:
            meta = all_metadata[code]
            
            # Delete message file
            msg_path = os.path.join(MESSAGES_DIR, f"{code}.txt")
            if os.path.exists(msg_path):
                os.remove(msg_path)
                
            # Delete uploaded file
            if meta.get("uploadFile"):
                file_path = os.path.join(UPLOADS_DIR, meta["uploadFile"])
                if os.path.exists(file_path):
                    os.remove(file_path)
            
            # Delete chat file if it exists
            chat_path = os.path.join(MESSAGES_DIR, f"chat_{code}.json")
            if os.path.exists(chat_path):
                os.remove(chat_path)
            
            del all_metadata[code]
            self._write_metadata(all_metadata)

    def get_file_stream(self, code: str) -> Optional[Tuple[Any, str, str]]:
        meta = self.get_transfer(code)
        if not meta or not meta.get("uploadFile"):
            return None
            
        file_path = os.path.join(UPLOADS_DIR, meta["uploadFile"])
        if not os.path.exists(file_path):
            return None
            
        def iterfile():
            with open(file_path, mode="rb") as file_like:
                yield from file_like

        return iterfile(), "application/octet-stream", meta.get("originalName", "download")

    def get_message(self, code: str) -> Optional[str]:
        msg_path = os.path.join(MESSAGES_DIR, f"{code}.txt")
        if os.path.exists(msg_path):
            with open(msg_path, 'r') as f:
                return f.read()
        return None

    def save_chat_message(self, code: str, sender: str, text: str) -> Optional[List[Dict[str, Any]]]:
        import time
        import uuid
        chat_path = os.path.join(MESSAGES_DIR, f"chat_{code}.json")
        messages = self.get_chat_messages(code)
        
        msg_id = f"msg_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
        new_msg = {
            "id": msg_id,
            "sender": sender,
            "text": text,
            "timestamp": time.time()
        }
        messages.append(new_msg)
        
        with open(chat_path, 'w') as f:
            json.dump(messages, f)
            
        return messages

    def get_chat_messages(self, code: str) -> List[Dict[str, Any]]:
        chat_path = os.path.join(MESSAGES_DIR, f"chat_{code}.json")
        if os.path.exists(chat_path):
            try:
                with open(chat_path, 'r') as f:
                    return json.load(f)
            except Exception:
                return []
        return []

