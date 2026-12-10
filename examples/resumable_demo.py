"""pyfilebrowser-sdk 分片续传 Demo.

用法:
    python examples/resumable_demo.py ./big.bin /demo/big.bin

中断后（Ctrl+C / 断网 / 进程退出）重新运行同一命令，会从 Upload-Offset 继续。
checkpoint 默认保存在 ./.pyfilebrowser-checkpoints/，请勿删除。
"""

import os
import sys

from pyfilebrowser import FileBrowserError, PyFileBrowserSDK

BASE = os.getenv("FB_BASE_URL", "https://<your-filebrowser-host>")
USERNAME = os.getenv("FB_USERNAME", "<username>")
PASSWORD = os.getenv("FB_PASSWORD", "<password>")
CHECKPOINT_DIR = os.getenv("FB_CHECKPOINT_DIR") or None


def main():
    if len(sys.argv) != 3:
        print("用法: python examples/resumable_demo.py <本地文件> <远端绝对路径>")
        print("示例: python examples/resumable_demo.py ./big.bin /demo/big.bin")
        sys.exit(2)

    local_file, remote_path = sys.argv[1], sys.argv[2]

    # 进程重启后 token 失效，重新创建 SDK 即重新登录
    sdk = PyFileBrowserSDK.create(
        BASE,
        USERNAME,
        PASSWORD,
        checkpoint_dir=CHECKPOINT_DIR,
    )

    print("开始分片上传:", {"local_file": local_file, "remote_path": remote_path})

    def progress(sent, total):
        percent = sent * 100 // total
        if percent % 10 == 0:
            print(f"进度 {sent}/{total} ({percent}%)")

    result = sdk.resumable.upload(
        local_file,
        remote_path,
        chunk_size=10 * 1024 * 1024,
        on_progress=progress,
    )
    print("上传完成:", result)
    print("鉴权下载地址:", result.download_url)


if __name__ == "__main__":
    try:
        main()
    except FileBrowserError as exc:
        print("上传失败:", exc)
        print("checkpoint 已保留，重新运行同一命令可续传。")
        raise
