# -*- coding: utf-8 -*-
"""
cr_reemision_nucleo.py - Núcleo de la reemisión de Costa Rica (sin ventana): Excel, plan de consecutivos, claves de 50,
DTO en lotes de 10, avance de secuenciales (ensayo por defecto) y T-SQL.

Se sacó de reemision_cr.py el 15/12/2026 SIN cambiar comportamiento: reemision_cr.py lo importa de aquí y el Reprocesador
de tramas (pestaña Costa Rica) lo usa también. Ver reemision_cr.py para la explicación completa del flujo.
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

VERSION = "1.0"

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
