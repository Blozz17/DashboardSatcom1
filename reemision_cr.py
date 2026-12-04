#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reemision_cr.py - Reemisión de comprobantes de Costa Rica con consecutivo nuevo (Centro de herramientas SatcomLa).

Hacienda no deja reprocesar un comprobante rechazado con el mismo consecutivo ni con la misma clave: hay que
reemitirlo con el siguiente consecutivo libre (y una clave nueva). A mano esto es:
    contar las facturas del Excel del cliente -> avanzar el secuencial en el servidor -> probar en testing ->
    enviar a producción.

Esta herramienta hace la parte que no toca nada (paso 1):
    1. Lee el Excel del cliente (uno o varios bloques: ECODESARROLLO, MARINA...; columnas IdReq, Fecha,
       Identificacion, RazonSocial, TipoDocumento, NumeroComprobante, Estado, ClaveNumerica) y revisa cada fila:
       consecutivo de 20 y clave de 50 que cuadren entre sí, repetidos, aceptados que NO se deben reemitir.
    2. Agrupa por serie (cédula del emisor + sucursal + terminal + tipo) y, con el "siguiente libre" que tú lees
       del servidor, asigna los consecutivos nuevos y la clave nueva de cada uno (vista previa).
    3. Si le das la carpeta con los DTO (Comprobante_<IdReq>.xml bajados de mySatcom), arma los DTO de la
       reemisión: NumeroDocumento nuevo, fecha y hora de Costa Rica, sin los 5 campos de autorización. Pasa cada
       uno por la aduana (Doctor de tramas) y los deja en lotes de 10: 01_PRODUCCION y 01_TESTING (la misma
       reemisión con los datos de testing que pongas: emisor, establecimiento, punto; NumeroDocumento 0000000000).

Paso 2 (v1.2): lee el siguiente libre de cada serie en fiscalDB.dbo.SECUENCIALES (solo lectura) y, con un ensayo
previo y confirmación escrita (AVANZAR), avanza la Secuencia de todas las series en una sola transacción, solo si
sigue donde estaba al asignar. Si este equipo no llega a la BD, arma el T-SQL equivalente para SSMS.
Enviar a testing y a producción lo haces tú en la web de mySatcom con las carpetas 01_TESTING y 01_PRODUCCION. Cada plan queda en reemision_cr_registro.jsonl para
avisar si un consecutivo ya se había usado en una reemisión anterior.

Uso:
    python reemision_cr.py                                     ventana
    python reemision_cr.py --excel reproceso.xlsx              revisa el Excel (consola)
    python reemision_cr.py --excel x.xlsx --siguiente 001-00010-01=18400 --siguiente 001-00005-01=13600 \
                           [--dtos carpeta] [--salida carpeta]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import sys
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERSION = "1.5"                                          # cambio 1.5 (03/12/2026, MARINA): RucEmisor NULL en todas las filas = un solo emisor. 1.4.1 (03/12/2026): conexión (SQL y DSN) desde satcom_core. 1.4, 02/12/2026: la fila del secuencial se elige también por
# RucEmisor = cédula del emisor (Sara); si la serie es de otro emisor, error y no se avanza. Antes 1.3 (01/12/2026): paso 2 también por DSN de ODBC (Sybase del sender
# de Opera CR: generar_secuencial=1, schema_secuencial=FiscalDB.), tabla y columnas configurables
# v1.2: paso 2, lee y avanza fiscalDB.dbo.SECUENCIALES (SQL Server)
# v1.1: copia de testing de cada DTO (01_TESTING)
# v1.0 (30/11/2026): Excel, consecutivos nuevos, clave y DTO de producción

UTC_CR = -6
TAM_LOTE = 10                                            # Satcom deja subir 10 archivos a la vez
REGISTRO = "reemision_cr_registro.jsonl"
ETAPAS_QUE_GASTAN = {"avance", "testing", "produccion"}   # se anotan cuando el número ya salió del servidor
TIPOS_CR = {"01": "Factura electrónica", "02": "Nota de débito", "03": "Nota de crédito", "04": "Tiquete electrónico",
            "08": "Factura de compra", "09": "Factura de exportación", "10": "Recibo de pago"}
# Campos de autorización que se quitan (práctica de tickets, regla cr_num_autorizacion)
CAMPOS_AUTORIZACION = ["EstadoComprobante", "ClaveAcceso", "NumeroAutorizacion", "FechaIN", "FechaAutorizacion"]
RE_ACEPTADO = re.compile(r"acept|autoriz", re.I)
RE_RECHAZADO = re.compile(r"rechaz", re.I)

COLS_EXCEL = OrderedDict([
    ("id_req", [r"^id_?req", r"idrequerimiento"]),
    ("fecha", [r"^fecha"]),
    ("identificacion", [r"^identificaci"]),
    ("razon", [r"razon", r"cliente|nombre"]),
    ("tipo_doc", [r"^tipo_?doc"]),
    ("numero", [r"numero_?comprobante", r"^consecutivo", r"^numero"]),
    ("estado", [r"^estado"]),
    ("clave", [r"clave"]),
])


# ======================================================================= consecutivo y clave
def partes_numero(numero):
    """'00100010010000018333' -> dict(sucursal='001', terminal='00010', tipo='01', consecutivo=18333). None si no son 20 dígitos."""
    n = re.sub(r"\D", "", str(numero or ""))
    if len(n) != 20:
        return None
    return dict(sucursal=n[:3], terminal=n[3:8], tipo=n[8:10], consecutivo=int(n[10:]))


def armar_numero(sucursal, terminal, tipo, consecutivo):
    return "%03d%05d%02d%010d" % (int(sucursal), int(terminal), int(tipo), int(consecutivo))


def partes_clave(clave):
    """Clave numérica de 50: 506 + ddmmaa + cédula (12) + consecutivo (20) + situación (1) + código de seguridad (8)."""
    c = re.sub(r"\D", "", str(clave or ""))
    if len(c) != 50 or not c.startswith("506"):
        return None
    return dict(pais=c[:3], dia=c[3:5], mes=c[5:7], anio=c[7:9], cedula=c[9:21], numero=c[21:41],
                situacion=c[41], seguridad=c[41 + 1:])


def armar_clave(cedula, numero20, fecha, situacion="1", seguridad=None):
    """Clave nueva. 'seguridad' = 8 dígitos; si no se da, uno al azar (Hacienda pide que no se repita)."""
    ced = re.sub(r"\D", "", str(cedula or ""))
    if not ced or len(ced) > 12:
        raise ValueError("Cédula del emisor inválida: %r" % cedula)
    if len(re.sub(r"\D", "", numero20)) != 20:
        raise ValueError("El consecutivo debe tener 20 dígitos: %r" % numero20)
    seguridad = seguridad if seguridad is not None else "%08d" % random.SystemRandom().randrange(10 ** 8)
    if not re.fullmatch(r"\d{8}", str(seguridad)):
        raise ValueError("El código de seguridad debe tener 8 dígitos.")
    return "506%s%s%s%s%s" % (fecha.strftime("%d%m%y"), ced.zfill(12), numero20, situacion, seguridad)


def hora_cr(ahora_utc=None):
    ahora_utc = ahora_utc or datetime.now(timezone.utc)
    return (ahora_utc + timedelta(hours=UTC_CR)).replace(tzinfo=None)


# ======================================================================= Excel
@dataclass
class Comprobante:
    grupo: str
    fila: int
    id_req: str = ""
    fecha: str = ""
    identificacion: str = ""
    razon: str = ""
    tipo_doc: str = ""
    numero: str = ""
    estado: str = ""
    clave: str = ""
    problemas: list = field(default_factory=list)       # impiden reemitirlo
    avisos: list = field(default_factory=list)

    @property
    def partes(self):
        return partes_numero(self.numero)

    @property
    def cedula(self):
        p = partes_clave(self.clave)
        return p["cedula"] if p else ""

    @property
    def serie(self):
        """(cédula del emisor, sucursal, terminal, tipo)."""
        p = self.partes
        return (self.cedula, p["sucursal"], p["terminal"], p["tipo"]) if p else None

    @property
    def ok(self):
        return not self.problemas


def nombre_serie(serie):
    ced, suc, ter, tipo = serie
    return "%s-%s-%s" % (suc, ter, tipo) + (" (emisor %s)" % ced.lstrip("0") if ced else "")


def clave_serie_corta(serie):
    """'001-00010-01': lo que se escribe en --siguiente."""
    return "%s-%s-%s" % serie[1:]


def _norm(c):
    import unicodedata
    t = unicodedata.normalize("NFKD", str(c or "")).encode("ascii", "ignore").decode().strip().lower()
    return re.sub(r"\s+", "_", t)


