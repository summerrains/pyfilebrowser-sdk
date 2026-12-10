"""TUS resumable upload support for pyfilebrowser-sdk."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Callable, Dict, Optional

from .errors import FileBrowserError
from .utils import encode_remote_path


@dataclass
class ResumableUploadResult:
    remote_path: str
    size: int
    upload_url: str
    download_url: str
    resumed: bool


class ResumableModule:
    """Chunked upload with a local checkpoint of the TUS upload URL.

    FileBrowser v2.63+ exposes TUS at /api/tus/<path>?override=<bool>.
    The server does not implement TUS termination (DELETE returns 404), so this
    module never terminates an upload; an interrupted upload is resumed via HEAD
    Upload-Offset on the next call.
    """

    DEFAULT_CHUNK_SIZE = 10 * 1024 * 1024

    def __init__(self, sdk):
        self._sdk = sdk

    @property
    def _http(self):
        return self._sdk._http

    def _checkpoint_path(
        self,
        local_file: str,
        remote_path: str,
        checkpoint_dir: Optional[str] = None,
    ) -> str:
        stat = os.stat(local_file)
        source = "|".join(
            [
                self._sdk.get_base_url(),
                remote_path,
                str(stat.st_size),
                str(int(stat.st_mtime * 1000)),
                os.path.basename(local_file),
            ]
        )
        key = hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]
        directory = checkpoint_dir or self._sdk.checkpoint_dir
        os.makedirs(directory, exist_ok=True)
        return os.path.join(directory, key + ".json")

    @staticmethod
    def _read_checkpoint(path: str) -> Optional[Dict[str, object]]:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return json.load(handle)
        except Exception:
            return None

    @staticmethod
    def _write_checkpoint(path: str, data: Dict[str, object]) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)

    @staticmethod
    def _remove_checkpoint(path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            pass

    def _create_upload_url(
        self,
        remote_path: str,
        size: int,
        filename: str,
        override: bool,
    ) -> str:
        metadata = "filename " + base64.b64encode(filename.encode("utf-8")).decode("ascii")
        response = self._http.request(
            "POST",
            "/api/tus" + encode_remote_path(remote_path)
            + "?override=" + ("true" if override else "false"),
            data=b"",
            headers={
                "Tus-Resumable": "1.0.0",
                "Upload-Length": str(size),
                "Upload-Metadata": metadata,
                "Content-Type": "application/offset+octet-stream",
            },
        )
        location = response.headers.get("Location")
        if not location:
            raise FileBrowserError("TUS creation response has no Location header", response.status_code)
        if location.startswith("http://") or location.startswith("https://"):
            return location
        return self._sdk.get_base_url() + location

    def _head_offset(self, upload_url: str) -> int:
        response = self._http.full_request(
            "HEAD",
            upload_url,
            headers={"Tus-Resumable": "1.0.0"},
        )
        return int(response.headers.get("Upload-Offset", "0"))

    def _patch_chunk(self, upload_url: str, offset: int, chunk: bytes) -> int:
        response = self._http.full_request(
            "PATCH",
            upload_url,
            data=chunk,
            headers={
                "Tus-Resumable": "1.0.0",
                "Upload-Offset": str(offset),
                "Content-Type": "application/offset+octet-stream",
            },
        )
        return int(response.headers.get("Upload-Offset", str(offset + len(chunk))))

    def create_upload(
        self,
        local_file: str,
        remote_path: str,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        override: bool = True,
        checkpoint_dir: Optional[str] = None,
    ) -> Dict[str, object]:
        """Prepare an upload (and checkpoint), returning its offset. Does not transfer data."""
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")

        size = os.path.getsize(local_file)
        checkpoint_file = self._checkpoint_path(local_file, remote_path, checkpoint_dir)
        checkpoint = self._read_checkpoint(checkpoint_file)
        saved_url = checkpoint.get("upload_url") if checkpoint else None

        if saved_url:
            upload_url = str(saved_url)
            offset = self._head_offset(upload_url)
            resumed = True
        else:
            upload_url = self._create_upload_url(
                remote_path,
                size,
                os.path.basename(local_file),
                override,
            )
            self._write_checkpoint(
                checkpoint_file,
                {
                    "upload_url": upload_url,
                    "remote_path": remote_path,
                    "size": size,
                },
            )
            offset = 0
            resumed = False

        return {
            "upload_url": upload_url,
            "checkpoint_file": checkpoint_file,
            "offset": offset,
            "size": size,
            "resumed": resumed,
        }

    def upload(
        self,
        local_file: str,
        remote_path: str,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        override: bool = True,
        checkpoint_dir: Optional[str] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> ResumableUploadResult:
        """Upload a file, resuming from the saved upload URL when available."""
        state = self.create_upload(
            local_file,
            remote_path,
            chunk_size=chunk_size,
            override=override,
            checkpoint_dir=checkpoint_dir,
        )
        upload_url = str(state["upload_url"])
        checkpoint_file = str(state["checkpoint_file"])
        size = int(state["size"])
        offset = int(state["offset"])
        resumed = bool(state["resumed"])

        with open(local_file, "rb") as handle:
            handle.seek(offset)
            while offset < size:
                chunk = handle.read(min(chunk_size, size - offset))
                if not chunk:
                    break
                offset = self._patch_chunk(upload_url, offset, chunk)
                if on_progress:
                    on_progress(offset, size)

        info = self._sdk.files.info(remote_path)
        remote_size = int(info.get("size", 0))
        if remote_size != size:
            raise FileBrowserError(
                f"Upload verification failed: remote={remote_size}, local={size}",
                0,
            )

        self._remove_checkpoint(checkpoint_file)
        return ResumableUploadResult(
            remote_path=remote_path,
            size=remote_size,
            upload_url=upload_url,
            download_url=self._sdk.files.get_raw_url(remote_path),
            resumed=resumed,
        )
