from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    bot_token: SecretStr
    owner_id: int = 0
    data_dir: Path = Path('data')
    digest_hour: int = 9
    timezone: str = 'Europe/Moscow'
    log_level: str = 'INFO'
    api_host: str = '127.0.0.1'
    api_port: int = 8080
    miniapp_url: str = ''
    cookie_secure: bool = True
    shared_reads: bool = True

    @property
    def db_path(self) -> Path:
        return self.data_dir / 'inbox.db'
