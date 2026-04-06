from __future__ import annotations

import asyncio
import shutil
from datetime import datetime
from pathlib import Path

from sqlalchemy import select, update

from nexus.config.loader import get_config
from nexus.db.base import async_session
from nexus.db.models import DownloadTask, FileRecord
from nexus.file_intel.detector import FileType


def _resolve_destination_root(file_type: FileType) -> Path:
	try:
		cfg = get_config()
		if file_type in {FileType.VIDEO, FileType.AUDIO}:
			root = cfg.intelligence.media_folder
		elif file_type is FileType.DOCUMENT:
			root = cfg.intelligence.docs_folder
		elif file_type is FileType.ARCHIVE:
			root = cfg.intelligence.archive_folder
		else:
			root = cfg.intelligence.other_folder
		return Path(root).expanduser().resolve()
	except Exception:
		return Path("./downloads/organized").resolve()


def _unique_destination(path: Path) -> Path:
	if not path.exists():
		return path

	stem, suffix = path.stem, path.suffix
	index = 1
	while True:
		candidate = path.with_name(f"{stem}_{index}{suffix}")
		if not candidate.exists():
			return candidate
		index += 1


def _source_path_candidates(path: Path) -> set[str]:
	candidates = {str(path), str(path.expanduser())}
	try:
		candidates.add(str(path.expanduser().resolve()))
	except Exception:
		pass
	return {value for value in candidates if value}


async def _update_records_after_move(source: Path, destination: Path, file_type: FileType) -> None:
	source_candidates = _source_path_candidates(source)
	destination_str = str(destination)
	file_size = int(destination.stat().st_size) if destination.exists() else 0

	async with async_session() as session:
		rows = await session.scalars(
			select(FileRecord).where(FileRecord.file_path.in_(source_candidates))
		)
		for row in rows.all():
			row.file_path = destination_str
			row.filename = destination.name
			row.file_type = file_type.value
			row.size_bytes = file_size
			row.organized = True

		await session.execute(
			update(DownloadTask)
			.where(DownloadTask.file_path.in_(source_candidates))
			.values(file_path=destination_str)
		)

		await session.commit()


async def organize_file(file_path: str, file_type: FileType) -> str:
	"""Organize a downloaded file into a date-based destination tree.

	Returns the final file path (which may remain unchanged when auto-organize is disabled).
	"""
	source = Path(file_path).expanduser().resolve()

	try:
		cfg = get_config()
		if not bool(cfg.intelligence.auto_organize):
			return str(source)
	except Exception:
		return str(source)

	if not source.exists():
		raise FileNotFoundError(f"Cannot organize missing file: '{source}'")

	if not source.is_file():
		raise ValueError(f"Cannot organize non-file path: '{source}'")

	date_subdir = datetime.utcnow().strftime("%Y/%m")
	destination_dir = _resolve_destination_root(file_type) / date_subdir
	destination_dir.mkdir(parents=True, exist_ok=True)

	destination = _unique_destination(destination_dir / source.name)
	if destination != source:
		await asyncio.to_thread(shutil.move, str(source), str(destination))

	await _update_records_after_move(source, destination, file_type)
	return str(destination)
