# -*- coding: utf-8 -*-
"""
armar_kit.py - Arma kit_web/SatcomKit.html (Kit web de Satcom para servidores de clientes).

La página es UN solo archivo: se baja de Zoho WorkDrive y se abre con doble clic en Edge o Chrome,
sin instalar nada y sin internet. No ejecuta nada en el servidor: arma consultas de solo lectura
para SSMS y analiza lo que se pega de vuelta.

Para no tener la lógica dos veces, este script saca de los .py del Centro (al momento de armar):
  - las causas, la regla por país (tabla completa) y los textos de Pendientes y de la brújula,
  - el catálogo del Doctor (con reglas_pais.json) y la regla de Costa Rica (consecutivo usado),
  - el texto para el cliente (cierre.py) y las llaves del mySatcom.config (Diagnóstico),
  - el código para desofuscar tramas de desofuscador.html,
  - casos de prueba con la respuesta de la brújula de Python (la página se autoprueba con ellos).
Cuando cambie una regla: volver a correr  python kit_web\\armar_kit.py  y subir el .html nuevo.

Powered by: Julian Arroyave
"""
import hashlib
import io
import json
import os
import re
import sys
from datetime import datetime

VERSION_KIT = "0.5"                                      # cambio 0.5 (04/12, MARINA): serie 001-00002-01-n y clave de 50 en carpetas; el numero suelto ya no sale dentro de un decimal (hora o monto). 0.4: búsqueda en carpetas flexible (prefijo pegado o solo el número). 0.3: ya se puede escribir la clave (el onkeydown cancelaba las teclas). 0.2 (03/12/2026): pestaña «Carpetas (Simphony)»: busca dentro
                                                         # de los XML de NoAuthorized* la lista del cliente (Marriott, sin PowerShell). 0.1: prototipo

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
PLANTILLA = os.path.join(AQUI, "plantilla_kit.html")
SALIDA = os.path.join(AQUI, "SatcomKit.html")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, RAIZ)

import brujula as BR  # noqa: E402
import cierre as CI  # noqa: E402
import diagnostico_mysatcom as DG  # noqa: E402
import doctor_tramas as DR  # noqa: E402
import pendientes as PN  # noqa: E402
import satcom_theme as ST  # noqa: E402


# --------------------------------------------------------------------------- regex Python -> JS
def rx(patron, flags="i"):
    """{s, f}: el patrón para new RegExp(s, f). Pasa los flags en línea de Python ((?s), (?i)) a flags de JS."""
    p = patron
    while True:
        m = re.match(r"\(\?([aiLmsux]+)\)", p)
        if not m:
            break
        for c in m.group(1):
            if c in "ims" and c not in flags:
                flags += c
        p = p[m.end():]
    if "(?P<" in p or "(?P=" in p:
        raise ValueError("Patrón con sintaxis solo de Python: %s" % patron)
    return {"s": p, "f": flags}


# --------------------------------------------------------------------------- datos
def regla_tabla():
    """La regla por país completa: 'pais|causa|llego|tiene_numero|origen' -> [accion, explicacion]."""
    causas = [c[0] for c in PN.CAUSAS] + ["ya_en_ente", "cr_consec_usado", "cr_consec_otro", "config",
                                          "diferencias_pago", "reintento_auto", "sin_mensaje", "otro"]
    tabla = {}
    for pais in ("EC", "CR", "CO", "BO", "PA", ""):
        for causa in causas:
            for llego in (True, False, None):
                for tn in (True, False):
                    for origen in ("bd", "web"):
                        acc, expl = PN.regla_pais(pais, causa, llego, tiene_numero=tn, origen=origen)
                        tabla["%s|%s|%s|%s|%s" % (pais, causa, llego, tn, origen)] = [acc, expl]
    return tabla


def para_cliente_tabla():
    causas = set(c[0] for c in PN.CAUSAS) | set(CI.CAUSA_CLIENTE) | set(getattr(CI, "TIPO_CLIENTE", {})) | {
        "ya_en_ente", "cr_consec_usado", "cr_consec_otro", "config", "diferencias_pago", "reintento_auto",
        "sin_mensaje", "otro"}
    out = {}
    for causa in sorted(causas):
        for pais in ("EC", "CR", "CO", "BO", "PA", ""):
            out["%s|%s" % (causa, pais)] = BR._para_cliente(causa, pais)
    return out


EJEMPLOS = [
    ("Regla: FAD09a, Rechazo: Fecha de emisión anterior a la fecha de inicio de la autorización de numeración", "", "bd", True),
    ("Execution Timeout Expired. The timeout period elapsed prior to completion of the operation", "EC", "bd", True),
    ("Execution Timeout Expired", "EC", "bd", False),
    ("El número de identificación es inválido", "CO", "bd", True),
    ("CLAVE DE ACCESO REGISTRADA", "EC", "bd", True),
    ("La numeración consecutiva # 00100001010000004567 ya existe en nuestras bases de datos desde el día "
     "2026-11-30 en la clave # 50630112600310213279000100001010000004567100000001, debe generar documentos nuevos "
     "con consecutivos nuevos", "", "bd", True),
    ("La numeración consecutiva # 001 ya existe en nuestras bases de datos desde el día 2026-11-30, debe generar "
     "documentos nuevos con consecutivos nuevos; El código CABYS 1234 no existe en el catálogo vigente", "", "web", True),
    ("La diferencia entre el total de la factura ($273.06) y el total de formas de pago ($325.50) es de $52.44, "
     "excediendo la tolerancia máxima permitida ($5.00). [Mensaje SRI:] 52-ERROR:ERROR EN DIFERENCIAS", "EC", "web", True),
    ("The element 'cabecera' has invalid child element 'codigoDocumentoSector'. List of possible elements "
     "expected: 'usuario'", "BO", "bd", True),
    ("ErrorEnvioAutorizador", "CO", "bd", True),
    ("Rechazado StatusCode 99 Regla: 90 Documento procesado anteriormente", "CO", "bd", True),
    ("No se pudo leer la firma electrónica del emisor (.p12)", "EC", "bd", True),
    ("Secuencial no configurado para el establecimiento 001 punto 002", "CO", "bd", True),
    ("Json Validation Error", "CR", "bd", True),
    ("Comprobante rechazado por el SIN: 1013", "BO", "web", True),
    ("Rechazado por Hacienda", "CR", "simphony", True),
    ("Error desconocido del proveedor", "", "bd", True),
]


