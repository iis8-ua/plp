"""Middleware que registra cada petición en el archivo de auditoría."""

from django.utils import timezone

from .audit import write_audit


class RequestAuditMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            response = self.get_response(request)
        except Exception:
            self._safe_log(request, 500, None)
            raise

        self._safe_log(request, response.status_code, self._error_code(response))
        return response

    def _error_code(self, response):
        data = getattr(response, 'data', None)
        if isinstance(data, dict):
            code = data.get('code')
            if isinstance(code, str):
                return code
        return None

    def _client_ip(self, request):
        forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if forwarded:
            return forwarded.split(',')[0].strip() or None
        real_ip = request.META.get('HTTP_X_REAL_IP', '').strip()
        return real_ip or request.META.get('REMOTE_ADDR') or None

    def _safe_log(self, request, status_code, error_code):
        try:
            transaction_id = getattr(request, 'plp_transaction_id', None)
            username = getattr(request, 'plp_username', None)
            destination_ip = (
                request.META.get('SERVER_ADDR')
                or request.META.get('REMOTE_ADDR')
                or None
            )
            entry = {
                'timestamp': timezone.now().isoformat(),
                'method': request.method,
                'path': request.path,
                'destination_host': request.get_host(),
                'destination_ip': destination_ip,
                'client_ip': self._client_ip(request),
                'status': status_code,
                'error_code': error_code,
                'transaction_id': str(transaction_id) if transaction_id else None,
                'username': username or None,
            }
            write_audit(entry)
        except Exception:
            pass