def _cabecera(fila):
    nombres = [_norm(c) for c in fila]
    hallado = {}
    for campo, patrones in COLS_EXCEL.items():
        for p in patrones:
            j = next((j for j, n in enumerate(nombres) if n and re.search(p, n) and j not in hallado.values()), None)
            if j is not None:
                hallado[campo] = j
                break
    return hallado if ("numero" in hallado and ("clave" in hallado or "id_req" in hallado)) else None


def _fecha_txt(v):
    s = str(v or "").strip()
    if re.fullmatch(r"\d{5}(\.\d+)?", s) and 36526 <= float(s) <= 73051:           # número de serie de Excel
        return (datetime(1899, 12, 30) + timedelta(days=int(float(s)))).strftime("%d/%m/%Y")
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)", s)
    if m:
        return "%s/%s/%s" % (m.group(3), m.group(2), m.group(1))
    return s


def leer_filas(filas):
    """Comprobantes de las filas de la hoja. Un bloque = una fila de título (una sola celda con texto, p. ej.
    ECODESARROLLO) + su fila de encabezados + datos. Si no hay título, el grupo es 'Hoja'."""
    out, cols, grupo = [], None, "Hoja"
    for i, f in enumerate(filas, start=1):
        celdas = [str(c).strip() if c is not None else "" for c in f]
        llenas = [c for c in celdas if c]
        if not llenas:
            continue
        cab = _cabecera(celdas)
        if cab:
            cols = cab
            continue
        if len(llenas) == 1 and not re.search(r"\d{10,}", llenas[0]):
            grupo = llenas[0]
            continue
        if not cols:
            continue
        g = lambda k: celdas[cols[k]] if k in cols and cols[k] < len(celdas) else ""
        c = Comprobante(grupo=grupo, fila=i, id_req=re.sub(r"\D", "", g("id_req")), fecha=_fecha_txt(g("fecha")),
                        identificacion=g("identificacion"), razon=g("razon"), tipo_doc=g("tipo_doc"),
                        numero=g("numero") if _danado(g("numero")) else re.sub(r"\D", "", g("numero")), estado=g("estado"), clave=re.sub(r"\D", "", g("clave")))
        if not (c.numero or c.clave or c.id_req):
            continue
        out.append(c)
    return revisar(out)


def _danado(v):
    return "E+" in str(v).upper()


def revisar(comps):
    """Marca problemas (no se reemite) y avisos en cada comprobante."""
    vistos_num, vistos_id = {}, {}
    for c in comps:
        p = c.partes
        pc = partes_clave(c.clave)
        if not p:
            c.problemas.append("NumeroComprobante no tiene 20 dígitos (%s)%s" % (
                c.numero or "vacío", ": Excel lo guardó como número y perdió dígitos" if _danado(c.numero) else ""))
        elif p["tipo"] not in TIPOS_CR:
            c.avisos.append("Tipo de documento %s desconocido" % p["tipo"])
        if not pc:
            c.problemas.append("ClaveNumerica no es una clave de 50 dígitos de Costa Rica (%s)" % (c.clave or "vacía"))
        elif p and pc["numero"] != c.numero:
            c.problemas.append("La clave trae el consecutivo %s y el Excel dice %s" % (pc["numero"], c.numero))
        if RE_ACEPTADO.search(c.estado or "") and not RE_RECHAZADO.search(c.estado or ""):
            c.problemas.append("Estado '%s': ya está aceptado en Hacienda, no se reemite" % c.estado)
        elif c.estado and not RE_RECHAZADO.search(c.estado):
            c.avisos.append("Estado '%s' (no dice Rechazado): confírmalo en Hacienda antes de reemitir" % c.estado)
        if c.numero:
            if c.numero in vistos_num:
                c.problemas.append("Repetido: el mismo consecutivo está en la fila %d" % vistos_num[c.numero])
            vistos_num.setdefault(c.numero, c.fila)
        if c.id_req:
            if c.id_req in vistos_id:
                c.problemas.append("Repetido: el mismo IdReq está en la fila %d" % vistos_id[c.id_req])
            vistos_id.setdefault(c.id_req, c.fila)
    return comps


