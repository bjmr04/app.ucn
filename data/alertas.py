"""Alertas de stock calculadas sobre el inventario visible.

Reutiliza el read model de inventario y el historial. "Recuperados hoy" sigue
la definición D4-A: una entrada del día que deja el producto en o sobre su
mínimo, partiendo de una situación bajo el mínimo.
"""
from __future__ import annotations

from core.tiempo import hoy_chile
from datetime import date
from typing import Any, Dict, List, Optional

from data.catalogos import listar_areas, listar_tipos_movimiento
from data.inventario import (
    historial,
    inventario_visible,
    resumen_movimientos_por_producto_area,
)

# Orden de prioridad: menor número = más crítico.
PRIORIDAD_ESTADO = {"Sin stock": 0, "Crítico": 1, "Bajo": 2, "Recuperado hoy": 3}
ESTADOS_ALERTA = tuple(PRIORIDAD_ESTADO)


def _normalizar(texto: Any) -> str:
    return " ".join(str(texto or "").strip().casefold().split())


def _id_int(valor: Any) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return 0


def _recuperados(
    filas: List[Dict[str, Any]],
    movimientos: List[Dict[str, Any]],
    tipos: Dict[int, Dict[str, Any]],
    areas: Dict[int, str],
) -> List[Dict[str, Any]]:
    """Detecta entradas de hoy que sacaron al producto de bajo el mínimo."""
    visibles = {fila.get("id_producto"): fila for fila in filas}
    por_producto: Dict[int, List[Dict[str, Any]]] = {}

    for movimiento in movimientos:
        id_producto = _id_int(movimiento.get("id_producto"))
        if id_producto in visibles:
            por_producto.setdefault(id_producto, []).append(movimiento)

    recuperados: List[Dict[str, Any]] = []
    for id_producto, movimientos_producto in por_producto.items():
        fila = visibles[id_producto]
        minimo = fila.get("stock_minimo") or 0
        if minimo <= 0:
            continue

        ordenados = sorted(
            movimientos_producto,
            key=lambda movimiento: (
                str(movimiento.get("fecha_hora_registro") or ""),
                _id_int(movimiento.get("id_hecho_inventario")),
            ),
        )

        delta_total = 0.0
        for movimiento in ordenados:
            tipo = tipos.get(_id_int(movimiento.get("id_tipo_movimiento"))) or {}
            try:
                factor = int(tipo.get("factor_stock"))
            except (TypeError, ValueError):
                factor = 0
            try:
                cantidad = float(movimiento.get("cantidad") or 0)
            except (TypeError, ValueError):
                cantidad = 0.0
            delta_total += cantidad * factor

        try:
            stock_actual = float(fila.get("stock_actual") or 0)
        except (TypeError, ValueError):
            stock_actual = 0.0
        stock = stock_actual - delta_total

        for movimiento in ordenados:
            tipo = tipos.get(_id_int(movimiento.get("id_tipo_movimiento"))) or {}
            try:
                factor = int(tipo.get("factor_stock"))
            except (TypeError, ValueError):
                factor = 0
            try:
                cantidad = float(movimiento.get("cantidad") or 0)
            except (TypeError, ValueError):
                cantidad = 0.0

            anterior = stock
            stock += cantidad * factor
            es_entrada = _normalizar(tipo.get("tipo_movimiento")) == "entrada"
            if es_entrada and anterior < float(minimo) <= stock:
                recuperados.append(
                    {
                        "id_producto": id_producto,
                        "producto": fila.get("nombre") or "Sin nombre",
                        "categoria": fila.get("categoria") or "Sin categoría",
                        "unidad": fila.get("unidad") or "",
                        "area": areas.get(_id_int(movimiento.get("id_area")), "Sin área"),
                        "stock_actual": stock_actual,
                        "stock_minimo": float(minimo),
                        "stock_despues": stock,
                        "estado": fila.get("estado"),
                        "recuperado_a": movimiento.get("fecha_hora_registro"),
                        "cantidad": cantidad,
                        "rut_usuario": str(movimiento.get("rut_usuario") or ""),
                    }
                )
                break

    recuperados.sort(
        key=lambda fila: str(fila.get("recuperado_a") or ""),
        reverse=True,
    )
    return recuperados


def _stock_por_area(
    snapshot: Dict[Any, Dict[str, float]],
    areas: Dict[int, str],
) -> Dict[int, Dict[str, float]]:
    """{id_producto: {nombre_área: stock}} para las áreas con movimientos."""
    resultado: Dict[int, Dict[str, float]] = {}
    for (id_producto, id_area), datos in snapshot.items():
        nombre = areas.get(_id_int(id_area), "Sin área")
        por_area = resultado.setdefault(_id_int(id_producto), {})
        por_area[nombre] = round(por_area.get(nombre, 0.0) + float(datos.get("stock") or 0), 4)
    return resultado


