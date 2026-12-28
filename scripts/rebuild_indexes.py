from src.storage.fs_utils import LOCK, ROOT, guard
from src.storage.indexer import rebuild

if __name__ == "__main__":
    with LOCK:
        guard()
        rebuild(ROOT)
