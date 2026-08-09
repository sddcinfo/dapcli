"""User-facing exception type for the dap CLI."""

from __future__ import annotations

import sys

import click


class DapError(click.ClickException):
    """A dap-cli error with a clean, actionable message.

    Click catches this and prints ``Error: <message>`` then exits with
    code 1, without showing a Python traceback. Use this for any
    failure that the operator is responsible for resolving (missing
    config, bad credentials, upstream HTTP errors) and let unexpected
    bugs (programming errors) raise normally so they show a traceback.
    """

    def __init__(self, message: str, *, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code

    def show(self, file=None) -> None:
        file = file or sys.stderr
        click.echo(f"Error: {self.message}", file=file)
