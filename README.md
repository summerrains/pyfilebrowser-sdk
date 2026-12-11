# pyfilebrowser-sdk

FileBrowser 文件服务的 Python SDK。功能与 Node 版 `egouploder-sdk` 对齐：登录、列目录、正确建目录、单文件上传、多目录并发上传、下载、鉴权地址、分享，以及基于 TUS 的断点续传。

> `egouploder-sdk-1.0.0.tgz` 是 Node.js/npm 包，Python 不能通过 pip 安装或直接调用，因此本包是独立实现的 Python 版本。
>
> **v1.1.0 新增**：① 带时限的公开下载直链 `shares.create_public_download()` / `public_download_url()`（匿名可访问，过期自动 404）；② 普通上传与并发上传的进度回调 `on_progress`。

## 安装

```bash
pip install pyfilebrowser-sdk
# 或从本地 wheel
pip install dist/pyfilebrowser_sdk-1.1.1-py3-none-any.whl
```

Python ≥ 3.8，依赖：`requests>=2.28`。

## 快速开始

```python
from pyfilebrowser import PyFileBrowserSDK

sdk = PyFileBrowserSDK.create(
    base_url="https://upload.cnomnibot.com",  # 不要带 /api/login
    username="18800001111",
    password="@18800001111",
)

print(sdk.files.list("/")["items"])
```

导入名是 `pyfilebrowser`（分发包名是 `pyfilebrowser-sdk`）。同时提供别名 `FileBrowserSDK`、`Client`。

---

## API 参考

### 1. 实例

| 方法 / 属性 | 说明 |
|---|---|
| `PyFileBrowserSDK.create(base_url, username, password, checkpoint_dir=None, timeout=60)` | 创建实例并登录，推荐入口 |
| `sdk.init()` | 手动登录 |
| `sdk.is_initialized()` | 是否已登录 |
| `sdk.get_base_url()` | base URL |
| `sdk.checkpoint_dir` | 续传 checkpoint 目录，默认 `./.pyfilebrowser-checkpoints` |
| `sdk.auth` | 鉴权模块 |
| `sdk.files` | 文件模块 |
| `sdk.resumable` | 断点续传模块 |
| `sdk.shares` | 分享模块 |
| `sdk.users` | 用户管理（需 admin） |

### 2. `sdk.auth`

| 方法 | 说明 |
|---|---|
| `login(username, password) -> str` | `POST /api/login`，返回 JWT |
| `logout()` | 清空内存 token |
| `token` / `get_token()` | 当前 token |

后续请求自动带 `X-Auth` 头；遇到 401 会自动重新登录并重试一次。

### 3. `sdk.files`

| 方法 | HTTP | 说明 |
|---|---|---|
| `list(path='/') -> dict` | `GET /api/resources<path>` | 列目录 / 取元数据 |
| `info(path) -> dict` | 同上 | `list` 的别名 |
| `upload(remote_path, content, override=False, on_progress=None, chunk_size=65536)` | `POST /api/resources<path>?override=true` | 整文件上传，`content` 可为 `bytes`/`str`/文件对象；`on_progress(sent, total)` 在发送每个数据块时回调 |
| `upload_many(items, concurrency=4, on_progress=None) -> List[UploadResult]` | 多次 POST | 多目录并发上传；`on_progress(remote_path, sent, total)` 逐块回调 |
| `mkdir(path)` | `POST /api/resources<path>/?override=false` | **已修正尾斜杠**，服务端自动补建父目录 |
| `mkdirp(path)` | 同上 | `mkdir` 别名 |
| `download(path) -> bytes` | `GET /api/raw<path>` | 下载内容 |
| `download_stream(path, chunk_size=65536) -> Iterator[bytes]` | `GET /api/raw<path>` | 流式下载 |
| `delete(path)` | `DELETE /api/resources<path>` | 删除 |
| `move(src, dest, override=False, rename=False)` | `PATCH ...?action=rename` | 移动/重命名 |
| `copy(src, dest, override=False, rename=False)` | `PATCH ...?action=copy` | 复制 |
| `get_raw_url(path, inline=True) -> str` | — | 拼接鉴权下载地址（**非公开链接**） |
| `get_web_url(path) -> str` | — | Web UI 地址，需登录 |