def leer_excel(ruta):
    """Comprobantes de todas las hojas del .xlsx (o de un .csv)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import rescate_ftp as RF
    ruta = str(ruta)
    if not ruta.lower().endswith((".xlsx", ".xlsm")):
        return leer_filas(RF.leer_tabla_docs(ruta))
    import zipfile
    with zipfile.ZipFile(ruta) as z:
        n = len([x for x in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", x)])
    comps = []
    for h in range(max(n, 1)):
        filas = [[str(c) for c in f] for f in RF.leer_xlsx(ruta, h)]
        hoja = [c for c in leer_filas(filas)]
        for c in hoja:
            c.problemas, c.avisos = [], []
        comps += hoja
    return revisar(comps)


# ======================================================================= plan
@dataclass
class Asignacion:
    comp: Comprobante
    numero_nuevo: str
    consecutivo_nuevo: int
    clave_nueva: str


def series(comps):
    """OrderedDict serie -> [Comprobante] (solo los que se pueden reemitir), en el orden del Excel."""
    out = OrderedDict()
    for c in comps:
        if c.ok and c.serie:
            out.setdefault(c.serie, []).append(c)
    return out


def _buscar_siguiente(siguientes, serie):
    for k in (serie, clave_serie_corta(serie), nombre_serie(serie)):
        if k in siguientes and str(siguientes[k]).strip() != "":
            return int(str(siguientes[k]).strip())
    return None


def planear(comps, siguientes, ahora=None, registro=None):
    """Asigna consecutivos nuevos por serie. 'siguientes' = {serie o '001-00010-01': siguiente número libre en el
    servidor}. Devuelve dict(asignaciones, avance={serie: (desde, hasta, nuevo_siguiente, cantidad)}, faltan=[serie],
    errores=[texto]). Orden: por fecha original y consecutivo viejo (el más viejo recibe el primero)."""
    ahora = ahora or hora_cr()
    usados = consecutivos_usados(registro) if registro else {}
    asign, avance, faltan, errores = [], OrderedDict(), [], []
    for serie, lista in series(comps).items():
        sig = _buscar_siguiente(siguientes, serie)
        if sig is None:
            faltan.append(serie)
            continue
        if sig <= 0:
            errores.append("%s: el siguiente libre debe ser mayor que 0." % nombre_serie(serie))
            continue
        viejo_max = max(c.partes["consecutivo"] for c in lista)
        if sig <= viejo_max:
            errores.append("%s: el siguiente libre (%d) no puede ser menor o igual que un consecutivo ya usado del Excel "
                           "(%d). Léelo otra vez en el servidor." % (nombre_serie(serie), sig, viejo_max))
            continue
        orden = sorted(lista, key=lambda c: (_fecha_orden(c.fecha), c.partes["consecutivo"]))
        hasta = sig + len(orden) - 1
        choque = sorted(n for n in usados.get(clave_serie_corta(serie) + "|" + serie[0], set()) if sig <= n <= hasta)
        if choque:
            errores.append("%s: %s ya se usaron en una reemisión anterior (ver %s)." % (
                nombre_serie(serie), ", ".join(map(str, choque[:10])), REGISTRO))
            continue
        for k, c in enumerate(orden):
            p = c.partes
            num = armar_numero(p["sucursal"], p["terminal"], p["tipo"], sig + k)
            asign.append(Asignacion(c, num, sig + k, armar_clave(serie[0], num, ahora)))
        avance[serie] = (sig, hasta, hasta + 1, len(orden))
    return dict(asignaciones=asign, avance=avance, faltan=faltan, errores=errores, fecha=ahora)


def _fecha_orden(f):
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", f or "")
    return (int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else (9999, 0, 0)


# ======================================================================= registro (no reutilizar consecutivos)
def ruta_registro(carpeta=None):
    if carpeta:
        return os.path.join(carpeta, REGISTRO)
    try:
        import satcom_sesion as SS
        return SS.ruta(REGISTRO)
    except Exception:
        return os.path.join(os.path.dirname(os.path.abspath(sys.argv[0] or __file__)), REGISTRO)


def consecutivos_usados(ruta):
    """{'001-00010-01|003102132790': {18400, ...}} de las reemisiones registradas."""
    out = {}
    try:
        with open(ruta, encoding="utf-8") as f:
            for linea in f:
                try:
                    d = json.loads(linea)
                except ValueError:
                    continue
                if d.get("etapa") not in ETAPAS_QUE_GASTAN:      # un plan o unos DTO armados no gastan números
                    continue
                for a in d.get("asignaciones", []):
                    p = partes_numero(a.get("nuevo"))
                    if p:
                        k = "%s-%s-%s|%s" % (p["sucursal"], p["terminal"], p["tipo"], a.get("cedula", ""))
                        out.setdefault(k, set()).add(p["consecutivo"])
    except OSError:
        pass
    return out


def registrar(ruta, plan, etapa, nota=""):
    d = {"fecha": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "etapa": etapa, "nota": nota,
         "asignaciones": [{"id_req": a.comp.id_req, "viejo": a.comp.numero, "nuevo": a.numero_nuevo,
                           "clave": a.clave_nueva, "cedula": a.comp.cedula} for a in plan["asignaciones"]]}
    with open(ruta, "a", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False) + "\n")


# ======================================================================= DTO de la reemisión
def _rc():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import reproceso_comprobantes as RC
    return RC


def _tag(texto, tag):
    m = re.search(r"<%s>\s*([^<]*?)\s*</%s>" % (tag, tag), texto)
    return m.group(1) if m else ""


def indexar_dtos(carpeta):
    """{id_req: ruta} y {numero20: ruta} de los Comprobante_*.xml de la carpeta (por nombre y por contenido)."""
    por_id, por_num = {}, {}
    for p in sorted(Path(carpeta).glob("*.xml")):
        try:
            t = _rc().leer(p)[0]
        except (OSError, UnicodeError):
            continue
        if "<Requerimiento" not in t:
            continue
        idr = _tag(t, "IdRequerimiento") or (re.search(r"(\d{15,})", p.stem) or [None, ""])[1]
        if idr:
            por_id.setdefault(idr, p)
        est, pto, cod, nd = (_tag(t, x) for x in ("Establecimiento", "Punto", "Codigo", "NumeroDocumento"))
        try:
            por_num.setdefault(armar_numero(est, pto, cod, nd), p)
        except ValueError:
            pass
        clave = _tag(t, "NumeroAutorizacion") or _tag(t, "ClaveAcceso")
        pc = partes_clave(clave)
        if pc:
            por_num.setdefault(pc["numero"], p)
    return por_id, por_num


def opciones_cr(ahora):
    RC = _rc()
    perfil = RC.PERFILES["CR"]
    return RC.Opciones(fecha=ahora.strftime("%d/%m/%Y"), tags=list(dict.fromkeys(perfil["borrar"] + CAMPOS_AUTORIZACION)),
                       campos_fecha=("FechaEmision",), fechas_si_hay=("FechaEmisionPais", "FechaEmisionFormatoPais"),
                       reemplazo_global=False, hora=ahora, timestamp=False)


RE_TS = re.compile(r"(<Descripcion>\s*Timestamp\s*</Descripcion>\s*<Valor>)([^<]*)(</Valor>)", re.S)


def sellar_timestamp(texto, ahora):
    """Timestamp completo con la hora de Costa Rica (si solo se cambia la fecha puede quedar en el futuro)."""
    return RE_TS.sub(lambda m: m.group(1) + ahora.strftime("%Y-%m-%dT%H:%M:%S") + "-06:00" + m.group(3), texto, count=1)


def dto_reemision(texto, asignacion, ahora):
    """El DTO con el consecutivo nuevo, fecha y hora de Costa Rica y sin los campos de autorización.
    Devuelve (texto_nuevo, problemas)."""
    RC = _rc()
    a = asignacion
    problemas = []
    est, pto, cod, nd = (_tag(texto, x) for x in ("Establecimiento", "Punto", "Codigo", "NumeroDocumento"))
    p = a.comp.partes
    if est and pto and cod:
        try:
            if (int(est), int(pto), int(cod)) != (int(p["sucursal"]), int(p["terminal"]), int(p["tipo"])):
                problemas.append("El DTO es de %s-%s-%s y el Excel dice %s-%s-%s" % (est, pto, cod, p["sucursal"],
                                                                                    p["terminal"], p["tipo"]))
        except ValueError:
            problemas.append("Establecimiento / Punto / Codigo del DTO no son números")
    if nd and nd.isdigit() and int(nd) != p["consecutivo"]:
        problemas.append("El DTO trae NumeroDocumento %s y el Excel %d" % (nd, p["consecutivo"]))
    largo = len(nd) if nd and nd.isdigit() else 10
    nuevo = str(a.consecutivo_nuevo).zfill(largo)
    op = opciones_cr(ahora)
    t = sellar_timestamp(RC.transformar(texto, op, numero=nuevo), ahora)
    if _tag(t, "NumeroDocumento") != nuevo:
        problemas.append("No se pudo poner el NumeroDocumento nuevo (¿falta la etiqueta?)")
    problemas += RC.verificar(t, op)
    return t, problemas


# --- nuevo v1.1: copia de testing. Julian prueba cada DTO en testing.mysatcomla.com con un emisor real activo en
# testing antes de producción: misma reemisión con los datos de testing que se pongan aquí (vacío = queda igual).
CAMPOS_TESTING = ("CodigoEmisor", "RucEmisor", "RazonSocialEmisor", "Establecimiento", "Punto", "NumeroDocumento")
TESTING_DEFECTO = {"NumeroDocumento": "0000000000"}       # 0000000000 = mySatcom asigna el consecutivo de testing
CONFIG = "reemision_cr.json"


def ruta_config():
    return ruta_registro().replace(REGISTRO, CONFIG)


def cargar_testing(ruta=None):
    datos = dict(TESTING_DEFECTO)
    try:
        with open(ruta or ruta_config(), encoding="utf-8") as f:
            d = json.load(f).get("testing") or {}
        datos.update({k: str(v) for k, v in d.items() if k in CAMPOS_TESTING})
    except (OSError, ValueError, AttributeError):
        pass
    return datos


def _leer_config(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def guardar_config(clave, valor, ruta=None):
    """Guarda una sección de reemision_cr.json sin borrar las demás. Nunca guarda claves."""
    ruta = ruta or ruta_config()
    d = _leer_config(ruta)
    d[clave] = valor
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    return ruta


def cargar_conexion(ruta=None):
    """cambio v1.3: + motor (por defecto DSN FiscalDB, el caso del sender de Opera CR) y la sección "secuencial"."""
    d = _leer_config(ruta or ruta_config())
    c = d.get("conexion") or {}
    motor = c.get("motor") if c.get("motor") in MOTORES else "dsn"
    return {"motor": motor, "servidor": str(c.get("servidor", "FiscalDB" if motor == "dsn" and "servidor" not in c else "")),
            "base": str(c.get("base", "") or BASE_SEC), "win_auth": bool(c.get("win_auth", True)),
            "usuario": str(c.get("usuario", "")), "tabla": str(c.get("tabla", "")),
            "secuencial": d.get("secuencial") or {}}


def guardar_testing(datos, ruta=None):
    return guardar_config("testing", {k: str(datos.get(k, "")).strip() for k in CAMPOS_TESTING}, ruta)


def copia_testing(texto, datos):
    """El DTO de producción con los datos de testing (solo los campos con valor; los que no están en el DTO se
    avisan). Devuelve (texto, avisos)."""
    avisos = []
    for campo in CAMPOS_TESTING:
        v = str((datos or {}).get(campo, "") or "").strip()
        if not v:
            continue
        if not re.fullmatch(r"[^<>&]{1,200}", v):
            raise ValueError("Testing: %s tiene caracteres no válidos." % campo)
        texto, n = re.subn(r"(<%s>)[^<]*(</%s>)" % (campo, campo), lambda m: m.group(1) + v + m.group(2), texto, count=1)
        if not n:
            avisos.append("El DTO no trae <%s>: no se pudo poner el de testing" % campo)
    return texto, avisos


def preparar_dtos(plan, carpeta_dtos, salida, ahora=None, tam=TAM_LOTE, aduana=True, testing=None):
    """Arma Reemision_CR_<fecha>/01_PRODUCCION/<serie>/Lote_NN (de a 10), 01_TESTING/<serie>/Lote_NN (la misma
    reemisión con los datos de testing; 'testing' = dict de CAMPOS_TESTING, None = sin copia), 02_REVISAR
    (+ MOTIVOS.txt) y 03_SIN_DTO.txt.
    Nunca toca los originales. Devuelve dict(raiz, listos=[(asig, ruta)], testing=[(asig, ruta)], revisar=[(asig, motivos)],
    sin_dto=[asig], avisos_testing=[texto])."""
    RC = _rc()
    ahora = ahora or plan.get("fecha") or hora_cr()
    por_id, por_num = indexar_dtos(carpeta_dtos)
    raiz = Path(salida) / ("Reemision_CR_%s" % datetime.now().strftime("%Y-%m-%d_%H%M%S"))
    listos, revisar_, sin_dto, de_testing, avisos_t = [], [], [], [], []
    por_serie = OrderedDict()
    for a in plan["asignaciones"]:
        ruta = por_id.get(a.comp.id_req) or por_num.get(a.comp.numero)
        if not ruta:
            sin_dto.append(a)
            continue
        texto = RC.leer(ruta)[0]
        try:
            nuevo, probs = dto_reemision(texto, a, ahora)
            nuevo = RC.declarar_utf8(nuevo)
        except Exception as ex:                          # un DTO raro no tumba el lote
            nuevo, probs = texto, ["No se pudo armar (%s: %s)" % (ex.__class__.__name__, ex)]
        avisos = []
        if aduana and not probs:
            err, avisos = RC.aduana(nuevo)
            probs += err
        nombre = "Comprobante_%s_%s.xml" % (a.comp.id_req or a.comp.numero, a.numero_nuevo[-10:])
        if probs:
            d = raiz / "02_REVISAR"
            d.mkdir(parents=True, exist_ok=True)
            RC.escribir(d / nombre, nuevo, "utf-8", False)
            revisar_.append((a, probs))
        else:
            por_serie.setdefault(a.comp.serie, []).append((a, nombre, nuevo, avisos))
    for serie, items in por_serie.items():
        for k in range(0, len(items), tam):
            lote = "Lote_%02d" % (k // tam + 1)
            d = raiz / "01_PRODUCCION" / clave_serie_corta(serie) / lote
            d.mkdir(parents=True, exist_ok=True)
            for a, nombre, nuevo, avisos in items[k:k + tam]:
                RC.escribir(d / nombre, nuevo, "utf-8", False)
                listos.append((a, d / nombre))
                if testing is not None:
                    dt = raiz / "01_TESTING" / clave_serie_corta(serie) / lote
                    dt.mkdir(parents=True, exist_ok=True)
                    t, av = copia_testing(nuevo, testing)
                    RC.escribir(dt / nombre, t, "utf-8", False)
                    de_testing.append((a, dt / nombre))
                    avisos_t += ["%s: %s" % (nombre, x) for x in av]
    raiz.mkdir(parents=True, exist_ok=True)
    if revisar_:
        (raiz / "02_REVISAR" / "MOTIVOS.txt").write_text("\r\n".join(
            "%s -> %s (IdReq %s)\r\n%s" % (a.comp.numero, a.numero_nuevo, a.comp.id_req, "\r\n".join("    - " + p for p in ps))
            for a, ps in revisar_) + "\r\n", encoding="utf-8")
    if sin_dto:
        (raiz / "03_SIN_DTO.txt").write_text(
            "Falta el DTO de estos comprobantes (bájalo de mySatcom como Comprobante_<IdReq>.xml):\r\n" +
            "\r\n".join("  IdReq %s  %s -> %s" % (a.comp.id_req, a.comp.numero, a.numero_nuevo) for a in sin_dto) + "\r\n",
            encoding="utf-8")
    if avisos_t:
        (raiz / "01_TESTING" / "AVISOS.txt").write_text("\r\n".join(avisos_t) + "\r\n", encoding="utf-8")
    escribir_plan(plan, raiz)
    return dict(raiz=raiz, listos=listos, testing=de_testing, revisar=revisar_, sin_dto=sin_dto, avisos_testing=avisos_t)


# ======================================================================= paso 2: secuenciales en fiscalDB
# nuevo v1.2: en CR el secuencial que se avanza es fiscalDB.dbo.SECUENCIALES (confirmado por Julian 30/11/2026: el
# mysatcom.sender.service apunta a fiscalDB). Mismo criterio que el Reprocesador Simphony (spfdb_get_secuencial):
# Secuencia = el ÚLTIMO número usado; el siguiente libre es Secuencia + 1. Reservar N = Secuencia pasa a Secuencia + N.
# Todo en UNA transacción con UPDLOCK/HOLDLOCK, una sola fila por serie, UPDATE por Id y Secuencia anterior, y además
# la Secuencia tiene que seguir donde estaba cuando se asignaron los consecutivos (si alguien facturó en el medio, nada).
BASE_SEC = "fiscalDB"
COLS_SEC = ("Id", "Tipo", "RucEmisor", "CodigoTipo", "Establecimiento", "Punto", "Secuencia", "ValidarRangos",
            "RangoInicioSecuencia", "RangoFinSecuencia")
SQL_SERIE = ("TRY_CONVERT(int, CodigoTipo) = TRY_CONVERT(int, ?) AND TRY_CONVERT(int, Establecimiento) = TRY_CONVERT(int, ?)"
             " AND TRY_CONVERT(int, Punto) = TRY_CONVERT(int, ?)")


class ErrorSecuencial(RuntimeError):
    pass


def _candado(accion):
    """Candado de solo lectura del Centro (satcom_sesion). Sin satcom_sesion no hay candado."""
    try:
        import satcom_sesion
    except ImportError:
        return
    satcom_sesion.exigir_escritura(accion)


# nuevo v1.3: en el cliente de Opera CR (MARINA) el sender (motor=Sybase) saca el consecutivo de una tabla del esquema
# FiscalDB a la que llega por el DSN de ODBC "FiscalDB". Por DSN no se usa nada propio de SQL Server: se leen las filas,
# se filtra la serie en Python y el UPDATE es por Id y Secuencia anterior (si alguien la movió, no toca nada), todo en
# una transacción (autocommit apagado). Tabla y columnas salen de reemision_cr.json ("secuencial") si son otras.
MOTORES = OrderedDict([("sqlserver", "SQL Server (fiscalDB del Api Integraciones)"), ("dsn", "DSN de ODBC (Sybase del sender)")])
TABLA_DSN = "FiscalDB.SECUENCIALES"
OPCIONALES_SEC = ("Tipo", "RucEmisor", "ValidarRangos", "RangoInicioSecuencia", "RangoFinSecuencia")
RE_IDENT = re.compile(r"^[A-Za-z_][\w]*(\.[A-Za-z_][\w]*){0,2}$")


def config_sec(datos=None):
    """dict(motor, tabla, columnas={lógica: real o ''}). datos = sección "secuencial" de reemision_cr.json."""
    d = dict(datos or {})
    motor = d.get("motor") if d.get("motor") in MOTORES else "sqlserver"
    tabla = str(d.get("tabla") or (TABLA_DSN if motor == "dsn" else "dbo.SECUENCIALES")).strip()
    if not RE_IDENT.match(tabla):
        raise ValueError("Nombre de tabla no válido: %r (ej. FiscalDB.SECUENCIALES)" % tabla)
    cols = {c: c for c in COLS_SEC}
    for k, v in (d.get("columnas") or {}).items():
        if k in cols:
            v = str(v or "").strip()
            if v and not RE_IDENT.match(v):
                raise ValueError("Columna no válida para %s: %r" % (k, v))
            if not v and k not in OPCIONALES_SEC:
                raise ValueError("La columna %s es obligatoria." % k)
            cols[k] = v
    return dict(motor=motor, tabla=tabla, columnas=cols)


def conectar_sec(conn):
    """conn: motor, servidor o dsn, base (fiscalDB), win_auth, usuario, clave."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    if conn.get("motor") == "dsn":                       # cambio v1.4.1: el DSN se abre con el núcleo común
        import satcom_core as SC
        return SC.conectar_dsn(conn.get("dsn") or conn.get("servidor"), conn.get("usuario"), conn.get("clave"))
    import reprocesador_simphony as RS
    if not str(conn.get("servidor") or "").strip():
        raise ValueError("Escribe el servidor SQL donde está fiscalDB.")
    return RS.conectar(dict(conn, base=conn.get("base") or BASE_SEC))


