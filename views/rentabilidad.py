"""Pantalla de Rentabilidad de INKubiertos.

Muestra las ventas reales importadas desde FUDO y calcula costo, utilidad y
margen solo cuando existe producto vinculado, cantidad informada y costo base
válido. Las ventas sin costo se informan aparte y nunca se presentan como
utilidad cero. No se calcula rentabilidad por área ni se inventan eventos.

Orden de la pantalla:
1. Ingresos del reporte horario FUDO (gráfico por día, semana o mes).
2. Rentabilidad de jornadas conciliadas.
3. Rentabilidad del detalle por producto.
4. Jornadas con artistas, comparadas con jornadas sin evento.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from html import escape
from typing import Any, Dict, Iterable, List, Optional, Set

import pandas as pd
import streamlit as st

from core.tiempo import hoy_chile
from core.exceptions import AuthorizationError
from data.catalogos import listar_eventos
from data.errors import ErrorDatos
from data.permisos import ADMINISTRADOR
from data.ventas import resumen_rentabilidad
from ui.feedback import boton_reintentar, cargando, mostrar_error, mostrar_vacio
from ui.format import (
    DIAS_CORTOS,
    MESES_ES,
    fmt_cantidad,
    fmt_clp,
    fmt_dia_semana,
    fmt_fecha,
    fmt_fecha_larga,
    fmt_mes,
    fmt_pct,
    fmt_semana,
    plural,
)
from ui.graficos import grafico_barras
from ui.layout import metric_grid, nota_metodologia, page_header, status_badge
from ui.state import go

ESCALAS = ("Días", "Semanas", "Meses")
TITULO_ESCALA = {"Días": "por día", "Semanas": "por semana", "Meses": "por mes"}
MODO_JORNADA = "Jornada comercial"
MODO_CALENDARIO = "Fecha calendario"

TONO_ESTADO_JORNADA = {
    "Conciliado": "green",
    "Pago incompleto": "amber",
    "Sin conciliación vigente": "muted",
    "Sin ventas registradas": "muted",
}


def _clp(valor: Any) -> str:
    return fmt_clp(valor) if valor is not None else "—"


def _pct(valor: Any) -> str:
    return fmt_pct(valor, 1) if valor is not None else "—"


# --- Tablas -------------------------------------------------------------------


def _tabla_agrupada(
    filas: List[Dict[str, Any]],
    *,
    etiqueta: str,
) -> str:
    cuerpo = []
    for fila in filas:
        nombre = str(fila.get("categoria" if etiqueta == "Categoría" else etiqueta.lower()) or "—")
        cuerpo.append(
            "<tr>"
            f'<td><span class="ink-product-name">{escape(nombre)}</span>'
            + (
                f'<div class="ink-muted">{escape(str(fila.get("categoria") or ""))}</div>'
                if etiqueta == "Producto" and fila.get("categoria")
                else ""
            )
            + "</td>"
            f'<td class="is-num">{escape(fmt_cantidad(fila.get("registros")))}</td>'
            f'<td class="is-num">{escape(fmt_cantidad(fila.get("cantidad")))}</td>'
            f'<td class="is-num">{escape(_clp(fila.get("ventas")))}</td>'
            f'<td class="is-num">{escape(_clp(fila.get("costo")))}</td>'
            f'<td class="is-num">{escape(_clp(fila.get("utilidad")))}</td>'
            f'<td class="is-num">{escape(_pct(fila.get("margen")))}</td>'
            "</tr>"
        )
    return (
        '<div class="ink-table-wrap">'
        '<table class="ink-table">'
        f"<thead><tr><th>{escape(etiqueta)}</th>"
        "<th class='is-num'>Registros</th>"
        "<th class='is-num'>Cantidad</th>"
        "<th class='is-num'>Ventas</th>"
        "<th class='is-num'>Costo estimado</th>"
        "<th class='is-num'>Utilidad estimada</th>"
        "<th class='is-num'>Margen estimado</th>"
        "</tr></thead>"
        f'<tbody>{"".join(cuerpo)}</tbody>'
        "</table>"
        "</div>"
    )


def _tabla_sin_costo(filas: List[Dict[str, Any]]) -> str:
    cuerpo = []
    for fila in filas:
        cuerpo.append(
            "<tr>"
            f'<td><span class="ink-product-name">'
            f'{escape(str(fila.get("producto") or "—"))}</span></td>'
            f'<td>{escape(str(fila.get("categoria") or "Sin categoría"))}</td>'
            f'<td class="is-num">{escape(fmt_cantidad(fila.get("registros")))}</td>'
            f'<td class="is-num">{escape(_clp(fila.get("monto")))}</td>'
            f'<td>{status_badge("Sin costo", "amber")}</td>'
            f'<td class="ink-muted">{escape(str(fila.get("motivo") or "—"))}</td>'
            "</tr>"
        )
    return (
        '<div class="ink-table-wrap">'
        '<table class="ink-table">'
        "<thead><tr><th>Producto</th><th>Categoría</th>"
        "<th class='is-num'>Registros</th>"
        "<th class='is-num'>Monto informado</th>"
        "<th>Estado</th><th>Motivo</th></tr></thead>"
        f'<tbody>{"".join(cuerpo)}</tbody>'
        "</table>"
        "</div>"
    )


def _tabla_eventos(filas: List[Dict[str, Any]]) -> str:
    cuerpo = []
    for fila in filas:
        cuerpo.append(
            "<tr>"
            f'<td><span class="ink-product-name">'
            f'{escape(str(fila.get("evento") or "Sin evento"))}</span></td>'
            f'<td class="is-num">{escape(fmt_cantidad(fila.get("registros")))}</td>'
            f'<td class="is-num">{escape(_clp(fila.get("ventas")))}</td>'
            f'<td class="is-num">{escape(fmt_cantidad(fila.get("identificadas")))}</td>'
            f'<td class="is-num">{escape(fmt_cantidad(fila.get("pendientes")))}</td>'
            "</tr>"
        )
    return (
        '<div class="ink-table-wrap">'
        '<table class="ink-table">'
        "<thead><tr><th>Evento</th>"
        "<th class='is-num'>Registros</th>"
        "<th class='is-num'>Ventas ($)</th>"
        "<th class='is-num'>Con producto</th>"
        "<th class='is-num'>Sin vincular</th></tr></thead>"
        f'<tbody>{"".join(cuerpo)}</tbody>'
        "</table>"
        "</div>"
    )


def _tabla_resumen(
    filas: List[Dict[str, Any]],
    *,
    texto: Iterable[str] = ("Jornada", "Artistas"),
    estados: Optional[Dict[str, str]] = None,
) -> str:
    """Tabla simple a partir de filas ya formateadas.

    Las columnas en `texto` se alinean a la izquierda, la columna "Estado" se
    muestra como etiqueta de color y el resto se alinea como número.
    """
    if not filas:
        return ""
    columnas = list(filas[0])
    texto_set: Set[str] = set(texto) | {"Estado"}

    def celda(columna: str, valor: Any, tag: str) -> str:
        clase = ' class="is-num"' if columna not in texto_set else ""
        if tag == "td" and columna == "Estado":
            contenido = status_badge(valor, (estados or {}).get(str(valor), "muted"))
        else:
            contenido = escape(str(valor))
        return f"<{tag}{clase}>{contenido}</{tag}>"

    cabecera = "".join(celda(c, c, "th") for c in columnas)
    cuerpo = "".join(
        "<tr>" + "".join(celda(c, fila.get(c, "—"), "td") for c in columnas) + "</tr>"
        for fila in filas
    )
    return (
        '<div class="ink-table-wrap"><table class="ink-table"><thead><tr>'
        + cabecera
        + "</tr></thead><tbody>"
        + cuerpo
        + "</tbody></table></div>"
    )


# --- Gráficos del detalle por producto ------------------------------------------


def _graficos(resumen: Dict[str, Any]) -> None:
    categorias = resumen.get("por_categoria") or []
    ventas_por_nombre: Dict[str, float] = {}
    for filas, campo in (
        (resumen.get("por_producto") or [], "ventas"),
        (resumen.get("sin_costo") or [], "monto"),
    ):
        for fila in filas:
            nombre = str(fila.get("producto") or "Sin nombre")
            ventas_por_nombre[nombre] = ventas_por_nombre.get(nombre, 0.0) + float(fila.get(campo) or 0)
    productos = [
        {"producto": nombre, "ventas": monto}
        for nombre, monto in ventas_por_nombre.items()
    ]

    if not categorias and not productos:
        mostrar_vacio(
            "Aún no hay ventas identificadas para graficar. "
            "Vincula los productos para ver sus ventas."
        )
        return

    col_categoria, col_producto = st.columns(2)
    with col_categoria:
        if categorias:
            datos = pd.DataFrame(
                [
                    {
                        "Categoría": str(fila.get("categoria") or "Sin categoría"),
                        "Utilidad estimada": float(fila.get("utilidad") or 0),
                    }
                    for fila in categorias
                ]
            )
            grafico_barras(
                datos,
                "Categoría",
                "Utilidad estimada",
                titulo="Utilidad estimada por categoría",
                subtitulo="Solo ventas con costo válido",
                eje_valor="Utilidad (CLP)",
            )
        else:
            st.caption("Sin ventas con costo para agrupar por categoría.")

    with col_producto:
        if productos:
            top = sorted(productos, key=lambda fila: fila["ventas"], reverse=True)[:10]
            datos = pd.DataFrame(
                [{"Producto": fila["producto"], "Ventas": fila["ventas"]} for fila in top]
            )
            grafico_barras(
                datos,
                "Producto",
                "Ventas",
                titulo="Productos más vendidos",
                subtitulo="Top 10 por monto vendido, con o sin costo",
                eje_valor="Ventas (CLP)",
                horizontal=True,
                altura=300,
            )
        else:
            st.caption("Sin ventas vinculadas para agrupar por producto.")


# --- Reporte horario FUDO -------------------------------------------------------


def _ventas_horarias(desde, hasta):
    """Lee ingresos horarios sin mezclarlos con ventas por producto."""
    from repositories.ventas import VentasFudoRepository

    client = VentasFudoRepository().client
    filas = []
    inicio = 0
    while True:
        consulta = client.table("hecho_venta_resumen_fudo").select(
            "fecha_venta,hora,total_venta,cantidad_operaciones"
        )
        if desde is not None:
            consulta = consulta.gte("fecha_venta", desde.isoformat())
        if hasta is not None:
            consulta = consulta.lte("fecha_venta", hasta.isoformat())
        lote = (consulta.order("fecha_venta").order("hora")
                .range(inicio, inicio + 499).execute().data or [])
        filas.extend(lote)
        if len(lote) < 500:
            break
        inicio += 500
    return filas


def _jornadas_horarias(filas, desde=None, hasta=None):
    """Agrupa horas FUDO por jornada comercial, sin alterar la fecha original."""
    jornadas = {}
    for fila in filas:
        fecha = date.fromisoformat(str(fila["fecha_venta"])[:10])
        if int(fila["hora"]) < 6:
            fecha -= timedelta(days=1)
        if (desde is not None and fecha < desde) or (hasta is not None and fecha > hasta):
            continue
        jornadas[fecha] = jornadas.get(fecha, Decimal(0)) + Decimal(str(fila["total_venta"]))
    return jornadas


def _agrupar_ingresos(ingresos_por_dia: Dict[Any, Any], escala: str) -> pd.DataFrame:
    """Agrupa ingresos diarios en días, semanas (lunes a domingo) o meses.

    Devuelve un DataFrame ordenado cronológicamente con las columnas
    Periodo (etiqueta del eje), Detalle (texto del tooltip), Inicio, Ingresos y
    Días con datos. Solo aparecen períodos con al menos un día importado.
    """
    grupos: Dict[date, Dict[str, Any]] = {}
    for clave, monto in ingresos_por_dia.items():
        dia = clave if isinstance(clave, date) else date.fromisoformat(str(clave)[:10])
        if escala == "Semanas":
            inicio = dia - timedelta(days=dia.weekday())
        elif escala == "Meses":
            inicio = dia.replace(day=1)
        else:
            inicio = dia
        grupo = grupos.setdefault(inicio, {"Ingresos": 0.0, "Dias": 0})
        grupo["Ingresos"] += float(monto or 0)
        grupo["Dias"] += 1

    filas = []
    for inicio in sorted(grupos):
        if escala == "Semanas":
            periodo = fmt_semana(inicio)
            detalle = f"{fmt_fecha(inicio)} al {fmt_fecha(inicio + timedelta(days=6))}"
        elif escala == "Meses":
            periodo = fmt_mes(inicio)
            detalle = f"{MESES_ES[inicio.month - 1].capitalize()} {inicio.year}"
        else:
            periodo = fmt_dia_semana(inicio)
            detalle = fmt_fecha(inicio)
        filas.append(
            {
                "Periodo": periodo,
                "Detalle": detalle,
                "Inicio": inicio,
                "Ingresos": grupos[inicio]["Ingresos"],
                "Dias": grupos[inicio]["Dias"],
            }
        )
    return pd.DataFrame(
        filas, columns=["Periodo", "Detalle", "Inicio", "Ingresos", "Dias"]
    )


def _filas_por_jornada(filas_jornada, desde, hasta, todo):
    """Reasigna las horas 00–05 a la jornada del día anterior."""
    resultado = []
    for fila in filas_jornada:
        fecha = date.fromisoformat(str(fila["fecha_venta"])[:10])
        if int(fila["hora"]) < 6:
            fecha -= timedelta(days=1)
        if not todo and not (desde <= fecha <= hasta):
            continue
        resultado.append(dict(fila, fecha_venta=fecha.isoformat()))
    return resultado


def _fecha_con_dia(valor: Any) -> str:
    """'Lun 24/11/2026': fecha completa con el día de la semana."""
    dia = valor if isinstance(valor, date) else date.fromisoformat(str(valor)[:10])
    return f"{DIAS_CORTOS[dia.weekday()]} {fmt_fecha(dia)}"


def _texto_periodo(desde, hasta, todo) -> str:
    return "Todo el período importado" if todo else f"Del {fmt_fecha(desde)} al {fmt_fecha(hasta)}"


def _seccion_ingresos(horarios, filas_jornada, desde, hasta, todo):
    """Ingresos del reporte horario con gráfico por día, semana o mes.

    Devuelve (filas usadas, ingresos totales).
    """
    st.markdown("### Ingresos del reporte horario FUDO")
    col_modo, col_escala = st.columns([1, 1])
    with col_modo:
        modo = st.radio(
            "Contar cada día como",
            [MODO_JORNADA, MODO_CALENDARIO],
            horizontal=True,
            key="rentabilidad_modo_horario",
            help=(
                "Jornada comercial: de 06:00 a 05:59 del día siguiente (las ventas "
                "de madrugada cuentan para la noche anterior). Fecha calendario: "
                "la fecha original del reporte FUDO."
            ),
        )
    with col_escala:
        escala = st.segmented_control(
            "Ver ingresos por",
            ESCALAS,
            default="Días",
            key="rent_escala_ingresos",
        ) or "Días"

    if modo == MODO_JORNADA:
        horarios = _filas_por_jornada(filas_jornada, desde, hasta, todo)

    if not horarios:
        st.info("No hay ingresos horarios para el rango seleccionado.")
        return horarios, None

    ingresos = sum((Decimal(str(f["total_venta"])) for f in horarios), Decimal(0))
    operaciones = sum(int(f["cantidad_operaciones"]) for f in horarios)
    diario = pd.DataFrame(horarios)
    diario["total_venta"] = pd.to_numeric(diario["total_venta"])
    serie = diario.groupby("fecha_venta")["total_venta"].sum()
    dias = len(serie)
    unidad = "jornada" if modo == MODO_JORNADA else "día"

    metric_grid([
        {"label": "Ingresos del período", "value": _clp(ingresos),
         "hint": _texto_periodo(desde, hasta, todo), "tone": "wine"},
        {"label": "Operaciones de venta", "value": fmt_cantidad(operaciones),
         "hint": "Boletas o tickets, no unidades vendidas.", "tone": "default"},
        {"label": "Ticket promedio", "value": _clp(ingresos / operaciones) if operaciones else "—",
         "hint": "Ingresos ÷ operaciones.", "tone": "muted"},
        {"label": f"Promedio por {unidad}", "value": _clp(ingresos / dias) if dias else "—",
         "hint": f"{plural(dias, unidad)} con datos.",
         "tone": "green"},
    ])

    agrupado = _agrupar_ingresos(serie.to_dict(), escala)
    agrupado["Días con datos"] = agrupado["Dias"].map(lambda n: plural(n, unidad))
    titulo = f"Ingresos {TITULO_ESCALA[escala]}"
    subtitulo = f"{modo} · {_texto_periodo(desde, hasta, todo)}"
    tooltip = [("Detalle", "Período")]
    if escala != "Días":
        tooltip.append(("Días con datos", "Con datos"))
    grafico_barras(
        agrupado,
        "Periodo",
        "Ingresos",
        titulo=titulo,
        subtitulo=subtitulo,
        eje_valor="Ingresos (CLP)",
        tooltip_extra=tooltip,
    )
    if escala != "Días":
        st.caption(
            "Las semanas van de lunes a domingo. Si el rango corta una semana o "
            "un mes a la mitad, esa barra suma solo los días incluidos."
        )

    nota_metodologia([
        "Fuente: reporte de ventas por hora importado desde FUDO.",
        "Estos ingresos no se suman al detalle por producto: ambos reportes "
        "pueden contener las mismas ventas.",
        "El reporte horario no trae productos, por eso no permite calcular "
        "costos ni utilidad.",
        "Los días sin archivo importado no aparecen en el gráfico; no se "
        "consideran ventas cero.",
    ])
    return horarios, ingresos


def _seccion_conciliadas(desde, hasta, todo):
    """Rentabilidad de las jornadas cuyo detalle cuadra con el reporte horario."""
    st.markdown("### Rentabilidad de jornadas conciliadas")
    try:
        from services.conciliacion import consultar_conciliacion

        _, h, d, pendientes_c, sin_costo_c, costos, firmas, confirmaciones = consultar_conciliacion(
            None if todo else desde, None if todo else hasta
        )
    except Exception:
        st.warning("No se pudo verificar la vigencia de las conciliaciones. Rentabilidad conciliada no disponible.")
        return {}

    vigentes = [
        k for k in sorted(h.keys() & d.keys())
        if h[k] == d[k] and not pendientes_c[k] and not sin_costo_c[k]
        and confirmaciones.get(k) == firmas[k]
    ]
    conciliadas = {k: h[k] - costos[k] for k in vigentes}
    ventas_c = sum(h[k] for k in vigentes)
    costo_c = sum(costos[k] for k in vigentes)
    utilidad_c = ventas_c - costo_c
    total_h = sum(h.values())

    metric_grid([
        {"label": "Jornadas conciliadas", "value": f"{len(vigentes)} de {len(h)}",
         "hint": f"Cubren {_pct(100 * ventas_c / total_h)} de los ingresos." if total_h > 0 else None,
         "tone": "default"},
        {"label": "Ingresos conciliados", "value": _clp(ventas_c) if vigentes else "—", "tone": "wine"},
        {"label": "Utilidad bruta", "value": _clp(utilidad_c) if vigentes else "—",
         "hint": f"Costo estimado: {_clp(costo_c)}" if vigentes else None, "tone": "green"},
        {"label": "Margen", "value": _pct(100 * utilidad_c / ventas_c) if ventas_c > 0 else "—", "tone": "muted"},
    ])
    if vigentes:
        with st.expander(f"Detalle por jornada ({len(vigentes)})", expanded=False):
            st.markdown(
                _tabla_resumen([
                    {
                        "Jornada": _fecha_con_dia(k),
                        "Ingresos": _clp(h[k]),
                        "Costo estimado": _clp(costos[k]),
                        "Utilidad bruta": _clp(h[k] - costos[k]),
                        "Margen": _pct(100 * (h[k] - costos[k]) / h[k]) if h[k] > 0 else "—",
                    }
                    for k in vigentes
                ]),
                unsafe_allow_html=True,
            )
    else:
        st.info(
            "Aún no hay jornadas conciliadas en el período. Confírmalas en "
            "«Gestión de ventas» → Conciliación."
        )
    nota_metodologia([
        "Una jornada está conciliada cuando el detalle por producto suma lo "
        "mismo que el reporte horario y la confirmación sigue vigente.",
        "Siempre se usa la jornada comercial (06:00 a 05:59).",
        "El costo usa el costo base actual de cada producto. No incluye pagos "
        "de artistas ni otros gastos, y no es utilidad contable.",
    ])
    return conciliadas


def _artistas_por_jornada(eventos, jornadas, desde=None, hasta=None, conciliadas=None):
    """Compara ingresos observados; no atribuye utilidad sin detalle conciliado."""
    conciliadas = conciliadas or {}
    fechas_evento = set()
    visitas: Dict[date, List[Dict[str, Any]]] = {}
    sin_fecha = 0
    for evento in eventos:
        if not evento.get("fecha_evento"):
            sin_fecha += 1
            continue
        fecha = date.fromisoformat(str(evento["fecha_evento"])[:10])
        fechas_evento.add(fecha)
        if (desde is not None and fecha < desde) or (hasta is not None and fecha > hasta):
            continue
        visitas.setdefault(fecha, []).append(evento)
    normales = [monto for fecha, monto in jornadas.items() if fecha not in fechas_evento]
    promedio = sum(normales) / len(normales) if normales else None

    st.markdown("### Jornadas con artistas")
    if sin_fecha:
        st.warning(
            f"{plural(sin_fecha, 'evento')} sin fecha de presentación. Complétala "
            "en «Artistas y eventos» para clasificar bien las jornadas."
        )
    metric_grid([
        {"label": "Jornadas con artista y ventas", "value": fmt_cantidad(sum(f in jornadas for f in visitas)),
         "hint": f"De {plural(len(visitas), 'jornada')} con evento en el período.", "tone": "wine"},
        {"label": "Ventas de una jornada sin evento", "value": _clp(promedio),
         "hint": f"Promedio de {plural(len(normales), 'jornada')} con datos.", "tone": "muted"},
    ])
    filas = []
    for fecha, grupo in sorted(visitas.items(), reverse=True):
        monto = jornadas.get(fecha)
        pagos = [e.get("costo_artista") for e in grupo]
        pago = sum(Decimal(str(p)) for p in pagos) if all(p is not None for p in pagos) else None
        utilidad = conciliadas.get(fecha.isoformat())
        ganancia = utilidad - pago if utilidad is not None and pago is not None else None
        if monto is None:
            estado = "Sin ventas registradas"
        elif ganancia is not None:
            estado = "Conciliado"
        elif utilidad is None:
            estado = "Sin conciliación vigente"
        else:
            estado = "Pago incompleto"
        filas.append({
            "Jornada": _fecha_con_dia(fecha),
            "Artistas": " / ".join(str(e.get("nombre_artista") or "Sin artista") for e in grupo),
            "Ventas": _clp(monto),
            "vs. jornada sin evento": _clp(monto - promedio) if monto is not None and promedio is not None else "—",
            "Pago artistas": _clp(pago),
            "Utilidad bruta": _clp(utilidad),
            "Resultado": _clp(ganancia),
            "Estado": estado,
        })
    if filas:
        st.markdown(_tabla_resumen(filas, estados=TONO_ESTADO_JORNADA), unsafe_allow_html=True)
    else:
        st.info("No hay eventos con fecha en el período.")
    nota_metodologia([
        "Las ventas son de la jornada completa (06:00 a 05:59), no de cada "
        "artista, y no se reparten entre artistas.",
        "«vs. jornada sin evento» compara con el promedio de las jornadas sin "
        "evento registrado del período.",
        "«Resultado» = utilidad bruta conciliada − pago de artistas. Solo se "
        "calcula con conciliación vigente y pagos informados; no incluye otros "
        "gastos ni mide el efecto causal del artista.",
        "Los días sin archivo importado no se consideran ventas cero; una "
        "jornada importada puede estar incompleta.",
    ])


# --- Detalle por producto -------------------------------------------------------


def _seccion_detalle(resumen, hoy, comparar_con_ingresos):
    """Rentabilidad estimada del detalle de ventas por producto."""
    st.markdown("### Rentabilidad del detalle por producto")

    total_detalle = resumen.get("ventas_totales")
    monto_costeado = resumen.get("monto_con_costo")
    registros = int(resumen.get("total_registros") or 0)
    costeados = int(resumen.get("ventas_con_costo") or 0)
    registros_sin_total = int(resumen.get("registros_sin_total") or 0)
    registros_sin_cantidad = int(resumen.get("registros_sin_cantidad") or 0)
    pendientes = int(resumen.get("ventas_pendientes") or 0)
    sin_costo = int(resumen.get("ventas_identificadas_sin_costo") or 0)
    cobertura = (
        100 * (monto_costeado or 0) / total_detalle
        if total_detalle is not None and total_detalle > 0
        and not registros_sin_total
        and not resumen.get("truncado")
        and 0 <= (monto_costeado or 0) <= total_detalle
        else None
    )

    hint_ventas = "Todas las ventas del detalle, con o sin producto vinculado."
    if registros_sin_total:
        hint_ventas += f" {plural(registros_sin_total, 'registro')} sin total."

    metric_grid([
        {"label": "Ventas del detalle", "value": _clp(total_detalle), "hint": hint_ventas, "tone": "wine"},
        {"label": "Costo estimado", "value": _clp(resumen.get("costo_estimado")),
         "hint": "Con el costo base actual de cada producto.", "tone": "muted"},
        {"label": "Utilidad bruta estimada", "value": _clp(resumen.get("utilidad_estimada")),
         "hint": "Solo ventas con producto, cantidad y costo.", "tone": "green"},
        {"label": "Margen estimado", "value": _pct(resumen.get("margen_estimado")),
         "hint": "Sobre las ventas que tienen costo.", "tone": "default"},
    ])

    with st.expander("Cobertura de costos del detalle", expanded=costeados < registros):
        hint_cantidad = "Unidades informadas en el archivo."
        if registros_sin_cantidad:
            hint_cantidad += f" {plural(registros_sin_cantidad, 'registro')} sin cantidad."
        metric_grid([
            {"label": "Ventas con costo", "value": _clp(monto_costeado),
             "hint": f"{costeados} de {plural(registros, 'registro')}.", "tone": "green"},
            {"label": "Cobertura del detalle", "value": _pct(cobertura),
             "hint": "Parte del monto del detalle que tiene costo.", "tone": "muted"},
            {"label": "Cantidad vendida",
             "value": fmt_cantidad(resumen.get("cantidad_total")) if resumen.get("cantidad_total") is not None else "—",
             "hint": hint_cantidad, "tone": "default"},
            {"label": "Pendientes de vincular", "value": fmt_cantidad(pendientes),
             "hint": f"{_clp(resumen.get('monto_pendiente'))} sin producto asignado." if pendientes else "Todo vinculado.",
             "tone": "amber" if pendientes else "muted"},
        ])

    if costeados < registros or resumen.get("truncado"):
        st.warning(
            "Cobertura parcial: la utilidad y el margen consideran solo las ventas "
            "con costo estimable."
            + (f" {plural(pendientes, 'venta')} sin vincular." if pendientes else "")
            + (f" {plural(sin_costo, 'venta')} con producto pero sin costo." if sin_costo else "")
        )
    if resumen.get("truncado"):
        st.warning(
            "Se analizaron las primeras 10.000 ventas del período. Acota las "
            "fechas para un cálculo completo."
        )

    _graficos(resumen)

    categorias = resumen.get("por_categoria") or []
    productos = resumen.get("por_producto") or []
    if categorias or productos:
        with st.expander("Detalle por categoría", expanded=False):
            if categorias:
                st.markdown(_tabla_agrupada(categorias, etiqueta="Categoría"), unsafe_allow_html=True)
            else:
                st.caption("Sin categorías con costo válido.")
        with st.expander("Detalle por producto", expanded=False):
            if productos:
                st.markdown(_tabla_agrupada(productos, etiqueta="Producto"), unsafe_allow_html=True)
            else:
                st.caption("Sin productos con costo válido.")

    detalle_sin_costo = resumen.get("sin_costo") or []
    if detalle_sin_costo:
        with st.expander(f"Ventas sin costo estimable ({len(detalle_sin_costo)})", expanded=False):
            st.caption("No se incluyen en el costo ni en la utilidad (no cuentan como utilidad cero).")
            st.markdown(_tabla_sin_costo(detalle_sin_costo), unsafe_allow_html=True)

    nota_metodologia([
        f"Estimación calculada al {fmt_fecha_larga(hoy)}.",
        "Costo, utilidad y margen usan el costo base actual de cada producto; "
        "no son costos históricos ni utilidad contable.",
        "Las ventas sin producto vinculado, sin cantidad o sin costo no se "
        "suman como utilidad cero: se informan por separado.",
        "No se calcula rentabilidad por área porque las ventas de FUDO no "
        "tienen área asociada.",
        "El total del detalle no se suma a los ingresos del reporte horario: "
        "pueden ser las mismas ventas." if comparar_con_ingresos else "",
    ])


# --- Pantalla -------------------------------------------------------------------


def render_rentabilidad() -> None:
    """Renderiza el resumen de rentabilidad estimada."""
    user = st.session_state.get("user") or {}
    if user.get("rol") != ADMINISTRADOR:
        st.error("No tienes permisos para acceder a esta sección.")
        st.stop()

    page_header(
        "Rentabilidad",
        "Ingresos reales de FUDO y estimaciones de costo, utilidad y margen",
    )

    try:
        eventos = listar_eventos(incluir_inactivos=True)
    except ErrorDatos as exc:
        mostrar_error(exc, prefijo="No se pudo cargar el catálogo de eventos.")
        eventos = []

    hoy = hoy_chile()
    todo_activo = bool(st.session_state.get("rent_todo", False))
    col_desde, col_hasta, col_evento, col_todo = st.columns([1, 1, 1.4, 0.9])
    with col_desde:
        desde = st.date_input(
            "Desde",
            value=hoy - timedelta(days=90),
            format="DD/MM/YYYY",
            key="rent_desde",
            disabled=todo_activo,
        )
    with col_hasta:
        hasta = st.date_input(
            "Hasta", value=hoy, format="DD/MM/YYYY", key="rent_hasta", disabled=todo_activo
        )
    evento_filtro: Optional[int] = None
    with col_evento:
        if eventos:
            evento = st.selectbox(
                "Evento",
                [None] + eventos,
                format_func=lambda item: (
                    "Todos los eventos"
                    if item is None
                    else str(item.get("nombre_evento") or "Sin nombre")
                ),
                key="rent_evento",
                help="Filtra solo las ventas que ya tienen un evento asignado.",
            )
            if evento is not None:
                try:
                    evento_filtro = int(evento.get("id_evento"))
                except (TypeError, ValueError):
                    evento_filtro = None
        else:
            st.selectbox("Evento", ["Sin eventos registrados"], disabled=True, key="rent_evento_vacio")
    with col_todo:
        st.write("")
        todo = st.checkbox(
            "Todo el período",
            key="rent_todo",
            help="Incluye todas las ventas importadas, sin límite de fechas.",
        )

    if desde > hasta and not todo:
        st.warning("La fecha «Desde» no puede ser posterior a «Hasta».")
        return

    try:
        with cargando("Calculando rentabilidad estimada…"):
            resumen = resumen_rentabilidad(
                desde=None if todo else desde,
                hasta=None if todo else hasta,
                id_evento=evento_filtro,
                usuario=user,
            )
    except (ErrorDatos, AuthorizationError) as exc:
        mostrar_error(exc, prefijo="No se pudo calcular la rentabilidad.")
        boton_reintentar("rentabilidad")
        return

    # El reporte horario y el detalle pueden representar las mismas ventas.
    # Se muestran por separado; solo las jornadas conciliadas se combinan.
    jornadas: Dict[date, Decimal] = {}
    conciliadas: Dict[str, Any] = {}
    consulta_horaria_ok = False
    horarios: List[Dict[str, Any]] = []
    ingresos = None
    if evento_filtro is None:
        try:
            horarios = _ventas_horarias(None if todo else desde, None if todo else hasta)
            filas_jornada = horarios if todo else _ventas_horarias(desde, hasta + timedelta(days=1))
            jornadas = _jornadas_horarias(filas_jornada, None if todo else desde, None if todo else hasta)
            consulta_horaria_ok = True
        except Exception:
            st.error("No se pudo consultar el reporte horario de FUDO.")
        if consulta_horaria_ok:
            horarios, ingresos = _seccion_ingresos(horarios, filas_jornada, desde, hasta, todo)
            st.divider()
            conciliadas = _seccion_conciliadas(desde, hasta, todo)
            st.divider()
    else:
        st.caption(
            "Con un evento seleccionado solo se muestra el detalle por producto: "
            "el reporte horario no tiene evento asignado."
        )

    if resumen.get("con_datos"):
        _seccion_detalle(resumen, hoy, comparar_con_ingresos=ingresos is not None)
    elif not (consulta_horaria_ok and (horarios or jornadas)):
        mostrar_vacio(
            "Aún no hay ventas importadas para el período seleccionado. "
            "Carga un archivo desde «Gestión de ventas» para comenzar."
        )
        if st.button("Ir a Gestión de ventas", key="rent_ir_fudo", type="primary"):
            go("fudo")
        return
    else:
        st.markdown("### Rentabilidad del detalle por producto")
        st.caption("Sin ventas detalladas por producto en el período: costo, utilidad y margen no disponibles.")

    st.divider()
    if evento_filtro is None:
        if consulta_horaria_ok:
            _artistas_por_jornada(
                eventos, jornadas, None if todo else desde, None if todo else hasta,
                conciliadas=conciliadas,
            )
        else:
            st.warning("Jornadas con artistas no disponibles: no se pudo consultar el reporte horario.")
    else:
        st.info("Las jornadas con artistas se calculan con todas las ventas. Elige «Todos los eventos» para verlas.")

    eventos_agrupados = resumen.get("eventos") or []
    eventos_con_id = [fila for fila in eventos_agrupados if fila.get("id_evento") is not None]
    if resumen.get("con_datos"):
        with st.expander("Ventas por evento asignado", expanded=False):
            if eventos_con_id:
                st.caption(
                    "Solo se agrupan las ventas que ya tienen un evento asignado; "
                    "no se deduce el evento a partir de la fecha."
                )
                st.markdown(_tabla_eventos(eventos_agrupados), unsafe_allow_html=True)
            else:
                st.info("Ninguna venta del período tiene un evento asignado.")
