from __future__ import annotations

import asyncio
import shutil
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import func, select

from nexus.api.schemas import FileRecordResponse
from nexus.config.loader import get_config
from nexus.db.base import async_session
from nexus.db.models import FileRecord

router = APIRouter(prefix="/files", tags=["files"])


def _serialize(record: FileRecord) -> FileRecordResponse:
	return FileRecordResponse(
		id=record.id,
		task_id=record.task_id,
		filename=record.filename,
		file_path=record.file_path,
		file_type=record.file_type,
		size_bytes=int(record.size_bytes or 0),
		organized=bool(record.organized),
		created_at=record.created_at,
	)


async def _load_file_or_404(file_id: str) -> FileRecord:
	async with async_session() as session:
		record = await session.scalar(select(FileRecord).where(FileRecord.id == file_id))
		if record is None:
			raise HTTPException(status_code=404, detail=f"File '{file_id}' not found")
		return record


def _path_candidates(raw_path: str | None) -> list[Path]:
	if not raw_path or not raw_path.strip():
		return []

	raw = Path(raw_path.strip()).expanduser()
	candidates: list[Path] = [raw]

	if raw.is_absolute():
		candidates.append(raw.resolve(strict=False))
	else:
		cwd_candidate = (Path.cwd() / raw).expanduser()
		candidates.extend([
			cwd_candidate,
			cwd_candidate.resolve(strict=False),
		])

		try:
			cfg = get_config()
			default_dir = Path(cfg.download.default_dir).expanduser()
			default_candidate = default_dir / raw
			candidates.extend([
				default_candidate,
				default_candidate.resolve(strict=False),
			])
		except Exception:
			pass

	seen: set[str] = set()
	unique: list[Path] = []
	for candidate in candidates:
		key = str(candidate)
		if key in seen:
			continue
		seen.add(key)
		unique.append(candidate)

	return unique


async def _delete_candidates(candidates: list[Path]) -> None:
	for path in candidates:
		if not path.exists():
			continue

		if not path.is_file():
			raise HTTPException(
				status_code=409,
				detail=f"Path '{path}' exists but is not a file; refusing delete.",
			)

		try:
			await asyncio.to_thread(path.unlink)
		except OSError as exc:
			raise HTTPException(
				status_code=409,
				detail=f"Failed to delete file '{path}': {exc}",
			) from exc


def _resolve_destination_root(file_type: str) -> Path:
	try:
		cfg = get_config()
		normalized = (file_type or "").strip().lower()

		if normalized in {"video", "audio"}:
			root = cfg.intelligence.media_folder
		elif normalized in {"document", "doc", "docs"}:
			root = cfg.intelligence.docs_folder
		elif normalized in {"archive", "archives"}:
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


@router.get("", response_model=list[FileRecordResponse])
async def list_files(
	file_type: str | None = Query(default=None, alias="type"),
	limit: int = Query(default=100, ge=1, le=1000),
) -> list[FileRecordResponse]:
	stmt = select(FileRecord).order_by(FileRecord.created_at.desc()).limit(limit)

	if file_type:
		stmt = stmt.where(func.lower(FileRecord.file_type) == file_type.strip().lower())

	async with async_session() as session:
		rows = await session.scalars(stmt)
		records = list(rows.all())

	return [_serialize(record) for record in records]


@router.get("/{file_id}", response_model=FileRecordResponse)
async def get_file(file_id: str) -> FileRecordResponse:
	record = await _load_file_or_404(file_id)
	return _serialize(record)


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(file_id: str) -> Response:
	record = await _load_file_or_404(file_id)
	await _delete_candidates(_path_candidates(record.file_path))

	async with async_session() as session:
		row = await session.scalar(select(FileRecord).where(FileRecord.id == file_id))
		if row is not None:
			await session.delete(row)
			await session.commit()

	return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{file_id}/organize", response_model=FileRecordResponse)
async def organize_file(file_id: str) -> FileRecordResponse:
	record = await _load_file_or_404(file_id)
	source = Path(record.file_path).expanduser().resolve()

	if not source.exists():
		raise HTTPException(
			status_code=404,
			detail=f"Source file not found on disk: '{source}'",
		)

	if not source.is_file():
		raise HTTPException(
			status_code=409,
			detail=f"Source path '{source}' is not a regular file.",
		)

	date_subdir = datetime.utcnow().strftime("%Y/%m")
	destination_dir = _resolve_destination_root(record.file_type) / date_subdir
	destination_dir.mkdir(parents=True, exist_ok=True)

	destination = _unique_destination(destination_dir / source.name)
	await asyncio.to_thread(shutil.move, str(source), str(destination))

	async with async_session() as session:
		row = await session.scalar(select(FileRecord).where(FileRecord.id == file_id))
		if row is None:
			raise HTTPException(status_code=404, detail=f"File '{file_id}' not found")

		row.file_path = str(destination)
		row.filename = destination.name
		row.organized = True
		await session.commit()
		await session.refresh(row)

	return _serialize(row)
