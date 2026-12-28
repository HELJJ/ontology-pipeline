"""hashlib.file_digest compatibility for the Python 3.10 mirror."""

try:
    from hashlib import file_digest
except ImportError:
    import hashlib

    def file_digest(stream, name):
        h = hashlib.new(name)
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(part)
        return h
