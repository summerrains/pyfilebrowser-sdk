class FileBrowserError(Exception):
    """Error returned by the FileBrowser API."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.message = message
        self.status = status

    def __str__(self) -> str:  # pragma: no cover - trivial
        if self.status:
            return f"HTTP {self.status}: {self.message}"
        return self.message