def _ced_norm(v):
    """Cédula solo con dígitos y sin ceros a la izquierda ('3-102-132790' y '003102132790' -> '3102132790')."""
    return re.sub(r"\D", "", str(v or "")).lstrip("0")


def tabla_sin_ruc(cur, cfg=None):
    """nuevo v1.5 (MARINA 03/12/2026): True si NINGUNA fila de la tabla de secuenciales trae RucEmisor
    (instalación de un solo emisor). Solo lectura; ante cualquier duda, False."""
    cfg = cfg or config_sec()
    col = cfg["columnas"].get("RucEmisor")
    if not col:
        return False
    try:
        defecto = cfg["motor"] == "sqlserver" and cfg["tabla"] == "dbo.SECUENCIALES"
        cur.execute("SELECT %s FROM %s%s" % (col, cfg["tabla"], " WITH (NOLOCK)" if defecto else ""))
        filas = cur.fetchall()
        return bool(filas) and all(not _ced_norm(r[0]) for r in filas)
    except Exception:
        return False


def elegir_fila_sec(filas, serie, por_emisor=True, un_emisor=False):
    """La única fila de la serie (CodigoTipo + Establecimiento + Punto) del emisor (RucEmisor = cédula de la clave).
    cambio v1.4 (Sara 02/12/2026): con cédula se filtra SIEMPRE por RucEmisor, no solo cuando hay varias filas.
    Ante la duda no se elige: varias filas -> error; la serie existe pero no para el emisor -> error.
    Sin cédula (o sin columna RucEmisor en la tabla, por_emisor=False) queda el criterio anterior."""
    ced = _ced_norm(serie[0]) if por_emisor else ""
    if ced:
        del_emisor = [f for f in filas if _ced_norm(f.get("RucEmisor")) == ced]
        # nuevo v1.5 (MARINA 03/12/2026): un solo emisor, RucEmisor NULL en TODA la tabla (un_emisor, de tabla_sin_ruc).
        # Entonces vale la fila vacía de la serie (si hay varias, el error de abajo). Una fila vacía suelta no basta.
        if un_emisor and not del_emisor and filas and all(not _ced_norm(f.get("RucEmisor")) for f in filas):
            del_emisor = filas
        if filas and not del_emisor:
            raise ErrorSecuencial("%s: la serie existe en SECUENCIALES (%d fila(s)) pero no para el emisor %s: "
                                  "no se avanza nada." % (nombre_serie(serie), len(filas), ced))
        filas = del_emisor
    if len(filas) != 1:
        raise ErrorSecuencial("%s: coinciden %d filas en SECUENCIALES; debe ser exactamente 1." % (nombre_serie(serie), len(filas)))
    return filas[0]


