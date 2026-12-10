"""pyfilebrowser-sdk 标准用法 Demo."""

import os
import time

import requests

from pyfilebrowser import FileBrowserError, PyFileBrowserSDK

BASE = os.getenv("FB_BASE_URL", "https://<your-filebrowser-host>")
USERNAME = os.getenv("FB_USERNAME", "<username>")
PASSWORD = os.getenv("FB_PASSWORD", "<password>")
CLEANUP = os.getenv("FB_CLEANUP") == "1"


def main():
    # 1. 登录
    sdk = PyFileBrowserSDK.create(BASE, USERNAME, PASSWORD)
    print("登录成功:", {
        "initialized": sdk.is_initialized(),
        "base_url": sdk.get_base_url(),
        "token_prefix": (sdk.auth.token or "")[:16] + "...",
    })

    # 2. 列目录
    root = sdk.files.list("/")
    print("根目录:", [f"{'[D]' if i['isDir'] else '[F]'} {i['name']}" for i in root["items"]])

    # 3. 建目录（已修正尾斜杠）
    demo_root = f"/egou-py-demo-{int(time.time())}"
    sdk.files.mkdir(f"{demo_root}/dirA")
    sdk.files.mkdir(f"{demo_root}/dirB")
    print("dirA.isDir =", sdk.files.info(f"{demo_root}/dirA")["isDir"])

    # 4. 单文件上传（带进度回调）
    def on_progress(sent: int, total: int):
        print(f"  progress: {sent}/{total} ({sent * 100 // total}%)")

    sdk.files.upload(
        f"{demo_root}/dirA/sample.txt",
        "hello from pyfilebrowser-sdk",
        override=True,
        on_progress=on_progress,
    )
    print("单文件上传成功")

    # 5. 多目录并发上传（含自动创建深层父目录 + 每项进度回调）
    results = sdk.files.upload_many([
        {"remote_path": f"{demo_root}/dirA/one.txt", "content": b"one"},
        {"remote_path": f"{demo_root}/dirB/two.txt", "content": "two"},
        {"remote_path": f"{demo_root}/auto/nested/three.txt", "content": b"three"},
    ], concurrency=3, on_progress=lambda path, sent, total: None)
    print("并发上传结果:", [(r.remote_path, r.ok, f"{r.sent}/{r.total}") for r in results])
    for directory in ("dirA", "dirB", "auto/nested"):
        items = sdk.files.list(f"{demo_root}/{directory}")["items"]
        print(f"  {directory}:", [(i["name"], i["size"]) for i in items])

    # 6. 下载
    content = sdk.files.download(f"{demo_root}/dirA/sample.txt")
    print("下载内容:", content.decode())

    # 7. 鉴权下载地址（非公开链接）
    raw_url = sdk.files.get_raw_url(f"{demo_root}/dirA/sample.txt")
    print("鉴权下载地址:", raw_url)
    response = requests.get(raw_url, headers={"X-Auth": sdk.auth.token}, timeout=30)
    print("带鉴权访问状态:", response.status_code)
    print("浏览器访问可设置 cookie:", "auth=<token>")

    # 8. 带时限的公开下载地址（无需登录，过期自动失效）
    share = None
    try:
        share = sdk.shares.create_public_download(
            f"{demo_root}/dirA/sample.txt", expires=1, unit="hours"
        )
        print("公开下载直链:", share["public_download_url"])
        print("过期时间(UTC):", share["expire_at"])
        print("Web 分享页面:", share["share_url"])
        # 匿名访问（不带任何鉴权）
        anon = requests.get(share["public_download_url"], timeout=30)
        print("匿名下载状态:", anon.status_code, "内容:", anon.content.decode())
    except FileBrowserError as exc:
        print("分享创建失败:", exc)

    if share and share.get("hash"):
        sdk.shares.delete(share["hash"])
        print("已删除测试分享:", share["hash"])

    if CLEANUP:
        sdk.files.delete(demo_root)
        print("已清理:", demo_root)


if __name__ == "__main__":
    main()
