"""Input the database can't store is the caller's mistake, so answer 400 instead of 500.

Text with a NUL character is the usual case: it is valid in JSON and in addresses, but
Postgres refuses it. Scanners send it all the time, and each one used to look like a
server error in the logs.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

# SQLSTATE class 22, "data exception": the statement was fine, a value in it was not.
_BAD_VALUE = "22"


async def _database_error(_request: Request, exc: DBAPIError) -> JSONResponse:
    if str(getattr(exc.orig, "sqlstate", None) or "").startswith(_BAD_VALUE):
        return JSONResponse({"detail": "invalid_input"}, status_code=400)
    raise exc


def add_bad_input_handler(app: FastAPI) -> None:
    app.add_exception_handler(DBAPIError, _database_error)
