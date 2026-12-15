# -*- coding: utf-8 -*-
"""Un solo «Reprocesar»: las formas de reprocesar agrupadas en una tarjeta con una pregunta corta.

Las herramientas siguen existiendo (y en Ctrl+K); lo que cambia es que en la vista de cada sistema salen
agrupadas en una sola tarjeta. Reemision CR no es una opcion: va dentro del Reprocesador de tramas (modo Costa Rica).
Sin Qt, nunca lanza.
"""
import ediciones

VERSION = "1.0"

# clave de MODULOS -> (titulo, pregunta); el orden base lo da ORDEN
OPCIONES = {
    "reproceso_web": ("Desde el portal web de mySatcom", "¿Los comprobantes se ven en el portal web del cliente?"),
    "reprocesos": ("Con XML sueltos", "¿Tienes los XML en archivos o en una carpeta?"),
    "reprocesador": ("Desde la BD o el log", "¿Están en la BD del cliente o en el log de Opera?"),
    "reprocesador_simphony": ("Simphony", "¿Son cheques de Simphony (fiscalDB o carpetas del Api Integraciones)?"),
}
ORDEN = {
    "hosting": ("reproceso_web", "reprocesos", "reprocesador", "reprocesador_simphony"),
    "inhouse": ("reprocesos", "reprocesador", "reprocesador_simphony", "reproceso_web"),
    "": ("reprocesos", "reproceso_web", "reprocesador", "reprocesador_simphony"),
}
CLAVE_TARJETA = "reprocesar"


def opciones_reprocesar(edicion, tipo_cliente=""):
    """Opciones de la edicion, ordenadas segun el tipo de cliente. edicion vacia = todas (carpeta de desarrollo)."""
    try:
        if edicion and edicion not in ediciones.EDICIONES:
            return []
        disponibles = set(ediciones.claves_de(edicion)) if edicion else set(OPCIONES)
        tipo = tipo_cliente if tipo_cliente in ("hosting", "inhouse") else ""
        sal = []
        for n, clave in enumerate(ORDEN[tipo], 1):
            if clave in OPCIONES and clave in disponibles:
                t, p = OPCIONES[clave]
                sal.append(dict(clave=clave, titulo=t, pregunta=p, orden=len(sal) + 1))
        return sal
    except Exception:
        return []


def de_sistema_vista(lista, edicion="", tipo_cliente=""):
    """La lista de un sistema con las formas de reprocesar juntas en una tarjeta «Reprocesar».
    Devuelve la lista nueva (la original no se toca)."""
    lista = list(lista or [])
    permitidas = {o["clave"] for o in opciones_reprocesar(edicion, tipo_cliente)}
    juntas = [m for m in lista if m.get("clave") in permitidas]
    if not juntas:
        return lista
    mias = [o for o in opciones_reprocesar(edicion, tipo_cliente) if o["clave"] in {m["clave"] for m in juntas}]
    tarjeta = dict(clave=CLAVE_TARJETA, grupo="reprocesar", nombre="Reprocesar", icono="reproceso", tecla="",
                   script="", args=[], especial="reprocesar", ruta=CLAVE_TARJETA,
                   sistemas=tuple(sorted({s for m in juntas for s in (m.get("sistemas") or ())})),
                   corta="Elige cómo: " + ", ".join(o["titulo"].lower() for o in mias[:3]),
                   descripcion="Una sola entrada para reprocesar: te pregunta de dónde vienen los comprobantes y abre la "
                               "herramienta adecuada.",
                   opciones=mias)
    primero = next(i for i, m in enumerate(lista) if m.get("clave") in permitidas)
    sal = []
    for i, m in enumerate(lista):
        if i == primero:
            sal.append(tarjeta)
        if m.get("clave") not in permitidas:
            sal.append(m)
    return sal
