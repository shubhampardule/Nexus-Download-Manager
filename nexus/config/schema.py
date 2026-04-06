from pydantic import BaseModel


class ServerConfig(BaseModel):
	host: str = "0.0.0.0"
	port: int = 8080
	api_key: str = ""


class Aria2Config(BaseModel):
	host: str = "localhost"
	port: int = 6800
	rpc_secret: str = ""


class DownloadConfig(BaseModel):
	default_dir: str = "~/Downloads/nexus"
	max_concurrent: int = 5
	global_bandwidth_kbps: int | None = None
	active_window_start: str | None = None
	active_window_end: str | None = None


class SchedulerConfig(BaseModel):
	timezone: str = "Asia/Kolkata"


class IntelligenceConfig(BaseModel):
	auto_organize: bool = True
	media_folder: str = "~/Downloads/nexus/media"
	docs_folder: str = "~/Downloads/nexus/docs"
	archive_folder: str = "~/Downloads/nexus/archive"
	other_folder: str = "~/Downloads/nexus/other"


class AppConfig(BaseModel):
	server: ServerConfig
	aria2: Aria2Config
	download: DownloadConfig
	scheduler: SchedulerConfig
	intelligence: IntelligenceConfig
