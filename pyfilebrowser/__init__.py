"""pyfilebrowser-sdk: Python SDK for FileBrowser file services."""

from __future__ import annotations

import os
from typing import Optional

from .client import (
    AuthModule,
    FilesModule,
    HttpClient,
    SharesModule,
    UploadResult,
    UsersModule,
)
from .errors import FileBrowserError
from .resumable import ResumableModule, ResumableUploadResult
from .utils import encode_remote_path

__version__ = "1.1.1"

__all__ = [
    "PyFileBrowserSDK",
    "FileBrowserSDK",
    "Client",
    "AuthModule",
    "FilesModule",
    "SharesModule",
    "UsersModule",
    "ResumableModule",
    "HttpClient",
    "FileBrowserError",
    "UploadResult",
    "ResumableUploadResult",
    "encode_remote_path",
    "__version__",
]


class PyFileBrowserSDK:
    """Main SDK entry point."""

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        checkpoint_dir: Optional[str] = None,
        timeout: int = 60,
    ):
        self._base_url = base_url.rstrip("/")
        self._http = HttpClient(self._base_url, username, password, timeout=timeout)
        self._checkpoint_dir = checkpoint_dir
        self._initialized = False

        self.auth = AuthModule(self._http)
        self.files = FilesModule(self._http)
        self.shares = SharesModule(self._http)
        self.users = UsersModule(self._http)
        self.resumable = ResumableModule(self)

    @classmethod
    def create(
        cls,
        base_url: str,
        username: str,
        password: str,
        checkpoint_dir: Optional[str] = None,
        timeout: int = 60,
    ) -> "PyFileBrowserSDK":
        sdk = cls(base_url, username, password, checkpoint_dir=checkpoint_dir, timeout=timeout)
        sdk.init()
        return sdk

    def init(self) -> "PyFileBrowserSDK":
        """Log in and store the token in memory."""
        self._http.login()
        self._initialized = True
        return self

    def is_initialized(self) -> bool:
        return self._initialized

    def get_base_url(self) -> str:
        return self._base_url

    @property
    def checkpoint_dir(self) -> str:
        return self._checkpoint_dir or os.path.join(os.getcwd(), ".pyfilebrowser-checkpoints")

    @property
    def base_url(self) -> str:
        return self._base_url


# Friendly aliases
FileBrowserSDK = PyFileBrowserSDK
Client = PyFileBrowserSDK
