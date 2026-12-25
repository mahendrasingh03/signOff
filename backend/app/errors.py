from typing import Any


class AppError(Exception):
    """An expected failure that maps to one consistent JSON error body."""

    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def not_found(what: str) -> AppError:
    return AppError(404, "not_found", f"{what} not found")


def conflict(message: str) -> AppError:
    return AppError(409, "conflict", message)


def forbidden(message: str = "You do not have permission to do that") -> AppError:
    return AppError(403, "forbidden", message)


def unauthorized(message: str = "Sign in to continue") -> AppError:
    return AppError(401, "unauthorized", message)


def invalid(message: str, details: Any = None) -> AppError:
    return AppError(422, "invalid", message, details)
