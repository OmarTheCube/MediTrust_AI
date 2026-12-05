"""Errors raised by the domain modules, each with the HTTP status the API answers with.

The domain modules (accounts.py, scheduling.py, review.py, ...) know nothing about HTTP. They raise one of
these, and the one handler in main.py turns it into {"detail": message} with the right status. So the rules
can be called from routers, background threads, maintenance commands and tests alike, and every router
reports a broken rule the same way.
"""


class DomainError(Exception):
    """A request the rules refuse. Subclasses set the HTTP status."""
    status = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class BadRequest(DomainError):
    """The request cannot be done now (a wrong or expired code, a step done out of order...)."""
    status = 400


class Unauthorized(DomainError):
    """Wrong credentials."""
    status = 401


class Forbidden(DomainError):
    """The caller may not do this."""
    status = 403


class NotFound(DomainError):
    status = 404


class Refused(DomainError):
    """The request conflicts with the current state of the record (already done, taken, in use...)."""
    status = 409


class Invalid(DomainError):
    """The request's data breaks a rule (a bad phone number, a missing reason...)."""
    status = 422


class TooMany(DomainError):
    """Too many attempts, or too soon after the last one."""
    status = 429
