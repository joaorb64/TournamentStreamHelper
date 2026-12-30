import hashlib
import os

from qtpy.QtCore import QSize, Qt
from qtpy.QtGui import QIcon, QImageReader

CACHE_DIR = "./user_data/cache/thumbnails"


def cached_icon(path: str, size: int = 64) -> QIcon:
    """An icon for a large image. Qt would otherwise decode it at full size and
    keep it in memory to draw a few pixels, so a small copy is saved once."""
    try:
        key = f"{os.path.abspath(path)}|{os.stat(path).st_mtime_ns}|{size}"
        cached = f"{CACHE_DIR}/{hashlib.sha1(key.encode()).hexdigest()}.png"

        if not os.path.exists(cached):
            reader = QImageReader(path)
            original = reader.size()
            if original.width() <= size and original.height() <= size:
                return QIcon(path)
            reader.setScaledSize(
                original.scaled(QSize(size, size), Qt.AspectRatioMode.KeepAspectRatio))
            image = reader.read()
            os.makedirs(CACHE_DIR, exist_ok=True)
            if image.isNull() or not image.save(cached):
                return QIcon(path)

        return QIcon(cached)
    except OSError:
        return QIcon(path)
