from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "road-damage-api"
    debug: bool = False

    postgres_user: str 
    postgres_password: str 
    postgres_db: str 
    postgres_host: str 
    postgres_port: int 

    admin_api_key: str
    demo_api_key: str

    
    model_path: str = "best.onnx"
    model_confidence_threshold: float = 0.25
    model_imgsz: int = 640
    max_upload_bytes: int = 1 * 1024 * 1024  # 1 MB
    max_image_pixels: int = 16_000_000

    # Dataset labeling limits
    max_dataset_zip_bytes: int = 50 * 1024 * 1024
    max_dataset_uncompressed_bytes: int = 100 * 1024 * 1024
    max_dataset_images: int = 100
    max_dataset_image_bytes: int = 5 * 1024 * 1024
    dataset_storage_dir: str = "data/datasets"

    database_url_override: str | None = Field(
        default=None,
        validation_alias="DATABASE_URL",
    )

    @field_validator("debug", mode="before")
    @classmethod
    def parse_debug_mode(cls, value: object) -> object:
        """Treat deployment and warning-level labels as a disabled debug flag."""
        if isinstance(value, str) and value.strip().lower() in {
            "release",
            "production",
            "warn",
            "warning",
        }:
            return False
        return value

    @property
    def database_url(self) -> str:
        if self.database_url_override:
            return self.database_url_override
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
