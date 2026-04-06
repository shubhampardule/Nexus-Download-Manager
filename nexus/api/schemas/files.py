from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class FileRecordResponse(BaseModel):
	id: str
	task_id: str
	filename: str
	file_path: str
	file_type: str
	size_bytes: int
	organized: bool
	created_at: datetime
