from src.storage.migration import LOCK, execute

if __name__ == "__main__":
    with LOCK:
        execute("verify")