`upload_many` 的 `items` 格式：

```python
[
    {"remote_path": "/a/1.txt", "content": b"...", "override": False},
    {"remote_path": "/b/2.txt", "content": "..."},
]
```

返回项 `UploadResult(remote_path, ok, error, sent, total)`，`sent`/`total` 是本项实际发送的字节数与总字节数。

普通上传进度回调示例：

```python
def on_progress(sent: int, total: int):
    print(f"上传中 {sent}/{total} ({sent * 100 // total}%)")

sdk.files.upload("/a/big.bin", open("big.bin", "rb"), on_progress=on_progress)

# 多目录并发时回调多一个路径参数
sdk.files.upload_many(
    [{"remote_path": "/x/1.bin", "content": b"..."},
     {"remote_path": "/y/2.bin", "content": b"..."}],
    on_progress=lambda path, sent, total: print(path, sent, total),
)
```

> 进度回调基于流式 reader 统计实际写入请求体的字节数；`resumable.upload()` 也有同签名的 `on_progress(sent, total)`，用于分片续传进度。

### 4. `sdk.resumable`（TUS 断点续传）

服务端要求：FileBrowser v2.63+，暴露 `TusSettings`，端点 `/api/tus/<path>`。

| 方法 | 说明 |
|---|---|
| `upload(local_file, remote_path, chunk_size=10MiB, override=True, checkpoint_dir=None, on_progress=None) -> ResumableUploadResult` | 上传；若 checkpoint 存在则续传 |
| `create_upload(local_file, remote_path, chunk_size=10MiB, override=True, checkpoint_dir=None) -> dict` | 仅创建 TUS 上传与 checkpoint，返回 `upload_url / offset / size / resumed`，不传数据 |

```python
result = sdk.resumable.upload(
    "./big.bin",
    "/videos/big.bin",
    chunk_size=5 * 1024 * 1024,
    on_progress=lambda sent, total: print(f"{sent}/{total}"),
)
print(result.resumed, result.upload_url, result.download_url)
```

恢复机制：

1. `create_upload` 向 `/api/tus/<path>?override=<bool>` 发送 `POST`，带 `Tus-Resumable: 1.0.0`、`Upload-Length`、`Upload-Metadata`，从 `Location` 取上传 URL，并写入本地 checkpoint JSON。
2. 下次调用时若有 checkpoint，先 `HEAD` 上传 URL 拿到 `Upload-Offset`，从该偏移继续 `PATCH`（`Content-Type: application/offset+octet-stream`）。
3. 本服务端不支持 TUS termination（`DELETE` 返回 404），所以 SDK 不发送终止请求；中断后直接重跑同一命令即可。
4. 上传完成后校验远端大小并删除 checkpoint。

`ResumableUploadResult` 字段：`remote_path`、`size`、`upload_url`、`download_url`、`resumed`、`conflicts_resolved`（本次触发 409 并成功重同步的次数）。

#### 409 自适应（v1.1.1 新增）

FileBrowser 在两种情况下返回 `409 Conflict`：

1. **偏移不一致**：客户端 `Upload-Offset` 与服务端临时文件实际大小不等，服务端报 `409 file size doesn't match the provided offset`；
2. **文件已存在**：`POST /api/tus/<path>?override=false` 目标已存在。

SDK 对两者统一采用「收到 409 先 `HEAD` 拿服务端 `Upload-Offset`，以服务端偏移为准续传」：