def _por_emisor(cfg):
    """True si la tabla de secuenciales tiene columna RucEmisor (en la configuración por DSN puede no tenerla)."""
    return bool((cfg or config_sec())["columnas"].get("RucEmisor"))


def _int(v):
    if isinstance(v, bool):
        return int(v)
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _filas_sec(cur, serie, bloqueo=False, cfg=None):
    cfg = cfg or config_sec()
    if cfg["motor"] == "sqlserver" and cfg["tabla"] == "dbo.SECUENCIALES" and cfg["columnas"] == {c: c for c in COLS_SEC}:
        cur.execute("SELECT %s FROM dbo.SECUENCIALES WITH (%s) WHERE %s" % (
            ", ".join(COLS_SEC), "UPDLOCK, HOLDLOCK" if bloqueo else "NOLOCK", SQL_SERIE), (serie[3], serie[1], serie[2]))
        return [dict(zip(COLS_SEC, r)) for r in cur.fetchall()]
    usadas = [c for c in COLS_SEC if cfg["columnas"][c]]       # SQL genérico (Sybase / SQL Anywhere / otra tabla)
    cur.execute("SELECT %s FROM %s" % (", ".join(cfg["columnas"][c] for c in usadas), cfg["tabla"]))
    filas = [dict({c: None for c in COLS_SEC}, **dict(zip(usadas, r))) for r in cur.fetchall()]
    clave = (_int(serie[3]), _int(serie[1]), _int(serie[2]))
    return [f for f in filas if (_int(f["CodigoTipo"]), _int(f["Establecimiento"]), _int(f["Punto"])) == clave]


def _sql_update(cfg):
    c = cfg["columnas"]
    if cfg["motor"] == "sqlserver" and cfg["tabla"] == "dbo.SECUENCIALES" and c == {k: k for k in COLS_SEC}:
        return "UPDATE dbo.SECUENCIALES SET Secuencia = ? WHERE Id = ? AND Secuencia = ?"
    return "UPDATE %s SET %s = ? WHERE %s = ? AND %s = ?" % (cfg["tabla"], c["Secuencia"], c["Id"], c["Secuencia"])


def leer_siguientes_sec(cn, lista_series, cfg=None):
    """Solo lectura: {serie: dict(fila, siguiente=Secuencia+1)} y [errores]."""
    cur, out, errores = cn.cursor(), OrderedDict(), []
    try:
        uno = tabla_sin_ruc(cur, cfg) if _por_emisor(cfg) else False              # nuevo v1.5
        for serie in lista_series:
            try:
                f = elegir_fila_sec(_filas_sec(cur, serie, cfg=cfg), serie, _por_emisor(cfg), uno)
                out[serie] = dict(fila=f, siguiente=int(f["Secuencia"] or 0) + 1)
            except ErrorSecuencial as ex:
                errores.append(str(ex))
    finally:
        cn.rollback()
    return out, errores


def avanzar_secuenciales(cn, plan, ensayo=True, cfg=None):
    """Avanza Secuencia de cada serie del plan: de (desde - 1) a hasta. Todo o nada. ensayo = ROLLBACK.
    Devuelve [dict(serie, id, antes, despues, cantidad)]. Cualquier diferencia = ROLLBACK y ErrorSecuencial."""
    if plan.get("errores") or plan.get("faltan") or not plan.get("avance"):
        raise ErrorSecuencial("El plan tiene errores o series sin siguiente libre: no se avanza nada.")
    if not ensayo:
        _candado("avanzar los secuenciales de la reemisión de Costa Rica")
    cur, hechos = cn.cursor(), []
    try:
        uno = tabla_sin_ruc(cur, cfg) if _por_emisor(cfg) else False              # nuevo v1.5
        for serie, (desde, hasta, nuevo_sig, n) in plan["avance"].items():
            f = elegir_fila_sec(_filas_sec(cur, serie, bloqueo=True, cfg=cfg), serie, _por_emisor(cfg), uno)
            antes = int(f["Secuencia"] or 0)
            if antes != desde - 1:
                raise ErrorSecuencial("%s: el servidor está en Secuencia %d (siguiente libre %d) y el plan empieza en %d. "
                                      "Alguien facturó en el medio: vuelve a leer los siguientes y a asignar." % (
                                          nombre_serie(serie), antes, antes + 1, desde))
            if _int(f["ValidarRangos"]) and _int(f["RangoFinSecuencia"]) is not None and hasta > _int(f["RangoFinSecuencia"]):
                raise ErrorSecuencial("%s: %d pasa el RangoFinSecuencia (%s)." % (nombre_serie(serie), hasta, f["RangoFinSecuencia"]))
            cur.execute(_sql_update(cfg or config_sec()), (hasta, f["Id"], antes))
            if cur.rowcount != 1:
                raise ErrorSecuencial("%s: el secuencial cambió mientras tanto: no se aplicó nada." % nombre_serie(serie))
            hechos.append(dict(serie=serie, id=f["Id"], antes=antes, despues=hasta, cantidad=n))
        if ensayo:
            cn.rollback()
        else:
            cn.commit()
        return hechos
    except Exception:
        cn.rollback()
        raise


def _sql_txt(v):
    return "'" + re.sub(r"[^\w\- ]", "", str(v)) + "'"


def sql_avance(plan, base=BASE_SEC):
    """T-SQL (ASCII) para correr en SSMS si este equipo no llega a la BD: revisa y avanza en UNA transacción, y solo
    si cada serie sigue donde estaba cuando se asignaron los consecutivos."""
    if plan.get("errores") or plan.get("faltan") or not plan.get("avance"):
        raise ValueError("El plan tiene errores o series sin siguiente libre.")
    b = "[%s]" % re.sub(r"[^\w]", "", base or BASE_SEC)
    # cambio v1.4: RucEmisor igual a la cédula (sin guiones/espacios ni ceros a la izquierda), ya no "vacío o termina en"
    serie_sql = lambda s, a="": ("TRY_CONVERT(int, %sCodigoTipo) = %d AND TRY_CONVERT(int, %sEstablecimiento) = %d AND "
                                 "TRY_CONVERT(int, %sPunto) = %d" % (a, int(s[3]), a, int(s[1]), a, int(s[2])))
    # cambio v1.5 (MARINA): la fila con RucEmisor vacío vale solo si NINGUNA fila de la tabla trae cédula (un solo emisor)
    filtro = lambda s: serie_sql(s) + (
        " AND (TRY_CONVERT(decimal(20, 0), REPLACE(REPLACE(RucEmisor, '-', ''), ' ', '')) = %s"
        " OR (NULLIF(LTRIM(RTRIM(RucEmisor)), '') IS NULL AND NOT EXISTS (SELECT 1 FROM %s.dbo.SECUENCIALES x WITH (NOLOCK)"
        " WHERE NULLIF(LTRIM(RTRIM(x.RucEmisor)), '') IS NOT NULL)))" % (_ced_norm(s[0]), b)
        if _ced_norm(s[0]) else "")
    L = ["-- Reemision Costa Rica %s: avance de secuenciales en %s.dbo.SECUENCIALES" % (plan["fecha"].strftime("%d/%m/%Y %H:%M"), b),
         "-- 1) Revisar (solo lectura). Secuencia = ultimo usado; debe coincidir con 'debe estar en'.", ""]
    for s, (desde, hasta, nuevo_sig, n) in plan["avance"].items():
        L.append("SELECT %s AS serie, %d AS debe_estar_en, %d AS queda_en, Id, RucEmisor, CodigoTipo, Establecimiento, Punto, "
                 "Secuencia, ValidarRangos, RangoFinSecuencia FROM %s.dbo.SECUENCIALES WITH (NOLOCK) WHERE %s;" % (
                     _sql_txt(clave_serie_corta(s)), desde - 1, hasta, b, filtro(s)))
    L += ["", "-- 2) Avanzar (todo o nada). Correr solo despues de revisar el paso 1.", "SET XACT_ABORT ON;", "BEGIN TRAN;"]
    for s, (desde, hasta, nuevo_sig, n) in plan["avance"].items():
        L += ["-- %s: %d comprobante(s), consecutivos %d a %d" % (_ascii(nombre_serie(s)), n, desde, hasta),
              "UPDATE %s.dbo.SECUENCIALES WITH (UPDLOCK, HOLDLOCK) SET Secuencia = %d WHERE %s AND Secuencia = %d;" % (
                  b, hasta, filtro(s), desde - 1),
              "IF @@ROWCOUNT <> 1 BEGIN ROLLBACK; RAISERROR('Serie %s no esta en %d (o hay mas de una fila): no se cambio nada.', 16, 1); RETURN; END" % (
                  clave_serie_corta(s), desde - 1)]
    L += ["COMMIT;", "PRINT 'Secuenciales avanzados.';"]
    return "\r\n".join(L) + "\r\n"


