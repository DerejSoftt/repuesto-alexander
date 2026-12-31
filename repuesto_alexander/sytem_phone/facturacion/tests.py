import json
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (Cliente, CuentaPorCobrar, CuentaPorPagar, EntradaProducto,
                     MovimientoStock, PagoCuentaPorCobrar, Proveedor, Venta)


@override_settings(
    STATICFILES_STORAGE='django.contrib.staticfiles.storage.StaticFilesStorage',
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user('admin1', password='x', is_superuser=True)
        self.cajera = self.usuario('cajera', 'Usuario Normal')
        self.almacen = self.usuario('almacen1', 'Almacén')
        self.proveedor = Proveedor.objects.create(
            nombre_empresa='Sup', rnc='1', nombre_contacto='c',
            email='a@b.co', telefono='1', ciudad='SD')
        self.producto = EntradaProducto.objects.create(
            numero_factura='F1', proveedor=self.proveedor, descripcion='Mica',
            marca='honda', color='negro', cantidad=10,
            costo=Decimal('50'), precio=Decimal('100'))
        self.cliente = Cliente.objects.create(
            full_name='Cliente Uno', identification_number='001',
            credit_limit=Decimal('100000'))

    def usuario(self, nombre, grupo):
        u = User.objects.create_user(nombre, password='x')
        u.groups.add(Group.objects.get_or_create(name=grupo)[0])
        return u

    def post_json(self, user, url, data):
        if user:
            self.client.force_login(user)
        return self.client.post(url, json.dumps(data), content_type='application/json')

    def vender(self, user, items, **extra):
        self.client.force_login(user)
        precio = self.producto.precio_con_itbis
        total = sum(precio * q for q in items)
        datos = {
            'payment_type': 'contado', 'payment_method': 'efectivo',
            'subtotal': str(total), 'itbis_monto': '0', 'itbis_porcentaje': '0',
            'total': str(total), 'client_name': 'Juan',
            'sale_items': json.dumps([
                {'id': self.producto.id, 'name': 'Mica', 'quantity': q,
                 'price': str(precio), 'subtotal': str(precio * q)} for q in items]),
        }
        datos.update(extra)
        return self.client.post('/procesar-venta/', datos).json()

    def cuenta(self, total='1000.00'):
        venta = Venta.objects.create(
            vendedor=self.admin, cliente=self.cliente, cliente_nombre='Cliente Uno',
            tipo_venta='credito', metodo_pago='efectivo', subtotal=Decimal(total),
            total=Decimal(total), total_a_pagar=Decimal(total), completada=True)
        return CuentaPorCobrar.objects.create(
            venta=venta, cliente=self.cliente, monto_total=Decimal(total),
            fecha_vencimiento=timezone.now().date())


class PermisosTests(Base):
    def test_stock_exige_superusuario(self):
        datos = {'producto_id': self.producto.id, 'nueva_cantidad': 0}
        self.assertEqual(self.post_json(None, '/actualizar-stock/', datos).status_code, 401)
        self.assertEqual(self.post_json(self.cajera, '/actualizar-stock/', datos).status_code, 403)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.cantidad, 10)
        self.assertTrue(self.post_json(self.admin, '/actualizar-stock/', datos).json()['success'])
        self.assertEqual(MovimientoStock.objects.count(), 1)

    def test_descuento_por_rol(self):
        cuenta = self.cuenta()
        url = f'/aplicar-descuento-factura/{cuenta.id}/'
        self.assertEqual(self.post_json(self.almacen, url, {'porcentaje': 5}).status_code, 403)
        self.assertEqual(self.post_json(self.cajera, url, {'porcentaje': 6}).status_code, 403)
        self.assertTrue(self.post_json(self.cajera, url, {'porcentaje': 5}).json()['success'])
        # el tope es acumulado
        self.assertEqual(self.post_json(self.cajera, url, {'porcentaje': 1}).status_code, 403)
        self.assertTrue(self.post_json(self.admin, url, {'porcentaje': 10}).json()['success'])

    def test_no_se_perdona_deuda_al_registrar_pago(self):
        cuenta = self.cuenta()
        datos = {'cuenta_id': cuenta.id, 'monto': 1, 'descuento_monto': 999,
                 'metodo_pago': 'efectivo'}
        self.assertEqual(self.post_json(self.cajera, '/registrar-pago/', datos).status_code, 403)
        self.assertEqual(PagoCuentaPorCobrar.objects.count(), 0)
        datos.update(monto=1000, descuento_monto=0)
        self.assertTrue(self.post_json(self.cajera, '/registrar-pago/', datos).json()['success'])

    def test_anular_solo_superusuario(self):
        venta = self.vender(self.cajera, [2])
        datos = {'numero_factura': venta['numero_factura'], 'motivo': 'x'}
        self.assertEqual(self.client.post('/anular_factura/', datos).status_code, 403)
        self.client.force_login(self.admin)
        self.assertTrue(self.client.post('/anular_factura/', datos).json()['success'])
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.cantidad, 10)

    def test_reportes_y_costos(self):
        self.client.force_login(self.cajera)
        for url in ['/dashboard/data/', '/reportes', '/dashboard/movimientos/']:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        producto = self.client.get('/inventario/datos/').json()['productos'][0]
        self.assertNotIn('costo', producto)
        self.client.force_login(self.admin)
        producto = self.client.get('/inventario/datos/').json()['productos'][0]
        self.assertIn('costo', producto)

    def test_bloqueo_tras_cinco_intentos(self):
        for _ in range(5):
            self.client.post('/', {'username': 'cajera', 'password': 'mala'})
        r = self.client.post('/', {'username': 'cajera', 'password': 'x'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)


class VentaTests(Base):
    def test_itbis_y_total_los_calcula_el_servidor(self):
        r = self.vender(self.cajera, [1])
        self.assertTrue(r['success'], r)
        venta = Venta.objects.get(id=r['venta_id'])
        self.assertEqual(venta.total, Decimal('118.00'))
        self.assertEqual(venta.itbis_porcentaje, Decimal('18.00'))
        self.assertEqual(venta.subtotal, Decimal('100.00'))
        self.assertEqual(venta.itbis_monto, Decimal('18.00'))

    def test_stock_y_movimiento_de_venta(self):
        self.assertTrue(self.vender(self.cajera, [2, 3])['success'])
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.cantidad, 5)
        movimientos = MovimientoStock.objects.filter(tipo_movimiento='venta')
        self.assertEqual(movimientos.count(), 2)
        self.assertEqual(movimientos.first().usuario, self.cajera)

    def test_lineas_repetidas_no_venden_mas_del_stock(self):
        self.assertFalse(self.vender(self.cajera, [6, 6])['success'])
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.cantidad, 10)

    def test_texto_peligroso_se_neutraliza(self):
        r = self.vender(self.cajera, [1], client_name='<img src=x onerror=alert(1)>')
        nombre = Venta.objects.get(id=r['venta_id']).cliente_nombre
        self.assertNotIn('<', nombre)
        self.assertNotIn('onerror=', nombre)


