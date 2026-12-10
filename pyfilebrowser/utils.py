from urllib.parse import quote


def encode_remote_path(path: str) -> str:
    """Encode each path segment, matching FileBrowser's JS encodePath helper."""
    normalized = path if path.startswith("/") else "/" + path
    segments = normalized.split("/")
    return "/".join([""] + [quote(segment, safe="") for segment in segments[1:]])
