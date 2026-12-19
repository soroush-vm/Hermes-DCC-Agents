class PlatformError(Exception):
    pass


class NotFoundError(PlatformError):
    pass


class ValidationError(PlatformError):
    pass