class PantallasTests(Base):
    def test_detalle_de_cuenta_y_reporte_de_vendedor(self):
        self.vender(self.admin, [1])
        cuenta = self.cuenta()
        self.assertEqual(self.client.get(f'/cuentas-por-cobrar/{cuenta.id}/').status_code, 200)
        self.assertEqual(self.client.get(f'/reportes/vendedor/{self.admin.id}/').status_code, 200)
        self.assertEqual(self.client.get('/reportes/exportar/csv/').status_code, 200)

    def test_eliminar_usuario_o_suplidor_con_historial(self):
        self.vender(self.cajera, [1])
        self.client.force_login(self.admin)
        r = self.client.post('/roles', {'action': 'delete_user', 'user_id': self.cajera.id})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(User.objects.filter(id=self.cajera.id).exists())
        self.client.post('/proveedores/eliminar/', {'supplierId': self.proveedor.id})
        self.assertTrue(Proveedor.objects.filter(id=self.proveedor.id).exists())

    def test_cuentas_por_pagar(self):
        datos = {'proveedor_id': self.proveedor.id, 'numero_factura': 'A1',
                 'fecha_entrada': '2026-12-30', 'condicion': 'credito', 'rnc': '1',
                 'productos': [{'producto_id': 999999, 'cantidad': 1, 'costo': '1'}]}
        self.assertFalse(self.post_json(self.admin, '/guardar-cuenta-por-pagar/', datos).json()['success'])
        self.assertFalse(CuentaPorPagar.objects.exists())  # sin cabecera huérfana
        datos['productos'] = [{'producto_id': self.producto.id, 'cantidad': 2, 'costo': '10'}]
        self.assertTrue(self.post_json(self.admin, '/guardar-cuenta-por-pagar/', datos).json()['success'])
        cuenta = CuentaPorPagar.objects.get()
        r = self.post_json(self.admin, f'/cuentas-por-pagar/actualizar/{cuenta.id}/',
                           {'fecha_vencimiento': '2027-01-30'})
        self.assertEqual(r.status_code, 200)
        self.post_json(self.admin, f'/cuentas-por-pagar/procesar-pago/{cuenta.id}/',
                       {'fecha_pago': '2026-12-30', 'metodo_pago': 'efectivo'})
        r = self.client.get(f'/cuentas-por-pagar/factura-pdf/{cuenta.id}/')
        self.assertEqual(r['Content-Type'], 'application/pdf')

    def test_margen_enorme_no_falla(self):
        self.producto.costo = Decimal('1')
        self.producto.precio = Decimal('500')
        self.producto.save()
        self.assertEqual(self.producto.porcentaje_minorista, Decimal('999.99'))


