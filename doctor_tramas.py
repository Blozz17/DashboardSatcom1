#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
doctor_tramas.py - Doctor de tramas Satcom: diagnostica rechazos, corrige los casos
conocidos y arma el informe del ticket (Word + HTML) con el mensaje para el cliente.

    python doctor_tramas.py                               abre la ventana
    python doctor_tramas.py Comprobante_1.xml carpeta\\    ventana con esos archivos cargados
    python doctor_tramas.py carpeta --diagnosticar        solo diagnostico por consola
    python doctor_tramas.py carpeta --corregir            escribe *_corregido.xml junto a cada trama
    python doctor_tramas.py carpeta --informe salida.docx informe Word (+ .html) del lote
    python doctor_tramas.py carpeta --sellar              Bolivia: pone la hora actual en FechaEmision, FechaEmisionPais
                                                          y FechaEmisionFormatoPais (el SIN da 3 minutos: sellar justo antes de enviar)
    python doctor_tramas.py carpeta --corregir --cajero "NOMBRE"
                                                          Bolivia: llena el Campo CAJERO vacío (si no, usa el del mismo folio)
    python doctor_tramas.py carpeta --corregir --descuento-en-lineas
                                                          Bolivia 1013: reparte el descuento en las lineas
                                                          en vez de mandarlo como DescuentoAdicional

Que revisa (reglas que salieron de los tickets reales):
    - Campos de reproceso que impiden reenviar (EstadoComprobante, ClaveAcceso, FechaIN, FechaAutorizacion)
    - Procesar=false (se genera la clave pero no se transmite)
    - Trama de Simphony (POS) en vez de Opera/FLIP
    - Ecuador: Detalle sin Impuestos, <Identidad> suelto, <Impuesto> vacio, MontoTotalSujetoIva nulo con base,
      tasa turistica duplicada, conciliacion Detalles + Impuestos + Propina = TotalConImpuestos,
      NC sin <Codigo> del documento sustento, TipoIdentificacion fuera de catalogo
    - Bolivia: 1013 "monto total erroneo" (descuento del POS que no viajo: las lineas suman mas que el total),
      Cuf/Cufd que hay que vaciar + fecha actual de Bolivia, FechaEmisionPais desfasada 12 h,
      ConexionOffline (contingencia), Comprobante duplicado, cliente S/N con 0
    - Costa Rica: lineas sin CABYS, exoneracion sin ceros a la izquierda
    - Colombia: Cufe que hay que vaciar, resolucion vencida
    - Panama: dDV sin ceros
    - Mensaje de rechazo del ente fiscal, traducido a causa probable
