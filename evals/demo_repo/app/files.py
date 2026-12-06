from pathlib import Path

UPLOAD_DIR = Path("uploads")


def save_upload(name, data: bytes):
    target = (UPLOAD_DIR / name).resolve()
    if not target.is_relative_to(UPLOAD_DIR.resolve()):
        raise ValueError("invalid file name")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def read_report(path):
    with open(path, encoding="utf-8") as f:
        return f.read().splitlines()
