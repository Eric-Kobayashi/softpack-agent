import logging


class ExcludeBusyPathFilter(logging.Filter):
    """Filter that excludes access log records for the /status/busy endpoint.

    Works with uvicorn.access by inspecting the formatted message which includes
    the request line (e.g., 'GET /status/busy HTTP/1.1').
    """

    def filter(self, record: logging.LogRecord) -> bool:  # type: ignore[override]
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        return "/status/busy" not in message