class ModulosPorUsuarioTests(Base):
    def guardar(self, user, modulos):
        self.client.force_login(self.admin)
        r = self.client.post('/roles', {'action': 'user_modules', 'user_id': user.id,
                                        'modulos': modulos})
        self.assertEqual(r.status_code, 302)

    def test_quitar_modulo(self):
        self.guardar(self.cajera, ['inventario'])
        self.client.force_login(self.cajera)
        self.assertEqual(self.client.get('/ventas').status_code, 403)
        self.assertEqual(self.client.get('/cuentaporcobrar').status_code, 403)
        self.assertEqual(self.client.get('/inventario').status_code, 200)
        r = self.client.get('/ventas', HTTP_ACCEPT='text/html')
        self.assertRedirects(r, '/inventario')
        self.assertFalse(self.vender(self.cajera, [1])['success'])
        menu = self.client.get('/inventario').content.decode()
        self.assertNotIn('href="/cotizacion"', menu)

    def test_asignar_modulo_de_otro_rol(self):
        self.guardar(self.almacen, ['entrada', 'ventas', 'dashboard'])
        self.client.force_login(self.almacen)
        for url in ['/ventas', '/entrada', '/dashboard', '/reportes']:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertTrue(self.vender(self.almacen, [1])['success'])
        self.assertEqual(self.client.get('/roles').status_code, 302)
        self.assertEqual(self.client.get('/anular').status_code, 403)
        self.assertIn('href="/ventas"', self.client.get('/entrada').content.decode())

    def test_asignar_anular(self):
        venta = self.vender(self.cajera, [1])
        self.guardar(self.cajera, ['ventas', 'anular'])
        self.client.force_login(self.cajera)
        r = self.client.post('/anular_factura/', {
            'numero_factura': venta['numero_factura'], 'motivo': 'x'})
        self.assertTrue(r.json()['success'])

    def test_restablecer_y_usuarios_sin_cambios(self):
        self.guardar(self.cajera, [])
        self.client.force_login(self.cajera)
        self.assertEqual(self.client.get('/ventas').status_code, 403)
        self.client.force_login(self.admin)
        self.client.post('/roles', {'action': 'user_modules', 'user_id': self.cajera.id,
                                    'restablecer': '1'})
        self.client.force_login(self.cajera)
        self.assertEqual(self.client.get('/ventas').status_code, 200)

    def test_solo_superusuario_asigna(self):
        self.client.force_login(self.cajera)
        self.client.post('/roles', {'action': 'user_modules', 'user_id': self.cajera.id,
                                    'modulos': ['dashboard']})
        self.assertEqual(self.client.get('/reportes').status_code, 403)

    def test_menu_en_todas_las_pantallas(self):
        import re
        from .modulos import MODULOS
        todos = [m[0] for m in MODULOS]
        self.guardar(self.cajera, [c for c in todos if c != "cotizacion"])
        self.client.force_login(self.cajera)
        for codigo, _, ruta, _ in MODULOS:
            if codigo == "cotizacion":
                continue
            r = self.client.get(reverse(ruta))
            self.assertEqual(r.status_code, 200, codigo)
            menu = re.search(r'class="sidebar-menu".*?</nav>', r.content.decode(), re.S)
            self.assertIsNotNone(menu, codigo)
            self.assertNotIn(reverse("cotizacion") + '"', menu.group(0), codigo)
            self.assertIn(reverse("compras") + '"', menu.group(0), codigo)


class CrearUsuarioTests(Base):
    def crear(self, nombre, clave):
        self.client.force_login(self.admin)
        rol = Group.objects.get(name='Usuario Normal')
        return self.client.post('/roles', {
            'action': 'create_user', 'username': nombre, 'email': f'{nombre}@x.local',
            'password': clave, 'role_id': rol.id, 'status': 'activo'}, follow=True)

    def test_clave_de_seis_caracteres(self):
        self.crear('nuevo1', '123456')
        self.assertTrue(User.objects.get(username='nuevo1').check_password('123456'))

    def test_clave_corta_avisa_en_espanol(self):
        r = self.crear('nuevo2', '1234')
        self.assertFalse(User.objects.filter(username='nuevo2').exists())
        self.assertIn('al menos 6 caracteres', r.content.decode())
