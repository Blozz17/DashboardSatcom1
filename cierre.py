#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cierre.py - Correo de cierre para el cliente (parte de «Pendientes»; Centro de herramientas SatcomLa).

Después de buscar (y, si se quiso, aplicar) los pendientes, arma en un clic:
    - el ASUNTO y el CUERPO del correo al hotel: qué pasó (causa raíz en palabras del cliente), qué hizo Satcom,
      qué tiene que hacer el hotel (folio por folio) y cómo evitar que se repita;
    - la EVIDENCIA en CSV (se abre en Excel): folio, número, fecha, causa, qué se hizo y resultado.

Privacidad: no copia el mensaje de error crudo (puede traer cédulas o nombres de huéspedes); solo folio, número,
fecha y la causa traducida. No envía nada: el texto se revisa, se edita y se copia.
"""
import csv
import io
from collections import OrderedDict, defaultdict

VERSION = "1.3"                                          # 1.2: «Autorizado» si Pendientes verificó el reenvío. 1.1: firma por vencer aparte y asunto de solo aviso. 1.0 02/12/2026: primera versión

PAISES = {"EC": "Ecuador", "CR": "Costa Rica", "CO": "Colombia", "BO": "Bolivia"}
ENTE = {"EC": "el SRI", "CR": "Hacienda", "CO": "la DIAN", "BO": "el SIN"}

# causa -> (qué pasó, cómo evitarlo). Lenguaje del cliente, sin jerga interna.
CAUSA_CLIENTE = {
    "diferencias_pago": ("El total de la factura no coincidía con las formas de pago: un cargo del folio no viajó en "
                         "el detalle de la factura (o el total quedó mal) y %(ente)s la devolvió.",
                         "Revisar en Opera que todos los códigos de cargo (TrxCode) del folio tengan su grupo "
                         "configurado para la factura electrónica."),   # n32
    "timeout": ("El proceso que arma la factura electrónica tardó más de lo permitido (suele pasar con folios con "
                "muchos cargos o en horas de mucho movimiento) y el envío se cortó.",
                "Si se repite con folios grandes, avisarnos para revisar el rendimiento del servidor."),
    "conexion": ("Se perdió la comunicación con el servicio de facturación o con %(ente)s en el momento del envío.",
                 "Verificar que el servidor del hotel tenga internet estable y que los servicios de Satcom estén "
                 "iniciados."),
    "sin_mensaje": ("El envío quedó incompleto sin una respuesta del servicio.",
                    "Verificar que los servicios de Satcom del servidor estén iniciados."),
    "identificacion": ("El número o el tipo de identificación del huésped no es válido para %(ente)s (por ejemplo, "
                       "guiones o puntos, un dígito de más o de menos, o un extranjero registrado con documento local).",
                       "Al registrar al huésped en Opera, escribir la identificación sin guiones ni puntos y elegir "
                       "el tipo correcto (pasaporte para extranjeros)."),
    "rechazo": ("%(ente_may)s rechazó el comprobante por un dato del documento.",
                "Revisar con Satcom el dato rechazado antes de volver a emitir documentos parecidos."),
    "validacion": ("Los datos del folio no pasaron la validación de la factura electrónica.",
                   "Revisar que el folio tenga completos los datos fiscales del huésped y de los cargos."),
    "secuencia": ("Hubo un problema con la numeración de la serie (rango o siguiente número).",
                  "Verificar que la resolución o el rango de numeración esté vigente."),
    "config": ("Hay una configuración del emisor que impide emitir (firma electrónica, licencia o plantilla).",
               "Renovar a tiempo la firma electrónica y avisar a Satcom de cualquier cambio de datos del emisor."),
    "mapeo": ("En el punto de venta se usó una forma de pago, un impuesto o un cargo que no estaba configurado en "
              "la facturación electrónica.",
              "Antes de crear una forma de pago, impuesto o cargo nuevo en Simphony, avisarnos para configurarlo."),
    "sin_respuesta_pos": ("El servicio de facturación del punto de venta no respondió cuando se cerró el cheque.",
                          "Si se repite, avisarnos en el momento para revisar el servicio."),
    "cuis_bo": ("El punto de venta no tenía un código CUIS vigente en el SIN, por eso no se pudo obtener el CUFD diario y "
                "el documento no se emitió.",
                "Mantener vigente el CUIS de cada punto de venta en el SIAT; avisarnos si cambia un punto o sucursal."),
    "sin_detalles": ("La factura se armó sin líneas porque un cargo del folio no tenía grupo configurado para la "
                     "factura electrónica.",
                     "Revisar que todos los códigos de cargo (TrxCode) nuevos tengan su grupo configurado."),
    "ya_en_ente": ("%(ente_may)s ya tenía o estaba procesando el documento: no hacía falta volver a enviarlo.", ""),
    "no_llego": ("Opera no llegó a enviar el folio al servicio de facturación (el servicio no respondió en ese "
                 "momento).",
                 "Si Opera muestra «No response from Fiscal service», avisar enseguida para revisar el servicio."),
    "no_llego_posible": ("Falta un número de folio en la secuencia de Opera; puede ser un folio que no debía "
                         "facturarse (depósito, cuenta por cobrar, folio en cero).", ""),
}
TIPO_CLIENTE = {
    "numero_repetido": "Dos documentos quedaron con el mismo número; Satcom está confirmando cuál es el válido.",
    "folio_doble": "Un folio quedó emitido dos veces; Satcom confirma cuál anular.",
    "sobre_el_siguiente": "La numeración de la serie necesita ajustarse para que el próximo documento no choque.",
    "fuera_de_rango": "Hay números fuera del rango autorizado: se necesita la resolución o el rango nuevo.",
    "hueco": "Hay números de la serie sin documento; Satcom está revisando su origen.",
    "pendiente": "Hay documentos sin respuesta hace varias horas; Satcom está revisando los servicios.",
}

# acción -> (qué hizo Satcom / qué falta). Las claves son las de pendientes.py.
HECHO = {"mismo": "Se reenvió con su mismo número", "nuevo": "Se reenvió (se le asignó su número)",
         "web": "Se corrigió y se reprocesó en mySatcom", "reemision_cr": "Se re-emite con un consecutivo nuevo",
         "no_reenviar": "No requiere acción: %(ente)s ya lo tiene"}
DEL_HOTEL = {"opera": "Reenviar el folio desde Opera (Cashiering > Folio History)",
             "perfil_opera": "Corregir la identificación en el perfil del huésped y reenviar el folio desde Folio History"}


def _ente(pais):
    e = ENTE.get(pais, "el ente fiscal")
    return {"ente": e, "ente_may": e[0].upper() + e[1:]}


def _causa_txt(p):
    if p.get("causa") in TIPO_CLIENTE:
        return TIPO_CLIENTE[p["causa"]], ""
    t = CAUSA_CLIENTE.get(p.get("causa"), ("Se presentó un error al emitir el comprobante.", ""))
    return tuple(x % _ente(p.get("pais")) for x in t)


def estado_final(p, resultados=None):
    """Una frase corta de cómo quedó: lo que dice el resultado del envío o lo que falta."""
    r = str((resultados or {}).get(llave(p), "") or "")
    if r:
        if "QUEDÓ AUTORIZADO" in r:                      # 1.2: Pendientes mira si quedaron
            return "Autorizado"
        if "SIGUE CON ERROR" in r:
            return "En revisión por Satcom"
        if r.startswith("HTTP") or "enviado" in r.lower() and not r.upper().startswith("NO "):
            return "Reenviado"
        return "En revisión por Satcom"
    acc = p.get("accion")
    if acc in DEL_HOTEL:
        return "Pendiente del hotel"
    if acc == "no_reenviar":
        return "Sin acción (ya estaba en %s)" % ENTE.get(p.get("pais"), "el ente")
    if acc == "reemision_cr":
        return "En re-emisión"
    if acc in ("mismo", "nuevo", "web"):
        return "Por reenviar"
    return "En revisión por Satcom"


def llave(p):
    """La misma llave que pendientes._llave (para leer los resultados del envío)."""
    return "|".join(str(p.get(k, "")) for k in ("origen", "id", "id_externo", "numero", "bill", "tipo"))


def _folio_txt(p):
    f = _folio(p)
    return f[0].upper() + f[1:] if f.startswith("cheque") else "Folio " + f


def _folio(p):
    f = p.get("bill") or p.get("id_externo") or p.get("numero") or "?"
    return ("cheque %s" % f) if p.get("origen") == "simphony" else f


def _fecha(p):
    f = str(p.get("fecha") or "")[:10]
    if len(f) == 10 and f[4] == "-":
        return "%s/%s/%s" % (f[8:10], f[5:7], f[:4])
    return f


def _es_firma(p):
    return "firma" in ("%s %s" % (p.get("serie", ""), p.get("mensaje", ""))).lower()


def _avisos(avisos):
    """Numeración, resolución o firma por vencer: el cliente tiene que actuar antes de que deje de facturar.
    1.1: la firma electrónica va en su propio bloque (lo que hay que hacer es distinto)."""
    if not avisos:
        return []
    L = []
    num = [p for p in avisos if not _es_firma(p)]
    fir = [p for p in avisos if _es_firma(p)]
    if num:
        L += ["", "IMPORTANTE: NUMERACIÓN POR VENCER"]
        L += ["  - %s: %s" % (p.get("serie") or "punto de emisión", p.get("mensaje", "")) for p in num]
        L.append("  Hay que solicitar o configurar la nueva numeración antes de esa fecha para no dejar de facturar.")
    if fir:
        L += ["", "IMPORTANTE: FIRMA ELECTRÓNICA POR VENCER"]
        L += ["  - %s" % p.get("mensaje", "") for p in fir]
        L.append("  Hay que renovar el certificado de firma electrónica con la entidad certificadora y enviárnoslo "
                 "para cargarlo antes de esa fecha; sin firma vigente no se puede emitir ningún comprobante.")
    return L


def resumen(pendientes, resultados=None):
    """Conteos para el correo."""
    c = defaultdict(int)
    for p in pendientes:
        c[estado_final(p, resultados)] += 1
    return dict(c)


def correo(pendientes, resultados=None, hotel="", contacto="", caso="", desde="", hasta="", firma="Soporte Satcom"):
    """(asunto, cuerpo) del correo de cierre. Texto plano, listo para pegar en Outlook o Gmail."""
    avisos = [p for p in (pendientes or []) if p.get("tipo") == "POR VENCER"]   # no son documentos: van aparte
    pend = [p for p in (pendientes or []) if p.get("tipo") != "POR VENCER"]
    hoteles = sorted({p.get("hotel") for p in pend if p.get("hotel")})
    hotel = hotel or ", ".join(hoteles)
    c = resumen(pend, resultados)
    del_hotel = [p for p in pend if estado_final(p, resultados) == "Pendiente del hotel"]
    abierto = c.get("En revisión por Satcom", 0) + c.get("Por reenviar", 0) + c.get("En re-emisión", 0)
    estado = "pendiente de su parte" if del_hotel else ("en proceso" if abierto else "resuelto")
    if not pend and avisos:                              # 1.1: solo avisos: el asunto no puede decir «resuelto»
        estado = "aviso: %s por vencer" % ("firma electrónica" if all(_es_firma(p) for p in avisos) else
                                           "numeración" if not any(_es_firma(p) for p in avisos) else "numeración y firma")
    periodo = (" del %s al %s" % (desde, hasta)) if desde and hasta else ""
    asunto = "%sComprobantes electrónicos%s%s: %s" % (("[Caso %s] " % caso) if caso else "",
                                                       (" " + hotel) if hotel else "", periodo, estado)
    L = ["Hola%s," % ((" " + contacto) if contacto else ""), ""]
    if not pend:
        L += ["Revisamos los comprobantes electrónicos%s%s y no encontramos documentos con error ni folios sin "
              "enviar." % ((" de " + hotel) if hotel else "", periodo)] + _avisos(avisos) + ["", "Saludos,", firma]
        return asunto, "\n".join(L)
    L.append("Revisamos los comprobantes electrónicos%s%s. Encontramos %d documento(s) con novedad:" % (
        (" de " + hotel) if hotel else "", periodo, len(pend)))
    for k in ("Reenviado", "Sin acción (ya estaba en %s)", "Pendiente del hotel", "En re-emisión", "Por reenviar",
              "En revisión por Satcom"):
        if "%s" in k:
            n = sum(v for e, v in c.items() if e.startswith("Sin acción"))
            k = "Sin acción (el ente fiscal ya los tenía)"
        else:
            n = c.get(k, 0)
        if n:
            L.append("  - %s: %d" % (k, n))
    L += ["", "QUÉ PASÓ"]
    grupos = OrderedDict()
    for p in pend:
        grupos.setdefault(_causa_txt(p), []).append(p)
    for (que, _evitar), items in grupos.items():
        L.append("  - %s (%d)" % (que, len(items)))
    hechos = defaultdict(int)
    for p in pend:                                       # solo lo que de verdad se hizo (no lo que falta enviar)
        acc, fin = p.get("accion"), estado_final(p, resultados)
        if acc in HECHO and (fin == "Reenviado" or acc in ("reemision_cr", "no_reenviar")):
            hechos[HECHO[acc] % _ente(p.get("pais"))] += 1
    if hechos:
        L += ["", "QUÉ HICIMOS"]
        L += ["  - %s: %d" % (k, v) for k, v in hechos.items()]
    if del_hotel:
        L += ["", "LO QUE NECESITAMOS DE USTEDES"]
        por_accion = OrderedDict()
        for p in del_hotel:
            por_accion.setdefault(DEL_HOTEL[p["accion"]], []).append(p)
        for que, items in por_accion.items():
            L.append("  %s:" % que)
            L += ["    %s%s" % (_folio_txt(p), (" del " + _fecha(p)) if _fecha(p) else "") for p in items[:60]]
            if len(items) > 60:
                L.append("    ... y %d más (ver el archivo adjunto)" % (len(items) - 60))
        L.append("  Cuando estén reenviados, avísennos y confirmamos que quedaron autorizados.")
    evitar = [e for (_q, e), _i in sorted(grupos.items(), key=lambda x: -len(x[1])) if e]
    if evitar:
        L += ["", "PARA QUE NO SE REPITA"]
        L += ["  - " + e for e in OrderedDict.fromkeys(evitar)]
    L += _avisos(avisos)
    L += ["", "Adjuntamos el detalle por folio (número, fecha, causa y estado)."]
    if abierto:
        L.append("Les escribimos de nuevo cuando quede cerrado lo que está en proceso.")
    L += ["", "Saludos,", firma]
    return asunto, "\n".join(L)


def evidencia_csv(pendientes, resultados=None):
    pendientes = [p for p in (pendientes or []) if p.get("tipo") != "POR VENCER"]
    return _evidencia_csv(pendientes, resultados)


def _evidencia_csv(pendientes, resultados=None):
    """CSV (punto y coma, se abre directo en Excel en español) con una fila por documento. Sin datos del huésped."""
    s = io.StringIO()
    w = csv.writer(s, delimiter=";", lineterminator="\r\n")
    w.writerow(["Hotel", "País", "Folio (BillNo)", "Número fiscal", "Fecha", "Causa", "Qué se hizo / qué falta",
                "Estado"])
    for p in sorted(pendientes or [], key=lambda x: (x.get("hotel", ""), str(x.get("fecha", "")), _folio(x))):
        que, _e = _causa_txt(p)
        acc = p.get("accion")
        hecho = (HECHO.get(acc) or DEL_HOTEL.get(acc) or "Revisión de Satcom") % _ente(p.get("pais"))
        w.writerow([p.get("hotel", ""), PAISES.get(p.get("pais"), p.get("pais", "")), p.get("bill", ""),
                    p.get("numero", ""), _fecha(p), que, hecho, estado_final(p, resultados)])
    return "﻿" + s.getvalue()                       # BOM: Excel respeta las tildes


def guardar(carpeta, asunto, cuerpo, csv_texto):
    """Escribe correo.txt y evidencia.csv en la carpeta; devuelve las dos rutas."""
    import os
    os.makedirs(carpeta, exist_ok=True)
    r1, r2 = os.path.join(carpeta, "correo_cliente.txt"), os.path.join(carpeta, "evidencia_cliente.csv")
    with open(r1, "w", encoding="utf-8") as f:
        f.write("Asunto: %s\n\n%s\n" % (asunto, cuerpo))
    with open(r2, "w", encoding="utf-8", newline="") as f:
        f.write(csv_texto)
    return r1, r2
