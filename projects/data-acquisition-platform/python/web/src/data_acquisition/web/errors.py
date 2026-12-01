from http import HTTPStatus
from typing import Any

from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException

from data_acquisition.shared.errors import (
    ConfigurationPersistenceError,
    DatabaseUnavailable,
    InvalidMeasurementUnit,
    MeasurementPersistenceError,
    SchemaVersionMismatch,
    UnknownProperty,
    UnknownSensorType,
    PlatformError,
)


HTTP_STATUS_BY_ERROR: dict[type[PlatformError], HTTPStatus] = {
    UnknownSensorType: HTTPStatus.BAD_REQUEST,
    UnknownProperty: HTTPStatus.NOT_FOUND,
    InvalidMeasurementUnit: HTTPStatus.UNPROCESSABLE_ENTITY,
    MeasurementPersistenceError: HTTPStatus.SERVICE_UNAVAILABLE,
    ConfigurationPersistenceError: HTTPStatus.SERVICE_UNAVAILABLE,
    DatabaseUnavailable: HTTPStatus.SERVICE_UNAVAILABLE,
    SchemaVersionMismatch: HTTPStatus.SERVICE_UNAVAILABLE,
}


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(PlatformError)
    def handle_data_acquisition_error(error: PlatformError) -> tuple[Any, int]:
        status = HTTP_STATUS_BY_ERROR.get(type(error), HTTPStatus.INTERNAL_SERVER_ERROR)
        details = getattr(error, "details", None)
        return _error_response(error.code, str(error), details), int(status)

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException) -> tuple[Any, int]:
        status = HTTPStatus(error.code or HTTPStatus.INTERNAL_SERVER_ERROR)
        return _error_response(
            f"http_{status.value}",
            status.phrase,
            None,
        ), int(status)

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception) -> tuple[Any, int]:
        app.logger.exception("Unhandled web request failure", exc_info=error)
        return _error_response(
            "internal_error",
            "An unexpected server error occurred",
            None,
        ), int(HTTPStatus.INTERNAL_SERVER_ERROR)


def _error_response(code: str, message: str, details: object) -> Any:
    error: dict[str, object] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return jsonify(error=error)