def _proporcion_minimo(stock: Any, minimo: Any) -> Optional[float]:
    try:
        minimo_f = float(minimo or 0)
        return float(stock or 0) / minimo_f if minimo_f > 0 else None
    except (TypeError, ValueError):
        return None


def unificar_alertas(
    en_alerta: List[Dict[str, Any]],
    recuperados: List[Dict[str, Any]],
    stock_areas: Optional[Dict[int, Dict[str, float]]] = None,
) -> List[Dict[str, Any]]:
    """Une todas las alertas en una sola lista, de la más a la menos crítica.

    Orden: Sin stock → Crítico → Bajo → Recuperado hoy. Dentro de cada estado,
    primero el producto con menor stock respecto de su mínimo, luego por nombre.
    Un producto que se recuperó hoy pero volvió a quedar en alerta aparece solo
    con su estado actual.
    """
    stock_areas = stock_areas or {}
    filas: List[Dict[str, Any]] = []
    en_alerta_ids = set()
    for fila in en_alerta:
        id_producto = _id_int(fila.get("id_producto"))
        en_alerta_ids.add(id_producto)
        filas.append(
            {
                "id_producto": id_producto,
                "producto": fila.get("nombre") or fila.get("producto") or "Sin nombre",
                "categoria": fila.get("categoria") or "Sin categoría",
                "unidad": fila.get("unidad") or "",
                "stock_actual": fila.get("stock_actual"),
                "stock_minimo": fila.get("stock_minimo"),
                "estado": fila.get("estado"),
                "proporcion": _proporcion_minimo(fila.get("stock_actual"), fila.get("stock_minimo")),
                "areas": dict(stock_areas.get(id_producto, {})),
                "recuperado_a": None,
                "area_entrada": None,
            }
        )
    for fila in recuperados:
        id_producto = _id_int(fila.get("id_producto"))
        if id_producto in en_alerta_ids:
            continue
        filas.append(
            {
                "id_producto": id_producto,
                "producto": fila.get("producto") or "Sin nombre",
                "categoria": fila.get("categoria") or "Sin categoría",
                "unidad": fila.get("unidad") or "",
                "stock_actual": fila.get("stock_actual"),
                "stock_minimo": fila.get("stock_minimo"),
                "estado": "Recuperado hoy",
                "proporcion": _proporcion_minimo(fila.get("stock_actual"), fila.get("stock_minimo")),
                "areas": dict(stock_areas.get(id_producto, {})),
                "recuperado_a": fila.get("recuperado_a"),
                "area_entrada": fila.get("area"),
            }
        )

    def clave(fila: Dict[str, Any]):
        proporcion = fila["proporcion"]
        try:
            stock = float(fila.get("stock_actual") or 0)
        except (TypeError, ValueError):
            stock = 0.0
        return (
            PRIORIDAD_ESTADO.get(fila["estado"], len(PRIORIDAD_ESTADO)),
            proporcion if proporcion is not None else stock,
            str(fila["producto"]).casefold(),
        )

    filas.sort(key=clave)
    return filas


def resumen_alertas(
    *,
    usuario: Optional[Dict[str, Any]] = None,
    hoy: Optional[date] = None,
) -> Dict[str, Any]:
    """Agrupa sin stock, críticos, bajos y recuperados del día."""
    dia = hoy or hoy_chile()
    filas = inventario_visible(usuario=usuario)
    sin_stock = [fila for fila in filas if fila.get("estado") == "Sin stock"]
    criticos = [fila for fila in filas if fila.get("estado") == "Crítico"]
    bajos = [fila for fila in filas if fila.get("estado") == "Bajo"]

    movimientos = historial(
        desde=dia,
        hasta=dia,
        limite=500,
        usuario=usuario,
    )
    tipos = {
        _id_int(tipo.get("id_tipo_movimiento")): tipo
        for tipo in listar_tipos_movimiento(incluir_inactivos=True)
    }
    areas = {
        _id_int(area.get("id_area")): str(area.get("nombre_area") or "Sin área")
        for area in listar_areas(incluir_inactivas=True)
    }

    recuperados = _recuperados(filas, movimientos, tipos, areas)

    try:
        stock_areas = _stock_por_area(
            resumen_movimientos_por_producto_area(usuario=usuario), areas
        )
        areas_disponibles = True
    except Exception:  # El detalle por área es complementario: no bloquea las alertas.
        stock_areas, areas_disponibles = {}, False

    return {
        "alertas": unificar_alertas(sin_stock + criticos + bajos, recuperados, stock_areas),
        "areas_disponibles": areas_disponibles,
        "fecha": dia,
        "total_productos": len(filas),
        "sin_stock": sin_stock,
        "criticos": criticos,
        "bajos": bajos,
        "recuperados": recuperados,
        "conteos": {
            "sin_stock": len(sin_stock),
            "criticos": len(criticos),
            "bajos": len(bajos),
            "recuperados": len(recuperados),
        },
    }