| 触发点 | 处理 |
|---|---|
| `PATCH` 收到 409 | 立即 `HEAD` 上传 URL 取权威 `Upload-Offset`，`seek` 到该偏移后继续传；`conflicts_resolved` 计数，超过 5 次仍冲突才报错 |
| `POST` 创建收到 409 | `HEAD ${base_url}/api/tus/<path>`：返回 200 + offset 说明存在未完成上传，直接续传；返回 404 说明文件真的已存在，抛出带 `override=True` 提示的清晰错误 |
| checkpoint 里的上传已失效 | `HEAD` 404 时丢弃陈旧 checkpoint 并重新创建，不再直接崩 |

实测覆盖：注入错误偏移触发 409 后自动重同步完成（`conflicts_resolved=1`，文件逐字节一致）、POST 409 识别未完成上传并续传、文件已存在给出明确错误、正常中断续传回归、陈旧 checkpoint 兜底。

> 服务端 `HEAD` 返回 `Upload-Offset` 才是唯一可信的进度来源；不要用本地记录的偏移直接重试 PATCH。

### 5. `sdk.shares`

| 方法 | 说明 |
|---|---|
| `list() -> List[dict]` | `GET /api/shares` |
| `get(hash) -> dict` | 先 `/api/shares/<hash>`，404/405/501 时回退 `/api/share/<hash>` |
| `create(path, expires=None, unit=None, password=None) -> dict` | 先 `/api/shares`，失败回退 `/api/share<path>`；返回值已附带下方所有地址与过期字段 |
| `create_public_download(path, expires=24, unit='hours', password=None, filename=None) -> dict` | 一步创建带时限的公开下载分享，返回可直接分发的地址 |
| `delete(hash)` | 同样带回退；**幂等**，已过期/已删除的分享（404）不报错 |
| `share_url(hash) -> str` | `${base_url}/share/<hash>` —— Web 页面地址，**不是**下载地址 |
| `public_download_url(hash, filename=None, inline=False) -> str` | `${base_url}/api/public/dl/<hash>[/<filename>]` —— **无鉴权公开下载直链**，过期后 404 |
| `public_info_url(hash) -> str` | `${base_url}/api/public/share/<hash>` —— 公开元信息，过期后 404 |

#### 带时限的公开下载地址（实测通过）

服务端分享对象含 `expire`（Unix 秒）字段。`create()` / `create_public_download()` 返回的 dict 额外附带：

| 字段 | 含义 |
|---|---|
| `public_download_url` | 匿名可访问的下载直链，无需 `X-Auth` / cookie |
| `public_info_url` | 匿名元信息地址（文件名、大小等） |
| `share_url` | Web 分享页面 |
| `expire_ts` / `expire_at` | 过期时间戳与 ISO-8601 UTC 时间 |

```python
share = sdk.shares.create_public_download(
    "/reports/2026.pdf",
    expires=2, unit="hours",   # 2 小时后失效
)
print(share["public_download_url"])  # 发给任何人，无需登录即可下载
print(share["expire_at"])            # '2026-12-10T04:23:00+00:00'

# 对方（匿名）下载
import requests
r = requests.get(share["public_download_url"])
# 过期后服务端返回 404，地址自动失效
```

实测链路（`upload.cnomnibot.com`，v2.63.23）：

- 创建 `expires=3, unit=seconds` 分享 → `GET /api/public/dl/<hash>` 返回 **200** 且内容逐字节一致；
- 等待过期后 → 同一地址返回 **404**，`/api/public/share/<hash>` 同样 404，服务端自动清除该分享；
- `expires/unit` 由 `POST /api/share<path>?expires=N&unit=unit` 写入（body 同步带 `password/expires/unit`），`unit` 取 `'seconds'/'minutes'/'hours'/'days'`。

> 注意：`/share/<hash>` 是前端 HTML 页面，任何时候都返回 200，不能用于判断是否过期；判断公开有效性请用 `/api/public/dl/<hash>` 或 `/api/public/share/<hash>`。本账号 `perm.share=false`，`POST /api/shares` 返回 404，SDK 自动回退到 `/api/share<path>` 成功创建。

