"""Configuración y escritura del log de auditoría de peticiones."""

import json
import logging


AUDIT_LOGGER_NAME = 'api.audit'
audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)


def build_logging_config(log_file, max_bytes, backup_count):
    return {
        'version': 1,
        'disable_existing_loggers': False,
        'formatters': {
            'audit_json': {'format': '%(message)s'},
        },
        'handlers': {
            'audit_file': {
                'class': 'logging.handlers.RotatingFileHandler',
                'filename': str(log_file),
                'maxBytes': int(max_bytes),
                'backupCount': int(backup_count),
                'encoding': 'utf-8',
                'delay': True,
                'formatter': 'audit_json',
            },
        },
        'loggers': {
            AUDIT_LOGGER_NAME: {
                'handlers': ['audit_file'],
                'level': 'INFO',
                'propagate': False,
            },
        },
    }


def write_audit(entry):
    """Escribe una entrada de auditoría sin interrumpir la respuesta si falla."""
    try:
        audit_logger.info(json.dumps(entry, ensure_ascii=False))
    except Exception:
        pass


def set_audit_username(request, username):
    """Guarda el usuario autenticado en el request original para el middleware."""
    try:
        django_request = getattr(request, '_request', request)
        django_request.plp_username = username
    except Exception:
        pass
