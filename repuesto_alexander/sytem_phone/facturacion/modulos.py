"""
Módulos por usuario.

Un usuario sin personalizar se comporta según su rol, como siempre.
Cuando el superusuario le asigna o quita módulos en la pantalla Roles, mandan
esos módulos: se guardan como permisos del propio usuario (access_<modulo>).
"""
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

MARCA = 'access_personalizado'

# (código, nombre, nombre de la ruta, icono). "Roles" queda solo para superusuario.
MODULOS = [
    ('ventas', 'Facturación', 'ventas', 'bx-receipt'),
    ('cotizacion', 'Cotización', 'cotizacion', 'bx-calculator'),
    ('registrodecliente', 'Registrar Cliente', 'registrodecliente', 'bx-user-plus'),
    ('listadecliente', 'Clientes', 'listadecliente', 'bx-group'),
    ('cuentaporcobrar', 'Cuenta por Cobrar', 'cuentaporcobrar', 'bx-money'),
    ('cuentaporpagar', 'Cuenta Por Pagar', 'cuentaporpagar', 'bx-credit-card'),
    ('reimprimirfactura', 'Reimprimir', 'reimprimirfactura', 'bx-printer'),
    ('inventario', 'Inventario', 'inventario', 'bx-archive'),
    ('entrada', 'Entrada Mercancía', 'entrada', 'bx-package'),
    ('compras', 'Compras', 'compras', 'bx-cart-download'),
    ('registrosuplidores', 'Registrar Suplidores', 'registrosuplidores', 'bx-building'),
    ('gestiondesuplidores', 'Suplidores', 'gestiondesuplidores', 'bx-buildings'),
    ('devoluciones', 'Devoluciones', 'devoluciones', 'bx-undo'),
    ('anular', 'Anular Factura', 'anular', 'bx-x-circle'),
    ('dashboard', 'Dashboard y Reportes', 'dashboard', 'bx-grid-alt'),
]
CODIGOS = [m[0] for m in MODULOS]

# Lo que cada rol ve hoy en su menú
POR_ROL = {
    'Usuario Normal': {
        'ventas', 'cotizacion', 'registrodecliente', 'listadecliente',
        'cuentaporcobrar', 'inventario', 'reimprimirfactura'},
    'Almacén': {
        'entrada', 'compras', 'inventario', 'registrosuplidores',
        'gestiondesuplidores'},
    'Usuario Especial': {
        'ventas', 'cotizacion', 'registrodecliente', 'listadecliente',
        'cuentaporcobrar', 'cuentaporpagar', 'entrada', 'compras', 'inventario',
        'registrosuplidores', 'gestiondesuplidores'},
}

# Vista -> módulos que dan acceso a ella. La caja no forma parte de esto.
_VISTAS_POR_MODULO = {
    'ventas': 'ventas procesar_venta buscar_productos comprobante_venta ventas_por_usuario_pdf',
    'cotizacion': 'cotizacion obtener_productoscotizacion generar_factura ver_factura',
    'registrodecliente': 'registrodecliente guardar_cliente',
    'listadecliente': 'listadecliente obtener_clientes',
    'cuentaporcobrar': (
        'cuentaporcobrar registrar_pago detalle_cuenta aplicar_descuento_factura '
        'generar_reporte_deudas_pdf generar_reporte_vencidas_pdf '
        'generar_historial_cliente_pdf generar_comprobante_pdf lista_comprobantes '
        'eliminar_cuenta_pagada anular_cuenta'),
    'cuentaporpagar': (
        'cuentaporpagar cuentas_por_pagar_datos procesar_pago_cuenta '
        'obtener_detalle_cuenta actualizar_cuenta_por_pagar '
        'eliminar_cuenta_por_pagar generar_factura_pago generar_factura_pdf'),
    'reimprimirfactura': 'reimprimir_factura buscar_facturaR ultima_factura',
    'inventario': 'inventario inventario_datos',
    'entrada': (
        'entrada agregar_nuevo_producto obtener_productos_disponibles '
        'obtener_datos_entrada obtener_datos_plantilla buscar_productos_similares'),
    'compras': 'compras buscar_productos_cuentas_pagar guardar_cuenta_por_pagar',
    'registrosuplidores': 'registrosuplidores',
    'gestiondesuplidores': 'gestiondesuplidores agregar_proveedor get_proveedor_data',
    'devoluciones': (
        'devoluciones buscar_factura_devolucion procesar_devolucion '
        'generar_pdf_devolucion'),
    'anular': (
        'anular buscar_factura anular_factura buscar_comprobante '
        'anular_comprobante_action ultimo_comprobante'),
    'dashboard': (
        'dashboard dashboard_data get_usuarios ventas_por_usuario ventas_usuario_pdf '
        'ventas_por_usuario_pdf movimientos_stock movimientos_stock_pdf reportes '
        'reporte_detallado_vendedor exportar_reporte_csv exportar_reporte_pdf'),
}
VISTAS = {}
for _modulo, _vistas in _VISTAS_POR_MODULO.items():
    for _vista in _vistas.split():
        VISTAS.setdefault(_vista, set()).add(_modulo)


