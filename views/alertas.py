"""Pantalla de alertas de stock.

Muestra en una sola tabla los productos sin stock, críticos, bajos y los
recuperados hoy (definición D4-A), ordenados del más al menos crítico, con
filtros por estado y por área. Todo se calcula desde el inventario visible y
el historial.
"""
from __future__ import annotations

from html import escape
from typing import Any, Dict, List, Optional

import streamlit as st

from core.exceptions import AuthorizationError
from data.alertas import ESTADOS_ALERTA, resumen_alertas
from data.errors import ErrorDatos
from data.permisos import ADMINISTRADOR
from ui.feedback import boton_reintentar, cargando, mostrar_error, mostrar_vacio
from ui.format import area_visible, fmt_cantidad, fmt_fecha_hora, fmt_fecha_larga, fmt_pct, plural
from ui.layout import metric_grid, nota_metodologia, page_header, status_badge

TONO_ESTADO = {"Sin stock": "muted", "Crítico": "red", "Bajo": "amber", "Recuperado hoy": "green"}
TODAS_LAS_AREAS = "Todas las áreas"


def _con_unidad(valor: Any, unidad: str) -> str:
    texto = fmt_cantidad(valor)
    return f"{texto} {unidad}" if unidad and unidad != "—" and texto != "—" else texto


def _celda_areas(areas: Dict[str, float], unidad: str) -> str:
    if not areas:
        return '<span class="ink-muted">Sin movimientos</span>'
    partes = [
        f"{escape(nombre)}: {escape(_con_unidad(stock, unidad))}"
        for nombre, stock in sorted(areas.items(), key=lambda item: item[1])
    ]
    return '<span class="ink-muted">' + "<br>".join(partes) + "</span>"


def _tabla_alertas(
    filas: List[Dict[str, Any]],
    area: Optional[str],
    *,
    mostrar_areas: bool = True,
) -> str:
    cuerpo = []
    for fila in filas:
        unidad = str(fila.get("unidad") or "")
        estado = str(fila.get("estado") or "—")
        detalle_estado = ""
        if fila.get("recuperado_a"):
            detalle_estado = (
                f'<div class="ink-muted">{escape(fmt_fecha_hora(fila["recuperado_a"]))}'
                + (f" · {escape(str(fila['area_entrada']))}" if fila.get("area_entrada") else "")
                + "</div>"
            )
        proporcion = fila.get("proporcion")
        if not mostrar_areas:
            columna_area = ""
        elif area:
            stock_area = (fila.get("areas") or {}).get(area)
            columna_area = f'<td class="is-num">{escape(_con_unidad(stock_area, unidad))}</td>'
        else:
            columna_area = f"<td>{_celda_areas(fila.get('areas') or {}, unidad)}</td>"
        cuerpo.append(
            "<tr>"
            f"<td>{status_badge(estado, TONO_ESTADO.get(estado, 'muted'))}{detalle_estado}</td>"
            f'<td><span class="ink-product-name">{escape(str(fila.get("producto")))}</span>'
            f'<div class="ink-muted">{escape(str(fila.get("categoria")))}</div></td>'
            f'<td class="is-num"><strong>{escape(_con_unidad(fila.get("stock_actual"), unidad))}</strong></td>'
            f'<td class="is-num">{escape(_con_unidad(fila.get("stock_minimo"), unidad))}</td>'
            f'<td class="is-num">{escape(fmt_pct(proporcion * 100) if proporcion is not None else "—")}</td>'
            f"{columna_area}"
            "</tr>"
        )
    if not mostrar_areas:
        cabecera_area = ""
    elif area:
        cabecera_area = f"<th class='is-num'>Stock en {escape(area)}</th>"
    else:
        cabecera_area = "<th>Stock por área</th>"
    titulo_stock = "Stock total" if mostrar_areas else "Stock"
    return (
        '<div class="ink-table-wrap">'
        '<table class="ink-table">'
        "<thead><tr><th>Estado</th><th>Producto</th>"
        f"<th class='is-num'>{titulo_stock}</th>"
        "<th class='is-num'>Mínimo</th>"
        "<th class='is-num'>% del mínimo</th>"
        f"{cabecera_area}</tr></thead>"
        f'<tbody>{"".join(cuerpo)}</tbody>'
        "</table>"
        "</div>"
    )