Las correcciones se escriben en un archivo nuevo (*_corregido.xml) y nunca tocan el original.
La linea de comandos usa solo la libreria estandar; la ventana necesita PySide6-Essentials.
"""
import argparse
import difflib
import glob
import html
import json
import os
import re
import sys
import time
import zipfile
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone

VERSION = "1.21"  # cambio 09/12/2026 (tickets antiguos de German y Christian): EC formas de pago mayores al total. Antes 1.19 (tickets de reprocesos de otros agentes): EC tipo de identificación contra su largo, espacios en la identificación (EC/CO), valores negativos y propina > 10% (EC), caída del SRI (SSL/TLS), control de fecha de reproceso (EC), dirección inválida (CR). Antes, 1.18 (tickets de Zoho): CR cédula jurídica de 9 dígitos, actividad económica del receptor corta, totales -51, montos negativos; CO razón social con puntuación; BO línea en cero; campo «prevencion» del catálogo.
# cambio 03/12/2026 (n32): Ecuador SRI 52, falta un cargo en Detalles -> ec_falta_detalle (no ec_total).
# cambio 03/12/2026 (n31): Bolivia, CAJERO vacío -> aviso (el SIAT rechaza por <usuario>) y corrección bo_cajero a pedido.
# cambio 30/11/2026: Bolivia sella también FechaEmisionPais y FechaEmisionFormatoPais; fecha futura con la hora del país; pagos sin monto no se suman
# cambio v1.14: causas de configuracion (secuencial, firma .p12, licencia,
# XSLT, SP), DetallesProceso de mySatcom, requiere_config; informe en carpeta nueva; --in-a-dto en lote (revision 27/11/2026)
# cambio v1.13: catalogo de rechazos en reglas_pais.json + "no reenviar"

CAMPOS_REPROCESO = ("EstadoComprobante", "ClaveAcceso", "FechaIN", "FechaAutorizacion")
TIPOS_DOC = {"01": "Factura", "03": "Liquidación", "04": "Nota de crédito", "05": "Nota de débito",
             "07": "Retención", "91": "Nota crédito", "92": "Nota débito"}
PAISES = {"ecuador": "EC", "costarica": "CR", "colombia": "CO", "bolivia": "BO", "panama": "PA"}
ID_EC = {"04", "05", "06", "07", "08", "09"}
ID_CO = {"11", "12", "13", "21", "22", "31", "41", "42", "47", "48", "50", "91"}

# Mensajes del ente fiscal -> (causa, que hacer, clave de correccion automatica o None)
MENSAJES = [
    (r"impuestos.*not complete|cvc-complex-type\.2\.4\.b.*Impuesto", "El bloque <Impuestos> de un Detalle está incompleto (suele traer <Identidad> suelto o <Impuesto> vacío).",
     "Quitar <Identidad> y poner la descripción en <Impuesto> (por ejemplo IVA 0%).", "impuestos"),
    (r"numDocModificado|fechaEmisionDocSustento|codDocModificado", "La nota de crédito no referencia la factura original.",
     "En DocumentosAsociados/Documento agregar <Codigo>01</Codigo> y el NumeroDocumento de la factura.", "nc_codigo"),
    (r"total de formas de pago|tolerancia m[aá]xima permitida|ERROR EN DIFERENCIAS", "mySatcom/SRI 52: el total del comprobante no cuadra con "
     "las formas de pago. Dos causas vistas en Opera (Ecuador): TotalComprobante llega en 0 o mal, o falta un cargo en Detalles "
     "(TrxCode sin grupo) y el pago sí está completo.",
     "Abrir la trama en el Doctor: si falta un cargo, se suma al detalle (ec_falta_detalle) y NO se baja el total ni el pago; "
     "si el TotalComprobante quedó mal, TotalComprobante = TotalConImpuestos (ec_total). Mismo secuencial (Ecuador).", None),
    (r"ErrorConsultaAutorizador|numeroComprobantes\s*=\s*0", "El SRI no recibió el comprobante: la trama trae Procesar=false y no se transmitió.",
     "Poner <Procesar>true</Procesar> y reenviar.", "procesar"),
    # SRI Ecuador: codigos oficiales mas frecuentes (catalogo de rechazos de mySatcom)
    (r"CLAVE (DE )?ACCESO EN PROCESAMIENTO|\b70\b.{0,40}PROCESAMIENTO", "SRI 70: la clave de acceso sigue en procesamiento en el SRI (cola).",
     "Esperar la respuesta del SRI (puede tardar hasta 24 h). No reenviar ni cambiar el secuencial.", None),
    (r"CLAVE (DE )?ACCESO REGISTRADA|\b43\b.{0,40}CLAVE", "SRI 43: esa clave de acceso ya existe en el SRI.",
     "No cambiar la clave si ya fue autorizada: consultar el estado en el SRI antes de reintentar.", None),
    (r"SECUENCIAL REGISTRADO|\b45\b.{0,40}SECUENCIAL", "SRI 45: ese numero ya fue emitido para el establecimiento y punto.",
     "Pasar el secuencial al siguiente disponible en sc_emision_documento (Reprocesador > Asignar secuencial y enviar).", None),
    (r"FIRMA INV[AÁ]LIDA|CERTIFICADO|\b(39|40)\b.{0,40}FIRMA", "SRI 39/40: firma invalida o certificado vencido / clave incorrecta.",
     "Actualizar el .p12 del emisor y revisar su vigencia (sc_firma_emisor).", None),
    (r"ESTABLECIMIENTO CERRADO|\b56\b.{0,40}ESTABLECIMIENTO", "SRI 56: el establecimiento (3 digitos) no esta habilitado en el SRI.",
     "Confirmar el codigo de establecimiento con el cliente / habilitarlo en el SRI.", None),
    (r"RUC (NO EXISTE|.{0,20}NO ACTIVO|.{0,20}INACTIVO)|\b46\b.{0,40}RUC", "SRI 46 / 2: el RUC del emisor o del receptor no existe o no esta activo en el catastro.",
     "Validar el RUC en el SRI; si es el receptor, corregir la identificacion o usar consumidor final.", None),
    (r"DOCUMENTO INV[AÁ]LIDO|ARCHIVO NO CUMPLE|\b35\b.{0,40}(DOCUMENTO|ESTRUCTURA)", "SRI 35: el XML no cumple el XSD (nodo faltante, orden o tipo de dato).",
     "Validar el XML contra el XSD de la version y corregir el nodo que nombra el mensaje.", None),
    (r"\b1013\b|MONTO TOTAL ES ERRONEO", "Bolivia (SIN 1013): la suma de las líneas no da el monto total. Casi siempre es un descuento "
     "aplicado en el POS que no viajó en la trama.",
     "Informar la diferencia como DescuentoAdicional (o repartirla en las líneas) y recalcular el IVA de la cabecera.", "bo_descuento"),
    (r"\b1018\b|SUBTOTAL ES ERRONEO", "Bolivia (SIN 1018): en alguna línea Cantidad × ValorUnitario no da el SubTotal. En Simphony "
     "(BK) pasa cuando la cantidad es > 1: viaja el total de la línea como ValorUnitario.",
     "ValorUnitario = SubTotal / Cantidad (lo hace la corrección del combo).", "bo_combo"),
    (r"\b(1002|1003|1009)\b", "Bolivia rechaza por CUF/CUFD o fecha inválidos (suele ser la hora de emisión desfasada).",
     "Vaciar Cuf, Cufd y ClaveAcceso y poner FechaEmision con la hora real de Bolivia (UTC-4).", "bolivia"),
    (r"duplicad", "La venta ya está facturada (mismo CHECKNUMBER/Timestamp con otro IdRequerimiento).",
     "Descartar: no se reprocesa.", None),
    # nuevo v1.12: visto en HLTA 003-004-010000025766 (27/11/2026). El SIN contesta 904 al paquete de contingencia y
    # mySatcom no guarda el motivo. Patrón: la factura se emitió ANTES de la "Desconexión configurada" y viajó en el
    # paquete, fuera del rango del evento significativo. Reprocesarla no sirve (vuelve en el mismo paquete).
    (r"\b904\b|OBSERVADA", "Bolivia (SIN 904 OBSERVADA): el SIN observó el comprobante, casi siempre dentro de un paquete "
     "de contingencia, y mySatcom no guarda el motivo. Causa más probable: se emitió antes de la desconexión y quedó fuera "
     "del rango del evento significativo.",
     "Re-emitirlo en línea: Cuf, Cufd y ClaveAcceso vacíos y FechaEmision con la hora actual de Bolivia. Reprocesarlo "
     "tal cual no sirve.", "bolivia"),
    (r"ConexionOffline|contingencia", "Emitido en contingencia (offline): no es un error.",
     "Va por el proceso de reenvío de contingencia del país, no por reproceso.", None),
    (r"ERROR EN DIFERENCIAS|52-ERROR|\b52\b.{0,40}DIFERENCIA|TotalSinImpuestos", "No cuadra TotalSinImpuestos con el detalle (tasa turística en Detalles y RubrosTerceros a la vez, o propina fuera de la conciliación).",
     "Dejar la tasa turística en un solo lugar y revisar Detalles + Impuestos + Propina = TotalConImpuestos.", None),
    # DIAN Colombia (Anexo Tecnico 1.9): reglas del validador previo
    (r"\bZD07\b", "DIAN ZD07: el certificado de firma está vencido.", "Renovar el certificado del emisor y cargarlo en mySatcom (sc_firma_emisor).", None),
    (r"\bFAD06\b", "DIAN FAD06: el CUFE no está bien calculado (SHA-384 no coincide).",   # cambio v1.13: fix cufe (SARA)
     "Confirmar que la clave técnica del emisor es la de la DIAN para ese prefijo (cambia al renovar la resolución) y reprocesar con <Cufe> vacío para que mySatcom lo recalcule.", "cufe"),
    (r"\bZC0[2-5]\b", "DIAN ZC02-ZC05: problema con la cadena o la revocación del certificado.", "Validar el certificado y su cadena de confianza; si está revocado, reemplazarlo.", None),
    (r"\bZE01\b", "DIAN ZE01: la firma no cumple XMLDSig / XAdES-EPES.", "Revisar el componente de firma y la política de firma configurada.", None),
    (r"\bZE02\b", "DIAN ZE02: el valor de la firma no coincide (el XML cambió después de firmar).", "No modificar el XML firmado; volver a generar y firmar.", None),
    (r"\bZE03\b", "DIAN ZE03: el NIT del emisor no es el dueño del certificado.", "Usar el certificado del NIT emisor o corregir el NIT de la resolución.", None),
    (r"procesado anteriormente|Regla:?\s*90\b", "DIAN 90: ese número de documento ya fue transmitido.", "No reenviar igual: consultar el estado en la DIAN; si hace falta un documento nuevo, usar el siguiente consecutivo.", None),
    (r"\bCTG01\b", "DIAN CTG01: la fecha de firma no cae en un periodo de contingencia DIAN.", "Reenviar como documento normal (no contingencia) o con la fecha real.", None),
    (r"\bFAD05[a-e]?\b", "DIAN FAD05: el número tiene caracteres no permitidos (a), está fuera del rango de la resolución (b-d) "   # cambio v1.13: FAD05c-e
     "o no existe para esa autorización (e). FAD05c suele ser rango agotado.", "Revisar prefijo/consecutivo contra la resolución vigente; si el rango se agotó, cargar la resolución nueva.", None),
    # Hacienda Costa Rica (v4.4)
    (r"clave num[eé]rica|d[ií]gito verificador.*clave", "Hacienda CR: la clave numérica (50 dígitos) tiene estructura o dígito verificador inválido.", "Regenerar la clave (sucursal, terminal, tipo, consecutivo, situación) y reenviar.", None),
    (r"CABYS", "Hacienda CR: código CABYS inexistente o descontinuado.", "Actualizar el CABYS (13 dígitos) del producto con el catálogo vigente del BCCR.", None),
    (r"BCCR|entidad certificadora", "Hacienda CR: firma no válida o certificado de una entidad no autorizada por el BCCR.", "Renovar / reemplazar la llave criptográfica del emisor.", None),
    # DGI Panama
    (r"e-?Tax|raz[oó]n social no coincide", "DGI Panamá: RUC o razón social no coinciden con el registro en e-Tax 2.0.", "Validar RUC + DV + razón social del emisor/receptor en e-Tax.", None),
    # SIN Bolivia
    (r"homologad|actividad econ[oó]mica", "Bolivia (SIN): la actividad económica no corresponde al catálogo de productos homologados.", "Revisar el código de actividad y el código de producto SIN del ítem.", None),
    (r"ADSIB", "Bolivia (SIN): el certificado no está habilitado por la ADSIB.", "Renovar / habilitar el certificado del emisor.", None),
    (r"fuera de (la )?fecha|fuera del rango de contingencia", "Bolivia (SIN): documento fuera de la fecha límite o del rango de contingencia.", "Revisar FechaEmision y el evento de contingencia (CAFC) antes de reenviar.", None),
    (r"CAX07", "DIAN CAX07: el impuesto no es base × tarifa / 100 (o está mal en nominales: bolsas, IBUA, ICUI).",   # cambio v1.13
     "Corregir el cálculo y el redondeo por línea en el origen (redondeo matemático a 2 decimales).", None),
    (r"CAS01b|CBF04", "DIAN: redondeo o referencia de la nota de crédito.",
     "Revisar redondeos a 2 decimales y la factura referenciada.", None),
    (r"dDV|digito verificador", "Panamá: dígito verificador sin ceros a la izquierda.", "Rellenar dDV con ceros a la izquierda.", None),
    # (cambio v1.13: los 3 genericos pasaron a _GENERICOS, que van al final, despues del catalogo de reglas_pais.json)
]
_GENERICOS = [
    # bugfix 27/11: errores internos de mySatcom (DetallesProceso). Antes «Secuencial no configurado … establecimiento/
    # punto» caía en el genérico "Punto de emisión no autorizado por el ente fiscal", que manda a revisar al ente.
    (r"secuencial no configurado", "mySatcom no tiene configurado el secuencial de ese documento en ese establecimiento/punto.",
     "Configurar el consecutivo en mySatcom (tipo de documento + establecimiento-punto) y reprocesar.", None),
    (r"could not find stored procedure", "Falta un procedimiento almacenado en la BD de mySatcom.",
     "Correr los scripts de la versión instalada (el mensaje nombra el SP que falta).", None),
    (r"leer la firma electr[oó]nica|firma electr[oó]nica.{0,80}\.p12|\.p12\b.{0,80}(no|error)",
     "mySatcom no puede leer el certificado de firma (.p12) del emisor.",
     "Revisar que el .p12 exista, no esté vencido y que su clave en la config del emisor sea la correcta; luego reprocesar.", None),
    (r"no tiene licencia activa", "El emisor no tiene licencia ACTIVA en mySatcom.", "Activar o renovar la licencia del emisor.", None),
    (r"plantilla xslt no configurada", "Falta la plantilla XSLT de ese tipo de documento.",
     "Configurar la plantilla (el mensaje dice cuál) en el emisor.", None),
    (r"lista sin elementos \(cliente\)", "La trama llegó sin el bloque Cliente.",
     "Revisar el origen (RX / POS): debe traer los datos del cliente.", None),
    (r"cvc-|schema|esquema", "La trama no cumple el esquema del ente fiscal.", "Revisar el campo que nombra el mensaje.", None),
    (r"resoluci[oó]n|prefijo", "Resolución o prefijo no vigente o no autorizado.", "Actualizar la resolución en la config del hotel.", None),
    (r"(?s)^(?!.*secuencial no configurado).*(punto de emisi[oó]n|establecimiento)", "Punto de emisión no autorizado por el ente fiscal.",
     "Registrar el establecimiento/punto o cambiar al autorizado.", None),
]
# nuevo v1.13: rechazos donde reenviar empeora las cosas (el ente ya tiene el documento o lo esta procesando).
# Reprocesos los marca "manual" en vez de reenviar. Se suman los de reglas_pais.json con "no_reenviar": true.
NO_REENVIAR = [r"CLAVE (DE )?ACCESO EN PROCESAMIENTO|\b70\b.{0,40}PROCESAMIENTO",
               r"CLAVE (DE )?ACCESO REGISTRADA|\b43\b.{0,40}CLAVE",
               r"procesado anteriormente|Regla:?\s*90\b", r"duplicad"]
_BASE = (list(MENSAJES), list(NO_REENVIAR))
PREVENCION = {}      # nuevo v1.18: patron -> acción preventiva ("prevencion" en reglas_pais.json)


def cargar_mensajes(ruta=None):
    """nuevo v1.13: suma a MENSAJES el catalogo "mensajes" de reglas_pais.json (antes de los genericos).
    Cada uno: {"pais", "patron", "causa", "accion", "fix" (opcional), "no_reenviar" (opcional)}.
    Si el archivo no esta o esta dañado, quedan los mensajes del codigo. Devuelve cuantos agrego."""
    MENSAJES[:] = _BASE[0]
    NO_REENVIAR[:] = _BASE[1]
    PREVENCION.clear()
    rutas = [ruta] if ruta else [os.path.join(d, "reglas_pais.json") for d in
                                 (os.path.dirname(os.path.abspath(__file__)), getattr(sys, "_MEIPASS", ""))]
    n = 0
    for r in rutas:
        if r and os.path.isfile(r):
            try:
                with open(r, encoding="utf-8-sig") as f:
                    datos = json.load(f)
                for m in datos.get("mensajes", []):
                    if not (isinstance(m, dict) and m.get("patron") and m.get("causa")):
                        continue
                    try:
                        re.compile(m["patron"])
                    except re.error:
                        continue
                    fix = m.get("fix") if m.get("fix") in FIXES else None
                    MENSAJES.append((m["patron"], m["causa"], m.get("accion", ""), fix))
                    if m.get("prevencion"):
                        PREVENCION[m["patron"]] = str(m["prevencion"])
                    if m.get("no_reenviar"):
                        NO_REENVIAR.append(m["patron"])
                    n += 1
            except (OSError, ValueError, AttributeError):
                pass
            break
    MENSAJES.extend(_GENERICOS)
    return n


# bugfix 27/11: errores de configuración del emisor o de mySatcom. Corregir el DTO y reenviarlo no los arregla
# (lab, FE160001: «No es posible leer la firma electronica … .p12»): el Reproceso web los deja en "manual".
REQUIERE_CONFIG = [r"leer la firma electr[oó]nica|firma electr[oó]nica.{0,80}\.p12|\.p12\b.{0,80}(no|error)",
                   r"no tiene licencia activa", r"plantilla xslt no configurada", r"secuencial no configurado",
                   r"could not find stored procedure"]


def _con_prev(accion, patron):
    """nuevo v1.18: suma la acción preventiva del catálogo (si la hay) a lo que se hace."""
    p = PREVENCION.get(patron)
    return "%s Prevención: %s" % (accion, p) if p else accion


def requiere_config(mensaje):
    """(causa, accion) si el error es de configuración (firma, licencia, plantilla, secuencial, SP); si no, None."""
    for patron in REQUIERE_CONFIG:
        if mensaje and re.search(patron, mensaje, re.I):
            for p, causa, accion, _ in MENSAJES:
                if p == patron:
                    return causa, accion
            return "Falla de configuración del emisor o de mySatcom.", "Corregir la configuración y luego reprocesar."
    return None


CR_CONSEC_USADO = (r"(?:\bla\s+)?numeraci[oó]n consecutiva[^.;\n]{0,300}?ya existe en nuestras bases de datos[^;\n]*?"
                   r"(consecutivos? nuevos?|(?=[;\n])|$)")


def cr_consecutivo_usado(mensaje):
    """Hacienda CR (aviso oficial: la numeración consecutiva no se puede reutilizar). None si el mensaje no lo trae;
    si lo trae, el texto de los OTROS errores del mismo rechazo ("" si no hay otro)."""
    t = str(mensaje or "")
    if not re.search(CR_CONSEC_USADO, t, re.I | re.S):
        return None
    resto = re.sub(CR_CONSEC_USADO, " ", t, flags=re.I | re.S)
    resto = re.sub(r"\s+", " ", resto).strip(" .,;:-|\"'[]{}()")
    return resto if len(re.sub(r"\W", "", resto)) >= 12 else ""


def no_reenviar(mensaje):
    """nuevo v1.13: (causa, accion) si el mensaje del ente dice que reenviar no sirve o duplica; si no, None.
    CR: consecutivo ya usado -> None: no se reenvía igual, se reemite con consecutivo nuevo (Julian, 2026-12-03)."""
    if cr_consecutivo_usado(mensaje) is not None:
        return None
    for patron in NO_REENVIAR:
        if mensaje and re.search(patron, mensaje, re.I):
            for p, causa, accion, _ in MENSAJES:
                if p == patron:
                    return causa, accion
            return "El ente fiscal ya tiene o está procesando el documento.", "No reenviar: consultar el estado."
    return None


# --------------------------------------------------------------------------
# Lectura
# --------------------------------------------------------------------------
def leer_texto(ruta):
    with open(ruta, "rb") as f:
        crudo = f.read()
    if crudo[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return crudo.decode("utf-16"), "utf-16"
    try:
        return crudo.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return crudo.decode("cp1252"), "cp1252"


def archivos_de(rutas):
    out = []
    for r in rutas:
        r = str(r).strip().strip('"')
        if os.path.isdir(r):
            out += sorted(f for f in glob.glob(os.path.join(r, "*")) if re.search(r"\.(xml|txt)$", f, re.I)
                          and not re.search(r"_corregido\.", f, re.I)
                          and not re.fullmatch(r"_?(resumen\w*|eventos)\.txt", os.path.basename(f), re.I))   # 11/12: informes de otras herramientas no son tramas
        elif os.path.isfile(r):
            out.append(r)
        else:
            out += sorted(glob.glob(r))
    return list(OrderedDict.fromkeys(out))


# Desfase UTC de cada país (sin horario de verano), para comparar fechas con la hora del país y no la del PC
UTC_PAIS = {"BO": -4, "CO": -5, "EC": -5, "PA": -5, "CR": -6}


def _pais(texto_pais):
    return PAISES.get(re.sub(r"[^a-z]", "", (texto_pais or "").lower()), "")


def pais_por_clave(clave):
    """11/12: país por la clave de acceso cuando la trama no trae <Pais>: 49 dígitos = Ecuador (SRI), 50 dígitos que
    empiezan con 506 = Costa Rica. Otro caso: "" (no se adivina)."""
    c = re.sub(r"\s", "", clave or "")
    if c.isdigit() and len(c) == 49:
        return "Ecuador"
    if c.isdigit() and len(c) == 50 and c.startswith("506"):
        return "Costa Rica"
    return ""


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def _plata(v):
    s = "{:,.2f}".format(_num(v))
    return s[:-3] if s.endswith(".00") else s


# --------------------------------------------------------------------------
# Diagnostico
# --------------------------------------------------------------------------
class Hallazgo(dict):
    """nivel: ERROR (impide reenviar) / AVISO / INFO.  fix: clave de correccion automatica o None."""

    def __init__(self, nivel, titulo, detalle="", fix=None):
        super().__init__(nivel=nivel, titulo=titulo, detalle=detalle, fix=fix)


def falta_detalle_ec(raiz):
    """nuevo v1.17 (Giardini, factura 000035763, SRI 52): el pago y el TotalComprobante cuadran entre sí y con el
    TotalImpuesto, pero a los Detalles les falta un cargo (base + IVA = diferencia). dict o None."""
    def n(x):
        return _num(raiz.findtext(x))
    pagos = sum(_num(p.findtext("Total")) for p in raiz.findall("Pagos/Pago"))
    total, tci, timp, propina = n("ResumenComprobante/TotalComprobante"), n("TotalConImpuestos"), \
        n("ResumenComprobante/TotalImpuesto"), n("Propina")
    if pagos <= 0 or abs(pagos - total) > 0.011 or pagos - tci <= 5.0:
        return None
    imps = raiz.findall("Detalles/Detalle/Impuestos/Impuesto")
    tasas = {_num(i.findtext("Porcentaje")) for i in imps if _num(i.findtext("Porcentaje")) > 0}
    if len(tasas) != 1:
        return None
    tasa = tasas.pop()
    base_det = sum(_num(i.findtext("BaseImponible")) for i in imps)
    iva_det = sum(_num(i.findtext("Valor")) for i in imps)
    base_real = round(pagos - propina - timp, 2)         # lo cobrado menos propina e IVA (sin redondeos de timp/tasa)
    falta_base = round(base_real - base_det, 2)
    falta_iva = round(timp - iva_det, 2)
    dif = round(pagos - tci, 2)
    if falta_base <= 0 or abs(falta_base + falta_iva - dif) > 0.02:
        return None
    if abs(base_real * tasa / 100.0 - timp) > 0.05 or abs(falta_base * tasa / 100.0 - falta_iva) > 0.05:
        return None
    dets = raiz.findall("Detalles/Detalle")
    un = len(dets) == 1 and len(imps) == 1
    return dict(base=falta_base, iva=falta_iva, dif=dif, tasa=tasa, base_det=base_det, un_detalle=un)


def diagnosticar(ruta):
    """Devuelve dict(archivo, tipo, numero, estado, pais, ..., hallazgos=[Hallazgo], severidad)."""
    import xml.etree.ElementTree as ET
    d = dict(archivo=ruta, nombre=os.path.basename(ruta), tipo="?", numero="—", estado="—", pais="", hallazgos=[], ok=False)
    try:
        texto, _ = leer_texto(ruta)
        raiz = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", texto.lstrip("﻿")))
    except Exception as ex:
        d["hallazgos"].append(Hallazgo("ERROR", "No es un XML válido", str(ex)[:120]))
        d["severidad"] = "ERROR"
        return d
    if raiz.tag != "Requerimiento":
        d["hallazgos"].append(Hallazgo("ERROR", "No es una trama de Satcom", "La raíz es <%s>, no <Requerimiento>." % raiz.tag))
        d["severidad"] = "ERROR"
        return d
    g = lambda t: (raiz.findtext(t) or "").strip()
    H = d["hallazgos"]
    m_moji = _RX_MOJI.search(texto)
    if m_moji:
        ctx = texto[max(0, m_moji.start() - 25):m_moji.end() + 15]
        H.append(Hallazgo("ERROR", "Texto con caracteres dañados (UTF-8 leído como ANSI): …%s…" % re.sub(r"<[^>]*>", " ", ctx).strip(),
                          "Típico de la Leyenda («NÂ° 453», «RECLAMACIÃ“N»). Puede dar ErrorEstructuraXml. Se reparan los textos.",
                          "mojibake"))
    cod = g("Codigo").zfill(2) if g("Codigo").isdigit() else g("Codigo")   # Bolivia manda 1 en vez de 01
    pais_txt = g("Pais")
    if not _pais(pais_txt):                              # 11/12: los DTO que baja mySatcom no traen <Pais>: se deduce
        pais_txt = pais_por_clave(g("ClaveAcceso")) or pais_txt
    d.update(tipo=TIPOS_DOC.get(cod, g("Descripcion") or "?"), numero=g("NumeroDocumento") or "—", estado=g("EstadoComprobante") or "—",
             pais=_pais(pais_txt), pais_nombre=pais_txt, fecha=g("FechaEmision"), total=g("TotalConImpuestos"),
             idreq=g("IdRequerimiento"), idext=g("IdExterno"), ruc=g("RucEmisor"), emisor=g("RazonSocialEmisor"),
             cliente="%s %s" % (g("Cliente/TipoIdentificacion"), g("Cliente/NumeroIdentificacion")))
    campos = {(c.findtext("Descripcion") or "").strip().upper(): (c.findtext("Valor") or "").strip()
              for c in raiz.findall("InformacionAdicional/Campo")}
    es_nc = cod in ("04", "91")
    estado = d["estado"].lower()
    autorizado = estado.startswith("autoriz")

    # ---- mensaje del ente fiscal, donde venga
    mensajes = []
    for el in raiz.iter():
        if el.text and re.search(r"mensaje|error|respuesta|motivo|observ", el.tag, re.I) and len(el.text.strip()) > 3:
            mensajes.append(el.text.strip())
    if not autorizado and d["estado"] not in ("—",) and not estado.startswith("autoriz"):
        mensajes.append(d["estado"])
    vistos = set()
    for msg in mensajes:
        for patron, causa, accion, fix in MENSAJES:
            if re.search(patron, msg, re.I) and patron not in vistos:
                vistos.add(patron)
                H.append(Hallazgo("INFO", "Mensaje del ente fiscal: " + causa, "«%s» → %s" % (msg[:140], _con_prev(accion, patron)), fix))

    # ---- generales
    if g("Canal") == "Servicios" or {"CHECKNUMBER", "RVC"} & set(campos):
        H.append(Hallazgo("INFO", "Trama de Simphony (POS)", "Canal %s · CHECKNUMBER %s · RVC %s" % (
            g("Canal") or "?", campos.get("CHECKNUMBER", "—"), campos.get("RVC", "—"))))
    if g("Procesar").lower() == "false" and d["pais"] == "EC":    # en Bolivia (Simphony) viaja asi y si se transmite
        H.append(Hallazgo("ERROR", "Procesar = false", "mySatcom genera la clave pero no transmite al ente fiscal.", "procesar"))
    presentes = [t for t in CAMPOS_REPROCESO if raiz.find(t) is not None]
    if presentes and not autorizado:
        H.append(Hallazgo("ERROR", "Trae campos de reproceso: " + ", ".join(presentes),
                          "Hay que quitarlos para que el facturador lo tome como un envío nuevo.", "reproceso"))
    if autorizado:
        H.append(Hallazgo("INFO", "Comprobante autorizado", "No necesita reproceso."))
        d["ok"] = True
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})|(\d{4})-(\d{2})-(\d{2})", d["fecha"])
    if m and not autorizado:
        try:
            f = date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m.group(1) else date(int(m.group(4)), int(m.group(5)), int(m.group(6)))
            hoy_ec = hora_pais("EC").date()
            if d["pais"] == "EC" and f != hoy_ec:             # 11/12: Ecuador no acepta una fecha que no sea la de hoy
                fin = re.search(r"<FechaIN>\s*(\d{1,2})/(\d{1,2})/(\d{4})", texto)      # fecha de proceso ya registrada
                nota_in = (" mySatcom ya registró el proceso el %s (FechaIN), distinto de la emisión: es el error «la fecha de "
                           "emisión es diferente a la fecha de proceso autorizada»." % ("%s/%s/%s" % fin.groups())
                           if fin and (int(fin.group(3)), int(fin.group(2)), int(fin.group(1))) != f else "")
                H.append(Hallazgo("ERROR", "Fecha de emisión %s (%s)" % (d["fecha"][:10], (
                    "hace %d días" % (hoy_ec - f).days) if f < hoy_ec else "fecha futura"),
                    "Ecuador solo acepta la fecha actual del país (hoy es %s).%s Se pone la de hoy en FechaEmision, "
                    "FechaEmisionPais y FechaEmisionFormatoPais, y se quitan EstadoComprobante, ClaveAcceso, FechaIN y "
                    "FechaAutorizacion para que mySatcom genere la clave nueva (lleva la fecha)." % (hoy_ec.strftime("%d/%m/%Y"), nota_in),
                    "ec_fecha_hoy"))
            elif (date.today() - f).days > 0 and d["pais"] not in ("BO", "EC"):       # en Bolivia la fecha la pone la correccion
                H.append(Hallazgo("AVISO", "Fecha de emisión %s (hace %d días)" % (d["fecha"][:10], (date.today() - f).days),
                                  "Si el país no acepta fechas pasadas, actualizarla con Reprocesos."))
        except ValueError:
            pass
    if es_nc:
        doc = raiz.find("DocumentosAsociados/Documento")
        if doc is None:
            H.append(Hallazgo("ERROR", "Nota de crédito sin DocumentosAsociados", "No referencia la factura que corrige."))
        elif not (doc.findtext("Codigo") or "").strip() or not (doc.findtext("NumeroDocumento") or "").strip():
            fac = _buscar_factura(texto)
            if fac and not (doc.findtext("NumeroDocumento") or "").strip():
                H.append(Hallazgo("ERROR", "La nota de crédito no trae el documento sustento: es la factura %s del %s" % (fac["numero"], fac["fecha"]),
                                  "Encontrada en el lote (%s): mismo emisor, cliente y total %s. Se completa Codigo 01, NumeroDocumento, "
                                  "FechaEmision e IdReqAsociado." % (os.path.basename(fac["archivo"]), _plata(fac["total"])), "nc_sustento"))
            else:
                H.append(Hallazgo("ERROR", "La nota de crédito no trae el documento sustento completo",
                                  "Falta <Codigo>01</Codigo> y/o <NumeroDocumento> de la factura original en DocumentosAsociados/Documento. "
                                  "Si cargas la factura original (autorizada) en el mismo lote, el Doctor la completa sola.", "nc_codigo"))

    # bugfix 27/11: errores que mySatcom dejó en <DetallesProceso> (p. ej. «Secuencial no configurado», «Lista sin
    # elementos (Cliente)», un SP que falta) y tramas sin Codigo/Pais: antes salían "? —" sin ningún hallazgo.
    procesos = [(x.text or "").strip() for x in raiz.findall("DetallesProceso/DetalleProceso") if (x.text or "").strip()]
    if procesos and not autorizado:
        H.append(Hallazgo("AVISO", "mySatcom registró %d error(es) al procesar la trama" % len(procesos),
                          " | ".join(re.sub(r"\s+", " ", p)[:160] for p in procesos[:4])))
        for p in procesos:
            for patron, causa, accion, fix in MENSAJES:
                if re.search(patron, p, re.I) and patron not in vistos:
                    vistos.add(patron)
                    H.append(Hallazgo("INFO", "Mensaje de mySatcom: " + causa, "«%s» → %s" % (p[:140], _con_prev(accion, patron)), fix))
    if not g("Codigo") and not g("Pais") and not autorizado:
        H.append(Hallazgo("AVISO", "La trama no trae Codigo ni Pais",
                          "No se puede saber el tipo de documento ni el país: las reglas por país no se aplican. "
                          "Suele ser una trama que mySatcom no terminó de armar (ver DetallesProceso)."))

    if autorizado:                              # el ente fiscal ya lo acepto: no hay nada que corregir
        d["severidad"] = "OK"
        d["fixes"] = []
        return d

    # ---- detalles e impuestos
    detalles = raiz.findall("Detalles/Detalle")
    # 11/12: los DTO de mySatcom (Simphony EC) traen SubTotal por línea y no Total
    sum_det = sum(_num(x.findtext("Total") if x.find("Total") is not None else x.findtext("SubTotal")) for x in detalles)
    sum_imp = 0.0
    base_total = 0.0
    sin_imp, identidad, imp_vacio = [], 0, 0
    for i, det in enumerate(detalles, 1):
        imps = det.findall("Impuestos/Impuesto")
        if not imps:
            sin_imp.append(str(i))
        for imp in imps:
            sum_imp += _num(imp.findtext("Valor"))
            base_total += _num(imp.findtext("BaseImponible"))
            if imp.find("Identidad") is not None and d["pais"] == "EC":
                identidad += 1
            hijo = imp.find("Impuesto")
            if hijo is not None and not (hijo.text or "").strip() and d["pais"] == "EC":
                imp_vacio += 1
    if detalles and sin_imp and d["pais"] in ("EC", ""):
        H.append(Hallazgo("ERROR", "Detalle(s) sin bloque <Impuestos>: %s" % ", ".join(sin_imp[:12]),
                          "Cada Detalle debe traer su Impuestos, aunque sea al 0%."))
    # nuevo v1.11: el InComprobante que arma mySatcom desde Opera/FLIP trae <Identidad>, <Impuesto /> y
    # MontoTotalSujetoIva nulo y el SRI lo autoriza (visto: HILLARY, factura 002-001-000183188). En esa trama
    # quedan como AVISO; siguen en ERROR en las de otros origenes, que es donde se vio «impuestos not complete».
    campos_ia = {(c.findtext("Descripcion") or "").strip().upper() for c in raiz.findall("InformacionAdicional/Campo")}
    de_opera = d["pais"] == "EC" and {"BILL NO", "FOLIO"} <= campos_ia and not {"CHECKNUMBER", "RVC"} & campos_ia
    # 11/12: un DTO que baja mySatcom (ya tiene IdRequerimiento y estado) con el nombre del impuesto vacío en las líneas: en el
    # caso HRI/EC de 33 facturas Simphony mySatcom solo mostraba el error de fecha, no el de impuestos -> aviso, no error
    de_mysatcom = bool(g("IdRequerimiento")) and bool(g("EstadoComprobante"))
    nv_ec = "AVISO" if (de_opera or de_mysatcom) else "ERROR"
    nota_opera = (" En tramas de Opera/FLIP viene así y se autoriza: solo corregir si el SRI devolvió ese error." if de_opera else
                  " En un DTO que ya pasó por mySatcom no está confirmado que cause rechazo: corregir solo si mySatcom/el SRI "
                  "muestran «impuestos not complete» (la corrección solo rellena el nombre, no cambia valores)." if de_mysatcom else "")
    if identidad or imp_vacio:
        H.append(Hallazgo(nv_ec, "Impuestos incompletos: %d <Identidad> suelto(s), %d <Impuesto> vacío(s)" % (identidad, imp_vacio),
                          "Da «impuestos not complete» en el SRI." + nota_opera, "impuestos"))
    if d["pais"] == "EC":
        msi = raiz.find("ResumenComprobante/MontoTotalSujetoIva")
        if msi is not None and base_total > 0 and (msi.get("{http://www.w3.org/2001/XMLSchema-instance}nil") == "true" or not (msi.text or "").strip()):
            H.append(Hallazgo(nv_ec, "MontoTotalSujetoIva viene nulo con base imponible %s" % _plata(base_total),
                              "Debe llevar la base real cuando algún impuesto tiene base distinta de cero." + nota_opera, "msi"))
        tot_res = raiz.findtext("ResumenComprobante/TotalComprobante")
        tci = _num(g("TotalConImpuestos"))
        pagos_ec = sum(_num(p.findtext("Total")) for p in raiz.findall("Pagos/Pago"))
        falta = falta_detalle_ec(raiz)                   # nuevo v1.17: SRI 52 por un cargo que no llegó a Detalles
        if falta:
            H.append(Hallazgo("ERROR", "Falta un cargo en Detalles: base %s + IVA %s = %s" % (
                _plata(falta["base"]), _plata(falta["iva"]), _plata(falta["dif"])),
                "El pago (%s) y el TotalImpuesto (%s) están bien, pero los Detalles solo suman %s de base: falta un cargo "
                "de %s (+%s de IVA %s%%). Por eso el SRI da 52 ERROR EN DIFERENCIAS. Casi siempre es un TrxCode de Opera "
                "sin grupo (ver Mapa de buckets). NO bajar el TotalComprobante ni el pago: eso factura de menos. %s" % (
                    _plata(pagos_ec), _plata(_num(raiz.findtext("ResumenComprobante/TotalImpuesto"))), _plata(falta["base_det"]),
                    _plata(falta["base"]), _plata(falta["iva"]), ("%g" % falta["tasa"]),
                    "Con «ec_falta_detalle» se suma al único detalle y se recalculan los totales." if falta["un_detalle"]
                    else "Hay varios detalles: agregar el cargo a mano en el que corresponda."),
                "ec_falta_detalle" if falta["un_detalle"] else None))
        if falta:
            pass
        elif tot_res is not None and tci > 0 and abs(_num(tot_res) - tci) > 0.011:
            H.append(Hallazgo("ERROR", "ResumenComprobante/TotalComprobante en %s y TotalConImpuestos en %s" % (_plata(_num(tot_res)), _plata(tci)),
                              "mySatcom compara el TotalComprobante contra las formas de pago (%s): «diferencia … excediendo la tolerancia "
                              "máxima permitida ($5.00)». Visto en Opera Ecuaresorts (NC 17/11/2026). Va TotalConImpuestos." % _plata(pagos_ec),
                              "ec_total"))
        # nuevo v1.20 (ticket 39896): forma de pago muy superior al total = no autoriza por diferencia de valor
        if not falta and tci > 0 and pagos_ec - tci > 5.0:       # misma tolerancia de $5.00 que mySatcom
            H.append(Hallazgo("ERROR", "Las formas de pago suman %s y el total del comprobante es %s" % (_plata(pagos_ec), _plata(tci)),
                              "Error operativo al ingresar la forma de pago (un monto mayor al de la factura): el SRI/mySatcom no autoriza por "
                              "diferencia de valor. Corregir el valor del pago para que sume el total y reprocesar con el mismo secuencial."))
        timp = raiz.findtext("ResumenComprobante/TotalImpuesto")
        propina = _num(g("Propina"))                     # nuevo v1.11: el 10% de servicio va dentro de TotalImpuesto
        if not falta and timp is not None and sum_imp and abs(_num(timp) - sum_imp) > 0.001 and abs(_num(timp) - sum_imp - propina) > 0.011:
            H.append(Hallazgo("AVISO", "ResumenComprobante/TotalImpuesto %s y los impuestos suman %s" % (_plata(_num(timp)), _plata(sum_imp)),
                              "Redondeo de Opera (58.50 × 15%% = 8.775). Se iguala a la suma de los impuestos con «ec_total».", "ec_total"))
        tipo_id = g("Cliente/TipoIdentificacion")
        if tipo_id and tipo_id not in ID_EC:
            H.append(Hallazgo("ERROR", "TipoIdentificacion %s fuera del catálogo del SRI" % tipo_id, "04 RUC, 05 Cédula, 06 Pasaporte, 07 Consumidor final, 08 Exterior, 09 Placa."))
        # nuevo v1.19 (tickets 56173 y 56621: documento sin secuencial desde el sistema de origen, mySatcom no lo procesa)
        if not g("NumeroDocumento").strip():
            H.append(Hallazgo("AVISO", "NumeroDocumento vacío en la trama",
                              "Si el sistema de origen (Opera, SAP) es quien asigna el secuencial, mySatcom no procesa el documento sin él: "
                              "pedir que lo regularicen en el origen y reenviar. Si el número lo asigna mySatcom (Simphony), ignorar este aviso."))
        # nuevo v1.19 (ticket 53361: factura sin razón social del receptor, el SRI la rechaza)
        if g("Cliente/NumeroIdentificacion") and not g("Cliente/RazonSocial").strip():
            H.append(Hallazgo("ERROR", "Cliente/RazonSocial vacía",
                              "El SRI rechaza el comprobante sin razón social del receptor. Completar el nombre del cliente en la trama (con el dato del cliente) y reprocesar."))
        # nuevo v1.19 (ticket 56880: tipos de identificación mal asignados, RUC contra cédula)
        num_id = re.sub(r"\s+", "", g("Cliente/NumeroIdentificacion"))
        if tipo_id in ("04", "05") and num_id.isdigit():
            esperado = {"04": 13, "05": 10}[tipo_id]
            if len(num_id) != esperado:
                sug = "04" if len(num_id) == 13 else ("05" if len(num_id) == 10 else "")
                H.append(Hallazgo("ERROR", "TipoIdentificacion %s pero la identificación trae %d dígitos (%s lleva %d)" % (
                    tipo_id, len(num_id), "RUC" if tipo_id == "04" else "cédula", esperado),
                    "El SRI rechaza el tipo que no cuadra con el largo. %s" % (
                        "Por el largo corresponde TipoIdentificacion %s (se corrige con «ec_tipo_id»); si el dato del cliente está mal, corregirlo en la tabla de clientes para que no se repita." % sug if sug
                        else "Revisar el número en la tabla de clientes."), "ec_tipo_id" if sug else None))
        # nuevo v1.19 (ticket 45436: pasaporte enviado como cédula/RUC)
        if tipo_id in ("04", "05") and re.search(r"[A-Za-z]", num_id) and re.fullmatch(r"[A-Za-z0-9]{5,20}", num_id):
            H.append(Hallazgo("ERROR", "TipoIdentificacion %s pero la identificación trae letras (parece pasaporte)" % tipo_id,
                              "Una cédula o un RUC solo llevan dígitos. Si es pasaporte corresponde TipoIdentificacion 06 (se corrige con «ec_pasaporte»); "
                              "confirmar con el cliente y corregir también el dato en la tabla de clientes.", "ec_pasaporte"))
        # nuevo v1.19 (ticket 61256, abierto: sin confirmar): el SRI autorizó una NC con otro número del enviado en la trama
        if es_nc:
            H.append(Hallazgo("AVISO", "Nota de crédito (Ecuador): confirmar el número que autoriza el SRI",
                              "Hay un caso reportado (ticket 61256, sin confirmar todavía) de NC reprocesadas a mano que el SRI autorizó con un "
                              "secuencial distinto al enviado en la trama. Antes de reprocesar una NC a mano, revisar el secuencial del punto en "
                              "sc_emision_documento y, al autorizar, comparar el número autorizado con el de la trama."))
        # nuevo v1.19 (ticket 43754): el SRI rechaza valores negativos y no deja reprocesar
        neg = [str(i) for i, x in enumerate(detalles, 1)
               if _num(x.findtext("Total")) < 0 or _num(x.findtext("SubTotal")) < 0
               or _num(x.findtext("Producto/ValorUnitario") or x.findtext("ValorUnitario")) < 0]
        if neg:
            H.append(Hallazgo("ERROR", "Valores negativos en el detalle (línea %s)" % ", ".join(neg[:8]),
                              "El SRI rechaza montos negativos en una factura (una devolución o ajuste va como nota de crédito). Corregir el origen y reemitir."))
        # nuevo v1.19 (ticket 46328): propina mayor al 10% del subtotal = SRI 52 ERROR EN DIFERENCIAS
        prop = _num(g("Propina"))
        base_prop = _num(g("ResumenComprobante/TotalSinImpuestos")) or sum_det
        if prop > 0 and base_prop > 0 and prop > base_prop * 0.10 + 0.011:
            H.append(Hallazgo("ERROR", "Propina %s mayor al 10%% del subtotal (%s)" % (_plata(prop), _plata(base_prop)),
                              "La propina legal es el 10%% de servicio: si pasa de ahí el SRI rechaza con 52 ERROR EN DIFERENCIAS. "
                              "Corregir la propina en el POS/origen; reprocesar igual vuelve a fallar."))
        rubros = [(r.findtext("Descripcion") or "").lower() for r in raiz.findall("RubrosTerceros/RubroTercero")]
        dets_tt = [x for x in detalles if "tur" in (x.findtext("Descripcion") or "").lower()]
        if dets_tt and any("tur" in r for r in rubros):
            H.append(Hallazgo("ERROR", "Tasa turística en Detalles y en RubrosTerceros a la vez", "Dejarla en un solo lugar; duplicada da ERROR EN DIFERENCIAS."))
    propina = _num(g("Propina"))
    total = _num(d["total"])
    if detalles and total and abs(sum_det + sum_imp + propina - total) > 0.011 and d["pais"] in ("EC", ""):
        H.append(Hallazgo("AVISO", "No cuadra: Detalles %s + Impuestos %s + Propina %s = %s, TotalConImpuestos %s" % (
            _plata(sum_det), _plata(sum_imp), _plata(propina), _plata(sum_det + sum_imp + propina), _plata(total)),
            "Diferencia de %s." % _plata(sum_det + sum_imp + propina - total)))

    # nuevo v1.19 (ticket 58973, Colombia: un espacio en la identificación bloqueó el envío a la DIAN)
    _ni = raiz.findtext("Cliente/NumeroIdentificacion") or ""
    if d["pais"] in ("EC", "CO", "CR") and (_ni != _ni.strip() or re.search(r"\s", _ni)):
        H.append(Hallazgo("ERROR", "NumeroIdentificacion con espacios o saltos de línea",
                          "El ente fiscal no reconoce la identificación con espacios (error operativo de captura). Se quitan con «id_espacios»; "
                          "corregirlo también en el origen (perfil / tabla de clientes).", "id_espacios"))

    # nuevo v1.21 (ticket 39508, EC: RUC «.0918959412001» con punto al inicio; el SRI solo admite letras, digitos y guion)
    if d["pais"] in ("EC", "CO", "CR") and _ni and not re.search(r"\s", _ni) and re.search(r"[^A-Za-z0-9\-]", _ni):
        H.append(Hallazgo("ERROR" if d["pais"] == "EC" else "AVISO", "NumeroIdentificacion con caracteres no permitidos (%s)" % _ni[:20],
                          "Solo se admiten letras, dígitos y guion. Corregir la ficha del cliente en el origen (punto, coma u otro "
                          "carácter de captura). En Ecuador, reprocesar con otra fecha exige evaluar la ventana del SRI."))

    # ---- aritmetica general (todas los paises): linea, impuestos, descuentos, total y pagos
    d["cuadre"] = {}
    H.extend(validar_aritmetica(raiz, d["pais"], d["cuadre"]))

    # ---- por pais
    if d["pais"] == "BO":
        # SIN: montoTotal = suma de subTotal de las lineas - descuentoAdicional (1013 si no cuadra)
        lineas_bo = []
        for i, det in enumerate(detalles, 1):
            cant, pu = _num(det.findtext("Cantidad")), _num(det.findtext("Producto/ValorUnitario") or det.findtext("ValorUnitario"))
            sub, desc = _num(det.findtext("SubTotal") or det.findtext("Total")), _num(det.findtext("Descuento"))
            lineas_bo.append(sub)
            if cant and pu and abs(cant * pu - desc - sub) > 0.011:
                H.append(Hallazgo("AVISO", "Línea %d: Cantidad × ValorUnitario − Descuento = %s y SubTotal %s" % (
                    i, _plata(cant * pu - desc), _plata(sub)), "El SIN valida subTotal = cantidad × precio − descuento."))
        _aprender_catalogo(texto)
        plan = _bo_plan(texto)
        d["bo_combo"] = plan
        combo_ok = bool(plan) and abs(plan["gap_final"]) < 0.011
        if combo_ok:
            partes = []
            if plan["item"]:
                partes.append("«%s» × %g por %s viajó en InformacionAdicional y no en Detalles" % (plan["item"][0], plan["item"][1], _plata(plan["item"][2])))
            if plan["espurias"]:
                partes.append("línea(s) basura %s (SubTotal distinto de su BaseImponible)" % ", ".join(str(i + 1) for i in plan["espurias"]))
            if plan["sin_detalle"]:
                partes.insert(0, "la trama no trae <Detalles> (DTO «Sin detalles» → NullReference / Fonet)")
            if plan["base"]:
                partes.append("línea(s) %s con SubTotal %s: Simphony le restó el combo; va su BaseImponible" % (
                    ", ".join(str(i + 1) for i in plan["base"]), ", ".join(_plata(plan["lineas"][i]["st"]) for i in plan["base"])))
            if plan["vu"]:
                partes.append("línea(s) %s con el total como ValorUnitario (1018)" % ", ".join(str(i + 1) for i in plan["vu"]))
            if plan["item"] and plan["item"][0].lower() not in CATALOGO_BO:
                partes.append("sin código conocido para «%s»: va como %s" % (plan["item"][0], SIN_CODIGO))
            H.append(Hallazgo("ERROR", "Combo de Simphony mal armado: " + "; ".join(partes),
                              "Rechazo 1013/1018. Con la corrección las líneas suman exactamente %s (lo pagado). Patrón confirmado en "
                              "BK SUCRE (17/11/2026): Simphony saca el plato del combo del detalle (o se lo resta a otra línea)." % _plata(plan["total"]), "bo_combo"))
        suma_lin = sum(lineas_bo)
        desc_ad = _num(raiz.findtext("ResumenComprobante/DescuentoAdicional") or raiz.findtext("DescuentoAdicional"))
        monto = _num(raiz.findtext("ResumenComprobante/TotalComprobante") or d["total"])
        dif = round(suma_lin - desc_ad - monto, 2)
        d["bo_descuento"] = None
        if combo_ok:
            pass                                            # la diferencia ya la explica el combo
        elif detalles and dif > 0.009:
            d["bo_descuento"] = round(suma_lin - monto, 2)
            H.append(Hallazgo("ERROR", "Descuento no informado: las líneas suman %s y el total es %s (diferencia %s)" % (
                _plata(suma_lin), _plata(monto), _plata(dif)),
                "Rechazo 1013 «EL CALCULO DEL MONTO TOTAL ES ERRONEO». El cliente pagó %s: se informa %s como DescuentoAdicional "
                "(procedimiento confirmado: autorizó el 17/11/2026). Si dudas, revisa el cheque de Simphony (CHECKNUMBER %s)." % (
                    _plata(monto), _plata(dif), campos.get("CHECKNUMBER", "—")), "bo_descuento"))
        elif detalles and dif < -0.009:
            H.append(Hallazgo("ERROR", "Las líneas suman %s, menos que el total %s (faltan %s)" % (_plata(suma_lin), _plata(monto), _plata(-dif)),
                              "Falta una línea o un cargo en el detalle: no se corrige automáticamente."))
        base_cab = sum(_num(x.findtext("BaseImponible")) for x in raiz.findall("Impuestos/Impuesto"))
        msi_bo = _num(raiz.findtext("ResumenComprobante/MontoTotalSujetoIva"))
        if base_cab and msi_bo and abs(base_cab - msi_bo) > 0.011 and not d["bo_descuento"]:
            H.append(Hallazgo("AVISO", "Impuestos de cabecera con base %s y MontoTotalSujetoIva %s" % (_plata(base_cab), _plata(msi_bo)), ""))
        # hora de FechaEmisionPais desfasada 12 h (causa conocida de 1002/1003/1009)
        h1 = re.search(r"[ T](\d\d):(\d\d):(\d\d)", d["fecha"])
        h2 = re.search(r"[ T](\d\d):(\d\d):(\d\d)", g("FechaEmisionPais"))
        if h1 and h2 and h1.groups()[1:] == h2.groups()[1:] and abs(int(h1.group(1)) - int(h2.group(1))) == 12:
            H.append(Hallazgo("AVISO", "FechaEmisionPais con la hora desfasada 12 h (%s vs %s)" % (d["fecha"][-8:], g("FechaEmisionPais")[-8:]),
                              "Es el desfase conocido que da 1002/1003/1009. Se corrige al sellar la hora de Bolivia "
                              "(sella FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais)."))
        if not autorizado and ((raiz.findtext("Cuf") or "").strip() or (raiz.findtext("Cufd") or "").strip()):
            H.append(Hallazgo("ERROR", "Cuf/Cufd con valor en un comprobante no autorizado",
                              "Vaciarlos para que mySatcom los recalcule. La FechaEmision se sella con la hora actual justo antes "
                              "de enviar: el SIN solo da 3 minutos.", "bolivia"))
        if "offline" in estado:
            H.append(Hallazgo("INFO", "ConexionOffline: emitido en contingencia", "No es un error; va por el proceso de contingencia."))
        if "duplicad" in estado:
            H.append(Hallazgo("INFO", "Comprobante duplicado", "La venta ya está facturada: se descarta."))
        if g("Cliente/NumeroIdentificacion") in ("0", "") and re.search(r"s/n|sin nombre", g("Cliente/RazonSocial"), re.I):
            H.append(Hallazgo("ERROR", "Cliente S/N con NumeroIdentificacion 0", "El estándar es 77777.", "sn77777"))
    if d["pais"] == "CR":
        sin_cabys = [str(i) for i, x in enumerate(detalles, 1) if not (x.findtext("Producto/CodigoAuxiliar") or x.findtext("CodigoAuxiliar") or "").strip()]
        if sin_cabys:
            H.append(Hallazgo("AVISO", "Líneas sin CodigoAuxiliar (CABYS): %s" % ", ".join(sin_cabys[:12]), "Hacienda exige CABYS por línea."))
        for ex in raiz.iter("Exoneracion"):
            td = (ex.findtext("TipoDocumento") or "").strip()
            if td and len(td) == 1:
                H.append(Hallazgo("AVISO", "Exoneración con TipoDocumento sin ceros (%s)" % td, "Rellenar con ceros a la izquierda."))
    if d["pais"] == "CO":
        if not autorizado and (raiz.findtext("Cufe") or "").strip():
            H.append(Hallazgo("ERROR", "Cufe con valor en un comprobante no autorizado", "Vaciarlo para que se recalcule.", "cufe"))
        fin = (raiz.findtext("ResolucionFiscal/FechaFin") or "").strip()
        if re.match(r"\d{4}-\d\d-\d\d", fin) and date(int(fin[:4]), int(fin[5:7]), int(fin[8:10])) < date.today():
            H.append(Hallazgo("ERROR", "Resolución vencida el %s" % fin[:10], "Actualizar la resolución en la config del hotel."))
        tipo_id = g("Cliente/TipoIdentificacion")
        if tipo_id and tipo_id not in ID_CO:
            H.append(Hallazgo("AVISO", "TipoIdentificacion %s poco usual para la DIAN" % tipo_id, "13 CC, 22 CE, 31 NIT, 41 Pasaporte."))
    H.extend(revisar_datos_pais(raiz, d["pais"]))                  # nuevo v1.18: datos por país (CR, CO, BO)
    if d["pais"] == "BO" and "CAJERO" in campos and not campos["CAJERO"]:   # n31 (Julian, req. 269155333506198357)
        otro = CAJEROS.get(_llave_folio(campos, g("RucEmisor")), "")
        H.append(Hallazgo("AVISO", "CAJERO vacío: el SIAT va a rechazar por <usuario>",
                          "InformacionAdicional > Campo CAJERO llegó sin <Valor>: el XSLT no arma <usuario> en la cabecera "
                          "y el SIAT responde ErrorEstructuraXml («invalid child element 'codigoDocumentoSector' … "
                          "expected: 'usuario'»). Poner el usuario de Opera que cerró el folio y reprocesar con el mismo "
                          "número. " + ("En el lote hay otro documento del mismo folio con CAJERO «%s»: la corrección usa "
                                         "ese." % otro if otro else "La corrección te pide el nombre (no inventa uno)."),
                          "bo_cajero"))
    if d["pais"] == "PA":
        dv = (raiz.findtext("Cliente/dDV") or raiz.findtext("dDV") or "").strip()
        if dv and len(dv) == 1:
            H.append(Hallazgo("AVISO", "dDV sin ceros a la izquierda (%s)" % dv, "La DGI lo espera con dos dígitos."))

    H.extend(reglas_pais(raiz, d["pais"], autorizado, {h["titulo"] for h in H}))   # nuevo: reglas_pais.json

    niveles = [h["nivel"] for h in H]
    d["severidad"] = "ERROR" if "ERROR" in niveles else "AVISO" if "AVISO" in niveles else "OK"
    d["fixes"] = [h["fix"] for h in H if h["fix"]]
    return d


# --------------------------------------------------------------------------
# nuevo v1.18 (09/12/2026, tickets de Zoho 56556, 54287, 57142, 54989): revisiones por pais antes de enviar.
# CR: cedula juridica de 9 digitos (-17/-38), actividad economica del receptor corta (-411), Total Exento/Gravado/
# Exonerado que no suman sus componentes (-51), montos negativos. CO: razon social con puntuacion al final.
# BO: lineas en cero. Todo lo que se corrige lo hace a pedido (FIXES); nunca inventa un dato.
# --------------------------------------------------------------------------
def _cr_totales_esperados(raiz):
    """dict {tag: valor} con Total Gravado/Exento/Exonerado calculados desde sus componentes; None si no hay resumen."""
    r = raiz.find("ResumenComprobante")
    if r is None:
        return None
    def t(x):
        return _num(r.findtext(x))
    partes = {"TotalGravado": ("TotalServGravados", "TotalMercanciasGravadas"),
              "TotalExento": ("TotalServExentos", "TotalMercanciasExentas"),
              "TotalExonerado": ("TotalServExonerado", "TotalMercExonerada")}
    esp = {}
    for tag, comps in partes.items():
        if r.find(tag) is not None and any(r.find(c) is not None for c in comps):
            esp[tag] = round(sum(t(c) for c in comps), 2)
    return esp


def cr_totales_mal(raiz):
    """[(tag, viene, debe)] de los totales de Hacienda CR que no suman sus componentes (error -51)."""
    r = raiz.find("ResumenComprobante")
    esp = _cr_totales_esperados(raiz)
    if r is None or not esp:
        return []
    return [(tag, round(_num(r.findtext(tag)), 2), v) for tag, v in esp.items()
            if abs(_num(r.findtext(tag)) - v) > 0.011]


def cr_cedula_candidata(raiz):
    """10 digitos de la cedula juridica si el nombre del cliente la trae con guiones (3-102-479986) y sus primeros 9
    digitos son la que viene; si no, ''. Nunca se inventa el digito que falta."""
    num = re.sub(r"\D", "", (raiz.findtext("Cliente/NumeroIdentificacion") or ""))
    if len(num) != 9:
        return ""
    for t in ("Cliente/RazonSocial", "Cliente/NombreComercial", "Cliente/IdCliente"):
        for m in re.finditer(r"(?<!\d)(\d)-(\d{3})-(\d{6})(?!\d)", raiz.findtext(t) or ""):
            c = "".join(m.groups())
            if c.startswith(num):
                return c
    return ""


def revisar_datos_pais(raiz, pais):
    """Hallazgos por pais que dependen solo de los datos de la trama (v1.18)."""
    H = []
    g = lambda t: (raiz.findtext(t) or "").strip()
    detalles = raiz.findall("Detalles/Detalle")
    if pais == "CR":
        tipo, num = g("Cliente/TipoIdentificacion"), re.sub(r"\D", "", g("Cliente/NumeroIdentificacion"))
        if tipo == "02" and len(num) == 9:
            cand = cr_cedula_candidata(raiz)
            H.append(Hallazgo("ERROR", "Cédula jurídica de 9 dígitos (el formato vigente pide 10)",
                              "Hacienda rechaza con -17/-38 la estructura de la identificación del receptor. Falta un dígito: "
                              "tomar la cédula completa del RUT o de Hacienda. " + (
                                  "El nombre del cliente trae «%s»: la corrección la usa." % (cand[0] + "-" + cand[1:4] + "-" + cand[4:])
                                  if cand else "En la trama no hay de dónde sacarla: se corrige a mano en el perfil del cliente."),
                              "cr_cedula_juridica" if cand else None))
        act = g("Cliente/ActividadEconomica")
        if act and len(act) < 6:
            H.append(Hallazgo("ERROR", "ActividadEconomica del receptor con %d caracteres (%s)" % (len(act), act),
                              "El esquema 4.4 pide mínimo 6 (formato anterior al catálogo vigente, p. ej. «410.0»): error -411. "
                              "Es opcional: se deja vacía y se reprocesa.", "cr_actividad_receptor"))
        mal = cr_totales_mal(raiz)
        if mal:
            H.append(Hallazgo("ERROR", "Totales de Hacienda que no suman sus componentes: " + ", ".join(
                "%s viene %s y debe ser %s" % (t, _plata(v), _plata(e)) for t, v, e in mal[:3]),
                "Hacienda da -51 («Total de venta no coincide con la suma de gravado, exento, exonerado y no sujeto»). "
                "Con «cr_totales» cada total se iguala a la suma de sus mercancías y servicios.", "cr_totales"))
        neg = []
        for i, det in enumerate(detalles, 1):
            vals = [det.findtext("Total"), det.findtext("SubTotal"), det.findtext("Producto/ValorUnitario") or det.findtext("ValorUnitario")]
            vals += [x.findtext("Valor") for x in det.findall("Impuestos/Impuesto")]
            if any(_num(v) < 0 for v in vals if v):
                neg.append(str(i))
        if neg:
            H.append(Hallazgo("ERROR", "Monto negativo en el detalle (líneas %s)" % ", ".join(neg[:8]),
                              "El esquema de Hacienda no admite montos negativos. Un descuento va en Descuento, no como línea negativa. "
                              "No se corrige solo: revisar el cargo en el origen y volver a cargar con DTO corregido. "
                              "Cada reproceso genera clave nueva: si hay notas de crédito, deben referenciar la clave AUTORIZADA."))
    if pais == "CO":
        for t, nombre in (("Cliente/RazonSocial", "La razón social"), ("Cliente/NombreComercial", "El nombre comercial")):
            v = raiz.findtext(t) or ""
            if v.strip() and re.search(r"[.,;:\-]\s*$", v):
                H.append(Hallazgo("AVISO", "%s del cliente termina en un signo de puntuación («%s»)" % (nombre, v.strip()[-1]),
                                  "Un punto al final dañó la estructura del XML y la DIAN rechazó el documento (caso real). "
                                  "Compararlo con el RUT: en «S.A.» el punto es válido; si el RUT no lo lleva, quitarlo en el perfil "
                                  "y reprocesar. No se corrige solo."))
                break
    if pais == "BO":
        ceros = [str(i) for i, det in enumerate(detalles, 1)
                 if _num(det.findtext("Cantidad")) and not _num(det.findtext("Total")) and not _num(det.findtext("SubTotal"))]
        if ceros:
            H.append(Hallazgo("AVISO", "Línea(s) con valor cero: %s" % ", ".join(ceros[:8]),
                              "El SIN rechaza las líneas en cero (visto con una promoción de la app). Revisar cómo envía el POS "
                              "las promociones: quitar la línea o informar el descuento en DescuentoAdicional."))
    return H


# --------------------------------------------------------------------------
# Reglas por pais en datos (nuevo v1.10): reglas_pais.json junto al Doctor. Se suman a las reglas del codigo
# sin reemplazarlas. Si el archivo no esta o esta dañado, el Doctor sigue igual que antes.
# --------------------------------------------------------------------------
_REGLAS = []


def cargar_reglas(ruta=None):
    """Lee reglas_pais.json (junto al script o dentro del .exe). Devuelve la lista de reglas validas."""
    del _REGLAS[:]
    rutas = [ruta] if ruta else [os.path.join(d, "reglas_pais.json") for d in
                                 (os.path.dirname(os.path.abspath(__file__)), getattr(sys, "_MEIPASS", ""))]
    for r in rutas:
        if r and os.path.isfile(r):
            try:
                with open(r, encoding="utf-8-sig") as f:
                    datos = json.load(f)
                _REGLAS.extend(x for x in datos.get("reglas", []) if isinstance(x, dict) and x.get("tipo") and x.get("campo"))
            except (OSError, ValueError, AttributeError):
                pass
            break
    _REGLAS.append(None)                                 # marca de 'ya se intento cargar'
    return [x for x in _REGLAS if x]


def _fecha_trama(v):
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})[ T]?(\d{1,2})?:?(\d{2})?:?(\d{2})?", v or "") or None
    if m:
        dd, mm, aa, hh, mi, ss = m.groups()
        return datetime(int(aa), int(mm), int(dd), int(hh or 0), int(mi or 0), int(ss or 0))
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?", v or "")
    if m:
        aa, mm, dd, hh, mi, ss = m.groups()
        return datetime(int(aa), int(mm), int(dd), int(hh or 0), int(mi or 0), int(ss or 0))
    return None


def reglas_pais(raiz, pais, autorizado=False, ya=(), ahora_utc=None):
    """[Hallazgo] de las reglas de reglas_pais.json que aplican al pais. 'ya' = titulos que el codigo ya reporto."""
    if not _REGLAS:
        cargar_reglas()
    ahora_utc = ahora_utc or datetime.now(timezone.utc).replace(tzinfo=None)
    out = []
    for r in (x for x in _REGLAS if x):
        if r.get("pais", "*") not in ("*", pais) or (autorizado and r.get("solo_no_autorizado")):
            continue
        g = lambda t: (raiz.findtext(t) or "").strip() if t else ""
        valor, datos, falla = g(r["campo"]), {}, False
        tipo = r["tipo"]
        try:
            if tipo == "presente":
                falla = raiz.find(r["campo"]) is not None
            elif tipo == "igual":
                falla = valor != "" and valor == str(r.get("valor", ""))
            elif tipo == "distinto":
                falla = valor != "" and valor != str(r.get("valor", ""))
            elif tipo == "prefijo":
                pre = g(r.get("campo_prefijo"))
                datos = dict(prefijo=pre, numero=valor)
                falla = bool(pre and valor) and not valor.upper().startswith(pre.upper())
            elif tipo == "rango":
                ini, fin = g(r.get("campo_inicio")), g(r.get("campo_fin"))
                n = re.findall(r"\d+", valor)
                datos = dict(inicio=ini, fin=fin)
                if n and ini.isdigit() and fin.isdigit():
                    valor = n[-1].lstrip("0") or "0"
                    falla = not int(ini) <= int(valor) <= int(fin)
            elif tipo in ("edad_max_min", "futura_min"):
                f = _fecha_trama(valor)
                if f:
                    # cambio 30/11/2026: sin "utc" en la regla se usa la hora del país del comprobante, no la del PC
                    # (el PC está en Colombia, UTC-5: una FechaEmision de Bolivia, UTC-4, salía "en el futuro")
                    desfase = r["utc"] if "utc" in r else UTC_PAIS.get(pais)
                    local = ahora_utc + timedelta(hours=float(desfase)) if desfase is not None else datetime.now()
                    minutos = (local - f).total_seconds() / 60.0
                    datos = dict(minutos="%d" % minutos)
                    falla = minutos > float(r.get("minutos", 3)) if tipo == "edad_max_min" else -minutos > float(r.get("minutos", 10))
        except (ValueError, TypeError, KeyError):
            continue
        if not falla:
            continue
        campos = dict(valor=valor, prefijo="", numero=valor, inicio="", fin="", minutos=r.get("minutos", ""))
        campos.update(datos)
        try:
            titulo = r.get("titulo", r.get("id", "Regla")).format(**campos)
            detalle = r.get("detalle", "").format(**campos)
        except (KeyError, IndexError, ValueError):
            titulo, detalle = r.get("titulo", ""), r.get("detalle", "")
        if titulo in ya:
            continue
        fix = r.get("fix") if r.get("fix") in FIXES else None
        out.append(Hallazgo(r.get("nivel", "AVISO") if r.get("nivel") in ("ERROR", "AVISO", "INFO") else "AVISO",
                            titulo, detalle + " [regla %s]" % r.get("id", "?"), fix))
    return out


# --------------------------------------------------------------------------
# Aritmetica del comprobante (reglas de composicion de mySatcom / entes fiscales)
#   linea:   SubTotal = Cantidad x ValorUnitario - Descuento ; Impuesto = Base x Porcentaje / 100
#   resumen: base e impuesto por tributo = suma de las lineas ; TotalDescuentos = suma de descuentos
#            Total = neto + impuestos + cargos (propina / rubros terceros) - descuento adicional ; Pagos = Total
# --------------------------------------------------------------------------
def _tol(n=1):
    """Tolerancia de redondeo: 1 centavo, y medio centavo por linea al sumar muchas."""
    return max(0.011, 0.005 * n)


def _clave_imp(imp):
    cod = (imp.findtext("CodigoImpuesto") or imp.findtext("Codigo") or imp.findtext("Impuesto") or "").strip().upper()
    pct = imp.findtext("Porcentaje") or imp.findtext("Tarifa") or ""
    return cod, (round(_num(pct), 2) if pct.strip() else None)


def _lista(nums, n=6):
    return ", ".join(nums[:n]) + (" …" if len(nums) > n else "")


def validar_aritmetica(raiz, pais="", cuadre=None):
    """Hallazgos de aritmetica. Si se pasa el dict cuadre, se llena con los numeros (para el panel de cuadre)."""
    H = []
    cuadre = {} if cuadre is None else cuadre
    detalles = raiz.findall("Detalles/Detalle")
    if not detalles:
        return H
    neto, desc_lin, bruto, lin_mal, imp_mal = 0.0, 0.0, 0.0, [], []
    por_imp = OrderedDict()
    for i, det in enumerate(detalles, 1):
        cant = _num(det.findtext("Cantidad"))
        vu = _num(det.findtext("Producto/ValorUnitario") or det.findtext("ValorUnitario"))
        desc = _num(det.findtext("Descuento"))
        sub_txt = det.findtext("SubTotal") if det.find("SubTotal") is not None else det.findtext("Total")
        sub = _num(sub_txt)
        neto += sub
        desc_lin += desc
        bruto += cant * vu if cant and vu else sub + desc
        if pais != "BO" and cant and vu and (sub_txt or "").strip() and abs(cant * vu - desc - sub) > _tol():
            lin_mal.append("%d (%s × %s − %s = %s, viene %s)" % (i, _plata(cant), _plata(vu), _plata(desc),
                                                               _plata(cant * vu - desc), _plata(sub)))
        for imp in det.findall("Impuestos/Impuesto"):
            base, val = _num(imp.findtext("BaseImponible")), _num(imp.findtext("Valor"))
            k = _clave_imp(imp)
            acc = por_imp.setdefault(k, [0.0, 0.0, 0])
            acc[0] += base
            acc[1] += val
            acc[2] += 1
            if k[1] is not None and base and abs(base * k[1] / 100.0 - val) > _tol():
                imp_mal.append("%d (%s × %s%% = %s, viene %s)" % (i, _plata(base), _plata(k[1]), _plata(base * k[1] / 100.0),
                                                                 _plata(val)))
    if lin_mal:
        H.append(Hallazgo("AVISO", "SubTotal distinto de Cantidad × ValorUnitario − Descuento en %d línea(s)" % len(lin_mal),
                          "Líneas " + _lista(lin_mal, 4) + ". El ente fiscal valida esta igualdad línea por línea."))
    if imp_mal:
        H.append(Hallazgo("AVISO", "Impuesto de línea distinto de BaseImponible × Porcentaje en %d caso(s)" % len(imp_mal),
                          "Líneas " + _lista(imp_mal, 4) + "."))
    imp_lineas = sum(v[1] for v in por_imp.values())
    # resumen de impuestos de cabecera vs suma de las lineas, por tributo y tarifa
    cab = OrderedDict()
    for imp in raiz.findall("Impuestos/Impuesto"):
        acc = cab.setdefault(_clave_imp(imp), [0.0, 0.0])
        acc[0] += _num(imp.findtext("BaseImponible"))
        acc[1] += _num(imp.findtext("Valor"))
    if cab and pais != "BO":                                # Bolivia: la cabecera la revisa su propia regla
        dif = []
        for k in set(cab) | set(por_imp):
            b1, v1 = cab.get(k, [0.0, 0.0])[:2]
            b2, v2, n = por_imp.get(k, [0.0, 0.0, 1])
            if abs(b1 - b2) > _tol(n) or abs(v1 - v2) > _tol(n):
                dif.append("%s %s%%: cabecera base %s / impuesto %s, líneas base %s / impuesto %s" % (
                    k[0] or "?", _plata(k[1]) if k[1] is not None else "?", _plata(b1), _plata(v1), _plata(b2), _plata(v2)))
        if dif:
            H.append(Hallazgo("ERROR", "El resumen de impuestos no cuadra con las líneas (%d tributo/tarifa)" % len(dif),
                              _lista(dif, 3) + ". La base y el impuesto de cada tributo deben ser la suma de las líneas."))
    # descuentos
    desc_ad = _num(raiz.findtext("ResumenComprobante/DescuentoAdicional") or raiz.findtext("DescuentoAdicional"))
    tdesc_txt = raiz.findtext("ResumenComprobante/TotalDescuentos") or raiz.findtext("ResumenComprobante/TotalDescuento") \
        or raiz.findtext("TotalDescuentos") or raiz.findtext("TotalDescuento")
    if (tdesc_txt or "").strip() and abs(_num(tdesc_txt) - (desc_lin + desc_ad)) > _tol(len(detalles)):
        H.append(Hallazgo("AVISO", "TotalDescuentos %s y los descuentos suman %s" % (_plata(_num(tdesc_txt)), _plata(desc_lin + desc_ad)),
                          "Líneas %s + descuento adicional %s." % (_plata(desc_lin), _plata(desc_ad))))
    # total del comprobante (EC y BO ya tienen su propia conciliacion)
    tot_txt = raiz.findtext("TotalConImpuestos") or raiz.findtext("ResumenComprobante/TotalComprobante")
    total = _num(tot_txt)
    cargos = _num(raiz.findtext("Propina")) + _num(raiz.findtext("ResumenComprobante/TotalOtrosCargos") or
                                                  raiz.findtext("TotalOtrosCargos"))
    rubros = sum(_num(r.findtext("Total") or r.findtext("Valor")) for r in raiz.findall("RubrosTerceros/RubroTercero"))
    cargos += rubros or _num(raiz.findtext("TotalRubrosTerceros"))
    if pais not in ("EC", "", "BO") and (tot_txt or "").strip():
        esperado = neto + imp_lineas + cargos - desc_ad
        dif_total = abs(esperado - total)
        redondeo_co = pais == "CO" and dif_total < 1.0       # nuevo v1.10: en Colombia, menos de 1 peso es redondeo
        if dif_total > _tol(len(detalles)):
            H.append(Hallazgo("AVISO" if redondeo_co else "ERROR", "El total no cuadra: neto %s + impuestos %s + cargos %s − descuento adicional %s = %s, "
                              "y el comprobante dice %s" % (_plata(neto), _plata(imp_lineas), _plata(cargos), _plata(desc_ad),
                                                            _plata(esperado), _plata(total)),
                              "Diferencia %s. Total = venta neta + impuestos + otros cargos.%s" % (
                                  _plata(esperado - total), " Es redondeo (menos de 1 peso en Colombia): no impide el envío."
                                  if redondeo_co else "")))
    # pagos = total
    pagos = raiz.findall("Pagos/Pago") or raiz.findall("FormasPago/FormaPago")
    # cambio 30/11/2026: en Bolivia el <Pago> no trae monto (solo la forma de pago): sin montos no hay nada que sumar
    con_monto = [p for p in pagos if any((p.findtext(t) or "").strip() for t in ("Total", "Valor", "Monto"))]
    if con_monto and total:
        suma = sum(_num(p.findtext("Total") or p.findtext("Valor") or p.findtext("Monto")) for p in pagos)
        dif = round(suma - total, 2)
        if abs(dif) > 5.0:
            H.append(Hallazgo("ERROR", "Los pagos suman %s y el total es %s (diferencia %s)" % (_plata(suma), _plata(total), _plata(dif)),
                              "mySatcom rechaza por encima de la tolerancia ($5.00): «diferencia … excediendo la tolerancia "
                              "máxima permitida». Los pagos deben sumar exactamente el TotalComprobante."))
        elif abs(dif) > 0.011:
            H.append(Hallazgo("AVISO", "Los pagos suman %s y el total es %s (diferencia %s)" % (_plata(suma), _plata(total), _plata(dif)),
                              "Pasa la tolerancia de mySatcom, pero el ente fiscal puede exigir que cuadre exacto."))
    tdesc_decl = _num(tdesc_txt) if (tdesc_txt or "").strip() else None
    filas = [("Líneas", len(detalles), None),
             ("Valor bruto (Cantidad × ValorUnitario)", bruto, None),
             ("Descuentos de línea + adicional", desc_lin + desc_ad, tdesc_decl),
             ("Venta neta (suma de SubTotal)", neto, None)]
    for k in sorted(set(cab) | set(por_imp), key=lambda x: (x[0], x[1] or 0)):
        nombre = "Impuesto %s %s%%" % (k[0] or "?", _plata(k[1]) if k[1] is not None else "?")
        filas.append((nombre + " · base", por_imp.get(k, [0.0])[0], cab[k][0] if k in cab else None))
        filas.append((nombre + " · valor", por_imp.get(k, [0.0, 0.0])[1], cab[k][1] if k in cab else None))
    if cargos:
        filas.append(("Otros cargos (propina, rubros terceros)", cargos, None))
    if pais == "BO":                                        # SIN: el IVA va incluido en el precio
        filas.append(("Total calculado (neto + cargos − desc. adicional; IVA incluido)", neto + cargos - desc_ad,
                      total if (tot_txt or "").strip() else None))
    else:
        filas.append(("Total calculado (neto + impuestos + cargos − desc. adicional)", neto + imp_lineas + cargos - desc_ad,
                      total if (tot_txt or "").strip() else None))
    if pagos:
        filas.append(("Pagos", sum(_num(p.findtext("Total") or p.findtext("Valor") or p.findtext("Monto")) for p in pagos),
                      total if total else None))
    cuadre["filas"] = filas
    return H


# --------------------------------------------------------------------------
# Correccion (sobre el texto, sin reformatear el XML)
# --------------------------------------------------------------------------
FIXES = OrderedDict([
    ("reproceso", "Quitar EstadoComprobante, ClaveAcceso, FechaIN y FechaAutorizacion"),
    ("procesar", "Poner Procesar = true"),
    ("impuestos", "Quitar <Identidad> y rellenar <Impuesto> vacío dentro de Impuestos"),
    ("nc_codigo", "Agregar <Codigo>01</Codigo> al documento sustento de la nota de crédito"),
    ("msi", "Poner MontoTotalSujetoIva = suma de BaseImponible"),
    ("bolivia", "Vaciar Cuf, Cufd y ClaveAcceso y sellar FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais con la hora actual de Bolivia (UTC-4)"),
    ("bo_combo", "Bolivia 1013/1018: plato del combo fuera del detalle (Simphony): pasarlo a Detalle, quitar líneas basura y corregir ValorUnitario"),
    ("bo_descuento", "Bolivia 1013: informar el descuento como DescuentoAdicional y recalcular el IVA de la cabecera"),
    ("bo_descuento_lineas", "Bolivia 1013 (respaldo): repartir el descuento en las líneas y recalcular el IVA"),
    ("nc_sustento", "Nota de crédito: completar el documento sustento con la factura autorizada del lote"),
    ("ec_total", "Ecuador: TotalComprobante = TotalConImpuestos y TotalImpuesto = suma de impuestos"),
    ("ec_falta_detalle", "Ecuador SRI 52: sumar al detalle el cargo que falta (base + IVA) y recalcular los totales"),
    ("mojibake", "Reparar textos dañados por codificación (NÂ° → N°, Ã“ → Ó)"),
    ("cufe", "Vaciar Cufe"),
    ("sn77777", "Cliente S/N: NumeroIdentificacion 77777"),
    ("bo_cajero", "Bolivia: llenar el Campo CAJERO vacío (el nombre que escribas o el de otro documento del mismo folio)"),
    ("cr_cedula_juridica", "Costa Rica: completar la cédula jurídica del receptor a 10 dígitos con la que trae su nombre (X-XXX-XXXXXX)"),
    ("cr_actividad_receptor", "Costa Rica: vaciar la ActividadEconomica del receptor (formato anterior, menos de 6 caracteres)"),
    ("cr_totales", "Costa Rica: TotalGravado, TotalExento y TotalExonerado = suma de sus mercancías y servicios"),
    ("id_espacios", "Quitar espacios y saltos de línea dentro de NumeroIdentificacion del receptor"),
    ("ec_pasaporte", "Ecuador: identificación con letras = pasaporte (TipoIdentificacion 06)"),
    ("ec_fecha_hoy", "Ecuador: poner la fecha de hoy en la emisión (no acepta otra) y quitar ClaveAcceso y campos de reproceso"),
    ("ec_tipo_id","Ecuador: poner el TipoIdentificacion que corresponde al largo (13 dígitos = RUC 04, 10 = cédula 05)"),
])
cargar_mensajes()                                        # nuevo v1.13: catalogo de rechazos de reglas_pais.json


def _quitar_tag(texto, tag):
    t = re.escape(tag)
    for forma in (r"<%s(?:\s[^>]*)?/>" % t, r"<%s(?:\s[^>]*)?>[^<]*</%s\s*>" % (t, t)):
        texto = re.sub(r"(?m)^[ \t]*%s[ \t]*\r?\n" % forma, "", texto)
        texto = re.sub(forma, "", texto)
    return texto


def _vaciar(texto, tag):
    return re.sub(r"<%s>[^<]*</%s>" % (tag, tag), "<%s />" % tag, texto)


def hora_bolivia():
    return datetime.now(timezone.utc) - timedelta(hours=4)          # Bolivia, UTC-4, sin horario de verano


CAMPOS_SELLO_BO = ("FechaEmision", "FechaEmisionPais", "FechaEmisionFormatoPais")


def sellar_texto(texto, ahora=None):
    """Bolivia: FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais con la hora actual, cada una en el formato que
    traia (dd/MM/yyyy HH:mm:ss o yyyy-MM-ddTHH:mm:ss.fff). Cambio 30/11/2026: antes solo FechaEmision, pero mySatcom manda
    al SIN la fecha de FechaEmisionPais y el comprobante se iba con la hora vieja (1002/1003/1009).
    FechaEmisionPais y FormatoPais solo se tocan si traen una fecha real: vacias o en 0001-01-01 quedan como estan."""
    ahora = ahora or hora_bolivia()

    def nueva(m):
        campo, vieja = m.group(1), m.group(2).strip()
        if campo != "FechaEmision" and (not re.match(r"\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}/\d{4}", vieja)
                                        or re.match(r"0001-|\d{1,2}/\d{1,2}/0001", vieja)):
            return m.group(0)                   # vacia, sin fecha o fija en 0001: no se toca
        if re.match(r"\d{4}-\d\d-\d\d", vieja):
            v = ahora.strftime("%Y-%m-%dT%H:%M:%S") + (ahora.strftime(".%f")[:4] if "." in vieja else "")
        else:
            v = ahora.strftime("%d/%m/%Y %H:%M:%S")
        return "<%s>%s</%s>" % (campo, v, campo)
    for campo in CAMPOS_SELLO_BO:
        texto = re.sub(r"<(%s)>([^<]*)</%s>" % (campo, campo), nueva, texto, count=1)
    return texto


def hora_pais(pais="EC"):
    """11/12: hora actual del país (UTC_PAIS, sin horario de verano)."""
    return datetime.now(timezone.utc) + timedelta(hours=UTC_PAIS.get(pais, 0))


def fecha_hoy_texto(texto, hoy=None):
    """11/12 (Ecuador): FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais con la fecha de hoy del país, cada una en
    el formato que traía (dd/MM/yyyy o yyyy-MM-dd, con o sin hora; la hora que traía se conserva). Las vacías o en 0001 no
    se tocan. Además quita EstadoComprobante, ClaveAcceso, FechaIN y FechaAutorizacion (la clave lleva la fecha)."""
    hoy = hoy or hora_pais("EC")

    def nueva(m):
        campo, vieja = m.group(1), m.group(2)
        v = vieja.strip()
        if re.match(r"0001-|\d{1,2}/\d{1,2}/0001", v):
            return m.group(0)
        if re.match(r"\d{4}-\d\d-\d\d", v):
            return "<%s>%s%s</%s>" % (campo, hoy.strftime("%Y-%m-%d"), v[10:], campo)
        if re.match(r"\d{1,2}/\d{1,2}/\d{4}", v):
            return "<%s>%s%s</%s>" % (campo, hoy.strftime("%d/%m/%Y"), re.sub(r"^\d{1,2}/\d{1,2}/\d{4}", "", v), campo)
        return m.group(0)
    for campo in CAMPOS_SELLO_BO:
        texto = re.sub(r"<(%s)>([^<]*)</%s>" % (campo, campo), nueva, texto, count=1)
    for t in CAMPOS_REPROCESO:
        texto = _quitar_tag(texto, t)
    return texto


def sellar_archivo(ruta, ahora=None):
    """Re-sella FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais en el archivo (Bolivia). Devuelve la hora puesta."""
    texto, enc = leer_texto(ruta)
    ahora = ahora or hora_bolivia()
    with open(ruta, "w", encoding="utf-8" if enc != "utf-16" else "utf-16", newline="") as f:
        f.write(sellar_texto(texto, ahora))
    return ahora


def es_bolivia(ruta):
    try:
        return re.search(r"<Pais>\s*Bolivia\s*</Pais>", leer_texto(ruta)[0], re.I) is not None
    except OSError:
        return False


def _fmt(v, como):
    """Escribe v con los mismos decimales que traia el valor original (116 / 116.00 / 13.000000)."""
    m = re.search(r"\.(\d+)$", como.strip())
    return ("%." + str(len(m.group(1))) + "f") % v if m else ("%d" % round(v) if abs(v - round(v)) < 1e-9 else "%.2f" % v)


def _poner(bloque, tag, valor):
    """Cambia <tag>x</tag> (o <tag />) por el valor nuevo, conservando el formato numerico."""
    m = re.search(r"<%s>([^<]*)</%s>" % (tag, tag), bloque)
    if m:
        return bloque[:m.start()] + "<%s>%s</%s>" % (tag, _fmt(valor, m.group(1)), tag) + bloque[m.end():]
    return re.sub(r"<%s\s*/>" % tag, "<%s>%.2f</%s>" % (tag, valor, tag), bloque, count=1)


# ---- Bolivia: plato principal del combo fuera del detalle (Simphony BK) --------------------------
# Simphony manda el plato principal como Campo de InformacionAdicional "<item>" = "cant | monto" en vez de
# Detalle; a veces deja ademas una linea basura (SubTotal != BaseImponible, y esa base es el SubTotal de otra
# linea) y en cantidades > 1 pone el total de la linea como ValorUnitario (1018 SUBTOTAL ERRONEO).
CATALOGO_BO = {}            # descripcion -> codigo, aprendido de las tramas que se van diagnosticando
SIN_CODIGO = "SINCOD"       # si el plato no aparece en ninguna trama: codigo visible para reemplazar a mano
_RUTA_CATALOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalogo_bolivia.json")


def _cargar_catalogo():
    try:
        with open(_RUTA_CATALOGO, encoding="utf-8") as fh:
            CATALOGO_BO.update(json.load(fh))
    except Exception:
        pass


def _guardar_catalogo():
    try:
        with open(_RUTA_CATALOGO, "w", encoding="utf-8") as fh:
            json.dump(CATALOGO_BO, fh, ensure_ascii=False, indent=1, sort_keys=True)
    except Exception:
        pass
_RX_ITEM = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*\|\s*(\d+(?:\.\d+)?)\s*$")


def _aprender_catalogo(texto):
    if not CATALOGO_BO:
        _cargar_catalogo()
    antes = len(CATALOGO_BO)
    for d in re.findall(r"<Producto>.*?</Producto>", texto, re.S):
        c, n = re.search(r"<Codigo>([^<]*)<", d), re.search(r"<Descripcion>([^<]*)<", d)
        if c and n and c.group(1).strip() and c.group(1).strip() != SIN_CODIGO:
            CATALOGO_BO.setdefault(n.group(1).strip().lower(), c.group(1).strip())
    if len(CATALOGO_BO) != antes:
        _guardar_catalogo()


def _tag(texto, t):
    m = re.search(r"<%s>([^<]*)<" % t, texto)
    return _num(m.group(1)) if m else 0.0


FACTURAS = []   # facturas autorizadas del lote: sirven de documento sustento a las notas de credito
CAJEROS = {}    # n31: (RUC, folio) -> CAJERO de otro documento del lote (para el bo_cajero)
CAJERO_BO = ""  # n31: el nombre que el usuario escribió para bo_cajero (vacío = solo el del lote)


def _llave_folio(campos, ruc=""):
    """(RUC, folio) de una trama por sus Campos de InformacionAdicional (FOLIO, BILL NO o CHECKNUMBER)."""
    folio = campos.get("FOLIO") or campos.get("BILL NO") or campos.get("CHECKNUMBER") or ""
    return (str(ruc or "").strip(), folio.strip()) if folio.strip() else None


def _campos_ia(texto):
    """{DESCRIPCION: valor} de InformacionAdicional (cabecera) y el RucEmisor, leídos del texto."""
    fuera = re.sub(r"<(Detalles|DocumentosAsociados|Cliente)>.*?</\1>", "", texto, flags=re.S)
    ia = re.search(r"<InformacionAdicional>(.*?)</InformacionAdicional>", fuera, re.S)
    campos = {}
    for c in re.finditer(r"<Campo\b[^>]*>(.*?)</Campo>", ia.group(1) if ia else "", re.S):
        dsc = re.search(r"<Descripcion>([^<]*)</Descripcion>", c.group(1))
        val = re.search(r"<Valor>([^<]*)</Valor>", c.group(1))
        if dsc:
            campos.setdefault(html.unescape(dsc.group(1)).strip().upper(), html.unescape(val.group(1)).strip() if val else "")
    ruc = re.search(r"<RucEmisor>([^<]*)</RucEmisor>", fuera)
    return campos, (ruc.group(1).strip() if ruc else "")


def _cajero_para(texto):
    """El cajero para bo_cajero: el que escribió el usuario o el de otro documento del mismo folio en el lote."""
    if CAJERO_BO.strip():
        return CAJERO_BO.strip()
    campos, ruc = _campos_ia(texto)
    return CAJEROS.get(_llave_folio(campos, ruc), "")


def _bo_cajero(texto):
    """Pone <Valor> al Campo CAJERO vacío de InformacionAdicional. Sin nombre (ni escrito ni del lote) no toca nada."""
    valor = _cajero_para(texto)
    if not valor:
        return texto
    pat = re.compile(r"(<Campo\b[^>]*>\s*<Descripcion>\s*CAJERO\s*</Descripcion>)(\s*)(?:<Valor\s*/>|<Valor>\s*</Valor>)?(\s*</Campo>)",
                     re.I)
    return pat.sub(lambda m: "%s%s<Valor>%s</Valor>%s" % (m.group(1), m.group(2), html.escape(valor, quote=False),
                                                         m.group(3)), texto, count=1)


def _ficha_factura(texto, archivo=""):
    def g(tag):
        m = re.search(r"<%s>([^<]*)</%s>" % (tag, tag), texto)
        return m.group(1).strip() if m else ""
    fuera = re.sub(r"<(DocumentosAsociados|Detalles|InformacionAdicional|Cliente)>.*?</\1>", "", texto, flags=re.S)
    def gf(tag):
        m = re.search(r"<%s>([^<]*)</%s>" % (tag, tag), fuera)
        return m.group(1).strip() if m else ""
    cli = re.search(r"<Cliente\b.*?</Cliente>", texto, re.S)
    ced = re.search(r"<NumeroIdentificacion>([^<]*)<", cli.group(0)) if cli else None
    fecha = gf("FechaEmisionPais") if re.search(r"\d:\d", gf("FechaEmisionPais")) else gf("FechaEmision")
    if fecha and not re.search(r"\d:\d", fecha):
        fecha += " 00:00:00"
    return dict(codigo=gf("Codigo"), estado=gf("EstadoComprobante"), ruc=gf("RucEmisor"), cliente=ced.group(1).strip() if ced else "",
                total=_num(gf("TotalConImpuestos")), numero="%s-%s-%s" % (gf("Establecimiento"), gf("Punto"), gf("NumeroDocumento").zfill(9)),
                fecha=fecha, id_req=gf("IdRequerimiento"), archivo=archivo)


def _buscar_factura(texto_nc):
    """Factura autorizada del lote que corresponde a la NC: mismo RUC emisor, mismo cliente y mismo total."""
    nc = _ficha_factura(texto_nc)
    cands = [f for f in FACTURAS if f["ruc"] == nc["ruc"] and f["cliente"] == nc["cliente"] and abs(f["total"] - nc["total"]) < 0.011]
    return cands[0] if len(cands) == 1 else None


def aprender_de(archivos):
    """Antes de diagnosticar, aprende del lote completo: el catalogo de codigos Bolivia (el plato que falta en una
    trama suele venir como linea normal en otra) y las facturas autorizadas (sustento de las notas de credito)."""
    del FACTURAS[:]
    CAJEROS.clear()
    for a in archivos:
        try:
            texto = leer_texto(a)[0]
            _aprender_catalogo(texto)
            campos, ruc = _campos_ia(texto)              # n31: el CAJERO de cada folio (para el que llegó vacío)
            llave = _llave_folio(campos, ruc)
            if llave and campos.get("CAJERO"):
                CAJEROS.setdefault(llave, campos["CAJERO"])
            f = _ficha_factura(texto, a)
            if f["codigo"] in ("01", "1") and f["estado"].lower().startswith("autoriz") and f["total"] > 0:
                FACTURAS.append(f)
        except Exception:
            pass


PLANTILLA_BK = ('<Detalle id="1"><InformacionAdicional><Campo id="1"><Descripcion>CodigoProductoSin</Descripcion><Valor /></Campo>'
                '<Campo id="2"><Descripcion>ActividadEconomicaSin</Descripcion><Valor /></Campo><Campo id="3"><Descripcion>'
                'UnidadMedidaSin</Descripcion><Valor /></Campo><Campo id="4"><Descripcion>UnidadMedida</Descripcion><Valor />'
                '</Campo></InformacionAdicional><Cantidad>1</Cantidad><NaturalezaDescuento /><SubTotal>0</SubTotal><Total>0</Total>'
                '<Exonerar>false</Exonerar><Producto><TipoProducto /><Codigo>0</Codigo><CodigoAuxiliar>58|63310|561110</CodigoAuxiliar>'
                '<CodigoExterno>63310</CodigoExterno><Descripcion>x</Descripcion><UnidadMedida>58</UnidadMedida><ValorUnitario>0'
                '</ValorUnitario><Actividad>561110</Actividad></Producto><Impuestos><Impuesto><CodigoImpuesto /><Impuesto>IVA 13%'
                '</Impuesto><CodigoPorcentaje /><Porcentaje>13.000000</Porcentaje><BaseImponible>0</BaseImponible><Valor>0</Valor>'
                '<Exonerado>false</Exonerado></Impuesto></Impuestos></Detalle>')


def _bo_lineas(texto):
    m_det = re.search(r"<Detalles>.*?</Detalles>", texto, re.S)
    dets = re.findall(r"<Detalle\b[^>]*>.*?</Detalle>", m_det.group(0), re.S) if m_det else []
    return m_det, dets, [dict(q=_tag(d, "Cantidad"), vu=_tag(d, "ValorUnitario"), st=_tag(d, "SubTotal"),
                              b=_tag(d, "BaseImponible")) for d in dets]


def _bo_plan(texto):
    """Analiza el detalle Bolivia (combos de Simphony). Devuelve None si no hay nada que hacer, o un dict con:
    espurias (lineas basura), base (lineas cuyo SubTotal se repara con su BaseImponible: Simphony le RESTO el
    plato del combo y quedo negativo), vu (indice -> ValorUnitario correcto, 1018), item (desc, cant, monto del
    plato que viajo en InformacionAdicional), sin_detalle y gap_final (0 = cuadra)."""
    if not re.search(r"<Requerimiento\b", texto):
        return None
    _, _, lineas = _bo_lineas(texto)
    m_tot = re.search(r"<TotalComprobante>([^<]*)<", texto) or re.search(r"<TotalConImpuestos>([^<]*)<", texto)
    if not m_tot:
        return None
    total = _num(m_tot.group(1))
    desc_ad = _tag(texto, "DescuentoAdicional")
    fuera = re.sub(r"<Detalles>.*?</Detalles>", "", texto, flags=re.S)
    items = []
    for c in re.findall(r"<Campo\b[^>]*>(.*?)</Campo>", fuera, re.S):
        dsc, val = re.search(r"<Descripcion>([^<]*)<", c), re.search(r"<Valor>([^<]*)<", c)
        if dsc and val and _RX_ITEM.match(val.group(1)):
            q, mto = _RX_ITEM.match(val.group(1)).groups()
            items.append((dsc.group(1).strip(), float(q), float(mto)))
    espurias = [i for i, l in enumerate(lineas) if abs(l["b"] - l["st"]) > 0.011
                and any(abs(l["b"] - o["st"]) < 0.011 for j, o in enumerate(lineas) if j != i)]
    vu = {i: round(l["st"] / l["q"], 4) for i, l in enumerate(lineas)
          if i not in espurias and l["q"] > 1 and abs(l["vu"] - l["st"]) < 0.011 and abs(l["q"] * l["vu"] - l["st"]) > 0.011}
    reparables = [i for i, l in enumerate(lineas) if i not in espurias and l["b"] > 0.009 and abs(l["b"] - l["st"]) > 0.011]

    def armar(base):
        suma = sum((l["b"] if i in base else l["st"]) for i, l in enumerate(lineas) if i not in espurias)
        gap = round(total + desc_ad - suma, 2)
        item = None
        if len(items) == 1 and gap > 0.009:
            dsc, q, mto = items[0]
            if mto < 0.009 or abs(mto - gap) < 0.011:      # monto 0.00 -> el precio sale de lo que falta
                item = (dsc, q, round(gap, 2))
        return item, round(gap - (item[2] if item else 0), 2)

    base = []
    item, gap_final = armar(base)
    if abs(gap_final) > 0.011 and reparables:
        item2, gap2 = armar(reparables)
        if abs(gap2) < 0.011:
            base, item, gap_final = reparables, item2, gap2
    base_vu = {i: round(lineas[i]["b"] / (lineas[i]["q"] or 1), 4) for i in base}
    vu = {i: v for i, v in vu.items() if i not in base}
    if not (espurias or vu or item or base):
        return None
    return dict(espurias=espurias, vu=vu, base=base_vu, item=item, gap_final=gap_final, lineas=lineas, total=total,
                sin_detalle=not lineas)


def _bo_combo(texto):
    """Aplica _bo_plan: quita lineas basura, repara SubTotal negativos con su BaseImponible, corrige ValorUnitario
    (1018) y agrega el plato que viajo en InformacionAdicional como Detalle (clon de una linea valida o plantilla BK
    si la trama no trae Detalles), renumerando los id. Solo toca la trama si al final cuadra exacto."""
    plan = _bo_plan(texto)
    if not plan or abs(plan["gap_final"]) > 0.011:
        return texto
    _aprender_catalogo(texto)
    m_det, dets, lineas = _bo_lineas(texto)
    m_pct = re.search(r"<Porcentaje>([^<]*)<", texto)
    pct = _num(m_pct.group(1)) if m_pct else 13.0
    nuevos = []
    for i, d in enumerate(dets):
        if i in plan["espurias"]:
            continue
        if i in plan["base"]:
            for t in ("SubTotal", "Total"):
                d = _poner(d, t, lineas[i]["b"])
            d = _poner(d, "ValorUnitario", plan["base"][i])
        if i in plan["vu"]:
            d = _poner(d, "ValorUnitario", plan["vu"][i])
        nuevos.append(d)
    if plan["item"]:
        dsc, q, mto = plan["item"]
        b = nuevos[0] if nuevos else PLANTILLA_BK
        cod = CATALOGO_BO.get(dsc.lower(), SIN_CODIGO)
        b = re.sub(r"(<Producto>.*?<Codigo>)[^<]*(</Codigo>)", lambda x: x.group(1) + cod + x.group(2), b, count=1, flags=re.S)
        b = re.sub(r"(<Producto>.*?<Descripcion>)[^<]*(</Descripcion>)", lambda x: x.group(1) + _x(dsc) + x.group(2), b, count=1, flags=re.S)
        b = re.sub(r"<Cantidad>[^<]*</Cantidad>", "<Cantidad>%g</Cantidad>" % q, b, count=1)
        b = re.sub(r"<Descuento>[^<]*</Descuento>", "<Descuento>0.00</Descuento>", b, count=1)
        b = _poner(b, "ValorUnitario", round(mto / q, 4))
        for t in ("SubTotal", "Total", "BaseImponible"):
            b = _poner(b, t, mto)
        b = _poner(b, "Valor", round(mto * pct / 100, 2))
        nuevos.append(b)
    nuevos = [re.sub(r'^<Detalle\b[^>]*>', '<Detalle id="%d">' % n, d, count=1) for n, d in enumerate(nuevos, 1)]
    if dets:
        bloque = m_det.group(0)
        sep = re.search(r"</Detalle>(\s*)<Detalle", bloque)
        sep = sep.group(1) if sep else ""
        ini = bloque[:bloque.index(dets[0])]
        fin = bloque[bloque.rindex(dets[-1]) + len(dets[-1]):]
        texto = texto[:m_det.start()] + ini + sep.join(nuevos) + fin + texto[m_det.end():]
    else:                                                   # la trama no traia <Detalles>: se crea
        bloque = "<Detalles>" + "".join(nuevos) + "</Detalles>"
        if re.search(r"<Detalles\s*/>", texto):
            texto = re.sub(r"<Detalles\s*/>", lambda x: bloque, texto, count=1)
        elif re.search(r"<Detalles>\s*</Detalles>", texto):
            texto = re.sub(r"<Detalles>\s*</Detalles>", lambda x: bloque, texto, count=1)
        elif "<DetalleExportacion" in texto:
            texto = texto.replace("<DetalleExportacion", bloque + "<DetalleExportacion", 1)
        else:
            texto = texto.replace("</Requerimiento>", bloque + "</Requerimiento>", 1)
    n_lin = len(nuevos)
    concepto = ("%s:%s" % (re.search(r"<Producto>.*?<Descripcion>([^<]*)<", nuevos[0], re.S).group(1), "%.2f" % plan["total"])
                if n_lin == 1 else "Varios detalles:%.2f" % plan["total"])
    return re.sub(r"<ConceptoEmision>[^<]*</ConceptoEmision>", lambda x: "<ConceptoEmision>%s</ConceptoEmision>" % concepto, texto, count=1)


_RX_MOJI = re.compile(r"[ÃÂ][\u0080-¿ŒœŠšŸŽžƒˆ˜–—‘-„†-•…‰‹›€™]")


def _desmojibake(s):
    """'NÂ° ... RECLAMACIÃ“N' (UTF-8 leido como Windows-1252) -> 'N° ... RECLAMACIÓN'."""
    def uno(m):
        for cod in ("cp1252", "latin-1"):
            try:
                return m.group(0).encode(cod).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
        return m.group(0)
    return re.sub(r">([^<]*)<", lambda m: ">" + (re.sub(r"[^<]+", uno, m.group(1)) if _RX_MOJI.search(m.group(1)) else m.group(1)) + "<", s)


def _bo_descuento(texto, en_lineas=False):
    """Bolivia 1013: cuadra suma de lineas - descuento = total.
    Por defecto el descuento va como DescuentoAdicional (Resumen y raiz) y TotalDescuentos; con en_lineas=True
    se reparte proporcionalmente en <Descuento> de cada Detalle (el residuo de centavos va a la linea mayor)."""
    m_det = re.search(r"<Detalles>.*?</Detalles>", texto, re.S)
    if not m_det:
        return texto
    dets = list(re.finditer(r"<Detalle\b[^>]*>.*?</Detalle>", m_det.group(0), re.S))
    subs = [_num((re.search(r"<SubTotal>([^<]*)<", d.group(0)) or re.search(r"<Total>([^<]*)<", d.group(0))).group(1)) for d in dets]
    total = _num((re.search(r"<TotalComprobante>([^<]*)<", texto) or re.search(r"<TotalConImpuestos>([^<]*)<", texto)).group(1))
    desc = round(sum(subs) - total, 2)
    if desc <= 0:
        return texto
    m_pct = re.search(r"<Porcentaje>([^<]*)<", texto)
    pct = _num(m_pct.group(1)) if m_pct else 13.0                  # IVA Bolivia 13%
    if en_lineas:
        partes = [round(desc * s / sum(subs), 2) for s in subs]
        partes[subs.index(max(subs))] += round(desc - sum(partes), 2)
        nuevo_det, ult = [], 0
        bloque_det = m_det.group(0)
        for d, s, dl in zip(dets, subs, partes):
            b = d.group(0)
            neto = round(s - dl, 2)
            if re.search(r"<Descuento>[^<]*</Descuento>|<Descuento\s*/>", b):
                b = re.sub(r"<Descuento>[^<]*</Descuento>|<Descuento\s*/>", "<Descuento>%.2f</Descuento>" % dl, b, count=1)
            else:
                b = re.sub(r"(</Cantidad>)", r"\1<Descuento>%.2f</Descuento>" % dl, b, count=1)
            b = _poner(b, "SubTotal", neto)
            b = _poner(b, "Total", neto)
            b = _poner(b, "BaseImponible", neto)
            b = _poner(b, "Valor", round(neto * pct / 100, 2))
            nuevo_det.append(bloque_det[ult:d.start()] + b)
            ult = d.end()
        texto = texto[:m_det.start()] + "".join(nuevo_det) + bloque_det[ult:] + texto[m_det.end():]
    else:
        for patron in (r"(<ResumenComprobante>.*?)(</ResumenComprobante>)",):
            m = re.search(patron, texto, re.S)
            if m:
                res = m.group(1)
                if re.search(r"<DescuentoAdicional>|<DescuentoAdicional\s*/>", res):
                    res = re.sub(r"<DescuentoAdicional>[^<]*</DescuentoAdicional>|<DescuentoAdicional\s*/>", "<DescuentoAdicional>%.2f</DescuentoAdicional>" % desc, res)
                else:
                    res += "<DescuentoAdicional>%.2f</DescuentoAdicional>" % desc
                if re.search(r"<TotalDescuentos>|<TotalDescuentos\s*/>", res):
                    res = re.sub(r"<TotalDescuentos>[^<]*</TotalDescuentos>|<TotalDescuentos\s*/>", "<TotalDescuentos>%.2f</TotalDescuentos>" % desc, res)
                else:
                    res = re.sub(r"(</TipoCambio>)", r"\1<TotalDescuentos>%.2f</TotalDescuentos>" % desc, res, count=1)
                texto = texto[:m.start()] + res + m.group(2) + texto[m.end():]
        # DescuentoAdicional de la raiz (fuera de ResumenComprobante y de Detalles)
        fuera = re.sub(r"<ResumenComprobante>.*?</ResumenComprobante>|<Detalles>.*?</Detalles>", lambda x: "\0" * len(x.group(0)), texto, flags=re.S)
        m = re.search(r"<DescuentoAdicional>[^<]*</DescuentoAdicional>|<DescuentoAdicional\s*/>", fuera)
        nuevo = "<DescuentoAdicional>%.2f</DescuentoAdicional>" % desc
        if m:
            texto = texto[:m.start()] + nuevo + texto[m.end():]
        else:
            texto = re.sub(r"(</InformacionCUFE>|<InformacionCUFE\s*/>)", r"\1" + nuevo, texto, count=1) if re.search(r"</InformacionCUFE>|<InformacionCUFE\s*/>", texto) \
                else re.sub(r"(<Pais>)", nuevo + r"\1", texto, count=1)
    # IVA de la cabecera sobre el total que se cobro
    m_imp = None
    for x in re.finditer(r"<Impuestos>.*?</Impuestos>", texto, re.S):
        if not m_det or x.start() < m_det.start() or x.start() > re.search(r"</Detalles>", texto).end():
            m_imp = x
            break
    if m_imp:
        b = _poner(m_imp.group(0), "BaseImponible", total)
        b = _poner(b, "Valor", round(total * pct / 100, 2))
        texto = texto[:m_imp.start()] + b + texto[m_imp.end():]
    return texto


def corregir_texto(texto, fixes):
    """Aplica las correcciones pedidas. Devuelve (texto_nuevo, [descripciones aplicadas])."""
    hechas = []
    if "ec_falta_detalle" in fixes:                      # v1.17: con un cargo faltante, ec_total bajaría el total
        fixes = ["ec_falta_detalle"] + [f for f in fixes if f not in ("ec_falta_detalle", "ec_total")]
    for fix in fixes:
        antes = texto
        if fix == "reproceso":
            for t in CAMPOS_REPROCESO:
                texto = _quitar_tag(texto, t)
        elif fix == "procesar":
            texto = re.sub(r"<Procesar>\s*false\s*</Procesar>", "<Procesar>true</Procesar>", texto, flags=re.I)
        elif fix == "impuestos":
            def arreglar(m):
                bloque = m.group(0)
                bloque = re.sub(r"(?m)^[ \t]*<Identidad>[^<]*</Identidad>[ \t]*\r?\n", "", bloque)
                bloque = re.sub(r"<Identidad>[^<]*</Identidad>", "", bloque)
                pct = re.search(r"<Porcentaje>\s*([\d.]+)", bloque)
                desc = "IVA %s%%" % (("%g" % float(pct.group(1))) if pct else "0")
                bloque = re.sub(r"<Impuesto\s*/>|<Impuesto>\s*</Impuesto>", "<Impuesto>%s</Impuesto>" % desc, bloque)
                return bloque
            texto = re.sub(r"<Impuesto>(?:(?!</Impuesto>\s*\n?\s*</Impuestos>).)*?</Impuesto>", arreglar, texto, flags=re.S)
        elif fix == "nc_codigo":
            def agregar(m):
                bloque = m.group(0)
                if re.search(r"<Codigo>\s*\S", bloque):
                    return bloque
                bloque = re.sub(r"<Codigo\s*/>|<Codigo>\s*</Codigo>", "", bloque)
                sangria = re.search(r"\n([ \t]*)<NumeroDocumento>", bloque)
                s = sangria.group(1) if sangria else "      "
                return re.sub(r"(\r?\n)([ \t]*)<NumeroDocumento>", lambda x: "%s%s<Codigo>01</Codigo>%s%s<NumeroDocumento>" % (x.group(1), s, x.group(1), x.group(2)), bloque, count=1)
            texto = re.sub(r"<Documento\b[^>]*>.*?</Documento>", agregar, texto, flags=re.S)
        elif fix == "msi":
            det = re.search(r"<Detalles>.*?</Detalles>", texto, re.S)
            bases = [float(x) for x in re.findall(r"<BaseImponible>\s*([\d.]+)", det.group(0) if det else texto)]
            texto = re.sub(r"<MontoTotalSujetoIva[^>]*/>|<MontoTotalSujetoIva>\s*</MontoTotalSujetoIva>",
                           "<MontoTotalSujetoIva>%.2f</MontoTotalSujetoIva>" % sum(bases), texto)
        elif fix == "bolivia":
            for t in ("Cuf", "Cufd", "ClaveAcceso"):
                texto = _vaciar(texto, t)
            texto = sellar_texto(texto)
        elif fix == "bo_combo":
            texto = _bo_combo(texto)
        elif fix in ("bo_descuento", "bo_descuento_lineas"):
            texto = _bo_descuento(texto, en_lineas=fix == "bo_descuento_lineas")
        elif fix == "nc_sustento":
            fac = _buscar_factura(texto)
            m_doc = re.search(r"(<Documento\b[^>]*>)(\s*)(.*?)(</Documento>)", texto, re.S)
            if fac and m_doc:
                cuerpo = re.sub(r"[ \t]*<(Codigo|NumeroDocumento|FechaEmision)\s*/>\s*|[ \t]*<(Codigo|NumeroDocumento|FechaEmision)>\s*</\2>\s*", "", m_doc.group(3))
                sang = re.search(r"\n([ \t]*)$", m_doc.group(2))
                sang = sang.group(1) if sang else ""
                nl = m_doc.group(2) or ""
                nuevos = "<Codigo>01</Codigo>%s%s<NumeroDocumento>%s</NumeroDocumento>%s%s<FechaEmision>%s</FechaEmision>%s%s" % (
                    nl and "\n", sang, fac["numero"], nl and "\n", sang, fac["fecha"], nl and "\n", sang)
                texto = texto[:m_doc.start()] + m_doc.group(1) + m_doc.group(2) + nuevos + cuerpo + m_doc.group(4) + texto[m_doc.end():]
                if fac["id_req"]:
                    texto = re.sub(r"<IdReqAsociado>[^<]*</IdReqAsociado>", "<IdReqAsociado>%s</IdReqAsociado>" % fac["id_req"], texto, count=1)
        elif fix == "ec_total":
            m_tci = re.search(r"<TotalConImpuestos>([^<]*)<", texto)
            if m_tci and _num(m_tci.group(1)) > 0:
                tci = _num(m_tci.group(1))
                m_res = re.search(r"<ResumenComprobante>.*?</ResumenComprobante>", texto, re.S)
                if m_res:
                    res = m_res.group(0)
                    res = re.sub(r"<TotalComprobante>[^<]*</TotalComprobante>", "<TotalComprobante>%.2f</TotalComprobante>" % tci, res, count=1)
                    fuera = texto[:m_res.start()] + texto[m_res.end():]
                    cab = re.search(r"<Impuestos>.*?</Impuestos>", re.sub(r"<Detalles>.*?</Detalles>", "", fuera, flags=re.S), re.S)
                    vals = [_num(v) for v in re.findall(r"<Valor>([^<]*)</Valor>", cab.group(0))] if cab else []
                    if vals:
                        res = re.sub(r"<TotalImpuesto>[^<]*</TotalImpuesto>", "<TotalImpuesto>%.2f</TotalImpuesto>" % sum(vals), res, count=1)
                    texto = texto[:m_res.start()] + res + texto[m_res.end():]
                texto = re.sub(r"(<ConceptoEmision>[^<]*?:\$?)0(?:\.0+)?(</ConceptoEmision>)", lambda x: x.group(1) + "%.2f" % tci + x.group(2), texto, count=1)
        elif fix == "ec_falta_detalle":                    # nuevo v1.17: un solo detalle, una sola tasa
            import xml.etree.ElementTree as ET
            try:
                raiz = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", texto.lstrip("\ufeff")))
                falta = falta_detalle_ec(raiz)
            except ET.ParseError:
                falta = None
            if falta and falta["un_detalle"]:
                nb = round(falta["base_det"] + falta["base"], 2)
                niva = round(_num(raiz.findtext("ResumenComprobante/TotalImpuesto")), 2)
                ntci = round(nb + niva + _num(raiz.findtext("Propina")), 2)
                m_det = re.search(r"<Detalles>.*?</Detalles>", texto, re.S)
                det = m_det.group(0)
                for tag in ("SubTotal", "Total", "ValorUnitario", "BaseImponible"):
                    det = re.sub(r"<%s>[^<]*</%s>" % (tag, tag), "<%s>%.2f</%s>" % (tag, nb, tag), det)
                det = re.sub(r"(<Impuesto>(?:(?!</Impuesto>).)*?)<Valor>[^<]*</Valor>", lambda x: x.group(1) + "<Valor>%.2f</Valor>" % niva, det, count=1, flags=re.S)
                texto = texto[:m_det.start()] + det + texto[m_det.end():]
                fuera = re.sub(r"<Detalles>.*?</Detalles>", "", texto, flags=re.S)
                m_cab = re.search(r"<Impuestos>.*?</Impuestos>", fuera, re.S)
                if m_cab:
                    cab = m_cab.group(0)
                    cab2 = re.sub(r"<BaseImponible>[^<]*</BaseImponible>", "<BaseImponible>%.2f</BaseImponible>" % nb, cab, count=1)
                    cab2 = re.sub(r"<Valor>[^<]*</Valor>", "<Valor>%.2f</Valor>" % niva, cab2, count=1)
                    d0, d1 = texto.find("<Detalles>"), texto.find("</Detalles>")
                    i = texto.find(cab)
                    while i != -1 and d0 <= i <= d1:
                        i = texto.find(cab, i + 1)
                    if i != -1:
                        texto = texto[:i] + cab2 + texto[i + len(cab):]
                texto = re.sub(r"<TotalSinImpuestos>[^<]*</TotalSinImpuestos>", "<TotalSinImpuestos>%.2f</TotalSinImpuestos>" % nb, texto, count=1)
                texto = re.sub(r"<TotalConImpuestos>[^<]*</TotalConImpuestos>", "<TotalConImpuestos>%.2f</TotalConImpuestos>" % ntci, texto, count=1)
        elif fix == "cr_cedula_juridica":                    # nuevo v1.18
            import xml.etree.ElementTree as ET
            try:
                cand = cr_cedula_candidata(ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", texto.lstrip("\ufeff"))))
            except ET.ParseError:
                cand = ""
            if cand:
                texto = re.sub(r"(<Cliente\b[^>]*>.*?<NumeroIdentificacion>)\s*\d{9}\s*(</NumeroIdentificacion>)",
                               lambda x: x.group(1) + cand + x.group(2), texto, count=1, flags=re.S)
        elif fix == "cr_actividad_receptor":                 # nuevo v1.18
            def _vaciar_act(m):
                v = re.search(r"<ActividadEconomica>([^<]*)</ActividadEconomica>", m.group(0))
                if v and 0 < len(v.group(1).strip()) < 6:
                    return m.group(0).replace(v.group(0), "<ActividadEconomica />")
                return m.group(0)
            texto = re.sub(r"<Cliente\b[^>]*>.*?</Cliente>", _vaciar_act, texto, count=1, flags=re.S)
        elif fix == "cr_totales":                            # nuevo v1.18
            import xml.etree.ElementTree as ET
            try:
                mal = cr_totales_mal(ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", texto.lstrip("\ufeff"))))
            except ET.ParseError:
                mal = []
            for tag, _v, debe in mal:
                texto = re.sub(r"<%s>[^<]*</%s>" % (tag, tag), "<%s>%.2f</%s>" % (tag, debe, tag), texto, count=1)
        elif fix == "id_espacios":                           # nuevo v1.19 (ticket 58973: un espacio en la identificación)
            def _sin_esp(m):
                return re.sub(r"\s+", "", m.group(0))
            texto = re.sub(r"(?<=<NumeroIdentificacion>)[^<]*(?=</NumeroIdentificacion>)",
                           lambda m: re.sub(r"\s+", "", m.group(0)), texto, count=1)
        elif fix == "ec_tipo_id":                            # nuevo v1.19 (ticket 56880: RUC contra cédula mal asignados)
            nid = re.search(r"<Cliente\b[^>]*>.*?<NumeroIdentificacion>\s*(\d+)\s*</NumeroIdentificacion>", texto, re.S)
            if nid:
                largo = len(nid.group(1))
                nuevo_t = "04" if largo == 13 else ("05" if largo == 10 else "")
                if nuevo_t:
                    texto = re.sub(r"(<Cliente\b[^>]*>.*?<TipoIdentificacion>)\s*0[45]\s*(</TipoIdentificacion>)",
                                   lambda x: x.group(1) + nuevo_t + x.group(2), texto, count=1, flags=re.S)
        elif fix == "ec_pasaporte":                          # nuevo v1.19 (ticket 45436)
            nid = re.search(r"<Cliente\b[^>]*>.*?<NumeroIdentificacion>\s*([A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*)\s*</NumeroIdentificacion>", texto, re.S)
            if nid:
                texto = re.sub(r"(<Cliente\b[^>]*>.*?<TipoIdentificacion>)\s*0[45]\s*(</TipoIdentificacion>)",
                               lambda x: x.group(1) + "06" + x.group(2), texto, count=1, flags=re.S)
        elif fix == "mojibake":
            texto = _desmojibake(texto)
        elif fix == "cufe":
            texto = _vaciar(texto, "Cufe")
        elif fix == "quitar_idreq":                      # 11/12: opcional (casilla), deja <IdRequerimiento /> vacío
            texto = _vaciar(texto, "IdRequerimiento")
        elif fix == "ec_fecha_hoy":
            texto = fecha_hoy_texto(texto)
        elif fix.startswith("secuencial="):              # 11/12: opcional, solo edita el XML (no toca ninguna BD)
            texto = cambiar_secuencial(texto, fix.split("=", 1)[1])
        elif fix == "bo_cajero":
            texto = _bo_cajero(texto)
        elif fix == "sn77777":
            def cliente(m):                                  # igual que los _REENVIAR: documento e IdExterno del cliente
                b = re.sub(r"<NumeroIdentificacion>\s*0?\s*</NumeroIdentificacion>", "<NumeroIdentificacion>77777</NumeroIdentificacion>", m.group(0), count=1)
                return re.sub(r"<IdExterno>\s*0\s*</IdExterno>", "<IdExterno>77777</IdExterno>", b, count=1)
            texto = re.sub(r"<Cliente\b[^>]*>.*?</Cliente>", cliente, texto, count=1, flags=re.S)
        if texto != antes:
            hechas.append("Dejar vacío el IdRequerimiento" if fix == "quitar_idreq" else
                          "Cambiar el NumeroDocumento (secuencial) a %s" % fix.split("=", 1)[1] if fix.startswith("secuencial=")
                          else FIXES.get(fix, fix))
    return texto, hechas


def cambiar_secuencial(texto, nuevo):
    """11/12 (opcional): pone `nuevo` en el NumeroDocumento de la cabecera (no el de DocumentosAsociados). Conserva los
    ceros a la izquierda del largo que ya tenía. Solo edita el texto: no adelanta ni toca ningún secuencial de BD."""
    nuevo = re.sub(r"\D", "", str(nuevo))
    if not nuevo:
        return texto
    corte = re.search(r"<DocumentosAsociados\b", texto)
    m = re.search(r"<NumeroDocumento>([^<]*)</NumeroDocumento>", texto)
    if not m or (corte and m.start() > corte.start()):
        return texto
    viejo = m.group(1).strip()
    valor = nuevo.zfill(len(viejo)) if viejo.isdigit() else nuevo
    return texto[:m.start(1)] + valor + texto[m.end(1):]


def corregir_archivo(ruta, fixes, en_sitio=False):
    """Escribe <nombre>_corregido.xml (o sobrescribe con en_sitio=True). Devuelve (ruta_salida, hechas, diff)."""
    texto, enc = leer_texto(ruta)
    nuevo, hechas = corregir_texto(texto, fixes)
    if not hechas:
        return "", [], []
    base, ext = os.path.splitext(ruta)
    salida = ruta if en_sitio else base + "_corregido" + ext
    with open(salida, "w", encoding="utf-8" if enc != "utf-16" else "utf-16", newline="") as f:
        f.write(nuevo)
    diff = [l for l in difflib.unified_diff(texto.splitlines(), nuevo.splitlines(), "antes", "después", n=0, lineterm="")
            if not l.startswith(("---", "+++", "@@"))]
    return salida, hechas, diff


# --------------------------------------------------------------------------
# Informe (Word + HTML) y mensaje al cliente
# --------------------------------------------------------------------------
def mensaje_cliente(diags, cliente="", ticket=""):
    n = len(diags)
    ok = [d for d in diags if d.get("ok")]
    corregibles = [d for d in diags if d.get("fixes") and not d.get("ok")]
    externos = [d for d in diags if not d.get("ok") and not d.get("fixes") and d.get("severidad") != "OK"]
    partes = ["Buen día%s." % ((" " + cliente) if cliente else "")]
    partes.append("Se realizó la revisión de los %d comprobante%s reportado%s%s." % (n, "" if n == 1 else "s", "" if n == 1 else "s", (" en el ticket " + ticket) if ticket else ""))
    if ok:
        partes.append("%d se encuentra%s autorizado%s y no requiere%s reproceso." % (len(ok), "" if len(ok) == 1 else "n", "" if len(ok) == 1 else "s", "" if len(ok) == 1 else "n"))
    if corregibles:
        ids = [d["idreq"] for d in corregibles if d.get("idreq")]
        partes.append("%d fue%s corregido%s y reprocesado%s desde la plataforma%s." % (
            len(corregibles), "" if len(corregibles) == 1 else "ron", "" if len(corregibles) == 1 else "s", "" if len(corregibles) == 1 else "s",
            (" (IdRequerimiento: %s)" % ", ".join(ids)) if ids else ""))
    if externos:
        motivos = OrderedDict()
        for d in externos:
            for h in d["hallazgos"]:
                if h["nivel"] in ("ERROR", "AVISO"):
                    motivos.setdefault(h["titulo"], 0)
                    motivos[h["titulo"]] += 1
        partes.append("%d documento%s continúa%s rechazado%s por causas originadas en el sistema de origen: %s." % (
            len(externos), "" if len(externos) == 1 else "s", "" if len(externos) == 1 else "n", "" if len(externos) == 1 else "s",
            "; ".join("%s (%d)" % (m, c) for m, c in list(motivos.items())[:4]) or "ver detalle en el informe"))
        partes.append("Si se requiere que desde Satcom se realice la corrección y el reproceso de esos documentos, puede hacerse, "
                      "pero se manejaría como soporte cobrable, dado que la causa no está en la plataforma.")
    partes.append("Quedamos atentos.")
    return "\n\n".join(partes)


def bloques_informe(diags, titulo, cliente="", ticket="", autor="", correcciones=None):
    """Lista de bloques para el Word/HTML: (tipo, contenido)."""
    hoy = datetime.now().strftime("%d/%m/%Y %H:%M")
    n = len(diags)
    err = sum(1 for d in diags if d["severidad"] == "ERROR")
    avi = sum(1 for d in diags if d["severidad"] == "AVISO")
    ok = sum(1 for d in diags if d.get("ok"))
    paises = sorted({d.get("pais_nombre") or "?" for d in diags})
    B = [("h1", titulo), ("p", "Fecha: %s%s%s%s" % (hoy, ("   ·   Cliente: " + cliente) if cliente else "", ("   ·   Ticket: " + ticket) if ticket else "",
                                                       ("   ·   Elaborado por: " + autor) if autor else ""))]
    B.append(("h2", "Resumen"))
    B.append(("p", "Se revisaron %d comprobante%s (%s). %d autorizado%s, %d con errores que impiden el reenvío y %d con avisos." % (
        n, "" if n == 1 else "s", ", ".join(paises), ok, "" if ok == 1 else "s", err, avi)))
    B.append(("tabla", (["Archivo", "Tipo", "Número", "Estado", "Total", "IdRequerimiento", "Resultado"],
              [[d["nombre"], d["tipo"], d["numero"], d["estado"], _plata(d.get("total", 0)), d.get("idreq", ""),
                "Autorizado" if d.get("ok") else {"ERROR": "Rechazado · corregir", "AVISO": "Revisar", "OK": "Sin hallazgos"}[d["severidad"]]] for d in diags])))
    causas = OrderedDict()
    for d in diags:
        for h in d["hallazgos"]:
            if h["nivel"] in ("ERROR", "AVISO"):
                causas.setdefault(h["titulo"], 0)
                causas[h["titulo"]] += 1
    if causas:
        B.append(("h2", "Causas encontradas"))
        B.append(("lista", ["%s — %d comprobante%s" % (c, k, "" if k == 1 else "s") for c, k in sorted(causas.items(), key=lambda x: -x[1])]))
    if correcciones:
        B.append(("h2", "Correcciones aplicadas"))
        B.append(("tabla", (["Archivo", "Corrección", "Archivo generado"],
                  [[os.path.basename(a), "; ".join(h), os.path.basename(s)] for a, s, h in correcciones])))
    B.append(("h2", "Detalle por comprobante"))
    for d in diags:
        B.append(("h3", "%s · %s %s · %s" % (d["nombre"], d["tipo"], d["numero"], d["estado"])))
        if d.get("idreq"):
            B.append(("p", "IdRequerimiento %s · IdExterno %s · Fecha %s · Total %s · Cliente %s" % (
                d.get("idreq"), d.get("idext") or "—", d.get("fecha", ""), _plata(d.get("total", 0)), d.get("cliente", ""))))
        if d["hallazgos"]:
            B.append(("lista", ["[%s] %s%s" % (h["nivel"], h["titulo"], (": " + h["detalle"]) if h["detalle"] else "") for h in d["hallazgos"]]))
        else:
            B.append(("p", "Sin hallazgos."))
    B.append(("h2", "Mensaje para el cliente"))
    for parrafo in mensaje_cliente(diags, cliente, ticket).split("\n\n"):
        B.append(("p", parrafo))
    return B


def _x(s):
    return html.escape(str(s), quote=False)


def escribir_docx(ruta, bloques):
    """Word minimo con la libreria estandar: titulos, parrafos, listas y tablas."""
    W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def run(texto, negrita=False, tam=None, color=None):
        rpr = ""
        if negrita or tam or color:
            rpr = "<w:rPr>%s%s%s</w:rPr>" % ("<w:b/>" if negrita else "", ('<w:color w:val="%s"/>' % color) if color else "",
                                              ('<w:sz w:val="%d"/>' % (tam * 2)) if tam else "")
        return '<w:r>%s<w:t xml:space="preserve">%s</w:t></w:r>' % (rpr, _x(texto))

    def par(texto, negrita=False, tam=None, color=None, sangria=False, espacio=120):
        ppr = '<w:pPr><w:spacing w:after="%d"/>%s</w:pPr>' % (espacio, '<w:ind w:left="360"/>' if sangria else "")
        return "<w:p>%s%s</w:p>" % (ppr, run(texto, negrita, tam, color))

    cuerpo = []
    for tipo, cont in bloques:
        if tipo == "h1":
            cuerpo.append(par(cont, True, 20, "7A6210", espacio=200))
        elif tipo == "h2":
            cuerpo.append(par(cont, True, 14, "7A6210", espacio=120))
        elif tipo == "h3":
            cuerpo.append(par(cont, True, 11, "333333", espacio=80))
        elif tipo == "p":
            cuerpo.append(par(cont))
        elif tipo == "lista":
            for item in cont:
                cuerpo.append(par("• " + item, sangria=True, espacio=60))
        elif tipo == "tabla":
            cab, filas = cont[0], cont[1]
            celdas = lambda fila, cabecera: "".join(
                '<w:tc><w:tcPr><w:shd w:val="clear" w:fill="%s"/></w:tcPr>%s</w:tc>' % ("F1E6C2" if cabecera else "FFFFFF", par(c, cabecera, 9, espacio=40))
                for c in fila)
            tbl = ['<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>' +
                   "".join('<w:%s w:val="single" w:sz="4" w:color="C9BD9A"/>' % b for b in ("top", "left", "bottom", "right", "insideH", "insideV")) +
                   "</w:tblBorders></w:tblPr>", "<w:tr>%s</w:tr>" % celdas(cab, True)]
            tbl += ["<w:tr>%s</w:tr>" % celdas(f, False) for f in filas]
            tbl.append("</w:tbl>")
            cuerpo.append("".join(tbl))
            cuerpo.append(par("", espacio=120))
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document %s><w:body>%s'
           '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr>'
           '</w:body></w:document>' % (W, "".join(cuerpo)))
    tipos = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    with zipfile.ZipFile(ruta, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", tipos)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
    return ruta


def escribir_html(ruta, bloques):
    css = ("body{font-family:Segoe UI,Arial,sans-serif;max-width:960px;margin:30px auto;color:#1E1A10;background:#FFFDF7;padding:0 20px}"
           "h1{color:#7A6210;border-bottom:2px solid #D4AF37;padding-bottom:6px}h2{color:#7A6210;margin-top:28px}h3{margin:18px 0 4px;font-size:14px}"
           "table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid #DED4B8;padding:6px 8px;text-align:left}th{background:#F1E6C2}"
           "li{margin:3px 0}.msg{background:#F7F1E1;border-left:4px solid #D4AF37;padding:10px 14px;white-space:pre-wrap}")
    out = ["<!doctype html><html><head><meta charset='utf-8'><title>%s</title><style>%s</style></head><body>" % (_x(bloques[0][1]), css)]
    en_msg = False
    for tipo, cont in bloques:
        if tipo == "h2" and cont.startswith("Mensaje para el cliente"):
            out.append("<h2>%s</h2><div class='msg'>" % _x(cont))
            en_msg = True
            continue
        if tipo in ("h1", "h2", "h3"):
            out.append("<%s>%s</%s>" % (tipo, _x(cont), tipo))
        elif tipo == "p":
            out.append("<p>%s</p>" % _x(cont))
        elif tipo == "lista":
            out.append("<ul>%s</ul>" % "".join("<li>%s</li>" % _x(i) for i in cont))
        elif tipo == "tabla":
            out.append("<table><tr>%s</tr>%s</table>" % ("".join("<th>%s</th>" % _x(c) for c in cont[0]),
                                                         "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % _x(c) for c in f) for f in cont[1])))
    if en_msg:
        out.append("</div>")
    out.append("</body></html>")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return ruta


def generar_informe(diags, ruta_docx, titulo="Informe de revisión de comprobantes", **kw):
    bloques = bloques_informe(diags, titulo, **kw)
    if os.path.dirname(os.path.abspath(ruta_docx)):      # cambio v1.14: la carpeta del informe puede no existir
        os.makedirs(os.path.dirname(os.path.abspath(ruta_docx)), exist_ok=True)
    escribir_docx(ruta_docx, bloques)
    ruta_html = os.path.splitext(ruta_docx)[0] + ".html"
    escribir_html(ruta_html, bloques)
    try:                                                 # nuevo v1.10: el informe queda en el expediente del incidente
        import satcom_sesion
        malos = sum(1 for d in diags if d.get("severidad") == "ERROR")
        satcom_sesion.anotar_evidencia(
            "Doctor", "Informe del Doctor de tramas",
            "Se diagnosticaron %d comprobante(s) con el Doctor de tramas, de los cuales %d presentaban errores que impedían "
            "su reenvío, y se generó el informe técnico correspondiente" % (len(diags), malos), archivos=[ruta_docx])
    except ImportError:
        pass
    return ruta_docx, ruta_html


def imprimir(diags):
    for d in diags:
        print("=" * 78)
        print("%s | %s %s | %s | %s" % (d["nombre"], d["tipo"], d["numero"], d["estado"], d.get("pais_nombre", "")))
        for h in d["hallazgos"]:
            print("  [%-5s] %s" % (h["nivel"], h["titulo"]))
            if h["detalle"]:
                print("          %s" % h["detalle"])
    e = sum(1 for d in diags if d["severidad"] == "ERROR")
    print("\n%d tramas, %d con errores, %d corregibles automáticamente." % (len(diags), e, sum(1 for d in diags if d.get("fixes"))))


# --------------------------------------------------------------------------
# Interfaz grafica (PySide6) - negro y dorado
# --------------------------------------------------------------------------
TEMA = dict(canvas="#000000", surface="#0D0C09", surface2="#17150F", line="#2F2A1A", ink="#F3ECD8", muted="#A39A82",
            accent="#D4AF37", accent_hover="#EBCB62", accent_soft="#2A220B", on_accent="#000000", dato="#E6D7A8",
            ok="#86C79A", ok_soft="#12241A", warn="#E8924A", warn_soft="#2E1B0C", bad="#EC6A61", bad_soft="#321412")
F_DISPLAY = ["Bahnschrift", "DIN Alternate", "Inter Display", "Inter", "Segoe UI"]
F_TEXTO = ["Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", "Arial"]
F_MONO = ["Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Menlo"]
QSS = """
QWidget { color: @ink; font-family: @f_texto; font-size: 13px; }
QMainWindow, #raiz { background: @canvas; }
#panel { background: @surface; }
#raya { background: @line; }
#titulo { font-family: @f_display; font-size: 23px; font-weight: 600; color: @accent; }
#seccion { font-family: @f_display; font-size: 15px; font-weight: 600; }
#suave { color: @muted; }
#firma { color: @muted; font-size: 11px; }
QLineEdit { background: @surface2; border: 1px solid @line; border-radius: 8px; padding: 7px 10px; }
QLineEdit:focus { border: 1px solid @accent; }
QPushButton { border-radius: 8px; padding: 8px 14px; font-weight: 600; }
QPushButton#primario { background: @accent; color: @on_accent; border: 2px solid @accent; padding: 10px 16px; font-size: 14px; }
QPushButton#primario:hover { background: @accent_hover; border-color: @accent_hover; }
QPushButton#primario:disabled { background: @surface2; border-color: @surface2; color: @muted; }
QPushButton#secundario { background: transparent; border: 1px solid @line; }
QPushButton#secundario:hover, QPushButton#secundario:focus { border-color: @accent; color: @accent; }
QPushButton#secundario:disabled { color: @muted; }
QPushButton#plano { background: transparent; border: 1px solid transparent; color: @accent; padding: 4px 6px; }
QPushButton#plano:hover { background: @accent_soft; }
QTableWidget { background: @surface; border: 1px solid @line; border-radius: 10px; gridline-color: transparent; outline: none; }
QTableWidget::item { padding: 0 10px; border-bottom: 1px solid @line; }
QTableWidget::item:selected { background: @accent_soft; color: @ink; }
QHeaderView { background: transparent; }
QHeaderView::section { background: @surface; color: @muted; border: none; border-bottom: 1px solid @line; padding: 9px 10px; font-weight: 600; }
QTableCornerButton::section { background: @surface; border: none; }
QTextBrowser, QPlainTextEdit { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px; }
QPlainTextEdit { font-family: @f_mono; font-size: 12px; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 17px; height: 17px; border: 1.5px solid @muted; border-radius: 5px; background: @surface; }
QCheckBox::indicator:checked { background: @accent; border-color: @accent; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 3px; }
QScrollBar::handle { background: @line; border-radius: 3px; min-height: 30px; }
QScrollBar::handle:hover { background: @accent; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { height: 0; background: transparent; }
QSplitter::handle { background: transparent; }
QToolTip { background: @accent; color: @on_accent; border: none; padding: 5px 8px; }
QMessageBox { background: @surface; }
"""

# Tema compartido Midnight Gold: si satcom_theme.py esta junto a este archivo, manda sobre lo de arriba
try:                                                     # nuevo: tema compartido
    import satcom_theme as ST
    TEMA, F_DISPLAY, F_TEXTO, F_MONO = ST.TEMA, ST.F_DISPLAY, ST.F_TEXTO, ST.F_MONO
except ImportError:                                      # sin el tema: queda el negro y dorado de arriba
    ST = None


def gui(iniciales=None, ejecutar=True):
    from PySide6.QtCore import QRectF, QSettings, Qt, QTimer, QUrl
    from PySide6.QtGui import QColor, QDesktopServices, QFont, QKeySequence, QPainter, QShortcut
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
                                   QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QStyle,
                                   QStyledItemDelegate, QStyleOptionViewItem, QTableWidget, QTableWidgetItem, QTextBrowser,
                                   QVBoxLayout, QWidget)
    T = TEMA
    ROL = Qt.ItemDataRole.UserRole
    A = ST if (ST and hasattr(ST, "animar")) else None          # v1.8: animación compartida (satcom_theme 1.1)

    def fuente(fams, px, peso=QFont.Weight.Normal):
        f = QFont()
        f.setFamilies(fams)
        f.setPixelSize(px)
        f.setWeight(peso)
        return f

    class Pastilla(QStyledItemDelegate):
        def paint(self, p, opcion, indice):
            o = QStyleOptionViewItem(opcion)
            self.initStyleOption(o, indice)
            tono = indice.data(ROL + 1)
            if not tono:
                return super().paint(p, opcion, indice)
            o.text = ""
            o.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, o, p, o.widget)
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setFont(fuente(F_TEXTO, 12, QFont.Weight.DemiBold))
            texto = str(indice.data())
            ancho = p.fontMetrics().horizontalAdvance(texto) + 22
            caja = QRectF(opcion.rect.left() + 10, opcion.rect.center().y() - 10.5, ancho, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(T[tono + "_soft"]))
            p.drawRoundedRect(caja, 11, 11)
            p.setPen(QColor(T[tono]))
            p.drawText(caja, Qt.AlignmentFlag.AlignCenter, texto)
            p.restore()

    class Ventana(QMainWindow):
        COLS = ["Resultado", "Archivo", "Tipo", "Número", "Estado", "País", "Hallazgos", "Corrección automática"]

        def __init__(self):
            super().__init__()
            self.cfg = ST.ajustes("SatcomLa", "DoctorTramas") if ST and hasattr(ST, "ajustes") else QSettings("SatcomLa", "DoctorTramas")   # cambio: modo portable
            self.diags, self.correcciones = [], []
            self.setWindowTitle("Doctor de tramas  v%s" % VERSION)
            self.resize(1300, 860)
            self.setMinimumSize(1000, 640)
            self.setAcceptDrops(True)
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            fila = QHBoxLayout(raiz)
            fila.setContentsMargins(0, 0, 0, 0)
            fila.setSpacing(0)
            fila.addWidget(self._panel())
            raya = QFrame(objectName="raya")
            raya.setFixedWidth(1)
            fila.addWidget(raya)
            fila.addWidget(self._area(), 1)
            self.aviso = A.aviso(raiz, T) if A else None      # v1.8: avisos flotantes
            self._clave_det = None
            QShortcut(QKeySequence("Ctrl+O"), self, self.agregar)
            QShortcut(QKeySequence("F5"), self, self.rediagnosticar)

        def _panel(self):
            panel = QFrame(objectName="panel")
            panel.setFixedWidth(336)
            col = QVBoxLayout(panel)
            col.setContentsMargins(22, 22, 22, 16)
            col.setSpacing(6)
            col.addWidget(QLabel("Tramas a revisar", objectName="seccion"))
            f = QHBoxLayout()
            b = QPushButton("Agregar archivos", objectName="secundario")
            b.setToolTip("Ctrl+O · o arrástralos a la ventana")
            b.clicked.connect(self.agregar)
            f.addWidget(b, 1)
            b = QPushButton("Carpeta", objectName="secundario")
            b.clicked.connect(self.agregar_carpeta)
            f.addWidget(b, 1)
            col.addLayout(f)
            f2 = QHBoxLayout()
            b = QPushButton("Quitar todo", objectName="plano")
            b.clicked.connect(self.limpiar)
            f2.addWidget(b)
            b = QPushButton("Trama In → DTO", objectName="plano")
            b.setToolTip("Arma el DTO de mySatcom desde la trama In del POS (InComprobante_*.txt).\n"
                         "Para DTO vacíos «Sin detalles» / NullReference / Fonet. Usa como plantilla una trama buena ya cargada.")
            b.clicked.connect(self.in_a_dto)
            f2.addWidget(b)
            f2.addStretch(1)
            col.addLayout(f2)
            col.addSpacing(14)
            col.addWidget(QLabel("Datos del ticket (para el informe)", objectName="seccion"))
            self.ed_cliente = QLineEdit(placeholderText="Cliente / hotel")
            self.ed_ticket = QLineEdit(placeholderText="Número de ticket")
            self.ed_autor = QLineEdit(placeholderText="Elaborado por")
            self.ed_autor.setText(str(self.cfg.value("autor", "") or ""))
            self.ed_autor.editingFinished.connect(lambda: self.cfg.setValue("autor", self.ed_autor.text()))
            for e in (self.ed_cliente, self.ed_ticket, self.ed_autor):
                col.addWidget(e)
            try:                                         # nuevo v1.10: prellenado desde el incidente abierto en el Centro
                import satcom_sesion
                inc = satcom_sesion.incidente_actual() or {}
                self.ed_cliente.setText(inc.get("cliente", ""))
                self.ed_ticket.setText(inc.get("ticket", ""))
            except ImportError:
                pass
            col.addSpacing(14)
            col.addWidget(QLabel("Correcciones", objectName="seccion"))
            self.c_sitio = QCheckBox("Sobrescribir el original")
            self.c_sitio.setToolTip("Si no, se escribe un *_corregido.xml junto al original")
            col.addWidget(self.c_sitio)
            self.c_lineas = QCheckBox("Bolivia 1013: respaldo, descuento en líneas")
            self.c_lineas.setToolTip("El procedimiento confirmado es DescuentoAdicional (autorizó el 17/11/2026).\n"
                                     "Marca esto solo si el SIN lo rechaza: reparte el descuento en el <Descuento> de cada línea.")
            col.addWidget(self.c_lineas)
            self.c_reproceso = QCheckBox("Quitar reproceso aun si está autorizado")
            self.c_reproceso.setToolTip("Quita EstadoComprobante, ClaveAcceso, FechaIN y FechaAutorizacion también en los autorizados")
            col.addWidget(self.c_reproceso)
            self.c_idreq = QCheckBox("Dejar vacío el IdRequerimiento")        # 11/12, opcional
            self.c_idreq.setToolTip("Opcional. Al corregir, también deja <IdRequerimiento /> vacío en cada trama\n"
                                    "(mySatcom la trata como requerimiento nuevo). Desmarcado: se conserva.")
            col.addWidget(self.c_idreq)
            self.e_sec = QLineEdit(placeholderText="Cambiar secuencial: empezar en… (opcional)")
            self.e_sec.setToolTip("Opcional. Pone este número en el NumeroDocumento de la cabecera de cada trama corregida "
                                  "y sigue +1 por trama, en el orden de la lista.\nSolo edita el XML: no toca ningún "
                                  "secuencial de la base de datos. Vacío: se conserva el número.")
            col.addWidget(self.e_sec)
            col.addStretch(1)
            self.b_corregir = QPushButton("Corregir lo corregible", objectName="primario")
            self.b_corregir.setToolTip("Aplica las correcciones automáticas a las tramas seleccionadas (o a todas)")
            self.b_corregir.clicked.connect(self.corregir)
            col.addWidget(self.b_corregir)
            self.b_sellar = QPushButton("Bolivia: sellar hora y enviar ya", objectName="secundario")
            self.b_sellar.setToolTip("Pone la hora actual de Bolivia en FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais de las corregidas (o seleccionadas).\n"
                                     "El SIN da 3 minutos: úsalo justo antes de enviar.")
            self.b_sellar.clicked.connect(self.sellar)
            col.addWidget(self.b_sellar)
            self.l_reloj = QLabel("", objectName="seccion", alignment=Qt.AlignmentFlag.AlignCenter)
            self.l_reloj.hide()
            col.addWidget(self.l_reloj)
            self.reloj = QTimer(self)
            self.reloj.timeout.connect(self.tic)
            self.sellado = None
            self.b_informe = QPushButton("Generar informe (Word + HTML)", objectName="secundario")
            self.b_informe.clicked.connect(self.informe)
            col.addWidget(self.b_informe)
            self.b_msg = QPushButton("Copiar mensaje al cliente", objectName="secundario")
            self.b_msg.clicked.connect(self.copiar_mensaje)
            col.addWidget(self.b_msg)
            col.addSpacing(6)
            if A:                                            # v1.8: animación sí/no (vale para todos los módulos)
                col.addWidget(A.boton_animacion(lambda si: A.pulso(self.b_corregir, si and self._corregibles(), T)),
                              0, Qt.AlignmentFlag.AlignCenter)
            col.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma", alignment=Qt.AlignmentFlag.AlignCenter))
            return panel

        def _area(self):
            area = QWidget()
            col = QVBoxLayout(area)
            col.setContentsMargins(26, 20, 26, 14)
            col.setSpacing(12)
            col.addWidget(QLabel("Doctor de tramas", objectName="titulo"))
            self.sub = QLabel("Agrega tramas de Satcom (Comprobante_*.xml) o arrástralas aquí: te digo por qué fallan, "
                              "corrijo lo conocido y armo el informe del ticket.", objectName="suave")
            self.sub.setWordWrap(True)
            col.addWidget(self.sub)
            self.tabla = QTableWidget(0, len(self.COLS))
            self.tabla.setHorizontalHeaderLabels(self.COLS)
            self.tabla.verticalHeader().setVisible(False)
            self.tabla.verticalHeader().setDefaultSectionSize(36)
            self.tabla.setShowGrid(False)
            self.tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.tabla.setSortingEnabled(True)
            self.tabla.setItemDelegateForColumn(0, Pastilla(self.tabla))
            self.tabla.itemSelectionChanged.connect(self.mostrar)
            h = self.tabla.horizontalHeader()
            h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            for i, w in enumerate((120, 220, 90, 120, 100, 70, 100, 175)):
                self.tabla.setColumnWidth(i, w)
            h.setStretchLastSection(False)
            h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)    # v1.9: el que se estira es Archivo; los titulos no se cortan
            h.setMinimumSectionSize(60)
            self.tabla.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)   # v1.9: nada queda fuera
            self.detalle = QTextBrowser()
            self.diff = QPlainTextEdit()
            self.diff.setReadOnly(True)
            self.diff.setPlaceholderText("Aquí sale el antes/después cuando corriges una trama.")
            det = QSplitter(Qt.Orientation.Horizontal)
            det.addWidget(self.detalle)
            det.addWidget(self.diff)
            det.setSizes([620, 380])
            part = QSplitter(Qt.Orientation.Vertical)
            part.setHandleWidth(12)
            part.addWidget(self.tabla)
            part.addWidget(det)
            part.setSizes([380, 320])
            part.setChildrenCollapsible(False)
            col.addWidget(part, 1)
            self.mensaje = QLabel("", objectName="suave")
            col.addWidget(self.mensaje)
            return area

        def decir(self, texto, ms=7000, aviso=False, tono="bien"):
            if texto and aviso and self.aviso:           # v1.8: además, tarjeta flotante
                self.aviso.mostrar(texto, tono)
            self.mensaje.setText(texto)
            if texto and ms:
                QTimer.singleShot(ms, lambda t=texto: self.mensaje.text() == t and self.mensaje.setText(""))

        def dragEnterEvent(self, e):
            if e.mimeData().hasUrls():
                e.acceptProposedAction()

        def dropEvent(self, e):
            self.cargar([u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()])

        def agregar(self):
            rutas, _ = QFileDialog.getOpenFileNames(self, "Tramas de Satcom", str(self.cfg.value("carpeta", "") or ""),
                                                    "Tramas (*.xml *.txt);;Todos (*)")
            if rutas:
                self.cargar(rutas)

        def agregar_carpeta(self):
            ruta = QFileDialog.getExistingDirectory(self, "Carpeta con tramas", str(self.cfg.value("carpeta", "") or ""))
            if ruta:
                self.cargar([ruta])

        def limpiar(self):
            self.diags, self.correcciones = [], []
            self.tabla.setRowCount(0)
            self.detalle.clear()
            self.diff.clear()

        def cargar(self, rutas):
            archivos = [a for a in archivos_de(rutas) if a not in {d["archivo"] for d in self.diags}]
            if not archivos:
                return self.decir("No hay tramas nuevas en lo que elegiste.")
            self.cfg.setValue("carpeta", os.path.dirname(archivos[0]))
            self.decir("Diagnosticando %d archivos…" % len(archivos), 0)
            QApplication.processEvents()
            aprender_de(archivos)
            for a in archivos:
                self.diags.append(diagnosticar(a))
            self.poblar()
            self.decir("")

        def rediagnosticar(self):
            rutas = [d["archivo"] for d in self.diags]
            self.limpiar()
            if rutas:
                self.cargar(rutas)

        def poblar(self):
            t = self.tabla
            t.setSortingEnabled(False)
            t.setRowCount(len(self.diags))
            mono = fuente(F_MONO, 12)
            for r, d in enumerate(self.diags):
                res, tono = ("Autorizado", "ok") if d.get("ok") else {"ERROR": ("Corregir", "bad"), "AVISO": ("Revisar", "warn"), "OK": ("Sin hallazgos", "ok")}[d["severidad"]]
                fixes = [FIXES.get(f, f) for f in OrderedDict.fromkeys(d.get("fixes", []))]
                celdas = [res, d["nombre"], d["tipo"], d["numero"], d["estado"], d.get("pais_nombre", "") or "", str(len(d["hallazgos"])),
                          ("%d: " % len(fixes) + "; ".join(fixes)) if fixes else "—"]
                for c, v in enumerate(celdas):
                    it = QTableWidgetItem(v)
                    it.setData(ROL, r)
                    it.setToolTip(v)
                    if c == 0:
                        it.setData(ROL + 1, tono)
                    if c in (3, 4):
                        it.setFont(mono)
                    t.setItem(r, c, it)
            t.setSortingEnabled(True)
            e = sum(1 for d in self.diags if d["severidad"] == "ERROR")
            self.sub.setText("%d tramas · %d autorizadas · %d con errores · %d corregibles automáticamente" % (
                len(self.diags), sum(1 for d in self.diags if d.get("ok")), e, sum(1 for d in self.diags if d.get("fixes") and not d.get("ok"))))
            if self.diags:
                t.selectRow(0)
            if A:                                            # v1.8: la tabla entra con fundido y el botón respira
                A.fundir(self.tabla, 300)
                A.pulso(self.b_corregir, self._corregibles(), T)

        def _corregibles(self):
            return sum(1 for d in self.diags if d.get("fixes") and not d.get("ok") and not d.get("corregido"))

        def _sel(self):
            filas = sorted({i.row() for i in self.tabla.selectionModel().selectedRows()})
            return [self.diags[self.tabla.item(f, 0).data(ROL)] for f in filas]

        def mostrar(self):
            sel = self._sel()
            clave = tuple(d["archivo"] for d in sel)
            if A and clave != self._clave_det:               # v1.8: el diagnóstico cambia con fundido
                A.fundir(self.detalle, 200)
            self._clave_det = clave
            if len(sel) != 1:
                self.detalle.setHtml('<p style="color:%s;margin:10px">%s</p>' % (T["muted"], "Elige una trama para ver el diagnóstico." if not sel else "%d tramas seleccionadas." % len(sel)))
                return
            d = sel[0]
            partes = ['<p style="margin:6px 8px"><b style="font-size:15px;color:%s">%s %s</b> &nbsp; <span style="color:%s">%s · %s · IdReq %s · Total %s</span></p>' % (
                T["accent"], html.escape(d["tipo"]), html.escape(d["numero"]), T["muted"], html.escape(d["estado"]), html.escape(d.get("pais_nombre") or "país ?"),
                html.escape(d.get("idreq") or "—"), _plata(d.get("total", 0)))]
            colores = {"ERROR": "bad", "AVISO": "warn", "INFO": "accent"}
            for h in d["hallazgos"]:
                c = colores[h["nivel"]]
                partes.append('<table cellspacing="0" style="margin:3px 8px"><tr><td width="58" align="center" bgcolor="%s" style="color:%s;padding:3px 6px"><b>%s</b></td>'
                              '<td style="padding:3px 10px"><b>%s</b>%s%s</td></tr></table>' % (
                                  T[c + "_soft"] if c != "accent" else T["accent_soft"], T[c], h["nivel"].title(), html.escape(h["titulo"]),
                                  ("<br><span style='color:%s'>%s</span>" % (T["muted"], html.escape(h["detalle"]))) if h["detalle"] else "",
                                  ("<br><span style='color:%s'>Corrección automática: %s</span>" % (T["ok"], html.escape(FIXES.get(h["fix"], h["fix"])))) if h["fix"] else ""))
            if not d["hallazgos"]:
                partes.append('<p style="color:%s;margin:8px">Sin hallazgos.</p>' % T["ok"])
            partes.append(self._html_cuadre(d.get("cuadre") or {}))
            self.detalle.setHtml("".join(partes))
            corr = next((c for c in self.correcciones if c[0] == d["archivo"]), None)
            self.diff.setPlainText("\n".join(corr[3]) if corr else "")
            if A and corr:
                A.fundir(self.diff, 260)

        def resizeEvent(self, e):
            super().resizeEvent(e)
            if hasattr(self, "tabla"):                      # v1.9: en pantallas angostas se esconden Tipo y Estado
                angosta = self.tabla.viewport().width() < 860
                for c in (2, 4):
                    self.tabla.setColumnHidden(c, angosta)
                anchos = (110, None, 90, 105, 100, 60, 80, 130) if angosta else (120, None, 90, 120, 100, 70, 100, 175)
                for c, w in enumerate(anchos):
                    if w:
                        self.tabla.setColumnWidth(c, w)

        def _html_cuadre(self, cuadre):
            """v1.9: tabla con los numeros del comprobante: lo calculado contra lo que dice la trama."""
            filas = cuadre.get("filas") or []
            if len(filas) < 2:
                return ""
            th = '<td style="padding:3px 10px;color:%s"><b>%s</b></td>'
            out = ['<p style="margin:12px 8px 2px;color:%s;letter-spacing:2px;font-size:11px">CUADRE DEL COMPROBANTE</p>' % T["muted"],
                   '<table cellspacing="0" style="margin:0 8px"><tr>' + "".join(th % (T["muted"], t) for t in
                                                                               ("Concepto", "Calculado", "En la trama", "Diferencia")) + "</tr>"]
            for nombre, calc, decl in filas:
                es_n = nombre == "Líneas"
                dif = None if decl is None else round(calc - decl, 2)
                color = T["muted"] if dif is None else (T["ok"] if abs(dif) <= 0.011 else T["bad"])
                out.append('<tr><td style="padding:2px 10px">%s</td><td align="right" style="padding:2px 10px">%s</td>'
                           '<td align="right" style="padding:2px 10px">%s</td><td align="right" style="padding:2px 10px;color:%s">%s</td></tr>' % (
                               html.escape(nombre), calc if es_n else _plata(calc), "" if decl is None else _plata(decl), color,
                               "" if dif is None else ("✓" if abs(dif) <= 0.011 else _plata(dif))))
            out.append("</table>")
            return "".join(out)

        def sellar(self):
            sel = self._sel()
            objetivo = sel if len(sel) > 1 else self.diags
            rutas = []
            for d in objetivo:
                ruta = d.get("corregido") or d["archivo"]
                if d.get("pais") == "BO" and not d.get("ok"):
                    rutas.append(ruta)
            if not rutas:
                return self.decir("No hay tramas de Bolivia por enviar (corrígelas primero).")
            ahora = hora_bolivia()
            try:
                for r in rutas:
                    sellar_archivo(r, ahora)
            except OSError as ex:
                return QMessageBox.warning(self, "No se pudo escribir", str(ex))
            self.sellado = (time.time(), len(rutas), ahora)
            self.reloj.start(250)
            self.tic()
            self.decir("%d trama(s) de Bolivia selladas con FechaEmision %s. Envíalas ya." % (len(rutas), ahora.strftime("%d/%m/%Y %H:%M:%S")), 0)
            if self.aviso:
                self.aviso.mostrar("⏱ Bolivia: %d trama(s) selladas, envíalas en los próximos 3 minutos" % len(rutas), "alerta", 6000)
            if A:
                A.fundir(self.l_reloj, 300)

        def tic(self):
            if not self.sellado:
                return
            t0, n, ahora = self.sellado
            quedan = 180 - (time.time() - t0)
            self.l_reloj.show()
            if quedan > 0:
                color = T["accent"] if quedan > 60 else T["warn"]
                self.l_reloj.setStyleSheet("color: %s" % color)
                self.l_reloj.setText("Enviar antes de %d:%02d  ·  %d trama(s)" % (quedan // 60, quedan % 60, n))
            else:
                self.reloj.stop()
                self.l_reloj.setStyleSheet("color: %s" % T["bad"])
                self.l_reloj.setText("Pasaron 3 minutos: vuelve a sellar antes de enviar")

        def corregir(self):
            sel = self._sel()
            objetivo = sel if len(sel) > 1 else self.diags
            hechos, saltados = 0, 0
            global CAJERO_BO                             # n31: bo_cajero sin nombre en el lote: se pide (no se inventa)
            CAJERO_BO = ""
            if any("bo_cajero" in d.get("fixes", []) and not _cajero_para(leer_texto(d["archivo"])[0]) for d in objetivo):
                from PySide6.QtWidgets import QInputDialog
                nombre, ok = QInputDialog.getText(self, "CAJERO vacío (Bolivia)",
                                                  "Usuario de Opera que cerró el folio (va en InformacionAdicional > "
                                                  "CAJERO).\nVacío o Cancelar: esas tramas quedan sin ese cambio.")
                CAJERO_BO = (nombre or "").strip() if ok else ""
            sec = re.sub(r"\D", "", self.e_sec.text())
            sec_n = None
            if self.e_sec.text().strip():
                if not sec:
                    return QMessageBox.warning(self, "Secuencial", "El secuencial inicial debe ser un número.")
                sec_n = int(sec)
                if QMessageBox.question(self, "Cambiar secuencial", "Se cambiará el NumeroDocumento de %d trama(s): de %s "
                                        "a %s (+1 por trama, en el orden de la lista).\nSolo cambia el XML. ¿Seguir?" % (
                                            len(objetivo), sec, int(sec) + len(objetivo) - 1)
                                        ) != QMessageBox.StandardButton.Yes:
                    return
            for d in objetivo:
                fixes = list(OrderedDict.fromkeys(d.get("fixes", [])))
                if self.c_lineas.isChecked():
                    fixes = ["bo_descuento_lineas" if f == "bo_descuento" else f for f in fixes]
                if self.c_reproceso.isChecked() and "reproceso" not in fixes:
                    fixes.append("reproceso")
                if self.c_idreq.isChecked() and "quitar_idreq" not in fixes:
                    fixes.append("quitar_idreq")
                if sec_n is None and (not fixes or (d.get("ok") and not (self.c_reproceso.isChecked() or self.c_idreq.isChecked()))):
                    saltados += 1
                    continue
                if sec_n is not None:                        # con secuencial pedido, todas las del objetivo, en orden
                    fixes.append("secuencial=%d" % sec_n)
                    sec_n += 1
                try:
                    salida, hechas, diff = corregir_archivo(d["archivo"], fixes, self.c_sitio.isChecked())
                except OSError as ex:
                    return QMessageBox.warning(self, "No se pudo escribir", str(ex))
                if hechas:
                    hechos += 1
                    self.correcciones = [c for c in self.correcciones if c[0] != d["archivo"]] + [(d["archivo"], salida, hechas, diff)]
                    d["corregido"] = salida
            CAJERO_BO = ""
            bo = sum(1 for d in objetivo if d.get("pais") == "BO" and d.get("corregido"))
            if A:
                A.pulso(self.b_corregir, self._corregibles(), T)
            if self.aviso and hechos:
                self.aviso.mostrar("✓ %d trama%s corregida%s" % (hechos, "" if hechos == 1 else "s", "" if hechos == 1 else "s"))
            self.decir("%d tramas corregidas, %d sin cambios.%s" % (hechos, saltados,
                       " Las de Bolivia: pulsa «sellar hora y enviar ya» justo antes de enviarlas (3 minutos)." if bo else ""), 0)
            self.mostrar()

        def in_a_dto(self):
            rutas, _ = QFileDialog.getOpenFileNames(self, "Tramas In del POS", str(self.cfg.value("carpeta", "") or ""),
                                                    "Trama In (*.txt *.xml);;Todos (*.*)")
            if not rutas:
                return
            try:
                import in_a_dto as conv
            except ImportError:
                return QMessageBox.warning(self, "Falta in_a_dto.py", "Copia in_a_dto.py junto a doctor_tramas.py.")
            ref = next((d["archivo"] for d in self.diags if d.get("pais") == "BO" and "desdeIn" not in d["archivo"]
                        and re.search(r"<Detalle\b", leer_texto(d["archivo"])[0])), None)
            hechos, avisos = [], []
            for r in rutas:
                try:
                    salida, av = conv.convertir(r, None, ref)
                    hechos.append(salida)
                    avisos += ["%s: %s" % (os.path.basename(salida), a) for a in av]
                except Exception as ex:
                    avisos.append("%s: no se pudo convertir (%s)" % (os.path.basename(r), ex))
            if hechos:
                self.cargar(hechos)
            if avisos:
                QMessageBox.information(self, "Trama In → DTO", "\n".join(avisos[:25]))
            self.decir("%d DTO armados desde la trama In (*_desdeIn.xml). Bolivia: sella la hora justo antes de enviar." % len(hechos), 0,
                       aviso=True)

        def informe(self):
            if not self.diags:
                return self.decir("Primero agrega tramas.")
            carpeta = os.path.dirname(self.diags[0]["archivo"])
            sugerido = os.path.join(carpeta, "Informe_%s%s.docx" % ((self.ed_ticket.text().strip() + "_") if self.ed_ticket.text().strip() else "", datetime.now().strftime("%Y%m%d_%H%M")))
            ruta, _ = QFileDialog.getSaveFileName(self, "Guardar informe", sugerido, "Word (*.docx)")
            if not ruta:
                return
            try:
                docx, htm = generar_informe(self.diags, ruta, cliente=self.ed_cliente.text().strip(), ticket=self.ed_ticket.text().strip(),
                                            autor=self.ed_autor.text().strip(), correcciones=[(a, s, h) for a, s, h, _ in self.correcciones])
            except OSError as ex:
                return QMessageBox.warning(self, "No se pudo guardar", str(ex))
            self.decir("Informe guardado: %s (y %s)" % (os.path.basename(docx), os.path.basename(htm)), 0, aviso=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(htm))

        def copiar_mensaje(self):
            if not self.diags:
                return self.decir("Primero agrega tramas.")
            QApplication.clipboard().setText(mensaje_cliente(self.diags, self.ed_cliente.text().strip(), self.ed_ticket.text().strip()))
            self.decir("Mensaje al cliente copiado al portapapeles.", aviso=True)

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    hoja = QSS
    valores = dict(T, f_display=", ".join('"%s"' % f for f in F_DISPLAY), f_texto=", ".join('"%s"' % f for f in F_TEXTO),
                   f_mono=", ".join('"%s"' % f for f in F_MONO))
    for clave in sorted(valores, key=len, reverse=True):
        hoja = hoja.replace("@" + clave, valores[clave])
    if ST:                                               # nuevo: tema compartido
        ST.preparar(app)
        hoja = ST.hoja(QSS, T)
    app.setStyleSheet(hoja)
    v = Ventana()
    if ST:                                               # nuevo: tema compartido
        ST.pulir(v)
    v.showMaximized()                    # siempre lo mas grande posible
    if iniciales:
        v.cargar(list(iniciales))
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    ap = argparse.ArgumentParser(description="Doctor de tramas Satcom: diagnostica, corrige e informa.")
    ap.add_argument("rutas", nargs="*", help="tramas, carpetas o patrones")
    ap.add_argument("--diagnosticar", action="store_true", help="solo diagnostico por consola")
    ap.add_argument("--corregir", action="store_true", help="escribe *_corregido.xml con las correcciones automaticas")
    ap.add_argument("--en-sitio", action="store_true", help="con --corregir: sobrescribe el original")
    ap.add_argument("--descuento-en-lineas", action="store_true", help="Bolivia 1013: reparte el descuento en las lineas")
    ap.add_argument("--secuencial-inicial", type=int, default=0, help="con --corregir: NumeroDocumento desde ese número, +1 por trama (opcional)")
    ap.add_argument("--vaciar-idreq",action="store_true", help="con --corregir: deja vacío el IdRequerimiento (opcional)")
    ap.add_argument("--sellar", action="store_true", help="Bolivia: pone la hora actual en FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais (justo antes de enviar)")
    ap.add_argument("--informe", metavar="DOCX", help="genera el informe Word (+ HTML) en esa ruta")
    ap.add_argument("--in-a-dto", action="store_true", help="convierte tramas In del POS al DTO de mySatcom (ver in_a_dto.py)")
    ap.add_argument("--sin-animacion", action="store_true", help="interfaz sin animaciones (equipos lentos o escritorio remoto)")
    ap.add_argument("--ref", help="con --in-a-dto: DTO bueno de la misma propiedad como plantilla")
    ap.add_argument("--cajero", default="", help="con --corregir: Bolivia, nombre para el Campo CAJERO vacío (bo_cajero)")
    ap.add_argument("--cliente", default="")
    ap.add_argument("--ticket", default="")
    a = ap.parse_args(argv)
    if getattr(a, "sin_animacion", False) and ST and hasattr(ST, "sin_animacion"):     # v1.8
        ST.sin_animacion()
    if a.in_a_dto:
        import in_a_dto as conv                          # cambio v1.14: el lote de in_a_dto (una In dañada o un archivo
        if not a.rutas:                                  # que no es trama In da un error claro y no corta las demás)
            print("Indica las tramas In.")
            return 1
        return conv.main(list(a.rutas) + (["--ref", a.ref] if a.ref else []))
    if a.sellar:
        archivos = [x for x in archivos_de(a.rutas) if es_bolivia(x)]
        if not archivos:
            print("No hay tramas de Bolivia en lo que indicaste.")
            return 1
        ahora = hora_bolivia()
        for x in archivos:
            sellar_archivo(x, ahora)
            print("SELLADA %s -> FechaEmision %s (Bolivia)" % (os.path.basename(x), ahora.strftime("%d/%m/%Y %H:%M:%S")))
        print("Envíalas antes de las %s (3 minutos)." % (ahora + timedelta(minutes=3)).strftime("%H:%M:%S"))
        return 0
    consola = a.diagnosticar or a.corregir or a.informe
    if not consola:
        try:
            gui(a.rutas or None)
            return 0
        except ImportError:
            print("Falta la libreria de la interfaz. Instalela una vez con:\n    pip install PySide6-Essentials")
            return 1
    archivos = archivos_de(a.rutas)
    if not archivos:
        print("No se encontraron tramas.")
        return 1
    aprender_de(archivos)
    global CAJERO_BO
    CAJERO_BO = (a.cajero or "").strip()                 # n31: sin --cajero, solo el del mismo folio en el lote
    diags = [diagnosticar(x) for x in archivos]
    imprimir(diags)
    correcciones = []
    if a.corregir:
        sec_n = a.secuencial_inicial or None
        for d in diags:
            if (d.get("fixes") and not d.get("ok")) or a.vaciar_idreq or sec_n:
                fixes = list(OrderedDict.fromkeys(d.get("fixes") or []))
                if sec_n:
                    fixes.append("secuencial=%d" % sec_n)
                    sec_n += 1
                if a.descuento_en_lineas:
                    fixes = ["bo_descuento_lineas" if f == "bo_descuento" else f for f in fixes]
                if a.vaciar_idreq:
                    fixes.append("quitar_idreq")
                salida, hechas, _ = corregir_archivo(d["archivo"], fixes, a.en_sitio)
                if hechas:
                    correcciones.append((d["archivo"], salida, hechas))
                    print("CORREGIDO -> %s: %s" % (salida, "; ".join(hechas)))
    if a.informe:
        docx, htm = generar_informe(diags, a.informe, cliente=a.cliente, ticket=a.ticket, correcciones=correcciones)
        print("INFORME -> %s\n           %s" % (docx, htm))
    return 0


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Doctor de tramas")
    sys.exit(main())
