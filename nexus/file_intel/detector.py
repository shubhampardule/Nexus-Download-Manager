from __future__ import annotations

import mimetypes
from enum import Enum
from pathlib import Path

try:  # Optional dependency.
	import magic as _magic  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - optional runtime dependency
	_magic = None


class FileType(str, Enum):
	VIDEO = "video"
	AUDIO = "audio"
	DOCUMENT = "document"
	ARCHIVE = "archive"
	OTHER = "other"


VIDEO_TYPES = {
	"video/mp4",
	"video/webm",
	"video/x-matroska",
	"video/quicktime",
	"video/x-msvideo",
	"video/x-ms-wmv",
	"video/mpeg",
	"application/vnd.rn-realmedia",
}

AUDIO_TYPES = {
	"audio/mpeg",
	"audio/mp4",
	"audio/flac",
	"audio/ogg",
	"audio/wav",
	"audio/x-wav",
	"audio/webm",
	"audio/aac",
	"audio/x-aac",
	"audio/x-ms-wma",
	"audio/x-m4a",
	"application/ogg",
}

DOC_TYPES = {
	"application/pdf",
	"application/msword",
	"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
	"application/vnd.ms-excel",
	"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
	"application/vnd.ms-powerpoint",
	"application/vnd.openxmlformats-officedocument.presentationml.presentation",
	"text/plain",
	"text/markdown",
	"text/csv",
	"application/json",
	"application/xml",
	"text/xml",
}

ARCHIVE_TYPES = {
	"application/zip",
	"application/x-zip-compressed",
	"application/x-tar",
	"application/gzip",
	"application/x-gzip",
	"application/x-7z-compressed",
	"application/x-rar-compressed",
	"application/vnd.rar",
	"application/x-bzip2",
	"application/x-xz",
}

VIDEO_EXTENSIONS = {
	".mp4",
	".mkv",
	".webm",
	".mov",
	".avi",
	".wmv",
	".m4v",
	".mpeg",
	".mpg",
	".ts",
}

AUDIO_EXTENSIONS = {
	".mp3",
	".m4a",
	".aac",
	".flac",
	".ogg",
	".wav",
	".wma",
	".opus",
}

DOC_EXTENSIONS = {
	".pdf",
	".doc",
	".docx",
	".xls",
	".xlsx",
	".ppt",
	".pptx",
	".txt",
	".md",
	".csv",
	".json",
	".xml",
}

ARCHIVE_EXTENSIONS = {
	".zip",
	".tar",
	".gz",
	".tgz",
	".bz2",
	".xz",
	".7z",
	".rar",
}


def _detect_mime_from_bytes(path: Path) -> str | None:
	if _magic is None:
		return None

	try:
		return str(_magic.from_file(str(path), mime=True)).strip().lower()
	except Exception:
		return None


def detect_mime_type(file_path: str | Path) -> str | None:
	"""Detect MIME type using python-magic (if available) and mimetypes fallback."""
	path = Path(file_path).expanduser()

	if path.exists() and path.is_file():
		by_bytes = _detect_mime_from_bytes(path)
		if by_bytes:
			return by_bytes

	guessed, _encoding = mimetypes.guess_type(str(path))
	if guessed:
		return guessed.lower()

	return None


def detect_file_type(file_path: str | Path) -> FileType:
	"""Return high-level file category for a path (video/audio/document/archive/other)."""
	path = Path(file_path)
	ext = path.suffix.lower()
	mime = detect_mime_type(path)

	if mime in VIDEO_TYPES or ext in VIDEO_EXTENSIONS or (mime and mime.startswith("video/")):
		return FileType.VIDEO

	if mime in AUDIO_TYPES or ext in AUDIO_EXTENSIONS or (mime and mime.startswith("audio/")):
		return FileType.AUDIO

	if mime in DOC_TYPES or ext in DOC_EXTENSIONS or (mime and mime.startswith("text/")):
		return FileType.DOCUMENT

	if mime in ARCHIVE_TYPES or ext in ARCHIVE_EXTENSIONS:
		return FileType.ARCHIVE

	return FileType.OTHER