def sql_avance_generico(plan, cfg):
    """nuevo v1.3: SQL estándar (Sybase / SQL Anywhere / ASE) para correrlo a mano por el DSN si la herramienta no
    conecta. Cada UPDATE solo toca la fila si la Secuencia sigue donde estaba: si alguno dice 0 filas, ROLLBACK."""
    if plan.get("errores") or plan.get("faltan") or not plan.get("avance"):
        raise ValueError("El plan tiene errores o series sin siguiente libre.")
    c, t = cfg["columnas"], cfg["tabla"]
    filtro = lambda s: "CAST(%s AS INT) = %d AND CAST(%s AS INT) = %d AND CAST(%s AS INT) = %d" % (
        c["CodigoTipo"], int(s[3]), c["Establecimiento"], int(s[1]), c["Punto"], int(s[2]))
    L = ["-- Reemision Costa Rica %s: avance de secuenciales en %s (por DSN, sin autocommit)" % (
        plan["fecha"].strftime("%d/%m/%Y %H:%M"), t),
         "-- 1) Revisar (solo lectura): cada serie debe dar UNA fila con %s = 'debe estar en'." % c["Secuencia"], ""]
    for s, (desde, hasta, nuevo_sig, n) in plan["avance"].items():
        L.append("SELECT '%s' AS serie, %d AS debe_estar_en, %d AS queda_en, * FROM %s WHERE %s;" % (
            clave_serie_corta(s), desde - 1, hasta, t, filtro(s)))
    L += ["", "-- 2) Avanzar. Cada UPDATE debe decir 1 fila. Si alguno dice 0 o mas de 1: ROLLBACK; y no sigas.",
          "--    Si todos dicen 1 fila: COMMIT;"]
    for s, (desde, hasta, nuevo_sig, n) in plan["avance"].items():
        L += ["-- %s: %d comprobante(s), consecutivos %d a %d" % (_ascii(nombre_serie(s)), n, desde, hasta),
              "UPDATE %s SET %s = %d WHERE %s AND %s = %d;" % (t, c["Secuencia"], hasta, filtro(s), c["Secuencia"], desde - 1)]
    L += ["-- COMMIT;   (quita el -- solo si todos dijeron 1 fila)"]
    return "\r\n".join(L) + "\r\n"


def _ascii(t):
    import unicodedata
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode("ascii")


# ======================================================================= salidas
def tabla_plan(plan):
    filas = []
    for a in plan["asignaciones"]:
        c = a.comp
        filas.append([c.grupo, c.id_req, c.fecha, c.razon, c.numero, a.numero_nuevo, a.clave_nueva])
    return ["Grupo", "IdReq", "Fecha original", "Cliente", "Consecutivo viejo", "Consecutivo nuevo", "Clave nueva"], filas


