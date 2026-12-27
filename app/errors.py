class ShopError(Exception):
    """A request we refuse on purpose. The message is safe to show to the user or the AI."""

    def __init__(self, code: str, message: str, http_status: int = 400):
        super().__init__(message)
        self.code, self.message, self.http_status = code, message, http_status
