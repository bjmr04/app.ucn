"""Pruebas de las alertas de stock y de la definición D4-A."""
from datetime import date

from data.alertas import _recuperados, resumen_alertas

FILAS = [
    {
        "id_producto": 1,
        "nombre": "Tomate",
        "categoria": "Verduras",
        "unidad": "kg",
        "stock_actual": 12,
        "stock_minimo": 10,
        "estado": "Disponible",
    },
    {
        "id_producto": 2,
        "nombre": "Harina",
        "categoria": "Insumos",
        "unidad": "kg",
        "stock_actual": 4,
        "stock_minimo": 10,
        "estado": "Crítico",
    },
    {
        "id_producto": 3,
        "nombre": "Aceite",
        "categoria": "Insumos",
        "unidad": "L",
        "stock_actual": 8,
        "stock_minimo": 10,
        "estado": "Bajo",
    },
    {
        "id_producto": 4,
        "nombre": "Sal",
        "categoria": "Insumos",
        "unidad": "kg",
        "stock_actual": 0,
        "stock_minimo": 5,
        "estado": "Sin stock",
    },
]

TIPOS = {
    1: {"id_tipo_movimiento": 1, "tipo_movimiento": "Entrada", "factor_stock": 1},
    2: {"id_tipo_movimiento": 2, "tipo_movimiento": "Salida", "factor_stock": -1},
    4: {"id_tipo_movimiento": 4, "tipo_movimiento": "Ajuste positivo", "factor_stock": 1},
}
AREAS = {1: "Barra", 2: "Cocina"}


def _movimiento(
    id_producto,
    cantidad,
    id_tipo,
    id_area=1,
    fecha="2026-11-03T10:00:00",
    id_hecho=1,
):
    return {
        "id_hecho_inventario": id_hecho,
        "id_producto": id_producto,
        "id_area": id_area,
        "id_tipo_movimiento": id_tipo,
        "cantidad": cantidad,
        "rut_usuario": "11111111-1",
        "fecha_hora_registro": fecha,
    }


def test_recuperado_cuando_entrada_cruza_el_minimo():
    movimientos = [_movimiento(1, 5, 1)]

    recuperados = _recuperados(FILAS, movimientos, TIPOS, AREAS)

    assert len(recuperados) == 1
    assert recuperados[0]["producto"] == "Tomate"
    assert recuperados[0]["stock_despues"] == 12
    assert recuperados[0]["area"] == "Barra"


def test_no_se_recupera_si_ya_estaba_sobre_el_minimo():
    filas = [{**FILAS[0], "stock_actual": 20}]
    movimientos = [_movimiento(1, 5, 1)]

    assert _recuperados(filas, movimientos, TIPOS, AREAS) == []


def test_ajuste_positivo_no_cuenta_como_entrada():
    filas = [{**FILAS[0], "stock_actual": 12}]
    movimientos = [_movimiento(1, 5, 4)]

    assert _recuperados(filas, movimientos, TIPOS, AREAS) == []


def test_secuencia_salida_y_entrada_del_dia():
    filas = [{**FILAS[0], "stock_actual": 13}]
    movimientos = [
        _movimiento(1, 2, 2, fecha="2026-11-03T09:00:00", id_hecho=1),
        _movimiento(1, 10, 1, fecha="2026-11-03T10:00:00", id_hecho=2),
    ]

    recuperados = _recuperados(filas, movimientos, TIPOS, AREAS)

    assert len(recuperados) == 1
    assert recuperados[0]["stock_despues"] == 13
    assert recuperados[0]["recuperado_a"] == "2026-11-03T10:00:00"


def test_producto_fuera_del_inventario_visible_se_ignora():
    movimientos = [_movimiento(99, 5, 1)]

    assert _recuperados(FILAS, movimientos, TIPOS, AREAS) == []


def test_resumen_agrupa_estados_y_recuperados(monkeypatch):
    monkeypatch.setattr(
        "data.alertas.inventario_visible",
        lambda *, usuario=None: FILAS,
    )
    movimientos = [_movimiento(1, 5, 1)]
    monkeypatch.setattr(
        "data.alertas.historial",
        lambda **kwargs: movimientos,
    )
    monkeypatch.setattr(
        "data.alertas.listar_tipos_movimiento",
        lambda incluir_inactivos=False: list(TIPOS.values()),
    )
    monkeypatch.setattr(
        "data.alertas.listar_areas",
        lambda incluir_inactivas=False: [
            {"id_area": 1, "nombre_area": "Barra"},
            {"id_area": 2, "nombre_area": "Cocina"},
        ],
    )

    resumen = resumen_alertas(usuario={"rol": "Administrador"}, hoy=date(2026, 11, 3))

    assert resumen["conteos"] == {
        "sin_stock": 1,
        "criticos": 1,
        "bajos": 1,
        "recuperados": 1,
    }
    assert len(resumen["sin_stock"]) == 1
    assert len(resumen["criticos"]) == 1
    assert len(resumen["bajos"]) == 1
    assert resumen["fecha"] == date(2026, 11, 3)