def filtrar_alertas(
    alertas: List[Dict[str, Any]],
    estados: Optional[List[str]] = None,
    area: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Filtra por estado y por área, conservando el orden de criticidad."""
    resultado = []
    for fila in alertas:
        if estados and fila.get("estado") not in estados:
            continue
        if area:
            en_area = area in (fila.get("areas") or {}) or fila.get("area_entrada") == area
            if not en_area:
                continue
        resultado.append(fila)
    return resultado


def render_alertas() -> None:
    """Renderiza las alertas de stock del alcance del usuario."""
    user = st.session_state.get("user") or {}
    es_admin = user.get("rol") == ADMINISTRADOR
    area_usuario = area_visible(user.get("area_asignada"))

    if es_admin:
        page_header("Alertas de stock", "Productos que requieren atención en todas las áreas")
        sin_datos = (
            "Aún no hay productos registrados. Cuando agregues productos, "
            "aquí verás los que estén sin stock, críticos o bajos."
        )
    else:
        page_header(
            "Alertas de stock",
            f"Productos que requieren atención en tu área · {area_usuario}"
            if area_usuario
            else "Productos que requieren atención en tu área",
        )
        sin_datos = (
            "Aún no hay movimientos en tu área. Cuando se registren entradas, "
            "aquí verás los productos sin stock, críticos o bajos."
        )

    if not es_admin and not area_usuario:
        mostrar_error(
            AuthorizationError(
                "Tu cuenta no tiene un área válida asignada. Contacta al administrador."
            )
        )
        return

    try:
        with cargando("Calculando alertas de stock…"):
            resumen = resumen_alertas(usuario=user)
    except (ErrorDatos, AuthorizationError) as exc:
        mostrar_error(exc, prefijo="No se pudieron calcular las alertas.")
        boton_reintentar("alertas")
        return

    conteos = resumen["conteos"]
    metric_grid(
        [
            {"label": "Sin stock", "value": fmt_cantidad(conteos["sin_stock"]),
             "hint": "Sin existencias.", "tone": "muted"},
            {"label": "Críticos", "value": fmt_cantidad(conteos["criticos"]),
             "hint": "Bajo el 70% del mínimo.", "tone": "red"},
            {"label": "Bajos", "value": fmt_cantidad(conteos["bajos"]),
             "hint": "Entre el 70% y el mínimo.", "tone": "amber"},
            {"label": "Recuperados hoy", "value": fmt_cantidad(conteos["recuperados"]),
             "hint": "Volvieron sobre el mínimo con una entrada de hoy.", "tone": "green"},
        ]
    )

    if resumen["total_productos"] == 0:
        mostrar_vacio(sin_datos)
        return

    alertas = resumen.get("alertas") or []

    col_estado, col_area = st.columns([2, 1])
    with col_estado:
        estados = st.multiselect(
            "Estado del stock",
            list(ESTADOS_ALERTA),
            default=[e for e in ESTADOS_ALERTA if e != "Recuperado hoy"],
            key="alertas_estados",
            placeholder="Todos los estados",
        )
    area_filtro: Optional[str] = None
    with col_area:
        if es_admin:
            nombres_area = sorted(
                {nombre for fila in alertas for nombre in (fila.get("areas") or {})}
                | {fila["area_entrada"] for fila in alertas if fila.get("area_entrada")}
            )
            elegida = st.selectbox(
                "Área",
                [TODAS_LAS_AREAS] + nombres_area,
                key="alertas_area",
                disabled=not resumen.get("areas_disponibles", True),
                help="Muestra los productos con stock o movimientos en esa área.",
            )
            area_filtro = None if elegida == TODAS_LAS_AREAS else elegida
        else:
            st.selectbox("Área", [area_usuario], disabled=True, key="alertas_area_operario")

    if es_admin and not resumen.get("areas_disponibles", True):
        st.caption("No se pudo cargar el detalle por área; el filtro de área no está disponible.")

    visibles = filtrar_alertas(alertas, estados, area_filtro)
    if not alertas:
        mostrar_vacio("No hay productos en alerta. Todos están en o sobre su mínimo.")
    elif not visibles:
        mostrar_vacio("No hay productos que coincidan con los filtros seleccionados.")
    else:
        st.markdown(
            '<div class="ink-table-meta">'
            f"<span>{plural(len(visibles), 'producto')} · del más al menos crítico</span>"
            "</div>",
            unsafe_allow_html=True,
        )
        # Para un operario el stock ya es el de su área: no se repite la columna.
        st.markdown(
            _tabla_alertas(visibles, area_filtro, mostrar_areas=es_admin),
            unsafe_allow_html=True,
        )

    nota_metodologia([
        f"Alertas calculadas al {fmt_fecha_larga(resumen.get('fecha'))}.",
        "Orden: Sin stock → Crítico → Bajo → Recuperado hoy. Dentro de cada "
        "estado, primero el producto más lejos de su mínimo.",
        "El estado se calcula con el stock total del producto frente a su "
        "mínimo. El filtro de área muestra los productos con movimientos en esa "
        "área y su stock allí.",
        "«Recuperado hoy» cuenta las entradas del día que dejaron un producto "
        "en o sobre su mínimo, partiendo de una situación bajo el mínimo. Es un "
        "cálculo del día y no un estado almacenado.",
    ])