def casos_prueba():
    out = []
    for msg, pais, origen, tiene in EJEMPLOS:
        p = BR.analizar_uno(msg, pais, origen, tiene, 1)
        out.append({"entrada": [msg, pais, origen, tiene], "esperado": {
            k: p[k] for k in ("pais", "causa", "titulo_causa", "accion", "titulo_accion", "color", "frase",
                              "gasta_numero", "llego", "pasos", "para_cliente")}
                    | {"especificas": [c for c, _ in p["especificas"]],
                       "herramienta": p["herramienta"][1] if p["herramienta"] else ""}})
    return out


def datos():
    DR.cargar_mensajes()
    genericos = {g[0] for g in DR._GENERICOS}
    return {
        "kit": VERSION_KIT, "armado": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "versiones": {"brujula": BR.VERSION, "pendientes": PN.VERSION, "doctor": DR.VERSION, "diagnostico": DG.VERSION},
        "paises": dict(PN.PAISES), "alias": PN._ALIAS_PAIS, "nombre_pais": dict(BR.NOMBRE_PAIS),
        "pistas": [[p, rx(r)] for p, r in BR.PISTAS_PAIS],
        "causas": [[c, t, rx(r), l] for c, t, r, l in PN.CAUSAS],
        "reintento": rx(PN.REINTENTO_AUTO), "horas_reintento": PN.HORAS_REINTENTO,
        "diferencias": rx(PN.DIFERENCIAS_PAGO),
        "firma_cert": rx(r"firma\s+electr|certificado|\.p12\b|licencia|PendienteValidacion"),
        "mensajes": [[rx(p), c, a, f, p in genericos] for p, c, a, f in DR.MENSAJES],
        "no_reenviar": [rx(p) for p in DR.NO_REENVIAR],
        "requiere_config": [rx(p) for p in DR.REQUIERE_CONFIG],
        "cr_consec": rx(DR.CR_CONSEC_USADO, "is"),
        "regla": regla_tabla(), "para_cliente": para_cliente_tabla(),
        "titulo_accion": dict(PN.TITULO_ACCION), "automaticas": list(PN.AUTOMATICAS),
        "frase": BR.FRASE, "paso_herramienta": BR.PASO_HERRAMIENTA,
        "herramienta": {k: v[1] for k, v in BR.HERRAMIENTA.items()}, "simphony": BR.SIMPHONY[1],
        "llaves_config": [list(x) for x in DG.LLAVES], "conexiones": list(DG.CONEXIONES),
        "pruebas": casos_prueba(),
        "acceso": {"sal": ST._SAL.hex(), "huella": ST._HUELLA, "vueltas": ST._VUELTAS},
        "tema": {k: ST.OSCURO[k] for k in ("canvas", "surface", "surface2", "line", "line_fuerte", "ink_alto", "ink",
                                           "muted", "ayuda", "accent", "accent_hover", "accent_soft", "cta",
                                           "cta_hover", "ok", "ok_soft", "warn", "warn_soft", "bad", "bad_soft", "dato")},
    }


def codigo_desofuscar():
    """El JS de desofuscador.html desde el inflate hasta antes de campo(): Inflate, b64aBytes, gunzip, desofuscar."""
    t = io.open(os.path.join(RAIZ, "desofuscador.html"), encoding="utf-8").read()
    ini = t.index("const Inflate = (() => {")
    fin = t.index("function campo(js, ruta)")
    return t[ini:fin].rstrip()


def armar():
    plantilla = io.open(PLANTILLA, encoding="utf-8").read()
    d = datos()
    html = (plantilla.replace("/*@@DATOS@@*/null", json.dumps(d, ensure_ascii=False).replace("</", "<\\/"))
            .replace("/*@@DESOFUSCAR@@*/", codigo_desofuscar())
            .replace("@@VERSION@@", VERSION_KIT).replace("@@ARMADO@@", d["armado"]))
    io.open(SALIDA, "w", encoding="utf-8", newline="\n").write(html)
    sha = hashlib.sha256(html.encode("utf-8")).hexdigest()
    io.open(os.path.join(AQUI, "SHA256.txt"), "w", encoding="ascii", newline="\r\n").write(
        "%s  SatcomKit.html  (kit %s, %s)\n" % (sha, VERSION_KIT, d["armado"]))
    print("Listo: %s (%d KB, %d casos de prueba). SHA256 %s" % (SALIDA, len(html.encode("utf-8")) // 1024,
                                                                len(d["pruebas"]), sha[:16]))


if __name__ == "__main__":
    armar()
