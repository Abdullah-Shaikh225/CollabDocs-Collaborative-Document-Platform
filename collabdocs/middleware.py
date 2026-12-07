import threading
import uuid


_audit_context = threading.local()


def get_audit_actor():
    return getattr(_audit_context, 'actor', None)


def set_audit_actor(actor):
    _audit_context.actor = actor


class AuditContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        actor = getattr(request.user, 'is_authenticated', False)
        set_audit_actor(request.user if actor else None)
        request.audit_request_id = str(uuid.uuid4())
        try:
            response = self.get_response(request)
            response['X-Request-ID'] = request.audit_request_id
            return response
        finally:
            set_audit_actor(None)