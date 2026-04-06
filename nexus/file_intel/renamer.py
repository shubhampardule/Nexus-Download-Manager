from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlparse

import aiohttp


_FILENAME_STAR_RE = re.compile(r"filename\*=([^']*)''([^;]+)", re.IGNORECASE)
_FILENAME_RE = re.compile(r'filename="?([^";]+)"?', re.IGNORECASE)
_NON_SAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")
_UNDERSCORE_RE = re.compile(r"_+")


def parse_content_disposition_filename(header_value: str | None) -> str | None:
	if not header_value:
		return None

	star_match = _FILENAME_STAR_RE.search(header_value)
	if star_match:
		charset = (star_match.group(1) or "utf-8").strip() or "utf-8"
		raw = star_match.group(2)
		try:
			decoded_bytes = unquote(raw).encode("latin-1", errors="ignore")
			name = decoded_bytes.decode(charset, errors="ignore")
		except Exception:
			name = unquote(raw)
		name = Path(name).name.strip()
		return name or None

	plain_match = _FILENAME_RE.search(header_value)
	if plain_match:
		name = Path(plain_match.group(1)).name.strip()
		return name or None

	return None


def filename_from_url(url: str) -> str | None:
	parsed = urlparse((url or "").strip())
	if not parsed.path:
		return None

	name = Path(unquote(parsed.path)).name.strip()
	return name or None


def sanitize_filename(
	filename: str,
	*,
	max_length: int = 200,
	strip_non_ascii: bool = True,
) -> str:
	name = (filename or "").strip().replace("\\", "/")
	name = Path(name).name

	if not name:
		name = "download.bin"

	stem = Path(name).stem
	suffix = Path(name).suffix

	if strip_non_ascii:
		stem = (
			unicodedata.normalize("NFKD", stem)
			.encode("ascii", errors="ignore")
			.decode("ascii", errors="ignore")
		)

	stem = stem.replace(" ", "_")
	stem = _NON_SAFE_CHARS_RE.sub("_", stem)
	stem = _UNDERSCORE_RE.sub("_", stem).strip("._-")
	if not stem:
		stem = "download"

	if suffix:
		suffix = _NON_SAFE_CHARS_RE.sub("", suffix)
		if suffix and not suffix.startswith("."):
			suffix = f".{suffix}"

	if not suffix:
		suffix = ".bin"

	max_length = max(8, int(max_length or 200))
	allowed_stem_len = max(1, max_length - len(suffix))
	if len(stem) > allowed_stem_len:
		stem = stem[:allowed_stem_len].rstrip("._-") or "download"

	return f"{stem}{suffix}"


def ensure_unique_filename(dest_dir: Path, filename: str) -> str:
	candidate = sanitize_filename(filename)
	path = dest_dir / candidate
	if not path.exists():
		return candidate

	stem = path.stem
	suffix = path.suffix
	index = 1
	while True:
		next_name = f"{stem}_{index}{suffix}"
		if not (dest_dir / next_name).exists():
			return next_name
		index += 1


async def _fetch_content_disposition_filename(url: str) -> str | None:
	timeout = aiohttp.ClientTimeout(total=8)
	async with aiohttp.ClientSession(timeout=timeout) as session:
		for method in ("HEAD", "GET"):
			request_kwargs: dict = {"allow_redirects": True}
			if method == "GET":
				request_kwargs["headers"] = {"Range": "bytes=0-0"}

			try:
				async with session.request(method, url, **request_kwargs) as response:
					header_value = response.headers.get("Content-Disposition")
					parsed = parse_content_disposition_filename(header_value)
					if parsed:
						return parsed

					if method == "HEAD" and response.status in {405, 501}:
						continue
			except Exception:
				if method == "HEAD":
					continue

	return None


async def resolve_download_filename(
	url: str,
	dest_dir: str | Path,
	*,
	engine: str,
	content_disposition: str | None = None,
	existing_name: str | None = None,
	max_length: int = 200,
	strip_non_ascii: bool = True,
) -> str | None:
	engine_key = (engine or "").strip().lower()
	if engine_key == "ytdlp":
		return existing_name

	target_dir = Path(dest_dir).expanduser().resolve()
	target_dir.mkdir(parents=True, exist_ok=True)

	header_name = parse_content_disposition_filename(content_disposition)
	if not header_name:
		header_name = await _fetch_content_disposition_filename(url)

	url_name = filename_from_url(url)
	candidate = header_name or url_name or existing_name or "download.bin"

	if Path(candidate).suffix == "" and url_name and Path(url_name).suffix:
		candidate = f"{candidate}{Path(url_name).suffix}"

	sanitized = sanitize_filename(
		candidate,
		max_length=max_length,
		strip_non_ascii=strip_non_ascii,
	)

	return ensure_unique_filename(target_dir, sanitized)


async def build_download_path(
	url: str,
	dest_dir: str | Path,
	*,
	engine: str,
	content_disposition: str | None = None,
	existing_name: str | None = None,
	max_length: int = 200,
	strip_non_ascii: bool = True,
) -> Path | None:
	target_dir = Path(dest_dir).expanduser().resolve()
	name = await resolve_download_filename(
		url,
		target_dir,
		engine=engine,
		content_disposition=content_disposition,
		existing_name=existing_name,
		max_length=max_length,
		strip_non_ascii=strip_non_ascii,
	)
	if not name:
		return None
	return target_dir / name