def test_resumen_sin_productos(monkeypatch):
    monkeypatch.setattr(
        "data.alertas.inventario_visible",
        lambda *, usuario=None: [],
    )
    monkeypatch.setattr("data.alertas.historial", lambda **kwargs: [])
    monkeypatch.setattr(
        "data.alertas.listar_tipos_movimiento",
        lambda incluir_inactivos=False: [],
    )
    monkeypatch.setattr(
        "data.alertas.listar_areas",
        lambda incluir_inactivas=False: [],
    )

    resumen = resumen_alertas(usuario={"rol": "Administrador"})

    assert resumen["conteos"] == {
        "sin_stock": 0,
        "criticos": 0,
        "bajos": 0,
        "recuperados": 0,
    }
    assert resumen["total_productos"] == 0


# --- Tabla única: orden por criticidad y filtros --------------------------------


def _fila_alerta(id_producto, nombre, estado, stock, minimo):
    return {
        "id_producto": id_producto,
        "nombre": nombre,
        "categoria": "Bar",
        "unidad": "UN",
        "stock_actual": stock,
        "stock_minimo": minimo,
        "estado": estado,
    }


def test_unificar_alertas_ordena_de_mas_a_menos_critico():
    from data.alertas import unificar_alertas

    en_alerta = [
        _fila_alerta(1, "Limones", "Bajo", 9, 10),
        _fila_alerta(2, "Hielo", "Crítico", 1, 10),
        _fila_alerta(3, "Ron", "Sin stock", 0, 5),
        _fila_alerta(4, "Pisco", "Crítico", 6, 10),
        _fila_alerta(5, "Menta", "Bajo", 7, 10),
    ]
    recuperados = [
        {"id_producto": 6, "producto": "Vodka", "stock_actual": 12, "stock_minimo": 10,
         "area": "Bar", "recuperado_a": "2026-11-30T12:00:00"},
        # Se recuperó y volvió a caer: solo aparece con su estado actual.
        {"id_producto": 1, "producto": "Limones", "stock_actual": 9, "stock_minimo": 10},
    ]
    stock_areas = {2: {"Bar": 1.0}, 6: {"Bar": 12.0}}

    filas = unificar_alertas(en_alerta, recuperados, stock_areas)

    assert [f["producto"] for f in filas] == [
        "Ron", "Hielo", "Pisco", "Menta", "Limones", "Vodka",
    ]
    assert [f["estado"] for f in filas] == [
        "Sin stock", "Crítico", "Crítico", "Bajo", "Bajo", "Recuperado hoy",
    ]
    assert filas[1]["areas"] == {"Bar": 1.0}
    assert filas[-1]["area_entrada"] == "Bar"


def test_stock_por_area_agrupa_por_nombre_de_area():
    from data.alertas import _stock_por_area

    snapshot = {(1, 10): {"stock": 3}, (1, 20): {"stock": 2}, (2, 10): {"stock": 0}}
    areas = {10: "Bar", 20: "Cocina"}

    assert _stock_por_area(snapshot, areas) == {
        1: {"Bar": 3.0, "Cocina": 2.0},
        2: {"Bar": 0.0},
    }


def test_filtrar_alertas_por_estado_y_area():
    from views.alertas import filtrar_alertas

    alertas = [
        {"producto": "Ron", "estado": "Sin stock", "areas": {"Bar": 0}},
        {"producto": "Papas", "estado": "Crítico", "areas": {"Cocina": 1}},
        {"producto": "Hielo", "estado": "Bajo", "areas": {"Bar": 2, "Cocina": 1}},
        {"producto": "Vodka", "estado": "Recuperado hoy", "areas": {}, "area_entrada": "Bar"},
    ]

    assert [f["producto"] for f in filtrar_alertas(alertas, ["Crítico", "Bajo"])] == ["Papas", "Hielo"]
    assert [f["producto"] for f in filtrar_alertas(alertas, None, "Bar")] == ["Ron", "Hielo", "Vodka"]
    assert [f["producto"] for f in filtrar_alertas(alertas, ["Bajo"], "Cocina")] == ["Hielo"]
    assert len(filtrar_alertas(alertas)) == 4
