import sys
import time

from django.conf import settings


def _logging_enabled():
    """Print logs normally; stay quiet while `manage.py test` runs.

    Set REQUEST_LOGGING_ENABLED = True/False in settings.py to force it.
    """
    return getattr(settings, 'REQUEST_LOGGING_ENABLED', 'test' not in sys.argv)


class RequestLoggingMiddleware:
    """Prints: METHOD  path  ->  status  (elapsed ms) for every request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.perf_counter()
        response = self.get_response(request)
        elapsed_ms = (time.perf_counter() - start) * 1000

        if _logging_enabled():
            print(
                f'[REQUEST] {request.method} {request.path} '
                f'-> {response.status_code} ({elapsed_ms:.2f} ms)',
                flush=True,
            )
        return response