def escribir_plan(plan, carpeta):
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    cab, filas = tabla_plan(plan)
    with open(carpeta / "PLAN_reemision.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(cab)
        for fila in filas:
            w.writerow(["'" + x if re.fullmatch(r"\d{12,}", str(x)) else x for x in fila])   # Excel no los redondea
    (carpeta / "RESUMEN.txt").write_text(resumen(plan), encoding="utf-8")
    return carpeta / "PLAN_reemision.csv"


def resumen(plan):
    """Texto corto para el ticket / captura."""
    L = ["Reemisión Costa Rica (%s hora CR)" % plan["fecha"].strftime("%d/%m/%Y %H:%M"), ""]
    for serie, (desde, hasta, nuevo_sig, n) in plan["avance"].items():
        L.append("Serie %s: %d comprobante(s) -> consecutivos %d a %d. El secuencial del servidor debe quedar con "
                 "siguiente libre = %d." % (nombre_serie(serie), n, desde, hasta, nuevo_sig))
    for serie in plan["faltan"]:
        L.append("Serie %s: falta el siguiente libre del servidor." % nombre_serie(serie))
    for e in plan["errores"]:
        L.append("ERROR: " + e)
    L.append("")
    for a in plan["asignaciones"]:
        L.append("  %s  %s -> %s" % (a.comp.id_req, a.comp.numero, a.numero_nuevo))
    return "\r\n".join(L) + "\r\n"


def informe_excel(comps):
    """Resumen de la revisión del Excel (consola y ventana)."""
    ok = [c for c in comps if c.ok]
    L = ["%d comprobante(s) en el Excel: %d se pueden reemitir, %d no." % (len(comps), len(ok), len(comps) - len(ok))]
    for serie, lista in series(comps).items():
        nums = sorted(c.partes["consecutivo"] for c in lista)
        L.append("  Serie %s: %d (grupo %s; consecutivos viejos %d a %d)" % (
            nombre_serie(serie), len(lista), ", ".join(sorted({c.grupo for c in lista})), nums[0], nums[-1]))
    for c in comps:
        for p in c.problemas:
            L.append("  NO fila %d (%s): %s" % (c.fila, c.numero or c.id_req, p))
        for p in c.avisos:
            L.append("  Aviso fila %d (%s): %s" % (c.fila, c.numero or c.id_req, p))
    return "\n".join(L)


# ======================================================================= consola
def _leer_siguientes(lista):
    out = {}
    for x in lista or []:
        m = re.fullmatch(r"\s*(\d{3}-\d{5}-\d{2})\s*=\s*(\d+)\s*", x)
        if not m:
            raise ValueError("--siguiente va así: 001-00010-01=18400 (sucursal-terminal-tipo=siguiente libre)")
        out[m.group(1)] = int(m.group(2))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Reemisión de comprobantes de Costa Rica con consecutivo nuevo")
    ap.add_argument("--excel", help="Excel del cliente con los rechazados")
    ap.add_argument("--siguiente", action="append", help="001-00010-01=18400: siguiente libre de esa serie en el servidor")
    ap.add_argument("--dtos", help="carpeta con los Comprobante_<IdReq>.xml bajados de mySatcom")
    ap.add_argument("--salida", help="dónde dejar la carpeta Reemision_CR_<fecha> (por defecto, junto al Excel)")
    ap.add_argument("--sql", action="store_true", help="imprime el T-SQL para avanzar fiscalDB.dbo.SECUENCIALES (no lo corre)")
    ap.add_argument("--sin-animacion", action="store_true")
    a = ap.parse_args(argv)
    if not a.excel:
        return gui(a.sin_animacion)
    comps = leer_excel(a.excel)
    print(informe_excel(comps))
    try:
        sig = _leer_siguientes(a.siguiente)
    except ValueError as ex:
        print("Error:", ex)
        return 2
    if not sig:
        print("\nPara asignar los consecutivos nuevos agrega --siguiente por serie (lo lees en el servidor).")
        return 0
    plan = planear(comps, sig)
    print("\n" + resumen(plan))
    if plan["errores"]:
        return 1
    if a.sql:
        print(sql_avance(plan))
        return 0
    salida = a.salida or os.path.dirname(os.path.abspath(a.excel))
    if a.dtos:
        r = preparar_dtos(plan, a.dtos, salida, testing=cargar_testing())
        print("Listos: %d · Revisar: %d · Sin DTO: %d -> %s" % (len(r["listos"]), len(r["revisar"]), len(r["sin_dto"]), r["raiz"]))
    else:
        print("Plan:", escribir_plan(plan, Path(salida) / ("Reemision_CR_%s" % datetime.now().strftime("%Y-%m-%d_%H%M%S"))))
    return 0


# ======================================================================= ventana
def gui(sin_animacion=False):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                                   QLineEdit, QMainWindow,
                                   QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                                   QVBoxLayout, QWidget)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import satcom_theme as ST
    except Exception:
        ST = None
    app = QApplication.instance() or QApplication(sys.argv)
    QSS = """
    QWidget { font-size: 13px; }
    #titulo { font-size: 26px; font-weight: 600; }
    #suave { color: gray; }
    QPlainTextEdit { font-family: Consolas, 'Cascadia Mono', monospace; font-size: 12px; }
    """
    QSS_TEMA = """
    QComboBox { background: @surface2; color: @ink; border: 1px solid @line; border-radius: 6px; padding: 6px 10px; min-height: 18px; }
    QComboBox:hover { border-color: @line_fuerte; }
    QComboBox:focus, QComboBox:on { border-color: @accent; }
    QComboBox::drop-down { border: none; width: 22px; }
    QComboBox QAbstractItemView { background: @surface2; color: @ink; border: 1px solid @line_fuerte; outline: none;
                                  selection-background-color: @accent_soft; selection-color: @ink_alto; }
    """
    if ST:
        ST.preparar(app)
        app.setStyleSheet(ST.hoja(QSS + QSS_TEMA))
    else:
        app.setStyleSheet(QSS)

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Reemisión Costa Rica  v%s" % VERSION)
            self.comps, self.plan = [], None
            w = QWidget()
            self.setCentralWidget(w)
            col = QVBoxLayout(w)
            col.setContentsMargins(28, 20, 28, 14)
            col.addWidget(QLabel("Reemisión Costa Rica", objectName="titulo"))
            col.addWidget(QLabel("Hacienda no deja reprocesar: cada comprobante rechazado sale con el siguiente consecutivo "
                                 "y una clave nueva. Excel -> siguiente libre (servidor) -> consecutivos nuevos -> DTO de "
                                 "testing y producción -> avanzar secuenciales (con ensayo y confirmación).", objectName="suave", wordWrap=True))
            f = QHBoxLayout()
            self.e_excel = QLineEdit(placeholderText="Excel del cliente (IdReq, NumeroComprobante, ClaveNumerica...)")
            b = QPushButton("Excel…", objectName="secundario")
            b.clicked.connect(self.elegir_excel)
            f.addWidget(self.e_excel, 1)
            f.addWidget(b)
            self.e_dtos = QLineEdit(placeholderText="Carpeta con los DTO bajados de mySatcom (Comprobante_<IdReq>.xml) — opcional")
            b2 = QPushButton("Carpeta DTO…", objectName="secundario")
            b2.clicked.connect(self.elegir_dtos)
            f.addWidget(self.e_dtos, 1)
            f.addWidget(b2)
            col.addLayout(f)
            ft = QHBoxLayout()                                       # nuevo v1.1: datos de testing
            ft.addWidget(QLabel("Datos de testing:", objectName="suave"))
            guardados = cargar_testing()
            self.e_test = {}
            for campo in CAMPOS_TESTING:
                e = QLineEdit(guardados.get(campo, ""), placeholderText=campo)
                e.setToolTip("%s en la copia de testing. Vacío = igual que producción." % campo +
                             (" 0000000000 = mySatcom asigna el consecutivo de testing." if campo == "NumeroDocumento" else ""))
                self.e_test[campo] = e
                ft.addWidget(e, 2 if campo == "RazonSocialEmisor" else 1)
            col.addLayout(ft)
            fc = QHBoxLayout()                                       # nuevo v1.2: conexión a fiscalDB (paso 2)
            fc.addWidget(QLabel("Secuencial:", objectName="suave"))
            cx = cargar_conexion()
            self._sec_extra = cx["secuencial"]
            self.c_motor = QComboBox()                               # nuevo v1.3: SQL Server o DSN (Sybase)
            for k, n in MOTORES.items():
                self.c_motor.addItem(n, k)
            self.c_motor.setCurrentIndex(list(MOTORES).index(cx["motor"]))
            fc.addWidget(self.c_motor, 2)
            self.e_srv = QLineEdit(cx["servidor"], placeholderText="Servidor SQL o nombre del DSN (ej. FiscalDB)")
            self.e_base = QLineEdit(cx["base"], placeholderText="Base")
            self.e_tabla = QLineEdit(cx["tabla"], placeholderText="Tabla (vacío = FiscalDB.SECUENCIALES)")
            self.e_tabla.setToolTip("Por DSN: la tabla del secuencial en el Sybase (schema_secuencial del sender + tabla)")
            self.c_win = QCheckBox("Windows")
            self.c_win.setChecked(cx["win_auth"])
            self.e_usr = QLineEdit(cx["usuario"], placeholderText="Usuario SQL")
            self.e_clave = QLineEdit(placeholderText="Clave (solo en memoria)")
            self.e_clave.setEchoMode(QLineEdit.EchoMode.Password)
            for wdg, k in ((self.e_srv, 2), (self.e_base, 1), (self.e_tabla, 2), (self.c_win, 0), (self.e_usr, 1),
                           (self.e_clave, 1)):
                fc.addWidget(wdg, k)

            def cambio_motor(_=0):
                dsn = self.c_motor.currentData() == "dsn"
                self.e_base.setVisible(not dsn)
                self.c_win.setVisible(not dsn)
                self.e_tabla.setVisible(dsn)
                self.e_usr.setPlaceholderText("Usuario (vacío = el del DSN)" if dsn else "Usuario SQL")
            self.c_motor.currentIndexChanged.connect(cambio_motor)
            cambio_motor()
            bl = QPushButton("Leer siguientes", objectName="secundario")
            bl.setToolTip("Solo lectura: trae Secuencia + 1 de cada serie de la tabla del secuencial")
            bl.clicked.connect(self.leer_sec)
            fc.addWidget(bl)
            col.addLayout(fc)
            sp = QSplitter(Qt.Orientation.Vertical)
            arriba = QWidget()
            ca = QVBoxLayout(arriba)
            ca.setContentsMargins(0, 0, 0, 0)
            ca.addWidget(QLabel("Series: escribe el SIGUIENTE número libre que ves en el servidor para cada una", objectName="suave"))
            self.t_series = QTableWidget(0, 4)
            self.t_series.setHorizontalHeaderLabels(["Serie (sucursal-terminal-tipo)", "Emisor", "Cantidad", "Siguiente libre en el servidor"])
            self.t_series.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            self.t_series.setMaximumHeight(170)
            ca.addWidget(self.t_series)
            self.t_plan = QTableWidget(0, 7)
            self.t_plan.setHorizontalHeaderLabels(tabla_plan({"asignaciones": []})[0])
            self.t_plan.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            ca.addWidget(self.t_plan, 1)
            sp.addWidget(arriba)
            self.log = QPlainTextEdit(readOnly=True)
            sp.addWidget(self.log)
            sp.setSizes([520, 200])
            col.addWidget(sp, 1)
            fila = QHBoxLayout()
            for texto, fn, nombre in (("1 · Revisar Excel", self.revisar, "secundario"),
                                      ("2 · Asignar consecutivos", self.asignar, "secundario"),
                                      ("3 · Armar DTO de la reemisión", self.armar, "primario"),
                                      ("4 · Avanzar secuenciales", self.avanzar, "secundario"),
                                      ("Copiar SQL", self.copiar_sql, "secundario"),
                                      ("Copiar resumen", self.copiar, "secundario")):
                bb = QPushButton(texto, objectName=nombre)
                bb.clicked.connect(fn)
                fila.addWidget(bb)
            fila.addStretch(1)
            fila.addWidget(QLabel("Powered by: Julian Arroyave", objectName="suave"))
            col.addLayout(fila)
            if ST:
                ST.pulir(self)

        def escribir(self, t):
            self.log.appendPlainText(t)

        def elegir_excel(self):
            r, _ = QFileDialog.getOpenFileName(self, "Excel del cliente", "", "Excel o CSV (*.xlsx *.xlsm *.csv *.txt)")
            if r:
                self.e_excel.setText(r)
                self.revisar()

        def elegir_dtos(self):
            r = QFileDialog.getExistingDirectory(self, "Carpeta con los DTO")
            if r:
                self.e_dtos.setText(r)

        def revisar(self):
            ruta = self.e_excel.text().strip()
            if not ruta:
                return self.escribir("Elige el Excel.")
            try:
                self.comps = leer_excel(ruta)
            except Exception as ex:
                return self.escribir("No se pudo leer el Excel: %s" % ex)
            self.log.clear()
            self.escribir(informe_excel(self.comps))
            ss = series(self.comps)
            self.t_series.setRowCount(len(ss))
            for i, (serie, lista) in enumerate(ss.items()):
                for j, v in enumerate((clave_serie_corta(serie), serie[0].lstrip("0") + "  " + ", ".join(sorted({c.grupo for c in lista})),
                                       str(len(lista)))):
                    it = QTableWidgetItem(v)
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    it.setData(Qt.ItemDataRole.UserRole, serie)
                    self.t_series.setItem(i, j, it)
                self.t_series.setItem(i, 3, QTableWidgetItem(""))
            self.plan = None
            self.t_plan.setRowCount(0)

        def asignar(self):
            if not self.comps:
                self.revisar()
            sig = {}
            for i in range(self.t_series.rowCount()):
                serie = self.t_series.item(i, 0).data(Qt.ItemDataRole.UserRole)
                v = (self.t_series.item(i, 3).text() if self.t_series.item(i, 3) else "").strip()
                if v and not v.isdigit():
                    return self.escribir("Serie %s: el siguiente libre debe ser un número." % clave_serie_corta(serie))
                if v:
                    sig[serie] = int(v)
            self.plan = planear(self.comps, sig, registro=ruta_registro())
            cab, filas = tabla_plan(self.plan)
            self.t_plan.setRowCount(len(filas))
            for i, fila in enumerate(filas):
                for j, v in enumerate(fila):
                    self.t_plan.setItem(i, j, QTableWidgetItem(str(v)))
            self.escribir("\n" + resumen(self.plan))

        def armar(self):
            if not self.plan or not self.plan["asignaciones"]:
                return self.escribir("Primero asigna los consecutivos (paso 2).")
            if self.plan["errores"] or self.plan["faltan"]:
                return self.escribir("Corrige los errores / series sin siguiente libre antes de armar.")
            dtos = self.e_dtos.text().strip()
            salida = os.path.dirname(os.path.abspath(self.e_excel.text().strip()))
            if not dtos:
                r = escribir_plan(self.plan, Path(salida) / ("Reemision_CR_%s" % datetime.now().strftime("%Y-%m-%d_%H%M%S")))
                registrar(ruta_registro(), self.plan, "plan")
                return self.escribir("Sin carpeta de DTO: dejé solo el plan en %s" % r)
            datos_t = {k: e.text().strip() for k, e in self.e_test.items()}
            try:
                guardar_testing(datos_t)
            except OSError as ex:
                self.escribir("No se pudieron guardar los datos de testing: %s" % ex)
            try:
                r = preparar_dtos(self.plan, dtos, salida, testing=datos_t)
            except ValueError as ex:
                return self.escribir(str(ex))
            registrar(ruta_registro(), self.plan, "dto")
            self.escribir("Producción: %d · Testing: %d · Revisar: %d · Sin DTO: %d\nCarpeta: %s" % (
                len(r["listos"]), len(r["testing"]), len(r["revisar"]), len(r["sin_dto"]), r["raiz"]))
            for x in r["avisos_testing"]:
                self.escribir("  Testing: " + x)
            for a, ps in r["revisar"]:
                self.escribir("  Revisar %s: %s" % (a.comp.numero, "; ".join(ps)))
            try:
                os.startfile(str(r["raiz"]))                 # Windows
            except Exception:
                pass

        def copiar(self):
            QApplication.clipboard().setText(resumen(self.plan) if self.plan else self.log.toPlainText())
            self.escribir("Copiado.")

        # ---- nuevo v1.2: paso 2 (fiscalDB.dbo.SECUENCIALES)
        def _cfg(self):
            motor = self.c_motor.currentData()
            extra = dict(self._sec_extra)
            extra.update(motor=motor, tabla=self.e_tabla.text().strip() if motor == "dsn" else "")
            return config_sec(extra)

        def _conexion(self):
            c = {"motor": self.c_motor.currentData(), "servidor": self.e_srv.text().strip(),
                 "base": self.e_base.text().strip() or BASE_SEC, "win_auth": self.c_win.isChecked(),
                 "usuario": self.e_usr.text().strip(), "tabla": self.e_tabla.text().strip()}
            try:
                guardar_config("conexion", c)                    # sin la clave
            except OSError:
                pass
            self._config = self._cfg()
            return conectar_sec(dict(c, clave=self.e_clave.text()))

        def leer_sec(self):
            if not self.comps:
                self.revisar()
            ss = list(series(self.comps))
            if not ss:
                return self.escribir("No hay series para leer.")
            try:
                cn = self._conexion()
                try:
                    leidos, errores = leer_siguientes_sec(cn, ss, cfg=self._config)
                finally:
                    cn.close()
            except Exception as ex:
                return self.escribir("No se pudo leer el secuencial: %s" % ex)
            for i in range(self.t_series.rowCount()):
                serie = self.t_series.item(i, 0).data(Qt.ItemDataRole.UserRole)
                if serie in leidos:
                    self.t_series.setItem(i, 3, QTableWidgetItem(str(leidos[serie]["siguiente"])))
            for serie, d in leidos.items():
                self.escribir("%s: Secuencia %s (Id %s) -> siguiente libre %d" % (
                    nombre_serie(serie), d["fila"]["Secuencia"], d["fila"]["Id"], d["siguiente"]))
            for e in errores:
                self.escribir("ERROR: " + e)
            self.plan = None
            self.escribir("Ahora: 2 · Asignar consecutivos.")

        def avanzar(self):
            p = self.plan
            if not p or not p["asignaciones"] or p["errores"] or p["faltan"]:
                return self.escribir("Primero asigna los consecutivos sin errores (paso 2).")
            try:
                cn = self._conexion()
            except Exception as ex:
                return self.escribir("No se pudo conectar: %s. Usa «Copiar SQL» y córrelo a mano (SSMS o Interactive SQL)." % ex)
            try:
                prueba = avanzar_secuenciales(cn, p, ensayo=True, cfg=self._config)
                detalle = "\n".join("  %s: Secuencia %d -> %d (%d números, Id %s)" % (
                    nombre_serie(h["serie"]), h["antes"], h["despues"], h["cantidad"], h["id"]) for h in prueba)
                self.escribir("Ensayo OK (nada cambió):\n" + detalle)
                texto, ok = QInputDialog.getText(
                    self, "Avanzar secuenciales: cambio REAL",
                    "Esto cambia %s y NO se puede deshacer sin romper la numeración:\n\n%s\n\n"
                    "Escribe AVANZAR para seguir." % (self._config["tabla"], detalle))
                if not ok or texto.strip().upper() != "AVANZAR":
                    return self.escribir("Cancelado: no se avanzó nada.")
                hechos = avanzar_secuenciales(cn, p, ensayo=False, cfg=self._config)
            except Exception as ex:
                return self.escribir("No se avanzó nada: %s" % ex)
            finally:
                cn.close()
            registrar(ruta_registro(), p, "avance", nota="; ".join("%s %d->%d" % (
                clave_serie_corta(h["serie"]), h["antes"], h["despues"]) for h in hechos))
            self.escribir("Secuenciales avanzados:\n" + "\n".join("  %s: %d -> %d" % (
                nombre_serie(h["serie"]), h["antes"], h["despues"]) for h in hechos) +
                "\nSigue: carga 01_TESTING en testing y, si autoriza, 01_PRODUCCION en producción.")

        def copiar_sql(self):
            try:
                if self.c_motor.currentData() == "dsn":                # nuevo v1.3: SQL estándar para el Sybase
                    texto = sql_avance_generico(self.plan or {}, self._cfg())
                else:
                    texto = sql_avance(self.plan or {}, self.e_base.text().strip() or BASE_SEC)
                QApplication.clipboard().setText(texto)
            except ValueError as ex:
                return self.escribir(str(ex))
            self.escribir("SQL copiado: corre primero el paso 1 (revisar) y luego el 2 (avanzar).")

    v = Ventana()
    v.resize(1200, 800)
    v.showMaximized()
    return app.exec()


if __name__ == "__main__":
    if len(sys.argv) == 1:                               # la ventana pide la clave, como los demás módulos
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import satcom_theme as _acceso
        except ImportError:
            sys.exit("Falta satcom_theme.py junto a este archivo: sin él no se puede validar el acceso.")
        _acceso.exigir_clave_o_salir("Reemisión Costa Rica")
    sys.exit(main())