def _permisos_propios(user):
    return set(user.user_permissions.filter(
        codename__startswith='access_').values_list('codename', flat=True))


def personalizado(user):
    return not user.is_superuser and MARCA in _permisos_propios(user)


def modulos_de(user):
    """Módulos que el usuario tiene hoy."""
    if user.is_superuser:
        return set(CODIGOS)
    propios = _permisos_propios(user)
    if MARCA in propios:
        return {c for c in CODIGOS if f'access_{c}' in propios}
    modulos = set()
    for nombre in user.groups.values_list('name', flat=True):
        modulos |= POR_ROL.get(nombre, set())
    return modulos


def restablecer(user):
    """Vuelve a los módulos del rol."""
    user.user_permissions.remove(
        *user.user_permissions.filter(codename__startswith='access_'))


def asignar(user, seleccion):
    seleccion = set(seleccion) & set(CODIGOS)
    restablecer(user)
    por_rol = set()
    for nombre in user.groups.values_list('name', flat=True):
        por_rol |= POR_ROL.get(nombre, set())
    if seleccion == por_rol:
        return
    tipo = ContentType.objects.get_for_model(Group)
    for codigo in [MARCA] + [f'access_{c}' for c in seleccion]:
        permiso, _ = Permission.objects.get_or_create(
            codename=codigo, content_type=tipo, defaults={'name': codigo})
        user.user_permissions.add(permiso)


def concedido(user):
    """Verdadero cuando el módulo de la vista actual fue asignado al usuario."""
    return getattr(user, '_modulo_concedido', False)


class ModulosPorUsuarioMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        necesarios = VISTAS.get(view_func.__name__)
        user = request.user
        if not necesarios or not user.is_authenticated or not personalizado(user):
            return None
        tiene = modulos_de(user)
        if tiene & necesarios:
            user._modulo_concedido = True
            return None
        mensaje = 'No tiene asignado este módulo.'
        if request.method == 'GET' and 'text/html' in request.headers.get('Accept', ''):
            for codigo, _, ruta, _ in MODULOS:
                if codigo in tiene:
                    return redirect(ruta)
            return HttpResponse(
                f'{mensaje} Pida acceso al administrador. '
                f'<a href="{reverse("logout")}">Cerrar sesión</a>', status=403)
        return JsonResponse(
            {'success': False, 'message': mensaje, 'error': mensaje}, status=403)


def menu_usuario(request):
    """Datos para el menú lateral de los usuarios personalizados."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated or not personalizado(user):
        return {}
    tiene = modulos_de(user)
    return {'menu_personalizado': True,
            'menu_modulos': [m for m in MODULOS if m[0] in tiene]}
