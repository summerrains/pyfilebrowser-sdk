"""Core client modules for pyfilebrowser-sdk."""

from __future__ import annotations

import io
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, BinaryIO, Callable, Dict, Iterator, List, Optional, Union
from urllib.parse import quote

import requests

from .errors import FileBrowserError
from .utils import encode_remote_path

Content = Union[bytes, str, BinaryIO]
ProgressCallback = Callable[[int, int], None]


@dataclass
class UploadResult:
    remote_path: str
    ok: bool
    error: Optional[Exception] = None
    sent: int = 0
    total: int = 0


class _ProgressReader:
    """Wrap bytes/str/BinaryIO in a file-like object that reports read progress."""

    def __init__(self, content: Content, on_progress: ProgressCallback):
        if isinstance(content, str):
            content = content.encode("utf-8")
        if isinstance(content, (bytes, bytearray)):
            stream: BinaryIO = io.BytesIO(content)
            total = len(content)
        else:
            stream = content  # type: ignore[assignment]
            total = _stream_size(stream)
        self._stream = stream
        self._total = total
        self._read = 0
        self._on_progress = on_progress

    def __len__(self) -> int:
        return self._total

    def read(self, size: int = -1) -> bytes:
        chunk = self._stream.read(size)
        if chunk:
            self._read += len(chunk)
            self._on_progress(self._read, self._total)
        return chunk


def _stream_size(stream: BinaryIO) -> int:
    """Best-effort byte length for a binary stream (seekable), else 0."""
    try:
        current = stream.tell()
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(current)
        return size
    except Exception:
        return 0


class HttpClient:
    """Thin requests wrapper: auth header, 401 auto-relogin, error wrapping."""

    def __init__(self, base_url: str, username: str, password: str, timeout: int = 60):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self.token: Optional[str] = None
        self._local = threading.local()

    @property
    def session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update({"Content-Type": "application/json"})
            self._local.session = session
        return session

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = dict(extra or {})
        if self.token:
            headers["X-Auth"] = self.token
        return headers

    @staticmethod
    def _message(response: requests.Response) -> str:
        try:
            return json.dumps(response.json(), ensure_ascii=False)
        except Exception:
            return response.text or f"{response.status_code} {response.reason}"

    def login(self, username: Optional[str] = None, password: Optional[str] = None) -> str:
        username = username or self.username
        password = password or self.password
        response = self.session.post(
            self.base_url + "/api/login",
            json={"username": username, "password": password},
            headers={"Content-Type": "application/json"},
            timeout=self.timeout,
        )
        if not response.ok:
            raise FileBrowserError(self._message(response), response.status_code)
        token = response.text.strip()
        if token.startswith('"') and token.endswith('"'):
            try:
                token = json.loads(token)
            except Exception:
                pass
        self.token = token
        return token

    def logout(self) -> None:
        self.token = None

    def full_request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Any] = None,
        data: Any = None,
        headers: Optional[Dict[str, str]] = None,
        stream: bool = False,
        allow_retry: bool = True,
        timeout: Optional[int] = None,
        **kwargs: Any,
    ) -> requests.Response:
        def do() -> requests.Response:
            return self.session.request(
                method,
                url,
                params=params,
                json=json_body,
                data=data,
                headers=self._headers(headers),
                timeout=timeout or self.timeout,
                stream=stream,
                **kwargs,
            )

        response = do()
        if (
            response.status_code == 401
            and allow_retry
            and not url.endswith("/api/login")
        ):
            self.login()
            response = do()
        if not response.ok:
            raise FileBrowserError(self._message(response), response.status_code)
        return response

    def request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        return self.full_request(method, self.base_url + path, **kwargs)

    def get_base_url(self) -> str:
        return self.base_url


class AuthModule:
    def __init__(self, http: HttpClient):
        self._http = http

    def login(self, username: str, password: str) -> str:
        return self._http.login(username, password)

    def logout(self) -> None:
        self._http.logout()

    @property
    def token(self) -> Optional[str]:
        return self._http.token

    def get_token(self) -> Optional[str]:
        return self._http.token


