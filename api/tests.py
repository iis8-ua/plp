"""Tests de la API contra el modelo de datos real."""

from decimal import Decimal
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient, APITestCase

from pagos.models import (
    Empresa,
    Reembolso,
    SaldoEmpresa,
    Ticket,
    Transaccion,
)


class ApiTests(APITestCase):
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

    def login(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.tokens[user]}')

    def assertNoCardData(self, payload):
        sensitive = (
            'card_number',
            'card_token',
            'cvv',
            'expiry',
            'payment_data',
            'ultimos4',
            'caducidad',
            'iban',
        )
        for field in sensitive:
            self.assertNotIn(field, payload)

    # ------------------------------------------------------------------ Auth

    def test_login(self):
        self.assertEqual(self.client.post('/login').status_code, 400)
        self.assertEqual(
            self.client.post('/login?user=tpv01', {'password': 'bad'}, format='json').status_code,
            401,
        )

        response = self.client.post(
            '/login?user=comercio', {'password': 'comercio'}, format='json'
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['token_type'], 'Bearer')
        self.assertEqual(response.data['expires_in'], 3600)
        self.assertEqual(response.data['user']['role'], 'comercio')
        self.assertEqual(response.data['user']['name'], 'Librería Horizonte')
        self.assertEqual(response.data['user']['company_name'], 'Librería Horizonte')

    def test_expired_token_is_rejected(self):
        self.login('comercio')
        token = Token.objects.get(user__username='comercio')
        Token.objects.filter(pk=token.pk).update(
            created=timezone.now() - timedelta(seconds=7200)
        )

        self.assertEqual(self.client.get('/balance').status_code, 401)

        self.client.credentials()
        refreshed = self.client.post(
            '/login?user=comercio', {'password': 'comercio'}, format='json'
        )
        self.assertEqual(refreshed.status_code, 200)
        self.assertNotEqual(refreshed.data['token'], token.key)
        self.assertEqual(
            self.client.get(
                '/balance',
                HTTP_AUTHORIZATION=f"Bearer {refreshed.data['token']}",
            ).status_code,
            200,
        )

    def test_login_roles(self):
        admin = self.client.post('/login?user=admin', {'password': 'admin'}, format='json')
        self.assertEqual(admin.data['user']['role'], 'admin')
        self.assertNotIn('company_id', admin.data['user'])

        tecnico = self.client.post('/login?user=tpv01', {'password': 'secret'}, format='json')
        self.assertEqual(tecnico.data['user']['role'], 'tecnico')

    def test_logout_invalidates_token(self):
        self.assertEqual(self.client.post('/logout').status_code, 401)

        self.login('comercio')
        self.assertEqual(self.client.post('/logout').status_code, 200)
        self.assertEqual(self.client.get('/balance').status_code, 401)

    # ---------------------------------------------------------------- Caja

    def test_balance_is_scoped_to_company(self):
        self.assertEqual(self.client.get('/balance').status_code, 401)

        self.login('comercio')
        response = self.client.get('/balance')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['company'], 'Librería Horizonte')
        self.assertEqual(
            [(item['currency'], item['amount']) for item in response.data['balances']],
            [('EUR', 1250.0), ('USD', 420.0), ('GBP', 180.0)],
        )

        self.login('admin')
        self.assertEqual(self.client.get('/balance').status_code, 403)

    def test_withdraw_by_currency(self):
        self.login('comercio')

        self.assertEqual(self.client.post('/withdraw').status_code, 400)
        self.assertEqual(
            self.client.post('/withdraw?amount=2000&currency=EUR').status_code, 400
        )
        self.assertEqual(
            self.client.post('/withdraw?amount=10&currency=CHF').status_code, 400
        )

        eur = self.client.post('/withdraw?amount=10&currency=EUR')
        self.assertEqual(eur.status_code, 200)
        self.assertEqual(eur.data['balance'], 1240.0)

        usd = self.client.post('/withdraw?amount=20&currency=USD')
        self.assertEqual(usd.status_code, 200)
        self.assertEqual(usd.data['balance'], 400.0)

        saldo = SaldoEmpresa.objects.get(
            empresa__nombre='Librería Horizonte', moneda_id='EUR'
        )
        self.assertEqual(saldo.saldo, Decimal('1240.00'))

    # --------------------------------------------------------------- Pagos

    def test_payments_are_scoped_and_numeric(self):
        self.login('comercio')
        response = self.client.get('/payments')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 7)

        first = response.data[0]
        self.assertEqual(first['reference'], 'P-1048')
        self.assertEqual(first['client'], 'Lucía García')
        self.assertEqual(first['invoice'], 'LH-F2026-1048')
        self.assertEqual(first['concept'], 'Compra LH-F2026-1048')
        self.assertIsInstance(first['amount'], float)
        self.assertEqual(first['currency'], 'EUR')
        self.assertEqual(first['status'], 'approved')
        self.assertEqual(first['reason'], 'Pago correcto')
        self.assertEqual(len(first['history']), 1)
        self.assertEqual(first['history'][0]['status'], 'approved')
        self.assertNoCardData(first)

        self.login('admin')
        self.assertEqual(self.client.get('/payments').status_code, 403)

    def test_payment_statuses_are_exposed(self):
        self.login('comercio')
        response = self.client.get('/payments')
        statuses = {payment['reference']: payment['status'] for payment in response.data}
        self.assertEqual(statuses['P-1027'], 'rejected')

    def test_pay_creates_real_transaction(self):
        self.login('comercio')
        before = Transaccion.objects.count()

        response = self.client.post(
            '/pay',
            {
                'total_amount': 12.5,
                'payment_method': 'card',
                'invoice': 'LH-F2026-2001',
                'payment_data': {'card_token': 'tok_4111111111111111', 'holder': 'Ana Pérez'},
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'approved')
        self.assertEqual(response.data['authorized_amount'], 12.5)
        self.assertEqual(response.data['currency'], 'EUR')
        self.assertEqual(response.data['balance'], 1262.5)
        self.assertNotIn('commission', response.data)
        self.assertNoCardData(response.data)
        self.assertEqual(Transaccion.objects.count(), before + 1)

        tx = Transaccion.objects.get(id=response.data['transaction_id'])
        self.assertEqual(tx.estado, Transaccion.Estado.APROBADA)
        self.assertEqual(tx.comision, Decimal('0.00'))
        self.assertEqual(tx.motivo, 'Pago correcto')
        self.assertEqual(tx.num_factura, 'LH-F2026-2001')
        self.assertEqual(tx.concepto, 'LH-F2026-2001')
        self.assertEqual(
            [event.estado for event in tx.historial.all()],
            [Transaccion.Estado.PENDIENTE, Transaccion.Estado.APROBADA],
        )

        saldo = SaldoEmpresa.objects.get(
            empresa__nombre='Librería Horizonte', moneda_id='EUR'
        )
        self.assertEqual(saldo.saldo, Decimal('1262.50'))

    def test_pay_rejects_raw_card_data(self):
        self.login('comercio')
        before = Transaccion.objects.count()
        response = self.client.post(
            '/pay',
            {
                'total_amount': 10,
                'payment_method': 'card',
                'invoice': 'LH-F2026-2002',
                'payment_data': {
                    'card_number': '4111111111111111',
                    'expiry': '12/28',
                    'cvv': '123',
                },
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Transaccion.objects.count(), before)

    def test_pay_rejects_product_details(self):
        self.login('comercio')
        before = Transaccion.objects.count()
        response = self.client.post(
            '/pay',
            {
                'total_amount': 10,
                'payment_method': 'card',
                'invoice': 'LH-F2026-2006',
                'products': [
                    {'product_id': 'P-1', 'name': 'Café', 'quantity': 1, 'unit_price': 10}
                ],
                'payment_data': {'card_token': 'tok_4111111111111111'},
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('products', response.data['message'])
        self.assertEqual(Transaccion.objects.count(), before)

    def test_pay_rejects_duplicate_invoice(self):
        self.login('comercio')
        before = Transaccion.objects.count()
        response = self.client.post(
            '/pay',
            {
                'total_amount': 10,
                'payment_method': 'card',
                'invoice': 'LH-F2026-1048',
                'payment_data': {'card_token': 'tok_4111111111111111'},
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'INVOICE_ALREADY_EXISTS')
        self.assertEqual(Transaccion.objects.count(), before)

    def test_pay_in_usd_credits_usd_balance(self):
        self.login('comercio')

        response = self.client.post(
            '/pay',
            {
                'total_amount': 50,
                'currency': 'USD',
                'payment_method': 'card',
                'invoice': 'LH-F2026-2003',
                'payment_data': {'card_token': 'tok_4111111111111111', 'holder': 'Ana Pérez'},
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['currency'], 'USD')
        self.assertEqual(response.data['balance'], 470.0)

        tx = Transaccion.objects.get(id=response.data['transaction_id'])
        self.assertEqual(tx.moneda_id, 'USD')
        self.assertEqual(tx.cantidad, Decimal('50.00'))

        usd = SaldoEmpresa.objects.get(
            empresa__nombre='Librería Horizonte', moneda_id='USD'
        )
        eur = SaldoEmpresa.objects.get(
            empresa__nombre='Librería Horizonte', moneda_id='EUR'
        )
        self.assertEqual(usd.saldo, Decimal('470.00'))
        self.assertEqual(eur.saldo, Decimal('1250.00'))

    def test_pay_rejects_invalid_currency(self):
        self.login('comercio')
        before = Transaccion.objects.count()

        response = self.client.post(
            '/pay',
            {
                'total_amount': 10,
                'currency': 'CHF',
                'payment_method': 'card',
                'invoice': 'LH-F2026-2004',
                'payment_data': {'card_token': 'tok_4111111111111111'},
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Transaccion.objects.count(), before)

    def test_pay_rejected_does_not_credit_balance(self):
        self.login('comercio')

        response = self.client.post(
            '/pay',
            {
                'total_amount': 20,
                'payment_method': 'card',
                'invoice': 'LH-F2026-2005',
                'payment_data': {'card_token': 'tok_4242424242424242'},
            },
            format='json',
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.data['code'], 'PAYMENT_REJECTED')

        tx = Transaccion.objects.get(referencia__startswith='P-', motivo='Tarjeta no aceptada')
        self.assertEqual(tx.estado, Transaccion.Estado.RECHAZADA)
        self.assertEqual(
            [event.estado for event in tx.historial.all()],
            [Transaccion.Estado.PENDIENTE, Transaccion.Estado.RECHAZADA],
        )

        saldo = SaldoEmpresa.objects.get(
            empresa__nombre='Librería Horizonte', moneda_id='EUR'
        )
        self.assertEqual(saldo.saldo, Decimal('1250.00'))

    def test_pay_card_ending_in_0002_is_approved(self):
        self.login('comercio')

        response = self.client.post(
            '/pay',
            {
                'total_amount': 20,
                'payment_method': 'card',
                'invoice': 'LH-F2026-2007',
                'payment_data': {'card_token': 'tok_4000000000000002'},
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'approved')

        tx = Transaccion.objects.get(id=response.data['transaction_id'])
        self.assertEqual(tx.estado, Transaccion.Estado.APROBADA)

        saldo = SaldoEmpresa.objects.get(
            empresa__nombre='Librería Horizonte', moneda_id='EUR'
        )
        self.assertEqual(saldo.saldo, Decimal('1270.00'))

    # ---------------------------------------------------------- Devoluciones

    def test_refunds_are_scoped_and_include_payment_data(self):
        self.login('comercio')
        response = self.client.get('/refunds')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 5)

        first = response.data[0]
        self.assertEqual(first['reference'], 'P-1048')
        self.assertEqual(first['client'], 'Lucía García')
        self.assertEqual(first['currency'], 'EUR')
        self.assertEqual(first['status'], 'pending')
        self.assertEqual(first['amount'], 42.5)
        self.assertEqual(first['payment_amount'], 42.5)

    def test_refund_request_creates_and_prevents_duplicates(self):
        self.login('comercio')
        tx = Transaccion.objects.get(referencia='P-1046')

        created = self.client.post(
            f'/refunds/request?transaction_id={tx.id}&reason=Motivo%20de%20prueba'
        )
        self.assertEqual(created.status_code, 202)
        self.assertEqual(len(self.client.get('/refunds').data), 6)

        duplicate = self.client.post(f'/refunds/request?transaction_id={tx.id}')
        self.assertEqual(duplicate.status_code, 409)

    def test_refund_request_requires_approved_payment(self):
        self.login('comercio')
        rejected = Transaccion.objects.get(referencia='P-1027')
        self.assertEqual(rejected.estado, Transaccion.Estado.RECHAZADA)

        response = self.client.post(f'/refunds/request?transaction_id={rejected.id}')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'PAYMENT_NOT_REFUNDABLE')

    def test_refund_request_accepts_optional_partial_amount(self):
        self.login('comercio')
        tx = Transaccion.objects.get(referencia='P-1046')

        response = self.client.post(
            f'/refunds/request?transaction_id={tx.id}&amount=40.00&reason=Cambio%20de%20fechas'
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.data['amount'], 40.0)
        self.assertEqual(response.data['remaining_amount'], 80.0)

        refund = Reembolso.objects.get(pk=response.data['request_id'])
        self.assertEqual(refund.cantidad, Decimal('40.00'))
        self.assertEqual(refund.estado, Reembolso.Estado.PENDIENTE)
        self.assertEqual(refund.motivo, 'Cambio de fechas')

        payment = next(
            item for item in self.client.get('/payments').data
            if item['transaction_id'] == str(tx.id)
        )
        self.assertEqual(payment['refunded_amount'], 0.0)
        self.assertEqual(payment['remaining_amount'], 120.0)

    def test_refund_request_validates_partial_amount(self):
        self.login('comercio')
        tx = Transaccion.objects.get(referencia='P-1041')

        for amount in ('0', '-5', '10.001', 'abc'):
            response = self.client.post(
                f'/refunds/request?transaction_id={tx.id}&amount={amount}'
            )
            self.assertEqual(response.status_code, 400, amount)
            self.assertEqual(response.data['code'], 'VALIDATION_ERROR')

        too_much = self.client.post(
            f'/refunds/request?transaction_id={tx.id}&amount=75.01'
        )
        self.assertEqual(too_much.status_code, 400)
        self.assertEqual(too_much.data['code'], 'REFUND_AMOUNT_EXCEEDS_REMAINING')
        self.assertFalse(Reembolso.objects.filter(transaccion=tx).exists())

    def test_partial_refunds_accumulate_until_payment_is_refunded(self):
        self.login('comercio')
        tx = Transaccion.objects.get(referencia='P-1046')

        first = self.client.post(f'/refunds/request?transaction_id={tx.id}&amount=40.00')
        self.assertEqual(first.status_code, 202)
        accepted = self.client.post(f"/refunds/accept?id={first.data['request_id']}")
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.data['balance'], 380.0)

        tx.refresh_from_db()
        self.assertEqual(tx.estado, Transaccion.Estado.APROBADA)
        event = tx.historial.last()
        self.assertEqual(event.estado, Transaccion.Estado.APROBADA)
        self.assertEqual(event.motivo, 'Devolución parcial aceptada de 40.00 USD')

        payment = next(
            item for item in self.client.get('/payments').data
            if item['transaction_id'] == str(tx.id)
        )
        self.assertEqual(payment['status'], 'approved')
        self.assertEqual(payment['refunded_amount'], 40.0)
        self.assertEqual(payment['remaining_amount'], 80.0)

        too_much = self.client.post(
            f'/refunds/request?transaction_id={tx.id}&amount=80.01'
        )
        self.assertEqual(too_much.status_code, 400)
        self.assertEqual(too_much.data['code'], 'REFUND_AMOUNT_EXCEEDS_REMAINING')

        second = self.client.post(f'/refunds/request?transaction_id={tx.id}')
        self.assertEqual(second.status_code, 202)
        self.assertEqual(second.data['amount'], 80.0)
        self.assertEqual(second.data['remaining_amount'], 0.0)

        final = self.client.post(f"/refunds/accept?id={second.data['request_id']}")
        self.assertEqual(final.status_code, 200)
        self.assertEqual(final.data['balance'], 300.0)

        tx.refresh_from_db()
        self.assertEqual(tx.estado, Transaccion.Estado.REEMBOLSADA)
        self.assertEqual(tx.motivo, 'Devolución aceptada')
        self.assertEqual(tx.historial.last().estado, Transaccion.Estado.REEMBOLSADA)

        payment = next(
            item for item in self.client.get('/payments').data
            if item['transaction_id'] == str(tx.id)
        )
        self.assertEqual(payment['status'], 'refunded')
        self.assertEqual(payment['refunded_amount'], 120.0)
        self.assertEqual(payment['remaining_amount'], 0.0)

    def test_rejected_refund_keeps_amount_available(self):
        self.login('comercio')
        tx = Transaccion.objects.get(referencia='P-1043')
        pending = Reembolso.objects.get(
            transaccion=tx, estado=Reembolso.Estado.PENDIENTE
        )

        rejected = self.client.post(f'/refunds/reject?id={pending.id}')
        self.assertEqual(rejected.status_code, 200)

        retry = self.client.post(
            f'/refunds/request?transaction_id={tx.id}&amount=10.00'
        )
        self.assertEqual(retry.status_code, 202)
        self.assertEqual(retry.data['amount'], 10.0)
        self.assertEqual(retry.data['remaining_amount'], 18.9)

    def test_refund_accept_discounts_balance(self):
        self.login('comercio')
        refund = Reembolso.objects.get(
            transaccion__referencia='P-1048', estado=Reembolso.Estado.PENDIENTE
        )

        response = self.client.post(f'/refunds/accept?id={refund.id}')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['refund']['status'], 'accepted')
        self.assertEqual(response.data['balance'], 1207.5)

        saldo = SaldoEmpresa.objects.get(
            empresa__nombre='Librería Horizonte', moneda_id='EUR'
        )
        self.assertEqual(saldo.saldo, Decimal('1207.50'))

        refund.refresh_from_db()
        self.assertEqual(refund.estado, Reembolso.Estado.ACEPTADO)
        self.assertEqual(
            refund.transaccion.estado, Transaccion.Estado.REEMBOLSADA
        )
        self.assertEqual(refund.transaccion.motivo, 'Devolución aceptada')
        self.assertEqual(
            refund.transaccion.historial.last().estado, Transaccion.Estado.REEMBOLSADA
        )

        self.assertEqual(
            self.client.post(f'/refunds/accept?id={refund.id}').status_code, 400
        )

    def test_refund_reject_keeps_balance(self):
        self.login('comercio')
        refund = Reembolso.objects.get(
            transaccion__referencia='P-1043', estado=Reembolso.Estado.PENDIENTE
        )

        response = self.client.post(f'/refunds/reject?id={refund.id}')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['refund']['status'], 'rejected')

        saldo = SaldoEmpresa.objects.get(
            empresa__nombre='Librería Horizonte', moneda_id='EUR'
        )
        self.assertEqual(saldo.saldo, Decimal('1250.00'))

    def test_refund_of_other_company_is_hidden(self):
        self.login('comercio')
        refund = Reembolso.objects.filter(
            transaccion__receptor__nombre='Librería Horizonte'
        ).first()
        Empresa.objects.get(nombre='Tienda del Barrio SL')
        self.assertIsNotNone(refund)

        # Un id inexistente devuelve 404 sin filtrar información.
        self.assertEqual(
            self.client.post('/refunds/accept?id=00000000-0000-0000-0000-000000000000').status_code,
            404,
        )

    # ------------------------------------------------------------- Empresas

    def test_companies_require_admin_role(self):
        self.assertEqual(self.client.get('/companies').status_code, 401)

        self.login('tpv01')
        self.assertEqual(self.client.get('/companies').status_code, 403)

        self.login('admin')
        response = self.client.get('/companies')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 3)

    def test_company_add_delete_and_reactivate(self):
        self.login('admin')

        created = self.client.put(
            '/companies/add',
            {
                'nombre': 'Prueba',
                'razon_social': 'Prueba, S.L.',
                'cif': 'B00000000',
                'tipo_empresa': 'Sociedad limitada',
                'actividad_economica': 'Comercio',
                'direccion': 'Calle Prueba 1',
                'codigo_postal': '28001',
                'ciudad': 'Madrid',
                'provincia': 'Madrid',
                'pais': 'España',
                'telefono': '+34 600 000 000',
                'email': 'prueba@example.com',
                'username': 'prueba',
                'password': 'PLP!Prueba2026#',
                'force_change': True,
            },
            format='json',
        )
        self.assertEqual(created.status_code, 200)
        company_id = created.data['id']
        self.assertEqual(created.data['status'], 'activo')
        self.assertEqual(created.data['razon_social'], 'Prueba, S.L.')
        self.assertEqual(created.data['username'], 'prueba')
        self.assertEqual(created.data['password'], 'PLP!Prueba2026#')
        self.assertEqual(
            SaldoEmpresa.objects.filter(empresa_id=company_id).count(), 3
        )

        login = self.client.post(
            '/login?user=prueba', {'password': 'PLP!Prueba2026#'}, format='json'
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.data['user']['role'], 'comercio')
        self.assertEqual(login.data['user']['company_id'], company_id)
        self.assertTrue(login.data['user']['force_password_change'])

        deleted = self.client.delete(f'/companies/delete?id={company_id}')
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.data['status'], 'dado-de-baja')

        reactivated = self.client.put(f'/companies/reactivate?id={company_id}')
        self.assertEqual(reactivated.status_code, 200)
        self.assertEqual(reactivated.data['status'], 'activo')

        self.assertEqual(self.client.delete('/companies/delete?id=nope').status_code, 404)

        self.assertEqual(
            self.client.put('/companies/add', {}, format='json').status_code, 400
        )

    # -------------------------------------------------------------- Tickets

    def test_tickets_are_scoped_by_company(self):
        self.login('comercio')
        merchant = self.client.get('/tickets')
        self.assertEqual(merchant.status_code, 200)
        self.assertEqual(len(merchant.data), 13)
        self.assertTrue(all(ticket['company_name'] == 'Librería Horizonte' for ticket in merchant.data))

        self.login('tpv01')
        technician = self.client.get('/tickets')
        self.assertEqual(len(technician.data), 14)

    def test_ticket_create_message_and_detail(self):
        self.login('comercio')
        created = self.client.post(
            '/ticket/add',
            {
                'company_id': str(Empresa.objects.get(nombre='Librería Horizonte').id),
                'subject': 'Consulta de prueba',
                'description': 'Detalle de la consulta',
            },
            format='json',
        )
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.data['id'], '1089')
        self.assertEqual(len(created.data['messages']), 1)

        updated = self.client.post(
            '/ticket/message?id=1089',
            {'message': '¿Alguna novedad?'},
            format='json',
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(len(updated.data['messages']), 2)
        self.assertEqual(updated.data['messages'][-1]['role'], 'comercio')
        self.assertEqual(updated.data['messages'][-1]['message'], '¿Alguna novedad?')

        # El comercio no puede escribir en tickets de otra empresa.
        self.assertEqual(
            self.client.post(
                '/ticket/message?id=1075', {'message': 'Hola'}, format='json'
            ).status_code,
            404,
        )

    def test_ticket_update_and_delete_require_staff(self):
        self.login('comercio')
        self.assertEqual(
            self.client.put('/ticket/update?id=1086', {'status': 'closed'}, format='json').status_code,
            403,
        )

        self.login('tpv01')
        ticket = Ticket.objects.get(numero=1086)
        initial_messages = ticket.mensajes.count()
        initial_history = ticket.historial.count()
        updated = self.client.put(
            '/ticket/update?id=1086',
            {'status': 'closed', 'reply': 'Incidencia resuelta.'},
            format='json',
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data['status'], 'closed')
        self.assertEqual(len(updated.data['messages']), initial_messages + 1)
        self.assertEqual(updated.data['messages'][-1]['role'], 'tecnico')
        self.assertEqual(updated.data['messages'][-1]['message'], 'Incidencia resuelta.')
        self.assertEqual(len(updated.data['history']), initial_history + 1)
        self.assertEqual(updated.data['history'][-1]['title'], 'Respuesta añadida')

        self.assertEqual(self.client.delete('/ticket/delete?id=1076').status_code, 200)
        self.assertEqual(self.client.delete('/ticket/delete?id=1076').status_code, 404)

        self.login('comercio')
        self.assertEqual(self.client.delete('/ticket/delete?id=1077').status_code, 403)

        self.login('admin')
        self.assertEqual(self.client.delete('/ticket/delete?id=1077').status_code, 200)
        self.assertFalse(Ticket.objects.filter(numero=1077).exists())

    def test_ticket_assignment(self):
        self.login('admin')
        carlos = get_user_model().objects.get(username='cruiz')
        assigned = self.client.put(
            '/ticket/assign?id=1088',
            {'technician_id': str(carlos.pk)},
            format='json',
        )
        self.assertEqual(assigned.status_code, 200)
        self.assertEqual(assigned.data['assignee']['name'], 'Carlos Ruiz')

        self.login('tpv01')
        self_assign = self.client.put('/ticket/assign?id=1076', {}, format='json')
        self.assertEqual(self_assign.status_code, 200)
        self.assertEqual(self_assign.data['assignee']['name'], 'Laura Martínez')

        unassigned = self.client.put(
            '/ticket/assign?id=1076', {'unassign': True}, format='json'
        )
        self.assertEqual(unassigned.status_code, 200)
        self.assertIsNone(unassigned.data['assignee'])

        self.assertEqual(
            self.client.put(
                '/ticket/assign?id=1088', {'unassign': True}, format='json'
            ).status_code,
            403,
        )

        self.login('comercio')
        self.assertEqual(
            self.client.put('/ticket/assign?id=1088', {}, format='json').status_code,
            403,
        )

    def test_technicians_list_and_create(self):
        self.login('tpv01')
        self.assertEqual(self.client.get('/technicians').status_code, 403)

        self.login('admin')
        listed = self.client.get('/technicians')
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.data), 6)
        self.assertEqual(len({item['email'] for item in listed.data}), 6)

        created = self.client.post(
            '/technicians',
            {
                'name': 'Ana López',
                'email': 'ana.lopez@plp.es',
                'username': 'alopez',
                'password': 'PLP!Ana2026#',
                'force_change': True,
            },
            format='json',
        )
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.data['username'], 'alopez')
        self.assertEqual(created.data['password'], 'PLP!Ana2026#')
        self.assertEqual(len(self.client.get('/technicians').data), 7)

        duplicate = self.client.post(
            '/technicians',
            {
                'name': 'Otra',
                'email': 'otra@plp.es',
                'username': 'alopez',
                'password': 'PLP!Ana2026#',
            },
            format='json',
        )
        self.assertEqual(duplicate.status_code, 400)

    def test_technician_deactivate_and_reactivate(self):
        self.login('admin')
        carlos = get_user_model().objects.get(username='cruiz')
        self.assertEqual(carlos.is_active, True)

        # Token de Carlos antes de la baja
        carlos_token = Token.objects.get_or_create(user=carlos)[0].key
        carlos_client = APIClient()
        carlos_client.credentials(HTTP_AUTHORIZATION=f'Bearer {carlos_token}')
        self.assertEqual(carlos_client.get('/balance').status_code, 403)

        deactivated = self.client.put(f'/technicians/deactivate?id={carlos.pk}')
        self.assertEqual(deactivated.status_code, 200)
        self.assertEqual(deactivated.data['status'], 'Inactivo')
        self.assertFalse(Token.objects.filter(user=carlos).exists())
        self.assertEqual(carlos_client.get('/balance').status_code, 401)

        anonymous = APIClient()
        self.assertEqual(
            anonymous.post(
                '/login?user=cruiz', {'password': 'tecnico123'}, format='json'
            ).status_code,
            401,
        )

        activated = self.client.put(f'/technicians/reactivate?id={carlos.pk}')
        self.assertEqual(activated.status_code, 200)
        self.assertEqual(activated.data['status'], 'Activo')
        self.assertEqual(
            anonymous.post(
                '/login?user=cruiz', {'password': 'tecnico123'}, format='json'
            ).status_code,
            200,
        )

        self.login('tpv01')
        self.assertEqual(
            self.client.put(f'/technicians/deactivate?id={carlos.pk}').status_code,
            403,
        )
        self.assertEqual(
            self.client.put('/technicians/deactivate?id=nope').status_code,
            403,
        )

    def test_profile_by_role(self):
        self.login('comercio')
        profile = self.client.get('/profile')
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.data['company']['nombre'], 'Librería Horizonte')
        self.assertEqual(profile.data['company']['cif'], 'B12345678')

        updated = self.client.put(
            '/profile',
            {'nombre': 'Librería Horizonte Centro', 'telefono': '+34 910 000 000'},
            format='json',
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data['company']['nombre'], 'Librería Horizonte Centro')
        self.assertEqual(updated.data['company']['telefono'], '+34 910 000 000')

        self.login('tpv01')
        technician = self.client.get('/profile')
        self.assertEqual(technician.data['role'], 'tecnico')
        self.assertIn('activity', technician.data)
        self.assertIn('assigned', technician.data['activity'])

        renamed = self.client.put(
            '/profile',
            {'name': 'Laura M. Martínez', 'email': 'laura@plp.es'},
            format='json',
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.data['name'], 'Laura M. Martínez')
        self.assertEqual(renamed.data['email'], 'laura@plp.es')

    def test_profile_password_change(self):
        self.login('comercio')
        wrong = self.client.post(
            '/profile/password',
            {'current_password': 'nope', 'new_password': 'NuevaClave123'},
            format='json',
        )
        self.assertEqual(wrong.status_code, 400)

        changed = self.client.post(
            '/profile/password',
            {'current_password': 'comercio', 'new_password': 'NuevaClave123'},
            format='json',
        )
        self.assertEqual(changed.status_code, 200)

        self.assertEqual(
            self.client.post(
                '/login?user=comercio',
                {'password': 'comercio'},
                format='json',
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                '/login?user=comercio',
                {'password': 'NuevaClave123'},
                format='json',
            ).status_code,
            200,
        )
