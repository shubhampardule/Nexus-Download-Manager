from abc import ABC, abstractmethod


class BaseEngine(ABC):
	@abstractmethod
	async def can_handle(self, url: str) -> bool:
		"""Return True if this engine can download this URL."""

	@abstractmethod
	async def start(self, task_id: str, url: str, dest_dir: str) -> None:
		"""Start downloading. Must update DB task row with progress."""

	@abstractmethod
	async def pause(self, task_id: str) -> None: ...

	@abstractmethod
	async def resume(self, task_id: str) -> None: ...

	@abstractmethod
	async def cancel(self, task_id: str) -> None: ...

	@abstractmethod
	async def get_status(self, task_id: str) -> dict:
		...