class FilesModule:
    def __init__(self, http: HttpClient):
        self._http = http

    def list(self, path: str = "/") -> Dict[str, Any]:
        return self._http.request("GET", "/api/resources" + encode_remote_path(path)).json()

    def info(self, path: str) -> Dict[str, Any]:
        return self.list(path)

    def upload(
        self,
        remote_path: str,
        content: Content,
        override: bool = False,
        on_progress: Optional[ProgressCallback] = None,
        chunk_size: int = 64 * 1024,
    ) -> None:
        """Upload a whole file in one POST. on_progress(sent, total) is called as bytes are read."""
        params = {"override": "true"} if override else None
        data: Any = content
        if on_progress:
            # requests streams the file-like object; chunk reads trigger progress callbacks
            class _Chunked(_ProgressReader):
                def read(self, size: int = -1) -> bytes:
                    return super().read(chunk_size if size < 0 else min(size, chunk_size))

            data = _Chunked(content, on_progress)
        self._http.request(
            "POST",
            "/api/resources" + encode_remote_path(remote_path),
            params=params,
            data=data,
            headers={"Content-Type": "application/octet-stream"},
        )

    def upload_many(
        self,
        items: List[Dict[str, Any]],
        concurrency: int = 4,
        on_progress: Optional[Callable[[str, int, int], None]] = None,
    ) -> List[UploadResult]:
        """Upload multiple files, possibly into different directories.

        on_progress(remote_path, sent, total) is called per file.
        """

        def task(item: Dict[str, Any]) -> UploadResult:
            remote = item["remote_path"]
            state = {"sent": 0, "total": 0}

            def progress(sent: int, total: int) -> None:
                state["sent"] = sent
                state["total"] = total
                if on_progress:
                    on_progress(remote, sent, total)

            try:
                self.upload(
                    remote,
                    item["content"],
                    bool(item.get("override", False)),
                    on_progress=progress,
                )
                return UploadResult(remote, True, sent=state["sent"], total=state["total"])
            except Exception as error:  # collect per-item failures
                return UploadResult(remote, False, error, sent=state["sent"], total=state["total"])

        workers = max(1, min(concurrency, len(items) or 1))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(task, item) for item in items]
            return [future.result() for future in futures]

    def mkdir(self, remote_path: str) -> None:
        """Create a directory. Trailing slash is required by FileBrowser v2.63+."""
        self._http.request(
            "POST",
            "/api/resources" + encode_remote_path(remote_path) + "/",
            params={"override": "false"},
            data=None,
            headers={"Content-Type": "application/json"},
        )

    def mkdirp(self, remote_path: str) -> None:
        """Alias of mkdir(). Missing parent directories are created by the server."""
        self.mkdir(remote_path)

    def download(self, remote_path: str) -> bytes:
        return self._http.request("GET", "/api/raw" + encode_remote_path(remote_path)).content

    def download_stream(
        self,
        remote_path: str,
        chunk_size: int = 64 * 1024,
    ) -> Iterator[bytes]:
        response = self._http.request(
            "GET",
            "/api/raw" + encode_remote_path(remote_path),
            stream=True,
        )

        def generator() -> Iterator[bytes]:
            try:
                for chunk in response.iter_content(chunk_size=chunk_size):
                    if chunk:
                        yield chunk
            finally:
                response.close()

        return generator()

    def delete(self, remote_path: str) -> None:
        self._http.request("DELETE", "/api/resources" + encode_remote_path(remote_path))

    def move(self, source: str, destination: str, override: bool = False, rename: bool = False) -> None:
        self._action(source, destination, "rename", override, rename)

    def copy(self, source: str, destination: str, override: bool = False, rename: bool = False) -> None:
        self._action(source, destination, "copy", override, rename)

    def _action(self, source: str, destination: str, action: str, override: bool, rename: bool) -> None:
        params: Dict[str, str] = {
            "action": action,
            "destination": encode_remote_path(destination),
        }
        if override:
            params["override"] = "true"
        if rename:
            params["rename"] = "true"
        self._http.request(
            "PATCH",
            "/api/resources" + encode_remote_path(source),
            params=params,
        )

    def get_raw_url(self, remote_path: str, inline: bool = True) -> str:
        """Authenticated raw URL. Needs X-Auth header or auth cookie."""
        suffix = "?inline=true" if inline else ""
        return self._http.get_base_url() + "/api/raw" + encode_remote_path(remote_path) + suffix

    def get_web_url(self, remote_path: str) -> str:
        """FileBrowser web UI URL (requires login)."""
        return self._http.get_base_url() + "/files" + encode_remote_path(remote_path)


def _is_fallback_status(error: Exception) -> bool:
    return isinstance(error, FileBrowserError) and error.status in (404, 405, 501)