### 6. `sdk.users`

`list()` / `get(user_id)` / `create(payload)` / `update(user_id, payload)` / `delete(user_id)`，需 admin 权限。

### 7. 异常

```python
from pyfilebrowser import FileBrowserError

try:
    sdk.files.upload("/x.txt", b"data")
except FileBrowserError as exc:
    print(exc.status, exc.message)
```

导出：`PyFileBrowserSDK`、`FileBrowserSDK`、`Client`、`AuthModule`、`FilesModule`、`ResumableModule`、`SharesModule`、`UsersModule`、`HttpClient`、`FileBrowserError`、`UploadResult`、`ResumableUploadResult`、`encode_remote_path`。

---

## 行为说明

| 场景 | 说明 |
|---|---|
| 建目录 | Node 版 `filebrowser-sdk.mkdir()` 缺尾斜杠会创建空文件；本包 `mkdir()` 已补 `/` |
| 多目录 | 无服务端批量 API；`upload_many()` 用线程池并发调用单文件上传，服务端自动创建缺失父目录 |
| 下载地址 | `get_raw_url()` 需要 `X-Auth` 头或 `auth=<token>` cookie，不是公开链接；公开且**带过期时间**的下载用 `shares.create_public_download()` 返回的 `public_download_url`，过期后自动 404 |
| 断点续传 | 服务端 TUS；本包保存 upload URL 到 checkpoint，跨进程从 `Upload-Offset` 续传 |
| 重复上传 | 不带 `override=True` 且文件已存在时服务端返回 409；续传模块会自动 `HEAD` 判断是否存在可续传的未完成上传，否则给出 `override=True` 提示 |
| 续传 409 | 偏移不一致时自动 `HEAD` 取服务端 `Upload-Offset` 重同步后续传，不再直接失败 |

---

## Demo

```bash
export FB_BASE_URL=https://upload.cnomnibot.com
export FB_USERNAME=18800001111
export FB_PASSWORD='@18800001111'

python examples/demo.py
python examples/resumable_demo.py ./big.bin /demo/big.bin
```

- `examples/demo.py`：登录、列目录、建目录、单文件上传、多目录并发上传、下载、鉴权地址、分享创建/删除。
- `examples/resumable_demo.py`：TUS 分片上传；按 `Ctrl+C` 或断网中断后重新运行同一命令，会从断点继续。

> Windows Git Bash 下以 `/xxx` 开头的远端路径会被自动转换成 Windows 路径。请在命令前加 `MSYS_NO_PATHCONV=1`，并把 Python 脚本路径写成 Windows 风格，例如：
>
> ```bash
> MSYS_NO_PATHCONV=1 python D:/FileBrowser/pyfilebrowser-sdk/examples/resumable_demo.py ./big.bin /demo/big.bin
> ```

## 发布到 PyPI

包已发布：https://pypi.org/project/pyfilebrowser-sdk/1.1.0/

```bash
pip install pyfilebrowser-sdk
```

### 后续更新一键发布

凭据保存在本机 `~/.pypirc`（`username=__token__`，`password=pypi-...`），项目代码与文档中不含任何 token。以后代码有更新时，在项目根目录运行：

```bash
python publish.py              # patch 版本 +1 (1.1.0 -> 1.1.1) 并自动升版/构建/上传/验证
python publish.py 1.2.0        # 发布指定版本
python publish.py --dry-run 1.2.0   # 只升版+构建+校验, 不上传
```

`publish.py` 会自动：同步 `pyproject.toml` / `__init__.py` / README 中的版本号 → 清理旧产物 → 重建 wheel + sdist → `twine check` → 从 `~/.pypirc` 读取凭据上传 → 轮询 PyPI 确认文件上线。

## License

MIT
