import os
from .local_fs import LocalFilesystemStorage
from .vercel_blob import VercelBlobStorage

def get_storage_backend():
    backend = os.environ.get("STORAGE_BACKEND", "local")
    if backend == "vercel_blob":
        return VercelBlobStorage()
    return LocalFilesystemStorage()