class SharesModule:
    def __init__(self, http: HttpClient):
        self._http = http

    def list(self) -> List[Dict[str, Any]]:
        return self._http.request("GET", "/api/shares").json()

    def get(self, share_hash: str) -> Dict[str, Any]:
        from urllib.parse import quote

        try:
            return self._http.request("GET", "/api/shares/" + quote(share_hash, safe="")).json()
        except FileBrowserError as error:
            if not _is_fallback_status(error):
                raise
            return self._http.request("GET", "/api/share/" + quote(share_hash, safe="")).json()

    def create(
        self,
        path: str,
        expires: Optional[str] = None,
        unit: Optional[str] = None,
        password: Optional[str] = None,
    ) -> Dict[str, Any]:
        remote_path = path if path.startswith("/") else "/" + path
        params: Dict[str, str] = {}
        if expires is not None:
            params["expires"] = str(expires)
        if unit:
            params["unit"] = unit

        try:
            share = self._http.request(
                "POST",
                "/api/shares",
                params=params,
                json_body={"path": remote_path, "password": password},
            ).json()
        except FileBrowserError as error:
            if not _is_fallback_status(error):
                raise
            legacy_body: Dict[str, str] = {"password": password or ""}
            if expires is not None:
                legacy_body["expires"] = str(expires)
            if unit:
                legacy_body["unit"] = unit
            share = self._http.request(
                "POST",
                "/api/share" + encode_remote_path(remote_path),
                params=params,
                json_body=legacy_body,
            ).json()
        return self._enrich(share, filename=os.path.basename(remote_path.rstrip("/")))

    def delete(self, share_hash: str) -> None:
        """Delete a share. Idempotent: an expired/already-deleted share (404) is ignored."""
        from urllib.parse import quote

        try:
            self._http.request("DELETE", "/api/shares/" + quote(share_hash, safe=""))
        except FileBrowserError as error:
            if not _is_fallback_status(error) and error.status != 404:
                raise
            try:
                self._http.request("DELETE", "/api/share/" + quote(share_hash, safe=""))
            except FileBrowserError as fallback_error:
                if fallback_error.status != 404:
                    raise

    def share_url(self, share_hash: str) -> str:
        """Web UI page for the share (requires the share to be alive; always serves HTML)."""
        return self._http.get_base_url() + "/share/" + quote(share_hash, safe="")

    def public_download_url(
        self,
        share_hash: str,
        filename: Optional[str] = None,
        inline: bool = False,
    ) -> str:
        """Anonymous, no-auth DIRECT download URL. Returns 404 once the share expires.

        Endpoint verified on FileBrowser v2.63.23: GET /api/public/dl/<hash>[/<filename>].
        """
        url = self._http.get_base_url() + "/api/public/dl/" + quote(share_hash, safe="")
        if filename:
            url += "/" + quote(filename.lstrip("/"), safe="")
        if inline:
            url += "?inline=true"
        return url

    def public_info_url(self, share_hash: str) -> str:
        """Anonymous metadata endpoint: GET /api/public/share/<hash> (404 after expiry)."""
        return self._http.get_base_url() + "/api/public/share/" + quote(share_hash, safe="")

    def create_public_download(
        self,
        path: str,
        expires: Union[int, str] = 24,
        unit: str = "hours",
        password: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create a time-limited public share and return it enriched with usable URLs.

        Args:
            path: remote file/dir path.
            expires: lifetime value (e.g. 2, '2'); how it is interpreted depends on `unit`.
            unit: 'seconds' | 'minutes' | 'hours' | 'days'.
            password: optional share password.
            filename: optional display filename appended to the download URL.

        Returns the share dict plus: public_download_url, public_info_url, share_url,
        expire_at (ISO-8601 UTC) and expire_ts (Unix seconds).
        """
        share = self.create(path, expires=str(expires), unit=unit, password=password)
        return self._enrich(share, filename=filename)

    def _enrich(self, share: Dict[str, Any], filename: Optional[str] = None) -> Dict[str, Any]:
        result = dict(share)
        share_hash = str(result.get("hash", ""))
        result["share_url"] = self.share_url(share_hash)
        result["public_download_url"] = self.public_download_url(share_hash, filename)
        result["public_info_url"] = self.public_info_url(share_hash)
        expire = result.get("expire")
        if expire:
            try:
                ts = int(expire)
                result["expire_ts"] = ts
                result["expire_at"] = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
            except (TypeError, ValueError):
                pass
        return result


class UsersModule:
    def __init__(self, http: HttpClient):
        self._http = http

    def list(self) -> List[Dict[str, Any]]:
        return self._http.request("GET", "/api/users").json()

    def get(self, user_id: int) -> Dict[str, Any]:
        return self._http.request("GET", f"/api/users/{user_id}").json()

    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._http.request("POST", "/api/users", json_body=payload).json()

    def update(self, user_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        current = self.get(user_id)
        merged = {**current, **payload, "id": user_id}
        return self._http.request("PUT", f"/api/users/{user_id}", json_body=merged).json()

    def delete(self, user_id: int) -> None:
        self._http.request("DELETE", f"/api/users/{user_id}")
