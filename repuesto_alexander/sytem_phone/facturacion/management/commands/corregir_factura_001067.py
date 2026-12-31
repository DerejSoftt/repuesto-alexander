"""
Corrige la factura F-2026-001067: la devolución del 30/12/2026 sumó el ITBIS
por segunda vez a precios que ya lo incluían.

    python manage.py corregir_factura_001067            # solo muestra
    python manage.py corregir_factura_001067 --aplicar  # guarda
"""
from decimal import Decimal, ROUND_HALF_UP

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from facturacion.models import CuentaPorCobrar, Venta

NUMERO = 'F-2026-001067'
ERRADO = Decimal('330689.88')
CORRECTO = Decimal('280245.66')


class Command(BaseCommand):
    help = f'Corrige el monto de la factura {NUMERO}'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        venta = Venta.objects.select_for_update().get(numero_factura=NUMERO)
        cuenta = CuentaPorCobrar.objects.select_for_update().get(venta=venta)

        if venta.total == CORRECTO and cuenta.monto_total == CORRECTO:
            self.stdout.write('La factura ya está corregida.')
            return

        # No tocar nada si los datos cambiaron desde que se analizó la factura
        lineas = sum(d.subtotal for d in venta.detalles.all())
        if (venta.anulada or cuenta.anulada or lineas != CORRECTO
                or venta.total != ERRADO or cuenta.monto_total != ERRADO
                or cuenta.monto_pagado > CORRECTO):
            raise CommandError(
                f'Los datos no son los esperados, no se cambió nada. '
                f'Líneas={lineas} total={venta.total} '
                f'cuenta={cuenta.monto_total} pagado={cuenta.monto_pagado}')

        subtotal = (CORRECTO / Decimal('1.18')).quantize(
            Decimal('0.01'), ROUND_HALF_UP)
        itbis = CORRECTO - subtotal

        self.stdout.write(f'Total:    {venta.total} -> {CORRECTO}')
        self.stdout.write(f'Subtotal: {venta.subtotal} -> {subtotal}')
        self.stdout.write(f'ITBIS:    {venta.itbis_monto} -> {itbis}')
        self.stdout.write(f'Deuda:    {cuenta.monto_total} -> {CORRECTO}')

        if not options['aplicar']:
            self.stdout.write('No se guardó nada. Agregue --aplicar.')
            return

        Venta.objects.filter(pk=venta.pk).update(
            subtotal=subtotal, itbis_monto=itbis,
            total=CORRECTO, total_a_pagar=CORRECTO)
        CuentaPorCobrar.objects.filter(pk=cuenta.pk).update(
            monto_total=CORRECTO)
        self.stdout.write(self.style.SUCCESS('Factura corregida.'))
