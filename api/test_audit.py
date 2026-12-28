"""Tests del log de auditoría de peticiones (US-27)."""

import copy
import json
import logging.config
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient, APITestCase

from api.audit import build_logging_config, write_audit
from pagos.models import Reembolso, Transaccion


class AuditLogTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.tokens = {
            user: Token.objects.get_or_create(
                user=get_user_model().objects.get(username=user)
            )[0].key
            for user in ('admin', 'tpv01', 'comercio')
        }

    def setUp(self):
        self.client = APIClient()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.log_path = self.tmp_path / 'api.log'

        self._original_logging = copy.deepcopy(settings.LOGGING)
        self.addCleanup(lambda: logging.config.dictConfig(self._original_logging))
        self.configure_log()

    def configure_log(self, max_bytes=5 * 1024 * 1024, backup_count=5):
        logging.config.dictConfig(
            build_logging_config(self.log_path, max_bytes, backup_count)
        )

    def login(self, user='comercio'):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.tokens[user]}')

    def pay_payload(self, invoice, card_token='tok_audit_0001', amount=10):
        return {
            'total_amount': amount,
            'currency': 'EUR',
            'payment_method': 'card',
            'invoice': invoice,
            'payment_data': {
                'card_token': card_token,
                'holder': 'Cliente de auditoría',
            },
        }

    def entries(self):
        if not self.log_path.exists():
            return []
        lines = self.log_path.read_text(encoding='utf-8').splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def last_entry(self):
        entries = self.entries()
        self.assertTrue(entries, 'El log debería contener al menos una entrada')
        return entries[-1]

    def all_log_text(self):
        files = sorted(self.tmp_path.glob('api.log*'))
        return '\n'.join(path.read_text(encoding='utf-8') for path in files)

    def test_successful_request_is_logged_with_destination_fields(self):
        response = self.client.post(
            '/login?user=comercio',
            {'password': 'comercio'},
            format='json',
            SERVER_ADDR='172.18.0.2',
            HTTP_HOST='pasalapasta.test',
            REMOTE_ADDR='198.51.100.7',
            HTTP_X_FORWARDED_FOR='203.0.113.5, 10.0.0.1',
        )
        self.assertEqual(response.status_code, 200)

        entry = self.last_entry()
        self.assertEqual(entry['method'], 'POST')
        self.assertEqual(entry['path'], '/login')
        self.assertEqual(entry['destination_host'], 'pasalapasta.test')
        self.assertEqual(entry['destination_ip'], '172.18.0.2')
        self.assertEqual(entry['client_ip'], '203.0.113.5')
        self.assertEqual(entry['status'], 200)
        self.assertIsNone(entry['error_code'])
        self.assertIsNone(entry['transaction_id'])
        self.assertEqual(entry['username'], 'comercio')
        self.assertIn('timestamp', entry)

    def test_error_request_is_logged_with_status_and_error_code(self):
        response = self.client.post('/login?user=comercio', {}, format='json')
        self.assertEqual(response.status_code, 400)

        entry = self.last_entry()
        self.assertEqual(entry['status'], 400)
        self.assertEqual(entry['error_code'], 'VALIDATION_ERROR')

        self.login()
        response = self.client.post('/pay', {}, format='json')
        self.assertEqual(response.status_code, 400)
        entry = self.last_entry()
        self.assertEqual(entry['error_code'], 'VALIDATION_ERROR')

        secret = 'SUPER_SECRET_PASSWORD_123'
        self.client.credentials()
        response = self.client.post(
            '/login?user=comercio', {'password': secret}, format='json'
        )
        self.assertEqual(response.status_code, 401)
        entry = self.last_entry()
        self.assertEqual(entry['status'], 401)
        self.assertEqual(entry['error_code'], 'INVALID_CREDENTIALS')
        self.assertIsNone(entry['username'])
        self.assertNotIn(secret, self.all_log_text())

    def test_authenticated_request_logs_username_and_real_ip(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.tokens['admin']}")
        response = self.client.get(
            '/companies',
            HTTP_X_REAL_IP='192.0.2.44',
            REMOTE_ADDR='10.0.0.1',
        )
        self.assertEqual(response.status_code, 200)
        entry = self.last_entry()
        self.assertEqual(entry['username'], 'admin')
        self.assertEqual(entry['client_ip'], '192.0.2.44')

    def test_client_ip_falls_back_to_remote_addr(self):
        self.login()
        response = self.client.get('/balance', REMOTE_ADDR='198.51.100.9')
        self.assertEqual(response.status_code, 200)
        entry = self.last_entry()
        self.assertEqual(entry['username'], 'comercio')
        self.assertEqual(entry['client_ip'], '198.51.100.9')

    def test_unauthenticated_request_logs_null_username(self):
        response = self.client.get('/balance', REMOTE_ADDR='198.51.100.20')
        self.assertEqual(response.status_code, 401)
        entry = self.last_entry()
        self.assertIsNone(entry['username'])
        self.assertEqual(entry['client_ip'], '198.51.100.20')

    def test_pay_approved_and_rejected_log_transaction_id(self):
        self.login()

        approved = self.client.post(
            '/pay', self.pay_payload('AUDIT-1001', 'tok_audit_ok'), format='json'
        )
        self.assertEqual(approved.status_code, 200)
        approved_entry = self.last_entry()
        self.assertEqual(approved_entry['transaction_id'], approved.data['transaction_id'])
        self.assertEqual(approved_entry['status'], 200)

        rejected_token = 'tok_4242424242424242'
        rejected = self.client.post(
            '/pay',
            self.pay_payload('AUDIT-1002', rejected_token),
            format='json',
        )
        self.assertEqual(rejected.status_code, 422)
        tx = Transaccion.objects.get(num_factura='AUDIT-1002')
        rejected_entry = self.last_entry()
        self.assertEqual(rejected_entry['transaction_id'], str(tx.id))
        self.assertEqual(rejected_entry['status'], 422)
        self.assertEqual(rejected_entry['error_code'], 'PAYMENT_REJECTED')
        self.assertNotIn(rejected_token, self.all_log_text())

    def test_duplicate_invoice_logs_existing_transaction_id(self):
        self.login()
        first = self.client.post(
            '/pay', self.pay_payload('AUDIT-DUP', 'tok_audit_ok'), format='json'
        )
        self.assertEqual(first.status_code, 200)

        second = self.client.post(
            '/pay', self.pay_payload('AUDIT-DUP', 'tok_audit_ok2'), format='json'
        )
        self.assertEqual(second.status_code, 400)
        entry = self.last_entry()
        self.assertEqual(entry['transaction_id'], first.data['transaction_id'])
        self.assertEqual(entry['error_code'], 'INVOICE_ALREADY_EXISTS')

    def test_refund_request_logs_transaction_id_in_success_and_error(self):
        self.login()
        tx = Transaccion.objects.get(referencia='P-1046')

        created = self.client.post(
            f'/refunds/request?transaction_id={tx.id}&reason=Motivo%20de%20prueba'
        )
        self.assertEqual(created.status_code, 202)
        entry = self.last_entry()
        self.assertEqual(entry['transaction_id'], str(tx.id))
        self.assertEqual(entry['status'], 202)

        rejected_tx = Transaccion.objects.get(referencia='P-1027')
        response = self.client.post(f'/refunds/request?transaction_id={rejected_tx.id}')
        self.assertEqual(response.status_code, 400)
        entry = self.last_entry()
        self.assertEqual(entry['transaction_id'], str(rejected_tx.id))
        self.assertEqual(entry['error_code'], 'PAYMENT_NOT_REFUNDABLE')

    def test_refund_accept_and_reject_log_transaction_id(self):
        self.login()
        refund = Reembolso.objects.get(
            transaccion__referencia='P-1048', estado=Reembolso.Estado.PENDIENTE
        )
        response = self.client.post(f'/refunds/accept?id={refund.id}')
        self.assertEqual(response.status_code, 200)
        entry = self.last_entry()
        self.assertEqual(entry['transaction_id'], str(refund.transaccion_id))
        self.assertEqual(entry['status'], 200)

        other_refund = Reembolso.objects.get(
            transaccion__referencia='P-1043', estado=Reembolso.Estado.PENDIENTE
        )
        response = self.client.post(f'/refunds/reject?id={other_refund.id}')
        self.assertEqual(response.status_code, 200)
        entry = self.last_entry()
        self.assertEqual(entry['transaction_id'], str(other_refund.transaccion_id))

    def test_list_endpoints_log_null_transaction_id(self):
        self.login()
        for path in ('/payments', '/refunds', '/balance'):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            entry = self.last_entry()
            self.assertIsNone(entry['transaction_id'])

    def test_sensitive_data_is_not_logged(self):
        self.login()
        token = self.tokens['comercio']
        card_token = 'tok_SECRET_4111111111111111'
        response = self.client.post(
            '/pay', self.pay_payload('AUDIT-SECRET', card_token), format='json'
        )
        self.assertEqual(response.status_code, 200)

        text = self.all_log_text()
        self.assertNotIn(token, text)
        self.assertNotIn('Bearer', text)
        self.assertNotIn('Authorization', text)
        self.assertNotIn(card_token, text)
        self.assertNotIn('card_token', text)
        self.assertNotIn('password', text)

    def test_log_write_failure_does_not_break_response(self):
        self.login()
        with patch('api.middleware.write_audit', side_effect=OSError('disco lleno')):
            response = self.client.get('/balance')
        self.assertEqual(response.status_code, 200)

        with patch('api.audit.audit_logger.info', side_effect=RuntimeError('fallo')):
            write_audit({'method': 'GET'})

    def test_log_rotates_and_keeps_history(self):
        self.configure_log(max_bytes=400, backup_count=2)
        self.login()
        for _ in range(6):
            self.assertEqual(self.client.get('/balance').status_code, 200)

        names = sorted(path.name for path in self.tmp_path.glob('api.log*'))
        self.assertIn('api.log', names)
        self.assertIn('api.log.1', names)
        self.assertLessEqual(len(names), 3)

    def test_log_keeps_entries_across_reconfiguration(self):
        self.login()
        self.assertEqual(self.client.get('/balance').status_code, 200)
        first_count = len(self.entries())

        self.configure_log()
        self.assertEqual(self.client.get('/balance').status_code, 200)
        entry_count = len(self.entries())
        self.assertGreaterEqual(entry_count, first_count + 1)
