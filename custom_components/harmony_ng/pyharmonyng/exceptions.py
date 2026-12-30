"""Exceptions raised by pyharmonyng."""

from __future__ import annotations


class HarmonyNgError(Exception):
    """Base class for every pyharmonyng error."""


class HarmonyNgConnectionError(HarmonyNgError):
    """The Hub could not be reached, or the connection dropped."""


class HarmonyNgAuthError(HarmonyNgError):
    """The Hub refused the credentials."""


class HarmonyNgBusyError(HarmonyNgError):
    """The Hub refused because something runs (HTTP 409 or a busy acknowledgement).

    `status` is the Hub's own reason when it gives one: `busy` while a firmware
    update runs, `activity_switch` while an activity switch holds an update back.
    """

    def __init__(self, message: str, *, status: str | None = None) -> None:
        """Store the Hub's error text and its reason, when there is one."""
        super().__init__(message)
        self.status = status


class HarmonyNgApiError(HarmonyNgError):
    """The Hub answered with an error.

    `status` is the Hub's own reason when it gives one: `source_unread` when a release
    check could not read the update source. An error page of a proxy has none.
    """

    def __init__(self, message: str, *, code: int | None = None, status: str | None = None) -> None:
        """Store the Hub's error text, the status code and its reason, when there is one."""
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


class HarmonyNgUnsupportedError(HarmonyNgError):
    """The firmware predates the API this library speaks."""


class HarmonyNgProtocolError(HarmonyNgError):
    """The Hub sent something the protocol does not allow."""
