import abc
from typing import Optional, Dict, Any, Tuple, List
from fastapi.responses import StreamingResponse

class StorageBackend(abc.ABC):
    @abc.abstractmethod
    def save_transfer(self, code: str, metadata: Dict[str, Any], message: Optional[str] = None, file_content: Optional[bytes] = None) -> None:
        """Saves a transfer. file_content contains the raw bytes of the uploaded file."""
        pass

    @abc.abstractmethod
    def get_transfer(self, code: str) -> Optional[Dict[str, Any]]:
        """Returns the metadata for a transfer, or None if not found."""
        pass

    @abc.abstractmethod
    def delete_transfer(self, code: str) -> None:
        """Deletes a transfer's data and metadata."""
        pass

    @abc.abstractmethod
    def get_file_stream(self, code: str) -> Optional[Tuple[Any, str, str]]:
        """Returns a tuple of (stream/bytes, content_type, filename) for downloading."""
        pass

    @abc.abstractmethod
    def get_message(self, code: str) -> Optional[str]:
        """Returns the message string, if one exists."""
        pass

    @abc.abstractmethod
    def save_chat_message(self, code: str, sender: str, text: str) -> Optional[List[Dict[str, Any]]]:
        """Appends a chat message to the chat history for a room, returning the full list of messages."""
        pass

    @abc.abstractmethod
    def get_chat_messages(self, code: str) -> List[Dict[str, Any]]:
        """Returns the full list of chat messages for a room, or an empty list if none exist."""
        pass

