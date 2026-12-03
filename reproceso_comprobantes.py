#!/usr/bin/env python3
"""
reproceso_comprobantes.py

Interfaz visual para dejar listo un lote de XML de comprobantes (FLIP/mySatcom,
Ecuador) antes de reenviarlo:

  - Cambia la fecha de emisión (FechaEmision, FechaEmisionPais,
    FechaEmisionFormatoPais) y la del campo adicional Timestamp.
  - Borra los campos de reproceso (EstadoComprobante, ClaveAcceso, FechaIN,
    FechaAutorizacion, y los que agregues).
  - No toca el bloque <DocumentosAsociados> de las notas de crédito.
  - Opcional: cambia el <NumeroDocumento> de los archivos que elijas.
  - Muestra qué líneas cambian en cada archivo antes de escribir nada,
    guarda un respaldo y verifica el resultado.

Requisito (una sola vez):
    pip install PySide6-Essentials

Uso:
    python reproceso_comprobantes.py
    python reproceso_comprobantes.py "C:\\ruta\\carpeta"
    python reproceso_comprobantes.py --sin-animacion      (equipos lentos o escritorio remoto)

La ventana sigue el flujo de trabajo: arriba la carpeta del lote; a la izquierda
1) fecha, 2) campos que se borran y 3) opciones; al centro el lote con su resumen
y el detalle de cada archivo; abajo, el botón para aplicar.

Tema: si satcom_theme.py está junto a este archivo, usa el tema compartido Midnight Gold.
"""

from __future__ import annotations

VERSION = "3.3"                                          # cambio 30/11/2026: Bolivia sella también FechaEmisionPais y
# FechaEmisionFormatoPais (si traen fecha); la aduana compara con la hora del país y no suma pagos sin monto
# cambio v3.2: tema El Diablo (CTA rojo)

import codecs
import csv
import difflib
import fnmatch
import html
import os
import re
import shutil
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# ════════════════════════════════════════════════════════════════════════════
#  LÓGICA (no depende de la interfaz)
# ════════════════════════════════════════════════════════════════════════════

# Ecuador: 17/09/2026  ·  Costa Rica y otros: 2026-11-10T13:24:46.235
FECHA = r"\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}"
CAMPOS_FECHA = ("FechaEmision", "FechaEmisionPais", "FechaEmisionFormatoPais")
RE_DOC_ASOCIADOS = re.compile(r"<DocumentosAsociados\b.*?</DocumentosAsociados\s*>", re.S)
RE_TIMESTAMP = re.compile(
    r"(<Descripcion>\s*Timestamp\s*</Descripcion>\s*<Valor>\s*)(\d{4}-\d{2}-\d{2})", re.S)
RE_NUMERO = re.compile(r"(<NumeroDocumento>\s*)([^<]*?)(\s*</NumeroDocumento>)")
RE_NOMBRE_TAG = re.compile(r"^[A-Za-z_][\w.\-]*$")

TAGS_BASE = ["EstadoComprobante", "ClaveAcceso", "FechaIN", "FechaAutorizacion"]
TAGS_OPCIONALES = ["NumeroAutorizacion"]
TIPOS = {"01": "Factura", "03": "Liquidación", "04": "Nota de crédito",
         "05": "Nota de débito", "06": "Guía de remisión", "07": "Retención"}

PENDIENTE, LISTO, REVISAR = "pendiente", "listo", "revisar"

# Reglas de reproceso por país (las que ya se confirmaron en tickets y en el Doctor de tramas).
#   borrar:     campos que se quitan del XML          opcionales: se ofrecen apagados
#   vaciar:     campos que quedan vacíos (<Cufe />)   fechas:     campos de fecha que se actualizan
#   global_:    la fecha vieja se cambia en todo el XML (como Buscar/Reemplazar), no solo en los campos
#   hora:       además de la fecha se pone la hora actual del país (Bolivia), con su desfase UTC
#   fechas_si_hay: campos de fecha que se actualizan solo si traen una fecha real (no se exigen ni se completan)
#   numero:     se ofrece cambiar el N° de documento   reglas: lo que hay que tener presente
PERFILES = {
    "EC": dict(nombre="Ecuador", ente="SRI", borrar=TAGS_BASE, opcionales=["NumeroAutorizacion"], vaciar=[],
               fechas=CAMPOS_FECHA, global_=True, hora=None, numero=True,
               reglas=["Procesar debe ir en true: en false la clave se genera pero no se transmite",
                       "Cada <Detalle> con su bloque <Impuestos>, incluso al 0 %",
                       "NC: DocumentosAsociados con <Codigo>01</Codigo> y el N° de la factura original"]),
    "CR": dict(nombre="Costa Rica", ente="Hacienda", borrar=TAGS_BASE + ["NumeroAutorizacion"], opcionales=[],
               vaciar=[], fechas=CAMPOS_FECHA, global_=True, hora=None, numero=True,
               reglas=["Valida primero en testing y luego pasa a producción",
                       "En testing cada XML lleva el siguiente consecutivo: no se reutiliza ni se reintenta",
                       "Cada línea con su CodigoAuxiliar (CABYS)"]),
    "CO": dict(nombre="Colombia", ente="DIAN", borrar=TAGS_BASE, opcionales=[], vaciar=["Cufe"],
               fechas=("FechaEmision", "FechaEmisionFormatoPais"), global_=False, hora=None, numero=False,
               reglas=["El Cufe queda vacío para que mySatcom lo recalcule",
                       "FechaEmisionPais viaja fija (01/01/0001): no se toca",
                       "Prefijo y resolución vigentes (vista Hoteles del dashboard)"]),
    "BO": dict(nombre="Bolivia", ente="SIN", borrar=["EstadoComprobante", "FechaIN", "FechaAutorizacion"],
               opcionales=[], vaciar=["Cuf", "Cufd", "ClaveAcceso"], fechas=("FechaEmision",), global_=False,
               fechas_si_hay=("FechaEmisionPais", "FechaEmisionFormatoPais"),   # 30/11/2026: el SIN usa FechaEmisionPais
               hora=-4, numero=False,
               reglas=["FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais con la hora actual de Bolivia (UTC-4); "
                       "se sella al aplicar",
                       "El SIN da 3 minutos: envía apenas apliques",
                       "ConexionOffline va por contingencia y «Comprobante duplicado» se descarta: no se reprocesan"]),
    "PA": dict(nombre="Panamá", ente="DGI", borrar=TAGS_BASE, opcionales=[], vaciar=[], fechas=CAMPOS_FECHA,
               global_=True, hora=None, numero=False,
               reglas=["dDV con ceros a la izquierda",
                       "TipoIdentificacion según el catálogo de la DGI"]),
}
ORDEN_PAISES = ("EC", "CR", "CO", "BO", "PA")
TOLERANCIA_HORA = 180            # Bolivia: una FechaEmision sellada hace menos de 3 min ya está bien


def clave_pais(texto):
    """'Panamá' -> 'PA'. Devuelve '' si no es un país con perfil."""
    limpio = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    limpio = re.sub(r"[^a-z]", "", limpio)
    return next((k for k, v in PERFILES.items()
                 if re.sub(r"[^a-z]", "", v["nombre"].lower().replace("á", "a")) == limpio), "")


def hora_pais(desfase):
    """Hora actual del país (desfase en horas respecto a UTC), sin zona."""
    return (datetime.now(timezone.utc) + timedelta(hours=desfase)).replace(tzinfo=None)


def _con_hora(vieja, ahora):
    """La fecha y hora nuevas en el mismo formato que traía el campo."""
    if re.match(r"\s*\d{4}-\d\d-\d\d", vieja):
        return ahora.strftime("%Y-%m-%dT%H:%M:%S") + (ahora.strftime(".%f")[:4] if "." in vieja else "")
    return ahora.strftime("%d/%m/%Y %H:%M:%S")


def _fecha_real(valor):
    """True si el valor es una fecha de verdad: no vacía ni la fija 0001-01-01 / 01/01/0001 (Colombia)."""
    v = (valor or "").strip()
    return bool(re.match(rf"({FECHA})", v)) and not re.match(r"0001-|\d{1,2}/\d{1,2}/0001", v)


def _leer_hora(valor):
    for formato in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(valor.strip()[:19], formato)
        except ValueError:
            pass
    return None


@dataclass
class Opciones:
    fecha: str                                  # DD/MM/YYYY
    tags: list = field(default_factory=lambda: list(TAGS_BASE))
    proteger_asociados: bool = True
    timestamp: bool = True
    campos_fecha: tuple = CAMPOS_FECHA           # nuevo: depende del país
    fechas_si_hay: tuple = ()                   # nuevo 30/11/2026: se actualizan solo si traen fecha (Bolivia: *Pais)
    reemplazo_global: bool = True               # nuevo: la fecha vieja se cambia en todo el XML
    vaciar: list = field(default_factory=list)  # nuevo: campos que quedan vacíos (<Cufe />)
    hora: object = None                         # nuevo: datetime; además de la fecha pone la hora (Bolivia)
    completar: bool = False                     # nuevo: rellena fechas de emisión vacías o faltantes
    moldes: dict = field(default_factory=dict)  # nuevo: campo -> valor de ejemplo del lote (su formato)

    def como(self, ejemplo):
        """La fecha nueva en el mismo formato que la fecha de ejemplo."""
        return self.fecha_iso if "-" in ejemplo else self.fecha

    @property
    def fecha_iso(self):
        dd, mm, yyyy = self.fecha.split("/")
        return f"{yyyy}-{mm}-{dd}"


@dataclass
class Cambio:
    linea: int
    antes: str
    despues: str | None          # None = la línea se borra


@dataclass
class Resultado:
    path: Path
    estado: str = REVISAR
    tipo: str = "—"
    numero: str = "—"
    numero_nuevo: str | None = None
    id_req: str = "—"
    fecha_actual: str = "—"
    cambios: list = field(default_factory=list)
    borrados: list = field(default_factory=list)
    vaciados: list = field(default_factory=list)    # nuevo: campos que se vacían
    pais: str = ""                                  # nuevo: clave del país según <Pais>
    limpiezas: list = field(default_factory=list)   # nuevo: qué se limpió del origen
    recodifica: bool = False                        # nuevo: se guarda en UTF-8 sin BOM
    completados: list = field(default_factory=list) # nuevo: fechas que venían vacías o sin etiqueta y se completaron
    avisos: list = field(default_factory=list)      # no impiden corregir
    problemas: list = field(default_factory=list)   # quedan aun después de corregir
    cambia: bool = False
    error: str = ""

    @property
    def numero_final(self):
        return self.numero_nuevo or self.numero


def leer(path):
    """Devuelve (texto, codificación, tiene_bom) sin alterar los saltos de línea."""
    crudo = Path(path).read_bytes()
    if crudo[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):     # InComprobante de Satcom viene en UTF-16
        return crudo.decode("utf-16"), "utf-16", True
    bom = crudo.startswith(codecs.BOM_UTF8)
    if bom:
        crudo = crudo[len(codecs.BOM_UTF8):]
    try:
        return crudo.decode("utf-8"), "utf-8", bom
    except UnicodeDecodeError:
        return crudo.decode("cp1252"), "cp1252", bom


def escribir(path, texto, codificacion, bom):
    datos = texto.encode(codificacion)
    Path(path).write_bytes((codecs.BOM_UTF8 if bom else b"") + datos)


def _segmentos(texto, proteger):
    """Parte el texto en trozos (trozo, editable). Los bloques
    <DocumentosAsociados> salen como no editables cuando proteger=True."""
    if not proteger:
        return [(texto, True)]
    partes, ultimo = [], 0
    for m in RE_DOC_ASOCIADOS.finditer(texto):
        partes.append((texto[ultimo:m.start()], True))
        partes.append((m.group(0), False))
        ultimo = m.end()
    partes.append((texto[ultimo:], True))
    return partes


def _editable(texto, proteger):
    return "".join(t for t, ed in _segmentos(texto, proteger) if ed)


def _borrar_tag(texto, tag):
    t = re.escape(tag)
    formas = (rf"<{t}(?:\s[^>]*)?/>",                    # <Tag /> o <Tag xsi:nil="true" />
              rf"<{t}(?:\s[^>]*)?>[^<]*</{t}\s*>")       # <Tag>valor</Tag>
    for forma in formas:
        texto = re.sub(rf"(?m)^[ \t]*{forma}[ \t]*\r?\n", "", texto)   # línea completa
        texto = re.sub(forma, "", texto)                                # resto
    return texto


RE_HORA = re.compile(r"\d{2}:\d{2}:\d{2}")


def _rellenar(ejemplo, op, hora):
    """Fecha nueva con la forma del valor de ejemplo (dd/mm/aaaa o ISO, con o sin hora y milisegundos)."""
    if op.hora:                                  # Bolivia: fecha y hora actuales del país
        return _con_hora(ejemplo, op.hora)
    iso = bool(re.match(r"\s*\d{4}-\d\d-\d\d", ejemplo))
    valor = op.fecha_iso if iso else op.fecha
    if RE_HORA.search(ejemplo):
        valor += ("T" if "T" in ejemplo else " ") + hora
        ms = re.search(r":\d{2}(\.\d+)", ejemplo)
        if ms:
            valor += "." + "0" * (len(ms.group(1)) - 1)
    return valor


def _parecido(nombre, campo):
    """<FechaEmisionFormatoPaisX> en lugar de <FechaEmisionFormatoPais>: mismo campo mal escrito."""
    if nombre in CAMPOS_FECHA or nombre == campo:
        return False
    return difflib.SequenceMatcher(None, nombre.lower(), campo.lower()).ratio() >= 0.88


def _fechas_malas(texto, op):
    """Campos de fecha del país que faltan o no traen una fecha: {campo: 'falta' | 'vacía' | 'valor raro'}."""
    malas = {}
    for campo in op.campos_fecha:
        m = re.search(rf"<{campo}(?:\s[^>]*)?(/>|>([^<]*)</{campo}\s*>)", texto)
        if not m:
            malas[campo] = "falta"
        elif m.group(1) == "/>" or not (m.group(2) or "").strip():
            malas[campo] = "vacía"
        elif not re.match(rf"\s*({FECHA})", m.group(2)):
            malas[campo] = f"«{m.group(2).strip()}»"
    return malas


def _completar(t, op, malas, notas):
    """Rellena (o crea junto a su vecino) las fechas de emisión vacías o faltantes, con la fecha nueva."""
    referencia = next((m.group(1) for c in CAMPOS_FECHA
                       for m in [re.search(rf"<{c}>\s*([^<]*\d[^<]*?)\s*</{c}>", t)]
                       if m and re.match(rf"({FECHA})", m.group(1))), "")
    hora = RE_HORA.search(referencia).group(0) if RE_HORA.search(referencia) else datetime.now().strftime("%H:%M:%S")
    for campo, como in list(malas.items()):
        ejemplo = op.moldes.get(campo) or referencia or op.fecha
        valor = _rellenar(ejemplo, op, hora)
        nuevo = f"<{campo}>{valor}</{campo}>"
        if como != "falta":                      # vacía o con texto que no es fecha
            t, n = re.subn(rf"<{campo}(?:\s[^>]*)?(?:/>|>[^<]*</{campo}\s*>)", nuevo, t, count=1)
            if n:
                notas.append(f"{campo} venía {como if como == 'vacía' else 'con ' + como}")
                del malas[campo]
            continue
        mal = next((x for x in re.findall(r"<([A-Za-z_][\w.\-]*)[\s>]", t) if _parecido(x, campo)), None)
        if mal:                                  # etiqueta mal escrita: se corrige el nombre
            t, n = re.subn(rf"<{re.escape(mal)}(?:\s[^>]*)?(?:/>|>[^<]*</{re.escape(mal)}\s*>)", nuevo, t, count=1)
            if n:
                notas.append(f"<{mal}> se renombró a <{campo}>")
                del malas[campo]
            continue
        i = CAMPOS_FECHA.index(campo) if campo in CAMPOS_FECHA else 0
        for vecino, despues in [(c, True) for c in reversed(CAMPOS_FECHA[:i])] + [(c, False) for c in CAMPOS_FECHA[i + 1:]]:
            linea = re.search(rf"(?m)^([ \t]*)<{vecino}>[^<]*</{vecino}\s*>[ \t]*(\r?\n)", t)
            if linea:                            # en su propia línea, con la misma sangría
                fila = f"{linea.group(1)}{nuevo}{linea.group(2)}"
                pos = linea.end() if despues else linea.start()
                t = t[:pos] + fila + t[pos:]
            else:
                m = re.search(rf"<{vecino}>[^<]*</{vecino}\s*>", t)
                if not m:
                    continue
                t = t[:m.end()] + nuevo + t[m.end():] if despues else t[:m.start()] + nuevo + t[m.start():]
            notas.append(f"faltaba <{campo}>")
            del malas[campo]
            break
    return t


def transformar(texto, op, numero=None, notas=None):
    """Aplica fecha nueva + borrado de campos (+ número de documento nuevo,
    si se indica). Devuelve el texto corregido. En 'notas' deja qué fechas se completaron."""
    notas = [] if notas is None else notas
    malas = _fechas_malas(_editable(texto, op.proteger_asociados), op) if op.completar else {}
    m = re.search(rf"<FechaEmision>\s*({FECHA})", _editable(texto, op.proteger_asociados))
    vieja = m.group(1) if m else None

    def con_hora(x):
        """Bolivia: fecha y hora actuales, salvo que ya se haya sellado hace menos de 3 minutos."""
        previa = _leer_hora(x.group(2))
        if previa and abs((op.hora - previa).total_seconds()) <= TOLERANCIA_HORA:
            return x.group(0)
        return x.group(1) + _con_hora(x.group(2), op.hora) + x.group(3)

    def editar(t):
        if malas:                        # nuevo: fechas vacías o faltantes
            t = _completar(t, op, malas, notas)
        if op.reemplazo_global and not op.hora and vieja and vieja != op.como(vieja):
            # igual que Buscar/Reemplazar todo, pero sin partir otras fechas
            t = re.sub(rf"(?<!\d){re.escape(vieja)}(?!\d)", op.como(vieja), t)
        for campo in op.campos_fecha:
            if op.hora:                  # fecha y hora del país
                t = re.sub(rf"(<{campo}>)([^<]*)(</{campo}>)", con_hora, t, count=1)
            else:                        # solo la fecha; la hora queda igual
                t = re.sub(rf"(<{campo}>\s*)({FECHA})", lambda x: x.group(1) + op.como(x.group(2)), t)
        for campo in op.fechas_si_hay:   # nuevo 30/11/2026: solo si traen una fecha real (no 0001-01-01 ni vacía)
            if op.hora:
                t = re.sub(rf"(<{campo}>)([^<]*)(</{campo}>)", lambda x: con_hora(x) if _fecha_real(x.group(2)) else x.group(0),
                           t, count=1)
            else:                        # solo la fecha; la hora queda igual
                t = re.sub(rf"(<{campo}>\s*)({FECHA})",
                           lambda x: x.group(1) + op.como(x.group(2)) if _fecha_real(x.group(2)) else x.group(0), t)
        if op.timestamp:
            t = RE_TIMESTAMP.sub(lambda x: x.group(1) + op.fecha_iso, t)
        for tag in op.tags:
            t = _borrar_tag(t, tag)
        for tag in op.vaciar:            # nuevo: <Tag>valor</Tag> -> <Tag />
            t = re.sub(rf"<{re.escape(tag)}>[^<]*</{re.escape(tag)}\s*>", f"<{tag} />", t)
        return t

    partes = [[editar(t) if ed else t, ed] for t, ed in _segmentos(texto, op.proteger_asociados)]
    if numero:
        for parte in partes:          # solo el primero: el del comprobante, no el asociado
            if parte[1]:
                parte[0], n = RE_NUMERO.subn(lambda x: x.group(1) + numero + x.group(3), parte[0], count=1)
                if n:
                    break
    return "".join(parte[0] for parte in partes)


def verificar(texto, op):
    """Lista de problemas que impiden reenviar el archivo tal como está."""
    t = _editable(texto, op.proteger_asociados)
    problemas = []
    for campo in op.campos_fecha:
        m = re.search(rf"<{campo}>\s*({FECHA})", t)
        if not m:
            hay = re.search(rf"<{campo}>\s*([^<]*)", t)
            problemas.append(f"Falta <{campo}>" if not hay else
                             f"{campo} tiene un formato de fecha desconocido: {hay.group(1).strip() or 'vacío'}")
        elif m.group(1) != op.como(m.group(1)):
            problemas.append(f"{campo} está en {m.group(1)}")
    for campo in op.fechas_si_hay:       # nuevo 30/11/2026: si trae fecha real, tiene que quedar con la nueva
        m = re.search(rf"<{campo}>\s*([^<]*)", t)
        if m and _fecha_real(m.group(1)) and re.match(rf"\s*({FECHA})", m.group(1)).group(1) != op.como(m.group(1).strip()):
            problemas.append(f"{campo} está en {m.group(1).strip()}")
    if op.timestamp:
        m = RE_TIMESTAMP.search(t)
        if m and m.group(2) != op.fecha_iso:
            problemas.append(f"Timestamp está en {m.group(2)}")
    for tag in op.tags:
        if re.search(rf"<{re.escape(tag)}[\s>/]", t):
            problemas.append(f"Todavía tiene <{tag}>")
    for tag in op.vaciar:
        if re.search(rf"<{re.escape(tag)}>\s*[^<\s][^<]*</", t):
            problemas.append(f"<{tag}> todavía tiene valor")
    return problemas


def _diferencias(antes, despues):
    a, b = antes.splitlines(), despues.splitlines()
    cambios = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        for k in range(max(i2 - i1, j2 - j1)):
            viejo = a[i1 + k] if i1 + k < i2 else ""
            nuevo = b[j1 + k] if j1 + k < j2 else None
            cambios.append(Cambio(i1 + k + 1 if i1 + k < i2 else i2, viejo, nuevo))
    return cambios


def _valor(texto, tag):
    m = re.search(rf"<{tag}>\s*([^<]*?)\s*</{tag}>", texto)
    return m.group(1) if m and m.group(1) else "—"


def analizar_archivo(path, op, numero=None, sal=None, revisar_aduana=False):
    r = Resultado(path=Path(path))
    try:
        texto, cod, bom = leer(path)
    except OSError as e:
        r.error = f"No se pudo leer: {e.strerror or e}"
        r.problemas = [r.error]
        return r

    libre = _editable(texto, op.proteger_asociados)
    codigos = [c for c in re.findall(r"<Codigo>\s*(\d{2})\s*</Codigo>", libre) if c in TIPOS]
    r.tipo = TIPOS[codigos[0]] if codigos else "—"
    r.numero = _valor(libre, "NumeroDocumento")
    r.id_req = _valor(libre, "IdRequerimiento")
    m = re.search(rf"<FechaEmision>\s*({FECHA})", libre)
    r.fecha_actual = m.group(1) if m else "—"
    if "-" in r.fecha_actual:                     # 2026-11-10 -> 10/11/2026
        r.fecha_actual = "/".join(reversed(r.fecha_actual.split("-")))
    r.borrados = [t for t in op.tags if re.search(rf"<{re.escape(t)}[\s>/]", libre)]
    r.vaciados = [t for t in op.vaciar if re.search(rf"<{re.escape(t)}>\s*[^<\s][^<]*</", libre)]
    r.pais = clave_pais(_valor(libre, "Pais"))

    base = texto
    if sal and sal.limpiar:                       # limpieza de datos sucios de origen
        base, r.limpiezas = limpiar(texto)
    r.recodifica = bool(sal and sal.utf8 and (cod != "utf-8" or bom))
    if r.recodifica:
        r.limpiezas.append("se guarda en UTF-8 sin BOM (venía " + ("con BOM" if bom and cod == "utf-8" else f"en {cod}") + ")")
    nuevo = transformar(base, op, numero, r.completados)
    r.cambia = nuevo != texto or r.recodifica
    if sal and sal.formatear:                     # el detalle se ve sobre el XML ya legible
        nl = _salto(texto)
        r.cambios = _diferencias(formatear_xml(texto, nl), formatear_xml(nuevo, nl)) if nuevo != texto else []
    else:
        r.cambios = _diferencias(texto, nuevo) if nuevo != texto else []
    r.problemas = verificar(nuevo, op)
    if revisar_aduana:                            # aduana: lo que rebotaría en Satcom va a 02_REVISAR
        final = formatear_xml(nuevo, _salto(texto)) if (sal and sal.formatear) else nuevo
        errores, avisos = aduana(declarar_utf8(final))
        r.problemas += [f"Aduana: {e}" for e in errores]
        r.avisos += [f"Aduana: {a}" for a in avisos]
    if r.completados:
        r.avisos.append("Fecha completada: " + "; ".join(r.completados))
    if r.limpiezas:
        r.avisos.append("Limpieza: " + "; ".join(r.limpiezas))
    if numero and numero != r.numero:
        if r.numero == "—":
            r.problemas.append("No tiene <NumeroDocumento> para cambiar")
        else:
            r.numero_nuevo = numero

    # Aviso: la fecha vieja también estaba en campos que no son los de emisión
    conocidos = set(CAMPOS_FECHA) | {"Valor", "NumeroDocumento"} | set(op.tags) | set(op.vaciar)
    extra = []
    for c in r.cambios:
        if c.despues is not None:
            tag = re.match(r"\s*<([\w.\-:]+)", c.antes)
            if (tag and tag.group(1) not in conocidos and tag.group(1) not in extra
                    and not any(_parecido(tag.group(1), c) for c in CAMPOS_FECHA)):
                extra.append(tag.group(1))
    if extra:
        r.avisos.append("La fecha también cambia en: " + ", ".join(extra))

    r.estado = REVISAR if r.problemas else (PENDIENTE if r.cambia else LISTO)
    return r


def forma_fecha(valor):
    """Forma de una fecha: ('iso'|'dmy', con hora, con 'T', milisegundos)."""
    ms = re.search(r":\d{2}(\.\d+)", valor)
    return (("iso" if re.match(r"\s*\d{4}-", valor) else "dmy"), bool(RE_HORA.search(valor)), "T" in valor,
            len(ms.group(1)) if ms else 0)


def moldes_de(textos):
    """Por campo de fecha, un valor de ejemplo con la forma más común en el lote."""
    formas = {}
    for texto in textos:
        for campo in CAMPOS_FECHA:
            m = re.search(rf"<{campo}>\s*([^<]*?)\s*</{campo}>", texto)
            if m and re.match(rf"({FECHA})", m.group(1)):
                formas.setdefault(campo, Counter())[(forma_fecha(m.group(1)), m.group(1))] += 1
    salida = {}
    for campo, cuenta in formas.items():
        por_forma = Counter()
        for (forma, _), n in cuenta.items():
            por_forma[forma] += n
        mejor = por_forma.most_common(1)[0][0]
        salida[campo] = next(v for (f, v) in cuenta if f == mejor)
    return salida


def listar(carpeta, patron="Comprobante_*.xml"):
    patron = (patron or "*.xml").lower()
    return sorted((p for p in Path(carpeta).iterdir()
                   if p.is_file() and fnmatch.fnmatch(p.name.lower(), patron)),
                  key=lambda p: p.name.lower())


def aplicar_archivo(path, op, carpeta_respaldo=None, numero=None, sal=None):
    """Vuelve a leer el archivo, lo corrige y lo sobrescribe. True si cambió."""
    texto, cod, bom = leer(path)
    sal = sal or Salida(limpiar=False, formatear=False, utf8=False)       # sin 'sal': como antes
    nuevo = transformar(limpiar(texto)[0] if sal.limpiar else texto, op, numero)
    recodifica = sal.utf8 and (cod != "utf-8" or bom)
    if nuevo == texto and not recodifica:
        return False
    if carpeta_respaldo:
        Path(carpeta_respaldo).mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, Path(carpeta_respaldo) / Path(path).name)
    if sal.formatear:
        nuevo = formatear_xml(nuevo, _salto(texto))
    if sal.utf8:
        escribir(path, declarar_utf8(nuevo), "utf-8", False)
    else:
        escribir(path, nuevo, cod, bom)
    return True


# ════════════════════════════════════════════════════════════════════════════
#  SALIDA PARA SATCOM: limpieza de origen, XML legible, aduana y lotes de 10
# ════════════════════════════════════════════════════════════════════════════

TAM_LOTE = 10                    # Satcom no deja subir más de 10 archivos a la vez
CARPETA_LISTOS, CARPETA_REVISAR = "01_LISTOS_SATCOM", "02_REVISAR"
CARPETA_TIPO = {"Factura": "Facturas", "Nota de crédito": "Notas_de_credito", "Nota de débito": "Notas_de_debito",
                "Liquidación": "Liquidaciones", "Guía de remisión": "Guias_de_remision", "Retención": "Retenciones"}

PLURAL_TIPO = {"Factura": "Facturas", "Nota de crédito": "Notas de crédito", "Nota de débito": "Notas de débito",
               "Liquidación": "Liquidaciones", "Guía de remisión": "Guías de remisión", "Retención": "Retenciones"}

# identificadores y códigos donde un espacio al inicio o al final hace rebotar el comprobante
TAGS_LIMPIAR = ("RucEmisor", "NumeroIdentificacion", "Ruc", "Nit", "Email", "email", "CorreoElectronico", "Correo",
                "Codigo", "CodigoPrincipal", "CodigoAuxiliar", "CodigoInterno", "NumeroDocumento", "IdRequerimiento",
                "CodigoEmisor", "Establecimiento", "Punto", "TipoIdentificacion")
RE_INVISIBLES = re.compile("[​‌‍⁠﻿­]")         # ancho cero, BOM suelto, guion suave
RE_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")                    # caracteres de control que rompen el XML
RE_LIMPIAR = re.compile(r"(<(%s)(?:\s[^>]*)?>)([^<]*)(</\2\s*>)" % "|".join(TAGS_LIMPIAR))


@dataclass
class Salida:
    """Cómo se escriben los archivos."""
    limpiar: bool = True         # espacios en identificadores, caracteres invisibles y de control
    formatear: bool = True       # XML legible: una etiqueta por línea, sangría de 2 espacios
    utf8: bool = True            # UTF-8 sin BOM y la declaración <?xml ... encoding="utf-8"?>


def limpiar(texto):
    """Limpieza de datos sucios de origen (PMS/POS). Devuelve (texto, [lo que se limpió])."""
    hechos = []
    t = RE_INVISIBLES.sub("", texto)
    if t != texto:
        hechos.append("caracteres invisibles")
    t2 = RE_CONTROL.sub("", t)
    if t2 != t:
        hechos.append("caracteres de control")
    t3 = t2.replace(" ", " ")
    if t3 != t2:
        hechos.append("espacios duros")
    recortados = []

    def recortar(m):
        valor = m.group(3)
        if valor != valor.strip() and valor.strip():
            if m.group(2) not in recortados:
                recortados.append(m.group(2))
            return m.group(1) + valor.strip() + m.group(4)
        return m.group(0)
    t4 = RE_LIMPIAR.sub(recortar, t3)
    if recortados:
        hechos.append("espacios en " + ", ".join(recortados))
    return t4, hechos


RE_TOKEN = re.compile(r"<\?.*?\?>|<!--.*?-->|<!\[CDATA\[.*?\]\]>|<![^>]*>|</[^>]+>|<[^>]+>|[^<]+", re.S)


def _salto(texto):
    return "\r\n" if "\r\n" in texto or "\n" not in texto.strip() else "\n"


def formatear_xml(texto, nl="\r\n", sangria="  "):
    """XML legible sin cambiar datos: una etiqueta por línea, hojas en una sola línea
    (<A>valor</A>), sangría de 2 espacios, mismo orden de etiquetas. Sirve igual para un XML de una sola línea."""
    tk = RE_TOKEN.findall(texto)
    out, nivel, i, n = [], 0, 0, len(tk)
    while i < n:
        x = tk[i]
        if not x.strip():                                    # espacios entre etiquetas: se rehacen
            i += 1
            continue
        if x.startswith(("<?", "<!")):
            out.append(sangria * nivel + x.strip())
        elif x.startswith("</"):
            nivel = max(0, nivel - 1)
            out.append(sangria * nivel + x)
        elif x.startswith("<") and x.endswith("/>"):
            out.append(sangria * nivel + x)
        elif x.startswith("<"):
            if i + 2 < n and not tk[i + 1].startswith("<") and tk[i + 2].startswith("</"):
                valor = tk[i + 1] if tk[i + 1].strip() or "\n" not in tk[i + 1] else ""
                out.append(sangria * nivel + x + valor + tk[i + 2])     # hoja: <A>valor</A>
                i += 3
                continue
            if i + 1 < n and tk[i + 1].startswith("</"):
                out.append(sangria * nivel + x + tk[i + 1])              # vacía: <A></A>
                i += 2
                continue
            out.append(sangria * nivel + x)
            nivel += 1
        else:
            out.append(sangria * nivel + x.strip())                     # texto suelto (no pasa en tramas)
        i += 1
    return nl.join(out) + nl


def declarar_utf8(texto):
    """La declaración XML dice utf-8 (el archivo se guarda en UTF-8 sin BOM)."""
    return re.sub(r'(<\?xml[^>]*?encoding\s*=\s*["\'])[^"\']*(["\'])', r"\1utf-8\2", texto.lstrip("﻿"), count=1)


_DOCTOR = []
_CACHE_ADUANA = {}


def _doctor():
    """El Doctor de tramas (doctor_tramas.py junto a este archivo), si está. Se carga una sola vez."""
    if not _DOCTOR:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import doctor_tramas
            _DOCTOR.append(doctor_tramas if hasattr(doctor_tramas, "diagnosticar") else None)
        except Exception:
            _DOCTOR.append(None)
    return _DOCTOR[0]


def aduana(texto_final):
    """Revisión antes de subir a Satcom. Devuelve (errores, avisos): los errores hacen que el archivo
    vaya a 02_REVISAR en vez de a un lote. Revisa que el XML esté bien formado y, si está el Doctor de
    tramas, su diagnóstico completo (estructura, impuestos, cuadre de totales, reglas del país)."""
    import hashlib
    import tempfile
    import xml.etree.ElementTree as ET
    clave = hashlib.sha1(texto_final.encode("utf-8", "replace")).hexdigest()
    if clave in _CACHE_ADUANA:
        return _CACHE_ADUANA[clave]
    errores, avisos = [], []
    try:
        ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", texto_final.lstrip("﻿")).encode("utf-8"))
    except ET.ParseError as ex:
        errores.append(f"El XML no está bien formado ({ex})")
    doc = _doctor() if not errores else None
    if doc:
        fd, tmp = tempfile.mkstemp(suffix=".xml")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(texto_final)
            d = doc.diagnosticar(tmp)
            for h in d.get("hallazgos", []):
                if h.get("fix") == "reproceso":          # los campos de reproceso los revisa Reprocesos según el país
                    continue                             # (en Bolivia ClaveAcceso queda vacío a propósito)
                arreglo = doc.FIXES.get(h.get("fix"), "") if h.get("fix") else ""
                texto = h["titulo"] + (f" · lo corrige el Doctor de tramas: {arreglo}" if arreglo else "")
                if h["nivel"] == "ERROR":
                    errores.append(texto)
                elif h["nivel"] == "AVISO":
                    avisos.append(texto)
        except Exception as ex:                     # la aduana nunca debe tumbar el análisis
            avisos.append(f"La aduana no pudo revisar este archivo ({ex.__class__.__name__})")
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    _CACHE_ADUANA[clave] = (errores, avisos)
    return errores, avisos


def texto_final(path, op, numero=None, sal=None):
    """El archivo tal como va a quedar: limpio, corregido, legible y en UTF-8."""
    sal = sal or Salida()
    texto, cod, bom = leer(path)
    t = transformar(limpiar(texto)[0] if sal.limpiar else texto, op, numero)
    if sal.formatear:
        t = formatear_xml(t, _salto(texto))
    return declarar_utf8(t) if sal.utf8 else t


def rangos(numeros):
    """['000000880', '000000881', '000000882', '000000890'] -> '000000880 a 000000882, 000000890'."""
    def clave(x):
        m = re.match(r"^(.*?)(\d+)$", x)
        return (m.group(1), int(m.group(2)), len(m.group(2))) if m else (x, -1, 0)
    orden = sorted(dict.fromkeys(n for n in numeros if n and n != "—"), key=clave)
    partes, i = [], 0
    while i < len(orden):
        j = i
        while j + 1 < len(orden):
            a, b = clave(orden[j]), clave(orden[j + 1])
            if a[0] == b[0] and a[1] >= 0 and b[1] == a[1] + 1:
                j += 1
            else:
                break
        partes.append(orden[i] if i == j else f"{orden[i]} a {orden[j]}" if j > i + 1 else f"{orden[i]}, {orden[j]}")
        i = j + 1
    return ", ".join(partes)


def preparar_lotes(resultados, carpeta, op, numeros=None, sal=None, tam=TAM_LOTE, ahora=None, avance=None):
    """Arma la carpeta de carga para Satcom sin tocar los originales:
        Satcom_<fecha>/01_LISTOS_SATCOM/<Tipo>/Lote_01 … (de a 'tam' archivos)
        Satcom_<fecha>/02_REVISAR/                      (los que rebotarían) + MOTIVOS.txt
        Satcom_<fecha>/RESUMEN.txt y resumen.csv
    Devuelve dict(raiz, lotes=[(tipo, ruta_lote, [Resultado])], revisar=[Resultado], fallos=[texto])."""
    numeros, sal = numeros or {}, sal or Salida()
    ahora = ahora or datetime.now()
    raiz = Path(carpeta) / f"Satcom_{ahora:%Y-%m-%d_%H%M%S}"
    listos = [r for r in resultados if r.estado != REVISAR]
    revisar = [r for r in resultados if r.estado == REVISAR]
    por_tipo = {}
    for r in listos:
        por_tipo.setdefault(r.tipo if r.tipo != "—" else "Otros", []).append(r)
    lotes, fallos, hechos_total = [], [], 0
    for tipo in sorted(por_tipo, key=lambda x: (x != "Factura", x)):
        lista = sorted(por_tipo[tipo], key=lambda r: (r.numero_final, r.path.name))
        for k in range(0, len(lista), tam):
            ruta = raiz / CARPETA_LISTOS / CARPETA_TIPO.get(tipo, re.sub(r"\W+", "_", tipo)) / f"Lote_{k // tam + 1:02d}"
            ruta.mkdir(parents=True, exist_ok=True)
            hechos = []
            for r in lista[k:k + tam]:
                try:
                    escribir(ruta / r.path.name, texto_final(r.path, op, numeros.get(r.path), sal), "utf-8", False)
                    hechos.append(r)
                except OSError as e:
                    fallos.append(f"{r.path.name}: {e.strerror or e}")
                hechos_total += 1
                if avance:
                    avance(hechos_total, len(listos))
            lotes.append((tipo, ruta, hechos))
    if revisar:
        dest = raiz / CARPETA_REVISAR
        dest.mkdir(parents=True, exist_ok=True)
        motivos = []
        for r in revisar:
            try:
                escribir(dest / r.path.name, texto_final(r.path, op, numeros.get(r.path), sal), "utf-8", False)
            except (OSError, UnicodeError):
                shutil.copy2(r.path, dest / r.path.name)
            motivos.append(f"{r.path.name}  ({r.tipo} {r.numero_final}, IdRequerimiento {r.id_req})")
            motivos += [f"    - {p}" for p in r.problemas]
        (dest / "MOTIVOS.txt").write_text("\r\n".join(motivos) + "\r\n", encoding="utf-8")
    raiz.mkdir(parents=True, exist_ok=True)
    linea = [f"Carga para Satcom preparada el {ahora:%d/%m/%Y %H:%M}", f"Origen: {carpeta}", ""]
    for tipo, ruta, hechos in lotes:
        linea.append(f"{ruta.relative_to(raiz)}  ({len(hechos)} archivos): {rangos([r.numero_final for r in hechos])}")
    if revisar:
        linea += ["", f"{CARPETA_REVISAR}: {len(revisar)} archivos (ver MOTIVOS.txt)"]
    (raiz / "RESUMEN.txt").write_text("\r\n".join(linea) + "\r\n", encoding="utf-8")
    with open(raiz / "resumen.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Carpeta", "Archivo", "Tipo", "NumeroDocumento", "IdRequerimiento", "Estado", "Motivos"])
        for tipo, ruta, hechos in lotes:
            for r in hechos:
                w.writerow([str(ruta.relative_to(raiz)), r.path.name, r.tipo, r.numero_final, r.id_req, "Listo", ""])
        for r in revisar:
            w.writerow([CARPETA_REVISAR, r.path.name, r.tipo, r.numero_final, r.id_req, "Revisar", " | ".join(r.problemas)])
    return dict(raiz=raiz, lotes=lotes, revisar=revisar, fallos=fallos)


def nota_ticket(pais, ente, carpeta, op, salida=None, resultados=None, en_sitio=False):
    """Nota de cierre para el ticket: solo párrafos (la herramienta de tickets no acepta tablas)."""
    resultados = resultados or []
    P = []
    campos = [*op.tags] + [f"{t} (vaciado)" for t in op.vaciar]
    fecha = (f"la fecha y hora de emisión a la hora actual de {pais}" if op.hora
             else f"la fecha de emisión al {op.fecha}")
    lista = ", ".join(campos[:-1]) + (" y " + campos[-1] if len(campos) > 1 else (campos[0] if campos else ""))
    P.append(f"Se realizó el reproceso de {len(resultados)} comprobantes electrónicos de {pais} ({ente}) de la carpeta "
             f"{Path(carpeta).name}. Se actualizó {fecha}" + (f" y se retiraron los campos de reproceso ({lista})" if lista else "")
             + ", dejando los archivos en XML legible y con codificación UTF-8.")
    if salida:
        listos = [r for _, _, h in salida["lotes"] for r in h]
        n_lotes = len(salida["lotes"])
        por_tipo = {}
        for r in listos:
            por_tipo.setdefault(r.tipo, []).append(r.numero_final)
        detalle = "; ".join(f"{len(v)} {(t if len(v) == 1 else PLURAL_TIPO.get(t, t)).lower()} ({rangos(v)})"
                            for t, v in por_tipo.items())
        P.append(f"Quedaron listos para su carga en Satcom {len(listos)} comprobantes, organizados en {n_lotes} "
                 f"lote{'s' if n_lotes != 1 else ''} de máximo {TAM_LOTE} archivos: {detalle}.")
        revisar = salida["revisar"]
    else:
        listos = [r for r in resultados if r.estado != REVISAR]
        P.append(f"Se actualizaron en su ubicación original {len(listos)} comprobantes: "
                 f"{rangos([r.numero_final for r in listos])}.")
        revisar = [r for r in resultados if r.estado == REVISAR]
    completos = [r for r in listos if r.completados]
    if completos:
        P.append(f"En {len(completos)} comprobante{'s' if len(completos) != 1 else ''} se completó la fecha de emisión "
                 f"que venía vacía o sin su etiqueta desde el origen, con la misma fecha del reproceso: "
                 f"{rangos([r.numero_final for r in completos])}.")
    if revisar:
        motivos = "; ".join(f"el {r.numero_final} ({r.problemas[0].rstrip('.')})" for r in revisar[:12] if r.problemas)
        P.append(f"Se excluyeron {len(revisar)} comprobante{'s' if len(revisar) != 1 else ''} por inconsistencias de "
                 f"origen que deben corregirse antes de su reenvío: {motivos}" + ("…" if len(revisar) > 12 else "") + ".")
    else:
        P.append("No se encontraron comprobantes con inconsistencias de origen.")
    return "\n\n".join(P)


def anotar_bitacora(detalle, nota="", datos=None):
    """Deja constancia en bitacora.jsonl (la misma del dashboard, junto a este archivo)."""
    import json
    try:
        try:                                             # cambio: en modo portable va a la carpeta de la sesion
            import satcom_sesion
            ruta = satcom_sesion.ruta("bitacora.jsonl", str(Path(__file__).resolve().parent))
        except ImportError:
            ruta = Path(__file__).resolve().parent / "bitacora.jsonl"
        with open(ruta, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(t=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), accion="Reproceso",
                                    detalle=detalle, nota=nota, datos=datos or {}), ensure_ascii=False) + "\n")
    except OSError:
        pass


# ════════════════════════════════════════════════════════════════════════════
#  INTERFAZ
# ════════════════════════════════════════════════════════════════════════════

try:
    from PySide6.QtCore import (QDate, QEasingCurve, QLocale, QPoint, QPointF, QRect, QRectF, QSettings, QSize, Qt,
                                QTimer, QUrl, QVariantAnimation)
    from PySide6.QtGui import (QAction, QBrush, QColor, QDesktopServices, QFont, QFontMetrics, QKeySequence,
                               QLinearGradient, QPainter, QPainterPath, QPen, QShortcut)
    from PySide6.QtWidgets import (
        QAbstractButton, QAbstractItemView, QApplication, QButtonGroup, QCalendarWidget,
        QDialog, QFileDialog, QFrame, QGraphicsDropShadowEffect, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLayout,
        QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
        QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
        QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)
except ImportError:
    sys.exit("Falta la librería de la interfaz. Instálala una vez con:\n"
             "    pip install PySide6-Essentials")

F_DISPLAY = ["Bahnschrift", "DIN Alternate", "Inter Display", "Inter", "Segoe UI"]
F_TEXTO = ["Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", "Arial"]
F_MONO = ["Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Menlo"]
MESES = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]

# Tema principal: negro y dorado, el mismo de flip_rx y del dashboard de SatcomLa
OSCURO = dict(
    canvas="#000000", surface="#0D0C09", surface2="#17150F", line="#2F2A1A",
    ink="#F3ECD8", muted="#A39A82", accent="#D4AF37", accent_hover="#EBCB62",
    accent_soft="#2A220B", on_accent="#000000",
    ok="#86C79A", ok_soft="#12241A", warn="#E8924A", warn_soft="#2E1B0C",
    bad="#EC6A61", bad_soft="#321412")
# Tema claro alterno: crema y dorado
CLARO = dict(
    canvas="#F4EFE2", surface="#FFFDF7", surface2="#F7F1E1", line="#DED4B8",
    ink="#1E1A10", muted="#6E6652", accent="#9A7A12", accent_hover="#7D6209",
    accent_soft="#F1E6C2", on_accent="#FFFFFF",
    ok="#1F7A4F", ok_soft="#DCF1E4", warn="#9A5A0A", warn_soft="#FAE8CC",
    bad="#B5352C", bad_soft="#F8DDDA")

ESTADOS = {PENDIENTE: ("Por corregir", "warn"), LISTO: ("Listo", "ok"), REVISAR: ("Revisar", "bad")}

QSS = """
QWidget { color: @ink; font-family: @f_texto; font-size: 13px; }
QMainWindow, #raiz, QDialog { background: @canvas; }
#panel { background: @surface; border-right: 1px solid @line; }
#panelInterior { background: @surface; }
#cabecera { background: @canvas; border-bottom: 1px solid @line; }
#barraAccion { background: @surface; border-top: 1px solid @line; }
#tarjeta { background: @surface; border: 1px solid @line; border-radius: 12px; }
#titulo { font-family: @f_display; font-size: 22px; font-weight: 600; color: @accent; }
#seccion { font-family: @f_display; font-size: 13px; font-weight: 600; color: @muted; }
#suave { color: @muted; }
#alerta { color: @warn; }
#bien { color: @ok; }
#mal { color: @bad; }
#firma { color: @muted; font-size: 11px; }
#archivo { font-family: @f_mono; font-size: 12px; color: @muted; }
#vacioTitulo { font-family: @f_display; font-size: 22px; font-weight: 600; }
QLineEdit { background: @surface2; border: 1px solid @line; border-radius: 8px;
            padding: 7px 10px; selection-background-color: @accent; selection-color: @on_accent; }
QLineEdit:focus { border: 1px solid @accent; }
QLineEdit#rutaLote { font-family: @f_mono; font-size: 12px; padding: 8px 12px; }
QPushButton { border-radius: 8px; padding: 8px 14px; font-weight: 600; }
QPushButton#primario { background: @accent; color: @on_accent; border: 2px solid @accent;
                       padding: 10px 16px; font-size: 14px; }
QPushButton#primario:hover { background: @accent_hover; border-color: @accent_hover; }
QPushButton#primario:focus { border-color: @ink; }
QPushButton#primario:disabled { background: @surface2; border-color: @surface2; color: @muted; }
QPushButton#secundario { background: transparent; border: 1px solid @line; }
QPushButton#secundario:hover, QPushButton#secundario:focus { border-color: @accent; color: @accent; }
QPushButton#secundario:disabled { color: @muted; }
QPushButton#plano { background: transparent; border: 1px solid transparent; color: @accent; padding: 4px 6px; }
QPushButton#plano:hover { background: @accent_soft; }
QPushButton#plano:focus { border-color: @accent; }
QPushButton#reciente { background: transparent; border: 1px solid @line; border-radius: 8px; color: @muted;
                       padding: 7px 12px; font-family: @f_mono; font-size: 12px; font-weight: 400; text-align: left; }
QPushButton#reciente:hover, QPushButton#reciente:focus { border-color: @accent; color: @ink; }
QTableWidget { background: @surface; border: 1px solid @line; border-radius: 10px;
               gridline-color: transparent; outline: none; }
QTableWidget::item { padding: 0 10px; border-bottom: 1px solid @line; }
QTableWidget::item:selected { background: @accent_soft; color: @ink; }
QHeaderView { background: transparent; }
QHeaderView::section { background: @surface; color: @muted; border: none;
                       border-bottom: 1px solid @line; padding: 9px 10px; font-weight: 600; }
QTableWidget QLineEdit { padding: 0 8px; border-radius: 0; border: 1px solid @accent; font-family: @f_mono; font-size: 12px; }
QTextBrowser { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px; }
QTextBrowser#detalleTexto { background: transparent; border: none; border-radius: 0; padding: 0; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 3px; }
QScrollBar::handle:vertical { background: @line; border-radius: 3px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: @accent; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { height: 0; background: transparent; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 3px; }
QScrollBar::handle:horizontal { background: @line; border-radius: 3px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: @accent; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal, QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { width: 0; background: transparent; }
QSplitter::handle { background: transparent; }
QToolTip { background: @accent; color: @on_accent; border: none; padding: 5px 8px; }
QMenu { background: @surface2; border: 1px solid @line; padding: 5px; }
QMenu::item { padding: 6px 22px 6px 12px; border-radius: 5px; }
QMenu::item:selected { background: @accent_soft; color: @accent; }
QMenu::separator { height: 1px; background: @line; margin: 4px 6px; }
QCalendarWidget QWidget { alternate-background-color: @surface2; }
QCalendarWidget QAbstractItemView { background: @surface; selection-background-color: @accent;
                                    selection-color: @on_accent; outline: none; }
QCalendarWidget QWidget#qt_calendar_navigationbar { background: @surface2; }
QCalendarWidget QToolButton { color: @ink; background: transparent; border: none; padding: 6px; font-weight: 600; }
QCalendarWidget QToolButton:hover { background: @accent_soft; border-radius: 6px; }
QCalendarWidget QSpinBox { background: @surface; border: 1px solid @line; }
QMessageBox QLabel { font-size: 13px; }
"""

# Tema compartido Midnight Gold: si satcom_theme.py está junto a este archivo, manda sobre lo de arriba
try:
    import satcom_theme as ST
    OSCURO, CLARO = ST.OSCURO, ST.CLARO
    F_DISPLAY, F_TEXTO, F_MONO = ST.F_DISPLAY, ST.F_TEXTO, ST.F_MONO
except ImportError:                                      # sin el tema: queda el negro y dorado de arriba
    ST = None
try:
    import avisos_ui as AV                               # n32: lo que no se puede enviar, como franja BLOQUEA
except ImportError:
    AV = None

# tokens del tema compartido que los temas propios no traen
_RESPALDO_TOKEN = {"ink_alto": "ink", "line_fuerte": "line", "eyebrow": "muted", "ayuda": "muted"}


def tk(tema, clave):
    """Color del tema; si el tema no trae esa llave, la más parecida."""
    return tema.get(clave) or tema[_RESPALDO_TOKEN.get(clave, "ink")]


def fuente(familias, px, peso=QFont.Weight.Normal, espaciado=0.0):
    f = QFont()
    f.setFamilies(familias)
    f.setPixelSize(px)
    f.setWeight(peso)
    if espaciado:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, espaciado)
    return f


def plural(n, uno, varios):
    return f"{n} {uno if n == 1 else varios}"


import math                                              # para el vaivén de la zona vacía
import time
from collections import Counter


# ── piezas dibujadas a mano (siguen el tema claro u oscuro) ─────────────────

ANIMAR = [True]              # se apaga con --sin-animacion o con el botón de la cabecera
SIN_ANIMACION = [False]      # True si se pidió por línea de comandos (manda sobre lo guardado)


def animar(dueno, clave, desde, hasta, ms, paso, curva=QEasingCurve.Type.OutCubic, fin=None):
    """Interpola un número de 'desde' a 'hasta' llamando paso(v). Sin animación salta al final."""
    previas = getattr(dueno, "_animaciones", None)
    if previas is None:
        previas = {}
        dueno._animaciones = previas
    vieja = previas.pop(clave, None)
    if vieja is not None:
        vieja.stop()
    if not ANIMAR[0] or ms <= 0 or desde == hasta:
        paso(float(hasta))
        if fin:
            fin()
        return None
    an = QVariantAnimation(dueno)
    an.setStartValue(float(desde))
    an.setEndValue(float(hasta))
    an.setDuration(ms)
    an.setEasingCurve(curva)
    an.valueChanged.connect(lambda v: paso(float(v)))
    if fin:
        an.finished.connect(fin)
    previas[clave] = an
    an.start()
    return an


def mezcla(a, b, f):
    """Color entre a y b (f de 0 a 1)."""
    a, b = QColor(a), QColor(b)
    f = min(max(f, 0.0), 1.0)
    return QColor.fromRgbF(*(a.getRgbF()[i] + (b.getRgbF()[i] - a.getRgbF()[i]) * f for i in range(4)))


def alfa(color, a):
    c = QColor(color)
    c.setAlphaF(max(0.0, min(1.0, a)))
    return c


class Sello(QAbstractButton):
    """La fecha nueva, dibujada como un sello fechador. Al cambiarla, el sello 'golpea'."""

    def __init__(self, ventana):
        super().__init__()
        self.v = ventana
        self.golpe = 1.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(100)
        self.setToolTip("Cambiar la fecha")
        self.setAccessibleName("Fecha de emisión nueva")

    def sellar(self):
        animar(self, "golpe", 0.0, 1.0, 420, self._poner, QEasingCurve.Type.OutBack)

    def _poner(self, v):
        self.golpe = v
        self.update()

    def paintEvent(self, _):
        t = self.v.tema
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        g = self.golpe
        tinta = QColor(t["accent"])
        p.translate(self.width() / 2, self.height() / 2)
        if g < 1.0:                                       # baja desde grande e inclinado, como un sello
            esc = 1.0 + 0.25 * (1.0 - g)
            p.scale(esc, esc)
            p.setOpacity(max(0.0, min(1.0, 0.2 + g)))
        p.rotate(-2.5 - 6.0 * (1.0 - min(g, 1.0)))
        ancho = min(self.width() - 26, 268)
        caja = QRectF(-ancho / 2, -40, ancho, 80)
        if self.underMouse() or self.hasFocus():
            p.setBrush(QColor(t["accent_soft"]))
        p.setPen(QPen(tinta, 2.4))
        p.drawRoundedRect(caja, 7, 7)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(tinta, 1))
        p.drawRoundedRect(caja.adjusted(5, 5, -5, -5), 4, 4)
        p.setPen(tinta)
        p.setFont(fuente(F_DISPLAY, 11, QFont.Weight.DemiBold, 2.2))
        desfase = self.v.perfil_actual()["hora"]
        if desfase is not None:                         # Bolivia: la hora del país, en vivo
            ahora = hora_pais(desfase)
            p.drawText(QRectF(caja.left(), caja.top() + 11, ancho, 16), Qt.AlignmentFlag.AlignCenter,
                       f"HORA DE {self.v.perfil_actual()['nombre'].upper()}")
            p.setFont(fuente(F_DISPLAY, 31, QFont.Weight.Bold, 1.5))
            p.drawText(QRectF(caja.left(), caja.top() + 25, ancho, 44), Qt.AlignmentFlag.AlignCenter,
                       ahora.strftime("%H:%M:%S"))
            return
        p.drawText(QRectF(caja.left(), caja.top() + 11, ancho, 16), Qt.AlignmentFlag.AlignCenter, "EMISIÓN")
        f = self.v.fecha
        p.setFont(fuente(F_DISPLAY, 31, QFont.Weight.Bold, 1.5))
        p.drawText(QRectF(caja.left(), caja.top() + 25, ancho, 44),
                   Qt.AlignmentFlag.AlignCenter, f"{f.day:02d} {MESES[f.month - 1]} {f.year}")

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()


class Flujo(QLayout):
    """Acomoda los widgets en filas y baja a la siguiente cuando no caben (para las fichas)."""

    def __init__(self, padre=None, espacio=6):
        super().__init__(padre)
        self._items, self.espacio = [], espacio
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, ancho):
        return self._acomodar(QRect(0, 0, ancho, 0), True)

    def setGeometry(self, r):
        super().setGeometry(r)
        self._acomodar(r, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _acomodar(self, r, solo_medir):
        x, y, alto_fila = r.x(), r.y(), 0
        for it in self._items:
            sh = it.sizeHint()
            if x + sh.width() > r.right() + 1 and alto_fila:
                x, y, alto_fila = r.x(), y + alto_fila + self.espacio, 0
            if not solo_medir:
                it.setGeometry(QRect(QPoint(x, y), sh))
            x += sh.width() + self.espacio
            alto_fila = max(alto_fila, sh.height())
        return y + alto_fila - r.y()


class Ficha(QAbstractButton):
    """Un campo que se borra: ficha que se prende y se apaga (con transición)."""

    def __init__(self, texto, ventana, extra=False):
        super().__init__()
        self.v, self.extra = ventana, extra
        self.brillo = 0.0
        self.setText(texto)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"Borrar <{texto}>")
        self.setToolTip(f"<{texto}> se borra del XML" + ("\nClic derecho para quitar este campo" if extra else ""))
        self.toggled.connect(lambda v: animar(self, "brillo", self.brillo, 1.0 if v else 0.0, 200, self._poner))

    def _poner(self, v):
        self.brillo = v
        self.update()

    def sizeHint(self):
        return QSize(QFontMetrics(fuente(F_MONO, 12)).horizontalAdvance(self.text()) + 40, 30)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _):
        t = self.v.tema
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        b = self.brillo
        encima = self.underMouse() or self.hasFocus()
        p.setBrush(alfa(t["accent_soft"], b))
        p.setPen(QPen(mezcla(tk(t, "line_fuerte"), t["accent"], max(b, 1.0 if encima else 0.0)), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        c = QPointF(r.left() + 15, r.center().y())
        if b < 0.99:                                    # circulito vacío que se apaga
            p.setPen(QPen(alfa(t["muted"], 1.0 - b), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 3.5, 3.5)
        if b > 0.01:                                    # palomita que crece
            p.save()
            p.translate(c)
            p.scale(0.5 + 0.5 * b, 0.5 + 0.5 * b)
            p.setPen(QPen(alfa(t["accent"], b), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            marca = QPainterPath()
            marca.moveTo(-4, 0)
            marca.lineTo(-1.2, 3)
            marca.lineTo(4, -3.5)
            p.drawPath(marca)
            p.restore()
        p.setPen(mezcla(t["muted"], t["ink"], b))
        p.setFont(fuente(F_MONO, 12))
        p.drawText(r.adjusted(26, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()


class Interruptor(QAbstractButton):
    """Opción de sí o no con un interruptor a la derecha; la perilla se desliza."""

    def __init__(self, texto, ventana, ayuda=""):
        super().__init__()
        self.v = ventana
        self.pos_ = 0.0
        self.setText(texto)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        if ayuda:
            self.setToolTip(ayuda)
        self.toggled.connect(lambda v: animar(self, "pos", self.pos_, 1.0 if v else 0.0, 220, self._poner,
                                              QEasingCurve.Type.OutBack))

    def _poner(self, v):
        self.pos_ = v
        self.update()

    def sizeHint(self):
        return QSize(240, 32)

    def paintEvent(self, _):
        t = self.v.tema
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        k = self.pos_
        pista = QRectF(self.width() - 38, (self.height() - 20) / 2, 36, 20)
        if self.hasFocus():
            p.setPen(QPen(QColor(t["accent"]), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(pista.adjusted(-3, -3, 3, 3), 13, 13)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(mezcla(tk(t, "line_fuerte"), t["accent"], k))
        p.drawRoundedRect(pista, 10, 10)
        x = pista.left() + 2 + (pista.width() - 20) * k
        p.setBrush(mezcla(t["muted"], t["on_accent"], k))
        p.drawEllipse(QRectF(x, pista.top() + 2, 16, 16))
        p.setPen(mezcla(t["muted"], t["ink"], max(k, 1.0 if self.underMouse() else 0.0)))
        p.setFont(fuente(F_TEXTO, 13))
        caja = QRectF(0, 0, self.width() - 50, self.height())
        texto = p.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, int(caja.width()))
        p.drawText(caja, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, texto)

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()


class Kpi(QAbstractButton):
    """Conteo de un estado que a la vez filtra la tabla. El número sube contando."""

    def __init__(self, ventana, clave, etiqueta, color=None):
        super().__init__()
        self.v, self.clave, self.etiqueta, self.color = ventana, clave, etiqueta, color
        self.numero, self.total, self.mostrado, self.realce = 0, 0, 0.0, 0.0
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(76)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggled.connect(lambda v: animar(self, "realce", self.realce, 1.0 if v else 0.0, 220, self._realce))

    def _realce(self, v):
        self.realce = v
        self.update()

    def _mostrar(self, v):
        self.mostrado = v
        self.update()

    def poner(self, n, total):
        self.numero, self.total = n, total
        self.setAccessibleName(f"{self.etiqueta}: {n}")
        animar(self, "n", self.mostrado, n, 700, self._mostrar)

    def paintEvent(self, _):
        t = self.v.tema
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        k = self.realce
        encima = self.underMouse() or self.hasFocus()
        p.setBrush(mezcla(t["surface"], t["surface2"], k))
        borde = mezcla(tk(t, "line_fuerte") if encima else t["line"], t["accent"], k)
        p.setPen(QPen(borde, 1 + 0.4 * k))
        p.drawRoundedRect(r, 12, 12)
        if k > 0.01:                                    # raya de acento abajo cuando filtra
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alfa(t["accent"], k))
            ancho = (r.width() - 32) * k
            p.drawRoundedRect(QRectF(r.left() + 16, r.bottom() - 4, ancho, 2), 1, 1)
        tono = QColor(t[self.color]) if self.color else QColor(tk(t, "ink_alto"))
        p.setPen(tono if self.numero else QColor(t["muted"]))
        p.setFont(fuente(F_DISPLAY, 28, QFont.Weight.DemiBold))
        p.drawText(r.adjusted(16, 8, -16, -30), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   str(int(round(self.mostrado))))
        if self.color and self.total:
            p.setPen(QColor(t["muted"]))
            p.setFont(fuente(F_MONO, 11))
            p.drawText(r.adjusted(16, 12, -16, -30), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{round(100 * self.mostrado / self.total)}%")
        if self.color:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t[self.color]))
            p.drawEllipse(QPointF(r.left() + 20, r.bottom() - 19), 3.5, 3.5)
        p.setPen(mezcla(t["muted"], t["ink"], k))
        p.setFont(fuente(F_TEXTO, 12, QFont.Weight.DemiBold if k > 0.5 else QFont.Weight.Normal))
        caja = r.adjusted(30 if self.color else 16, 44, -10, -6)
        p.drawText(caja, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(self.etiqueta, Qt.TextElideMode.ElideRight, int(caja.width())))

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()


class BarraLote(QWidget):
    """Proporción del lote: por corregir / listos / a revisar. Se reacomoda con transición."""

    ORDEN = (PENDIENTE, LISTO, REVISAR)

    def __init__(self, ventana):
        super().__init__()
        self.v = ventana
        self.actual = [0.0, 0.0, 0.0]
        self.setFixedHeight(6)

    def poner(self, partes):
        cuenta = {e: n for n, e in partes}
        total = sum(cuenta.values())
        objetivo = [cuenta.get(e, 0) / total if total else 0.0 for e in self.ORDEN]
        self.setToolTip("  ·  ".join(f"{cuenta[e]} {ESTADOS[e][0].lower()}" for e in self.ORDEN if cuenta.get(e)))
        inicio = list(self.actual)

        def paso(f):
            self.actual = [a + (b - a) * f for a, b in zip(inicio, objetivo)]
            self.update()

        animar(self, "barra", 0.0, 1.0, 800, paso, QEasingCurve.Type.InOutCubic)

    def paintEvent(self, _):
        t = self.v.tema
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        recorte = QPainterPath()
        recorte.addRoundedRect(r, 3, 3)
        p.setClipPath(recorte)
        p.fillRect(r, QColor(t["line"]))
        x = r.left()
        for f, estado in zip(self.actual, self.ORDEN):
            ancho = r.width() * f
            p.fillRect(QRectF(x, r.top(), ancho, r.height()), QColor(t[ESTADOS[estado][1]]))
            x += ancho


class BarraProgreso(QWidget):
    """Línea fina sobre la barra de acción mientras se escriben los archivos."""

    def __init__(self, ventana):
        super().__init__()
        self.v = ventana
        self.valor, self.opacidad = 0.0, 0.0
        self.setFixedHeight(3)

    def poner(self, f):
        self.valor = f
        self.opacidad = 1.0
        self.repaint()

    def terminar(self):
        animar(self, "op", 1.0, 0.0, 900, self._op, QEasingCurve.Type.InCubic)

    def _op(self, v):
        self.opacidad = v
        self.update()

    def paintEvent(self, _):
        if self.opacidad <= 0.01:
            return
        t = self.v.tema
        p = QPainter(self)
        p.setOpacity(self.opacidad)
        ancho = self.width() * self.valor
        g = QLinearGradient(0, 0, max(ancho, 1), 0)
        g.setColorAt(0, QColor(t["accent"]))
        g.setColorAt(1, QColor(t["accent_hover"]))
        p.fillRect(QRectF(0, 0, ancho, self.height()), QBrush(g))


class Aviso(QWidget):
    """Tarjeta flotante abajo a la derecha que entra deslizándose y se va sola."""

    def __init__(self, padre, ventana):
        super().__init__(padre)
        self.v = ventana
        self.texto, self.tono, self.vida = "", "bien", 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.apagar = QTimer(self)
        self.apagar.setSingleShot(True)
        self.apagar.timeout.connect(lambda: animar(self, "vida", self.vida, 0.0, 320, self._vida,
                                                   QEasingCurve.Type.InCubic))
        self.hide()

    def _vida(self, v):
        self.vida = v
        self.setVisible(v > 0.01)
        self.update()

    def mostrar(self, texto, tono="bien", ms=4500):
        self.texto, self.tono = texto, tono
        fm = QFontMetrics(fuente(F_TEXTO, 13, QFont.Weight.DemiBold))
        ancho = min(fm.horizontalAdvance(texto) + 64, 560)
        padre = self.parentWidget()
        self.setGeometry(padre.width() - ancho - 24, padre.height() - 130, ancho, 56)
        self.raise_()
        animar(self, "vida", self.vida, 1.0, 380, self._vida, QEasingCurve.Type.OutBack)
        self.apagar.start(ms)

    def paintEvent(self, _):
        t = self.v.tema
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        v = max(0.0, min(self.vida, 1.15))
        p.setOpacity(min(v, 1.0))
        p.translate(0, (1.0 - v) * 22)
        caja = QRectF(self.rect()).adjusted(1, 1, -1, -9)
        color = QColor(t[self.tono if self.tono in ("ok", "warn", "bad") else
                         {"bien": "ok", "alerta": "warn", "mal": "bad"}.get(self.tono, "accent")])
        p.setPen(QPen(alfa(color, 0.7), 1))
        p.setBrush(QColor(t["surface2"]))
        p.drawRoundedRect(caja, 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(alfa(color, 0.18))
        p.drawEllipse(QPointF(caja.left() + 22, caja.center().y()), 9, 9)
        p.setBrush(color)
        p.drawEllipse(QPointF(caja.left() + 22, caja.center().y()), 4, 4)
        p.setPen(QColor(t["ink"]))
        p.setFont(fuente(F_TEXTO, 13, QFont.Weight.DemiBold))
        texto = p.fontMetrics().elidedText(self.texto, Qt.TextElideMode.ElideRight, int(caja.width() - 52))
        p.drawText(caja.adjusted(40, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, texto)


class PastillaEstado(QStyledItemDelegate):
    def __init__(self, ventana):
        super().__init__(ventana)
        self.v = ventana

    def paint(self, p, opcion, indice):
        o = QStyleOptionViewItem(opcion)
        self.initStyleOption(o, indice)
        o.text = ""
        o.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, o, p, o.widget)
        estado = indice.data(Qt.ItemDataRole.UserRole + 1)
        if estado not in ESTADOS:
            return
        texto, color = ESTADOS[estado]
        t = self.v.tema
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(fuente(F_TEXTO, 12, QFont.Weight.DemiBold))
        ancho = p.fontMetrics().horizontalAdvance(texto) + 22
        caja = QRectF(opcion.rect.left() + 10, opcion.rect.center().y() - 10.5, ancho, 22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t[color + "_soft"]))
        p.drawRoundedRect(caja, 11, 11)
        p.setPen(QColor(t[color]))
        p.drawText(caja, Qt.AlignmentFlag.AlignCenter, texto)
        p.restore()


class IconoCarpeta(QWidget):
    """Carpeta con flecha que flota suave mientras se espera el lote."""

    def __init__(self, ventana):
        super().__init__()
        self.v = ventana
        self.fase = 0.0
        self.setFixedSize(64, 62)
        self.reloj = QTimer(self)
        self.reloj.timeout.connect(self._tic)

    def showEvent(self, e):
        if ANIMAR[0]:
            self.reloj.start(33)

    def hideEvent(self, e):
        self.reloj.stop()

    def _tic(self):
        if not ANIMAR[0]:
            self.reloj.stop()
            return
        self.fase += 0.06
        self.update()

    def paintEvent(self, _):
        t = self.v.tema
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(0, 4 + 3 * math.sin(self.fase))
        p.setPen(QPen(QColor(t["accent"]), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(QColor(t["accent_soft"]))
        c = QPainterPath()
        c.moveTo(6, 12)
        c.lineTo(24, 12)
        c.lineTo(29, 18)
        c.lineTo(58, 18)
        c.lineTo(58, 48)
        c.lineTo(6, 48)
        c.closeSubpath()
        p.drawPath(c)
        dy = 2.5 * max(0.0, math.sin(self.fase * 2))           # la flecha 'empuja' hacia adentro
        p.drawLine(QPointF(32, 24 + dy), QPointF(32, 38 + dy))
        p.drawLine(QPointF(26, 32 + dy), QPointF(32, 38 + dy))
        p.drawLine(QPointF(38, 32 + dy), QPointF(32, 38 + dy))


class ZonaVacia(QFrame):
    """Estado inicial: suelta aquí la carpeta, o elige una reciente."""

    def __init__(self, ventana):
        super().__init__()
        self.v = ventana
        self.activa = False
        self.setMaximumWidth(620)
        self.setMinimumHeight(330)
        col = QVBoxLayout(self)
        col.setContentsMargins(40, 36, 40, 32)
        col.setSpacing(6)
        col.addWidget(IconoCarpeta(ventana), 0, Qt.AlignmentFlag.AlignHCenter)
        col.addSpacing(8)
        self.titulo = QLabel("", objectName="vacioTitulo", alignment=Qt.AlignmentFlag.AlignCenter)
        self.texto = QLabel("", objectName="suave", alignment=Qt.AlignmentFlag.AlignCenter)
        self.texto.setWordWrap(True)
        col.addWidget(self.titulo)
        col.addWidget(self.texto)
        col.addSpacing(14)
        self.boton = QPushButton("Elegir carpeta", objectName="primario")
        self.boton.setMinimumWidth(200)
        self.boton.clicked.connect(ventana.elegir_carpeta)
        col.addWidget(self.boton, 0, Qt.AlignmentFlag.AlignHCenter)
        col.addSpacing(18)
        self.l_recientes = QLabel("Recientes", objectName="seccion")
        col.addWidget(self.l_recientes)
        self.caja_recientes = QVBoxLayout()
        self.caja_recientes.setSpacing(6)
        col.addLayout(self.caja_recientes)
        col.addStretch(1)

    def poner(self, titulo, texto, recientes):
        self.titulo.setText(titulo)
        self.texto.setText(texto)
        while self.caja_recientes.count():
            w = self.caja_recientes.takeAt(0).widget()
            if w:
                w.deleteLater()
        fm = QFontMetrics(fuente(F_MONO, 12))
        for ruta in recientes[:4]:
            b = QPushButton(fm.elidedText(ruta, Qt.TextElideMode.ElideMiddle, 500), objectName="reciente")
            b.setToolTip(ruta)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, r=ruta: self.v.abrir_ruta(r))
            self.caja_recientes.addWidget(b)
        self.l_recientes.setVisible(bool(recientes))

    def resaltar(self, si):
        self.activa = si
        if not hasattr(self, "hormigas"):
            self.fase = 0.0
            self.hormigas = QTimer(self)
            self.hormigas.timeout.connect(self._tic)
        if si and ANIMAR[0]:
            self.hormigas.start(40)                       # el borde punteado camina mientras arrastras
        else:
            self.hormigas.stop()
        self.update()

    def _tic(self):
        self.fase += 1.0
        self.update()

    def paintEvent(self, e):
        t = self.v.tema
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pluma = QPen(QColor(t["accent"] if self.activa else tk(t, "line_fuerte")), 1.5, Qt.PenStyle.DashLine)
        pluma.setDashPattern([5, 4])
        pluma.setDashOffset(-getattr(self, "fase", 0.0))
        p.setPen(pluma)
        p.setBrush(QColor(t["accent_soft"] if self.activa else t["surface"]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 18, 18)


# ── ventana ────────────────────────────────────────────────────────────────

class Ventana(QMainWindow):
    COLUMNAS = ["Estado", "Tipo", "N° documento", "IdRequerimiento", "Fecha actual", "Cambios", "Avisos"]

    def __init__(self, carpeta_inicial=None):
        super().__init__()
        self.cfg = ST.ajustes("ReprocesoComprobantes", "Reproceso") if ST and hasattr(ST, "ajustes") else QSettings("ReprocesoComprobantes", "Reproceso")   # cambio: modo portable
        self.tema = CLARO if self.cfg.value("tema") == "claro" else OSCURO      # oscuro por defecto
        self.fecha = date.today()
        self.resultados = []
        self.numeros = {}            # ruta -> número de documento nuevo
        self.ultimo_respaldo = None
        self.filtro_activo = "todos"
        self._mensaje_fijo = None    # (texto, tono) mientras dura un aviso
        self._det_clave = None       # qué muestra el detalle (para fundir solo cuando cambia)
        self.perfil = str(self.cfg.value("perfil", "EC") or "EC")
        self.perfil = self.perfil if self.perfil in PERFILES else "EC"
        self.perfil_manual = False   # True si el usuario eligió el país a mano para este lote
        self._carpeta_previa = None
        self._lote_info = dict(leido=False, asoc=False, ts=False, paises=Counter())
        self._ver_asoc = self._ver_ts = True
        self._limite_bo = None       # Bolivia: hasta cuándo vale la hora sellada
        self._an_pulso = None
        if not SIN_ANIMACION[0]:                         # preferencia común a todos los módulos (si hay tema)
            ANIMAR[0] = (ST.animaciones_activas() if ST and hasattr(ST, "animaciones_activas")
                         else str(self.cfg.value("animar", True)).lower() in ("true", "1"))

        self.setWindowTitle("Reproceso de comprobantes")
        self.setMinimumSize(980, 600)
        self._tamano_inicial()
        self.setAcceptDrops(True)

        raiz = QWidget(objectName="raiz")
        self.setCentralWidget(raiz)
        col = QVBoxLayout(raiz)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.addWidget(self._cabecera())
        cuerpo = QHBoxLayout()
        cuerpo.setContentsMargins(0, 0, 0, 0)
        cuerpo.setSpacing(0)
        cuerpo.addWidget(self._panel())
        cuerpo.addWidget(self._principal(), 1)
        col.addLayout(cuerpo, 1)
        self.aviso = Aviso(raiz, self)

        QShortcut(QKeySequence("F5"), self, self.analizar)
        QShortcut(QKeySequence("Ctrl+Return"), self, self.aplicar)
        QShortcut(QKeySequence("Ctrl+F"), self, lambda: (self.buscar.setFocus(), self.buscar.selectAll()))
        QShortcut(QKeySequence("Ctrl+O"), self, self.elegir_carpeta)

        self.aplicar_tema()
        inicial = carpeta_inicial or self.cfg.value("carpeta", "")
        if inicial and Path(inicial).is_dir():
            self.ed_carpeta.setText(str(inicial))
        self.analizar()

    # ── construcción ────────────────────────────────────────────────────────

    def _seccion(self, texto):
        return QLabel(texto, objectName="seccion")

    def _cabecera(self):
        cab = QFrame(objectName="cabecera")
        fila = QHBoxLayout(cab)
        fila.setContentsMargins(26, 16, 26, 16)
        fila.setSpacing(10)
        titulos = QVBoxLayout()
        titulos.setSpacing(1)
        titulos.addWidget(QLabel("Reproceso de comprobantes", objectName="titulo"))
        titulos.addWidget(QLabel("Fecha de emisión nueva y limpieza de campos antes de reenviar el lote",
                                 objectName="suave"))
        fila.addLayout(titulos)
        fila.addSpacing(28)
        self.ed_carpeta = QLineEdit(objectName="rutaLote",
                                    placeholderText="Pega la ruta de la carpeta o arrástrala a la ventana")
        self.ed_carpeta.setMinimumWidth(260)
        self.ed_carpeta.editingFinished.connect(self.analizar)
        fila.addWidget(self.ed_carpeta, 1)
        b = QPushButton("Elegir carpeta", objectName="secundario")
        b.setToolTip("Ctrl+O")
        b.clicked.connect(self.elegir_carpeta)
        fila.addWidget(b)
        self.b_abrir_carpeta = QPushButton("Abrir", objectName="plano")
        self.b_abrir_carpeta.setToolTip("Abrir la carpeta del lote en el explorador")
        self.b_abrir_carpeta.clicked.connect(
            lambda: self.carpeta() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.carpeta()))))
        fila.addWidget(self.b_abrir_carpeta)
        fila.addSpacing(18)
        self.b_anim = QPushButton("", objectName="plano")
        self.b_anim.setToolTip("Apágala si el equipo va lento o entras por escritorio remoto")
        self.b_anim.clicked.connect(self.alternar_animacion)
        fila.addWidget(self.b_anim)
        self.b_tema = QPushButton("", objectName="secundario")
        self.b_tema.clicked.connect(self.cambiar_tema)
        fila.addWidget(self.b_tema)
        return cab

    def _panel(self):
        panel = QFrame(objectName="panel")
        panel.setFixedWidth(320)
        self.panel = panel
        fuera = QVBoxLayout(panel)
        fuera.setContentsMargins(0, 0, 0, 0)
        fuera.setSpacing(0)

        dentro = QWidget(objectName="panelInterior")
        col = QVBoxLayout(dentro)
        col.setContentsMargins(22, 22, 22, 12)
        col.setSpacing(6)

        col.addWidget(self._seccion("País del lote"))
        col.addSpacing(2)
        self.caja_paises = QWidget()
        self.flujo_paises = Flujo(self.caja_paises, 6)
        self.g_pais = QButtonGroup(self)
        self.fichas_pais = {}
        for k in ORDEN_PAISES:
            f = Ficha(PERFILES[k]["nombre"], self)
            f.setToolTip(f"Reglas de reproceso de {PERFILES[k]['nombre']} ({PERFILES[k]['ente']})")
            f.setAccessibleName(f"País {PERFILES[k]['nombre']}")
            f.clicked.connect(lambda _=False, k=k: self.elegir_pais(k))
            self.g_pais.addButton(f)
            self.flujo_paises.addWidget(f)
            self.fichas_pais[k] = f
        col.addWidget(self.caja_paises)
        self.nota_pais = QLabel("", objectName="suave")
        self.nota_pais.setWordWrap(True)
        col.addWidget(self.nota_pais)

        col.addSpacing(16)
        col.addWidget(self._seccion("1 · Fecha de emisión"))
        self.sello = Sello(self)
        self.sello.clicked.connect(self.abrir_calendario)
        col.addWidget(self.sello)
        f = QHBoxLayout()
        self.nota_fecha = QLabel("", objectName="suave")
        self.b_hoy = QPushButton("Volver a hoy", objectName="plano")
        self.b_hoy.clicked.connect(lambda: self.poner_fecha(date.today()))
        f.addWidget(self.nota_fecha, 1)
        f.addWidget(self.b_hoy)
        col.addLayout(f)

        col.addSpacing(18)
        col.addWidget(self._seccion("2 · Campos que se borran"))
        col.addSpacing(2)
        self.caja_fichas = QWidget()
        self.flujo = Flujo(self.caja_fichas, 6)
        self.fichas = {}
        col.addWidget(self.caja_fichas)
        self.l_vaciar = QLabel("Se vacían (quedan como <Campo />)", objectName="suave")
        col.addWidget(self.l_vaciar)
        self.caja_vaciar = QWidget()
        self.flujo_vaciar = Flujo(self.caja_vaciar, 6)
        self.fichas_vaciar = {}
        col.addWidget(self.caja_vaciar)
        col.addSpacing(2)
        self.ed_extra = QLineEdit(placeholderText="Otro campo + Enter")
        self.ed_extra.setToolTip("Agrega otro campo a borrar. Se recuerda para la próxima vez.")
        self.ed_extra.returnPressed.connect(self.agregar_campo)
        col.addWidget(self.ed_extra)

        col.addSpacing(18)
        col.addWidget(self._seccion("3 · Opciones"))
        self.c_asociados = Interruptor("No tocar el documento asociado", self,
                                       "Las notas de crédito conservan intacto el bloque <DocumentosAsociados>")
        self.c_timestamp = Interruptor("Actualizar también el Timestamp", self,
                                       "El campo adicional Timestamp toma la fecha nueva")
        self.c_respaldo = Interruptor("Guardar respaldo de los originales", self,
                                      "Copia cada archivo a una subcarpeta respaldo_… antes de escribirlo")
        for c in (self.c_asociados, self.c_timestamp, self.c_respaldo):
            c.setChecked(True)
            col.addWidget(c)
        self.c_completar = Interruptor("Completar fechas vacías", self,
                                       "Si FechaEmisionPais o FechaEmisionFormatoPais viene vacía, con texto que no es "
                                       "fecha, sin etiqueta o con el nombre mal escrito, se rellena con la fecha nueva "
                                       "y el formato que usa el resto del lote. Solo los campos de fecha del país.")
        self.c_completar.setChecked(str(self.cfg.value("completar_fecha", True)).lower() in ("true", "1"))
        self.c_completar.toggled.connect(lambda v: (self.cfg.setValue("completar_fecha", v), self.analizar()))
        col.addWidget(self.c_completar)
        self.c_numero = Interruptor("Editar el N° de documento", self,
                                    "Con esto activo, doble clic en un N° de documento de la tabla para escribir otro")
        self.c_numero.toggled.connect(self.permitir_numero)
        col.addWidget(self.c_numero)
        self.c_asociados.toggled.connect(self.analizar)
        self.c_timestamp.toggled.connect(self.analizar)
        self.c_respaldo.toggled.connect(lambda _: (self._actualizar_botones(), self.mostrar_detalle()))

        col.addSpacing(18)
        col.addWidget(self._seccion("4 · Salida"))
        self.c_lotes = Interruptor(f"Lotes de {TAM_LOTE} para Satcom", self,
                                   f"Arma Satcom_<fecha>/01_LISTOS_SATCOM/<tipo>/Lote_01… de a {TAM_LOTE} archivos y manda a "
                                   "02_REVISAR los que rebotarían. Los originales no se tocan.")
        self.c_formatear = Interruptor("XML legible (pretty print)", self,
                                       "Una etiqueta por línea con sangría, mismo orden y mismos datos")
        self.c_utf8 = Interruptor("UTF-8 sin BOM", self, "Evita el error de prólogo XML inválido")
        self.c_limpiar = Interruptor("Limpiar datos de origen", self,
                                     "Quita espacios al inicio y al final de RUC/NIT, correos y códigos, "
                                     "y los caracteres invisibles o de control que deja el PMS/POS")
        for clave, c in (("salida_lotes", self.c_lotes), ("salida_formatear", self.c_formatear),
                         ("salida_utf8", self.c_utf8), ("salida_limpiar", self.c_limpiar)):
            c.setChecked(str(self.cfg.value(clave, True)).lower() in ("true", "1"))
            c.toggled.connect(lambda v, k=clave: self.cfg.setValue(k, v))
            col.addWidget(c)
        self.c_lotes.toggled.connect(lambda _: (self._ajustar_opciones(), self._actualizar_botones(), self.mostrar_detalle()))
        for c in (self.c_formatear, self.c_utf8, self.c_limpiar):
            c.toggled.connect(self.analizar)

        col.addSpacing(16)
        self.l_reglas = self._seccion("Reglas")
        col.addWidget(self.l_reglas)
        self.reglas = QLabel("", objectName="suave")
        self.reglas.setWordWrap(True)
        self.reglas.setTextFormat(Qt.TextFormat.RichText)
        col.addWidget(self.reglas)

        col.addSpacing(12)
        col.addWidget(QLabel("Archivos que se leen", objectName="suave"))
        self.ed_patron = QLineEdit(objectName="rutaLote")
        self.ed_patron.setText(str(self.cfg.value("patron", "Comprobante_*.xml") or "Comprobante_*.xml"))
        self.ed_patron.setToolTip("Patrón del nombre de los XML del lote; * vale por cualquier texto")
        self.ed_patron.editingFinished.connect(self.analizar)
        col.addWidget(self.ed_patron)
        col.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(dentro)
        fuera.addWidget(scroll, 1)
        fuera.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma",
                               alignment=Qt.AlignmentFlag.AlignCenter))
        fuera.addSpacing(12)
        self.reloj_pais = QTimer(self)                   # Bolivia: el sello muestra la hora en vivo
        self.reloj_pais.timeout.connect(self.sello.update)
        self.reloj_cuenta = QTimer(self)                 # Bolivia: cuenta regresiva de 3 minutos
        self.reloj_cuenta.timeout.connect(self._tic_bolivia)
        self._poner_perfil(self.perfil)
        return panel

    def _principal(self):
        area = QWidget()
        col = QVBoxLayout(area)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        cont = QWidget()
        c = QVBoxLayout(cont)
        c.setContentsMargins(26, 20, 26, 16)
        c.setSpacing(12)
        self.pila = QStackedWidget()
        c.addWidget(self.pila, 1)
        col.addWidget(cont, 1)

        # página 0: sin lote
        vacio = QWidget()
        v = QVBoxLayout(vacio)
        v.addStretch(2)
        self.zona = ZonaVacia(self)
        fila = QHBoxLayout()
        fila.addStretch(1)
        fila.addWidget(self.zona, 4)
        fila.addStretch(1)
        v.addLayout(fila)
        v.addStretch(3)
        self.pila.addWidget(vacio)

        # página 1: lote cargado
        lote = QWidget()
        l = QVBoxLayout(lote)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(10)

        ff = QHBoxLayout()
        ff.setSpacing(10)
        self.filtros = {}
        grupo = QButtonGroup(self)
        for clave, etiqueta, color in (("todos", "Archivos en el lote", None),
                                       (PENDIENTE, "Por corregir", "warn"),
                                       (LISTO, "Listos para reenviar", "ok"),
                                       (REVISAR, "Necesitan revisión", "bad")):
            fb = Kpi(self, clave, etiqueta, color)
            fb.clicked.connect(lambda _=False, k=clave: self.filtrar(k))
            grupo.addButton(fb)
            self.filtros[clave] = fb
            ff.addWidget(fb)
        self.filtros["todos"].setChecked(True)
        l.addLayout(ff)
        self.barra_lote = BarraLote(self)
        l.addWidget(self.barra_lote)
        l.addSpacing(4)

        hh = QHBoxLayout()
        hh.setSpacing(8)
        self.buscar = QLineEdit(placeholderText="Buscar por número, IdRequerimiento o archivo   (Ctrl+F)")
        self.buscar.setClearButtonEnabled(True)
        self.buscar.setMinimumWidth(180)
        self.buscar.textChanged.connect(lambda _: self.refrescar_filas())
        hh.addWidget(self.buscar, 1)
        self.chips = {}                                  # nuevo: filtros rápidos por novedad de origen
        for clave, texto, ayuda in (("limpieza", "Con limpieza", "Solo los archivos a los que se les limpió algo del origen"),
                                    ("completa", "Fecha completada", "Solo los archivos con una fecha vacía o faltante que se completó")):
            ch = Ficha(texto, self)
            ch.setToolTip(ayuda)
            ch.setAccessibleName(ayuda)
            ch.base = texto
            ch.toggled.connect(lambda _: self.refrescar_filas())
            ch.hide()
            self.chips[clave] = ch
            hh.addWidget(ch)
        self.botones_barra = []
        for texto, corto, ayuda, fn in (
                ("Copiar IdRequerimiento", "Copiar IDs",
                 "Copia los de las filas seleccionadas, o los de todas las visibles",
                 lambda: self.copiar("id_req", "IdRequerimiento")),
                ("Copiar N° de documento", "Copiar N°",
                 "Copia los de las filas seleccionadas, o los de todas las visibles",
                 lambda: self.copiar("numero_final", "números de documento")),
                ("Exportar CSV", "CSV", "Guarda la tabla (filtrada) como CSV", self.exportar)):
            b = QPushButton(texto, objectName="secundario")
            b.setToolTip(ayuda)
            b.clicked.connect(fn)
            self.botones_barra.append((b, texto, corto))
            hh.addWidget(b)
        l.addLayout(hh)

        self.tabla = QTableWidget(0, len(self.COLUMNAS))
        self.tabla.setHorizontalHeaderLabels(self.COLUMNAS)
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.verticalHeader().setDefaultSectionSize(40)
        self.tabla.setShowGrid(False)
        self.tabla.setWordWrap(False)
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.tabla.itemChanged.connect(self.numero_editado)
        self.tabla.setSortingEnabled(True)
        self.tabla.setItemDelegateForColumn(0, PastillaEstado(self))
        self.tabla.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabla.customContextMenuRequested.connect(self.menu_fila)
        self.tabla.itemSelectionChanged.connect(self.mostrar_detalle)
        self.tabla.itemDoubleClicked.connect(
            lambda it: None if (it.column() == 2 and self.c_numero.isChecked()) else self.abrir_archivo())
        h = self.tabla.horizontalHeader()
        h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        h.setHighlightSections(False)
        for i, w in enumerate((118, 124, 108, 172, 108, 146)):
            self.tabla.setColumnWidth(i, w)
        h.setStretchLastSection(True)
        h.setMinimumSectionSize(50)
        self.tabla.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.tabla.setMinimumHeight(140)

        det = QFrame(objectName="tarjeta")
        d = QVBoxLayout(det)
        d.setContentsMargins(18, 14, 14, 12)
        d.setSpacing(8)
        dh = QHBoxLayout()
        dh.setSpacing(8)
        self.det_titulo = QLabel("Resumen del lote", objectName="seccion")
        self.det_archivo = QLabel("", objectName="archivo")
        self.det_archivo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.b_abrir = QPushButton("Abrir archivo", objectName="plano")
        self.b_abrir.clicked.connect(self.abrir_archivo)
        dh.addWidget(self.det_titulo)
        dh.addWidget(self.det_archivo, 1)
        dh.addWidget(self.b_abrir)
        d.addLayout(dh)
        self.detalle = QTextBrowser(objectName="detalleTexto")
        self.detalle.setOpenLinks(False)
        self.detalle.anchorClicked.connect(self._enlace)         # nuevo: archivos y filtros clicables
        d.addWidget(self.detalle, 1)
        det.setMinimumWidth(320)
        det.setMinimumHeight(150)

        self.partidor = QSplitter(Qt.Orientation.Horizontal)
        self.partidor.setHandleWidth(12)
        self.partidor.addWidget(self.tabla)
        self.partidor.addWidget(det)
        self.partidor.setStretchFactor(0, 3)
        self.partidor.setStretchFactor(1, 2)
        self.partidor.setChildrenCollapsible(False)
        l.addWidget(self.partidor, 1)
        self.pila.addWidget(lote)

        # barra de acción
        barra = QFrame(objectName="barraAccion")
        pila_barra = QVBoxLayout(barra)
        pila_barra.setContentsMargins(0, 0, 0, 0)
        pila_barra.setSpacing(0)
        self.progreso = BarraProgreso(self)
        pila_barra.addWidget(self.progreso)
        b = QHBoxLayout()
        b.setContentsMargins(26, 9, 26, 12)
        b.setSpacing(8)
        pila_barra.addLayout(b)
        self.mensaje = QLabel("", objectName="suave")
        self.mensaje.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.mensaje.setWordWrap(True)
        b.addWidget(self.mensaje, 1)
        self.b_deshacer = QPushButton("Deshacer el último cambio", objectName="plano")
        self.b_deshacer.clicked.connect(self.deshacer)
        self.b_deshacer.hide()
        self.b_respaldo = QPushButton("Abrir respaldo", objectName="plano")
        self.b_respaldo.clicked.connect(self.abrir_respaldo)
        self.b_respaldo.hide()
        self.b_revisar = QPushButton("Abrir revisar", objectName="plano")        # nuevo: 02_REVISAR en un clic
        self.b_revisar.setToolTip(f"Abre {CARPETA_REVISAR} con los archivos excluidos y su MOTIVOS.txt")
        self.b_revisar.clicked.connect(self.abrir_revisar)
        self.b_revisar.hide()
        self.b_nota = QPushButton("Copiar nota del ticket", objectName="plano")
        self.b_nota.setToolTip("Nota de cierre en párrafos: qué se hizo, lotes, consecutivos y los excluidos con su motivo")
        self.b_nota.clicked.connect(self.copiar_nota)
        self.b_nota.hide()
        self.b_analizar = QPushButton("Volver a analizar", objectName="secundario")
        self.b_analizar.setToolTip("F5")
        self.b_analizar.clicked.connect(self.analizar)
        self.b_aplicar = QPushButton("Aplicar cambios", objectName="primario")
        self.b_aplicar.setToolTip("Ctrl+Enter")
        self.b_aplicar.setMinimumWidth(260)
        self.b_aplicar.clicked.connect(self.aplicar)
        for w in (self.b_deshacer, self.b_respaldo, self.b_revisar, self.b_nota, self.b_analizar, self.b_aplicar):
            b.addWidget(w)
        col.addWidget(barra)
        return area

    # ── campos que se borran ────────────────────────────────────────────────

    def _agregar_ficha(self, tag, prendida, extra, vaciar=False):
        f = Ficha(tag, self, extra)
        f.setChecked(prendida)
        f.brillo = 1.0 if prendida else 0.0
        f.toggled.connect(self.analizar)
        if vaciar:
            f.setToolTip(f"<{tag}> queda vacío para que se recalcule")
            f.setAccessibleName(f"Vaciar <{tag}>")
        if extra:
            f.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            f.customContextMenuRequested.connect(lambda _pos, t=tag: self.quitar_campo(t))
        (self.flujo_vaciar if vaciar else self.flujo).addWidget(f)
        (self.fichas_vaciar if vaciar else self.fichas)[tag] = f
        return f

    def _guardar_extras(self):
        extras = [t for t, f in self.fichas.items() if f.extra]
        self.cfg.setValue(f"tags_extra_{self.perfil}", extras)

    def _extras_guardados(self):
        valor = self.cfg.value(f"tags_extra_{self.perfil}", None)
        if valor is None and self.perfil == "EC":       # lo que se guardaba antes de haber países
            valor = self.cfg.value("tags_extra", [])
        valor = valor or []
        return [valor] if isinstance(valor, str) else list(valor)

    # ── país ────────────────────────────────────────────────────────────────

    def perfil_actual(self):
        return PERFILES[self.perfil]

    def elegir_pais(self, clave):
        """El usuario eligió el país a mano: manda sobre lo detectado hasta que cambie la carpeta."""
        self.perfil_manual = True
        self._poner_perfil(clave)
        self.analizar()

    def _poner_perfil(self, clave):
        self.perfil = clave
        self.cfg.setValue("perfil", clave)
        P = PERFILES[clave]
        self.fichas_pais[clave].setChecked(True)
        for flujo, fichas in ((self.flujo, self.fichas), (self.flujo_vaciar, self.fichas_vaciar)):
            for f in list(fichas.values()):
                f.hide()
                flujo.removeWidget(f)
                f.deleteLater()
            fichas.clear()
        for tag in P["borrar"]:
            self._agregar_ficha(tag, True, extra=False)
        for tag in P["opcionales"]:
            self._agregar_ficha(tag, False, extra=False)
        for tag in self._extras_guardados():
            if RE_NOMBRE_TAG.match(tag) and tag not in self.fichas:
                self._agregar_ficha(tag, False, extra=True)
        for tag in P["vaciar"]:
            self._agregar_ficha(tag, True, extra=False, vaciar=True)
        self.l_vaciar.setVisible(bool(P["vaciar"]))
        self.caja_vaciar.setVisible(bool(P["vaciar"]))
        for caja, flujo in ((self.caja_fichas, self.flujo), (self.caja_vaciar, self.flujo_vaciar)):
            flujo.setGeometry(QRect(0, 0, max(caja.width(), 200), caja.height()))   # acomoda ya, sin parpadeo
            caja.updateGeometry()
        self.l_reglas.setText(f"Reglas de {P['nombre']} ({P['ente']})")
        self.reglas.setText("<br>".join(f"·&nbsp;{html.escape(x)}" for x in P["reglas"]))
        if P["hora"] is not None:
            self.reloj_pais.start(1000)
            self.sello.setToolTip(f"En {P['nombre']} la fecha y la hora se ponen solas al aplicar")
        else:
            self.reloj_pais.stop()
            self.sello.setToolTip("Cambiar la fecha")
        self._ajustar_opciones()
        self._pintar_nota_fecha()
        self.sello.sellar()

    def agregar_campo(self):
        nuevos = []
        for tag in re.split(r"[,;\s]+", self.ed_extra.text().strip()):
            tag = tag.strip("<>/ ")
            if not tag:
                continue
            if not RE_NOMBRE_TAG.match(tag):
                self.decir(f"«{tag}» no es un nombre de campo XML válido.", 6000, "alerta")
                continue
            if tag in self.fichas:
                self.fichas[tag].setChecked(True)
                continue
            self._agregar_ficha(tag, True, extra=True).setChecked(True)
            nuevos.append(tag)
        self.ed_extra.clear()
        if nuevos:
            self._guardar_extras()
            self.caja_fichas.updateGeometry()
            self.analizar()

    def quitar_campo(self, tag):
        f = self.fichas.pop(tag, None)
        if f:
            self.flujo.removeWidget(f)
            f.deleteLater()
            self._guardar_extras()
            self.analizar()
            self.decir(f"Se quitó <{tag}> de la lista.", 4000)

    # ── tamaño de la ventana ────────────────────────────────────────────────

    def _tamano_inicial(self):
        pantalla = QApplication.primaryScreen()
        libre = pantalla.availableGeometry() if pantalla else None
        if not libre:
            self.resize(1360, 860)
            return
        ancho = min(1500, int(libre.width() * 0.94))
        alto = min(940, int(libre.height() * 0.92))
        self.resize(max(ancho, 980), max(alto, 600))
        self.move(libre.center() - self.rect().center())
        self._abrir_maximizada = libre.width() < 1300 or libre.height() < 820

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not hasattr(self, "partidor"):
            return
        ancho = self.width()
        for b, largo, corto in self.botones_barra:
            b.setText(corto if ancho < 1500 else largo)
        self.panel.setFixedWidth(292 if ancho < 1180 else 320)
        vertical = ancho < 1380                             # con poco ancho el detalle baja
        orient = Qt.Orientation.Vertical if vertical else Qt.Orientation.Horizontal
        if self.partidor.orientation() != orient:
            self.partidor.setOrientation(orient)
            total = self.partidor.height() if vertical else self.partidor.width()
            self.partidor.setSizes([int(total * 0.6), int(total * 0.4)])

    # ── tema ────────────────────────────────────────────────────────────────

    def aplicar_tema(self):
        if ST:
            hoja = ST.hoja(QSS, self.tema)
        else:
            hoja = QSS
            valores = dict(self.tema,
                           f_display=", ".join(f'"{f}"' for f in F_DISPLAY),
                           f_texto=", ".join(f'"{f}"' for f in F_TEXTO),
                           f_mono=", ".join(f'"{f}"' for f in F_MONO))
            for clave in sorted(valores, key=len, reverse=True):
                hoja = hoja.replace("@" + clave, valores[clave])
        QApplication.instance().setStyleSheet(hoja)
        self.b_tema.setText("Tema claro" if self.tema is OSCURO else "Tema oscuro")
        self._texto_anim()
        if ST:
            ST.pulir(self, tema=self.tema)
        self.pintar_filas()
        self.mostrar_detalle()
        self._actualizar_botones()
        for w in self.findChildren(QWidget):
            w.update()

    def cambiar_tema(self):
        self.tema = CLARO if self.tema is OSCURO else OSCURO
        self.cfg.setValue("tema", "oscuro" if self.tema is OSCURO else "claro")
        self.aplicar_tema()

    # ── fecha ───────────────────────────────────────────────────────────────

    def poner_fecha(self, f):
        cambio = f != self.fecha
        self.fecha = f
        if cambio:
            self.sello.sellar()
        self.sello.update()
        self.analizar()

    def abrir_calendario(self):
        if self.perfil_actual()["hora"] is not None:
            self.aviso.mostrar(f"En {self.perfil_actual()['nombre']} la fecha y la hora se ponen solas al aplicar",
                               "alerta", 3500)
            return
        dlg = QDialog(self, Qt.WindowType.Popup)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(6, 6, 6, 6)
        cal = QCalendarWidget()
        cal.setLocale(QLocale(QLocale.Language.Spanish, QLocale.Country.Ecuador))
        cal.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        cal.setSelectedDate(QDate(self.fecha.year, self.fecha.month, self.fecha.day))
        cal.clicked.connect(lambda q: (dlg.accept(), self.poner_fecha(date(q.year(), q.month(), q.day()))))
        lay.addWidget(cal)
        dlg.move(self.sello.mapToGlobal(QPoint(0, self.sello.height())))
        dlg.exec()

    # ── carpeta ─────────────────────────────────────────────────────────────

    def opciones(self):
        P = self.perfil_actual()
        tags = [t for t, f in self.fichas.items() if f.isChecked()]
        vaciar = [t for t, f in self.fichas_vaciar.items() if f.isChecked()]
        hora = hora_pais(P["hora"]) if P["hora"] is not None else None   # Bolivia: se recalcula al aplicar
        return Opciones(fecha=(hora.date() if hora else self.fecha).strftime("%d/%m/%Y"), tags=tags,
                        proteger_asociados=(not self._ver_asoc) or self.c_asociados.isChecked(),
                        timestamp=self._ver_ts and self.c_timestamp.isChecked(),
                        campos_fecha=tuple(P["fechas"]), fechas_si_hay=tuple(P.get("fechas_si_hay", ())),
                        reemplazo_global=P["global_"],
                        vaciar=vaciar, hora=hora, completar=self.c_completar.isChecked(),
                        moldes=self._lote_info.get("moldes", {}))

    def salida(self):
        return Salida(limpiar=self.c_limpiar.isChecked(), formatear=self.c_formatear.isChecked(),
                      utf8=self.c_utf8.isChecked())

    def _ajustar_opciones(self):
        """Solo se muestran las opciones que aplican al país y a lo que trae el lote."""
        P, info = self.perfil_actual(), self._lote_info
        self._ver_asoc = info["asoc"] if info["leido"] else P["hora"] is None
        self._ver_ts = P["hora"] is None and (info["ts"] if info["leido"] else True)
        self.c_asociados.setVisible(self._ver_asoc)
        self.c_timestamp.setVisible(self._ver_ts)
        self.c_numero.setVisible(P["numero"])
        if hasattr(self, "c_lotes"):                     # con lotes los originales no se tocan: no hace falta respaldo
            self.c_respaldo.setVisible(not self.c_lotes.isChecked())
        if not P["numero"] and self.c_numero.isChecked():
            self.c_numero.setChecked(False)

    def _leer_lote(self, archivos):
        """Antes de analizar: de qué país es el lote y qué trae (notas de crédito, Timestamp)."""
        info = dict(leido=True, asoc=False, ts=False, paises=Counter())
        textos = []
        for p in archivos:
            try:
                texto = leer(p)[0]
            except OSError:
                continue
            textos.append(texto)
            m = re.search(r"<Pais>\s*([^<]*?)\s*</Pais>", texto)
            info["paises"][clave_pais(m.group(1)) if m else ""] += 1
            info["asoc"] = info["asoc"] or "<DocumentosAsociados" in texto
            info["ts"] = info["ts"] or RE_TIMESTAMP.search(texto) is not None
        info["moldes"] = moldes_de(textos)               # nuevo: formato de cada fecha en el lote
        return info

    def _nota_pais(self):
        P, paises = self.perfil_actual(), self._lote_info["paises"]
        conocidos = [(k, n) for k, n in paises.most_common() if k]
        if not self._lote_info["leido"]:
            return "Se detecta solo al abrir el lote (por el campo <Pais> de los XML).", "suave"
        if not conocidos:
            return f"Los XML no traen <Pais>: se usan las reglas de {P['nombre']}.", "alerta"
        if len(conocidos) > 1:
            return "El lote mezcla países: " + " · ".join(f"{PERFILES[k]['nombre']} {n}" for k, n in conocidos), "alerta"
        k, n = conocidos[0]
        if k != self.perfil:
            return f"Elegiste {P['nombre']}, pero el lote es de {PERFILES[k]['nombre']} ({n}).", "alerta"
        return f"Detectado en el lote: {P['nombre']} ({n} XML).", "suave"

    def carpeta(self):
        texto = self.ed_carpeta.text().strip().strip('"')
        return Path(texto) if texto else None

    def recientes(self):
        r = self.cfg.value("recientes", []) or []
        r = [r] if isinstance(r, str) else list(r)
        return [x for x in r if x and Path(x).is_dir()]

    def _recordar(self, carpeta):
        r = [str(carpeta)] + [x for x in self.recientes() if x != str(carpeta)]
        self.cfg.setValue("recientes", r[:6])

    def abrir_ruta(self, ruta):
        self.ed_carpeta.setText(str(ruta))
        self.analizar()

    def elegir_carpeta(self):
        inicio = str(self.carpeta() or (self.recientes() or [str(Path.home())])[0])
        ruta = QFileDialog.getExistingDirectory(self, "Carpeta con los XML", inicio)
        if ruta:
            self.abrir_ruta(ruta)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self.zona.resaltar(True)

    def dragLeaveEvent(self, e):
        self.zona.resaltar(False)

    def dropEvent(self, e):
        self.zona.resaltar(False)
        ruta = Path(e.mimeData().urls()[0].toLocalFile())
        self.abrir_ruta(ruta if ruta.is_dir() else ruta.parent)

    # ── análisis ────────────────────────────────────────────────────────────

    def analizar(self, *_):
        if not hasattr(self, "b_aplicar"):
            return
        self._pintar_nota_fecha()
        self.cfg.setValue("patron", self.ed_patron.text().strip() or "Comprobante_*.xml")

        carpeta = self.carpeta()
        self.resultados = []
        self.b_abrir_carpeta.setEnabled(bool(carpeta and carpeta.is_dir()))
        if str(carpeta) != str(self._carpeta_previa):     # carpeta nueva: el país se vuelve a detectar
            self._carpeta_previa = carpeta
            self.perfil_manual = False
        if not carpeta or not carpeta.is_dir():
            self._lote_info = dict(leido=False, asoc=False, ts=False, paises=Counter())
            self._ajustar_opciones()
            self._pintar_nota_pais()
            if carpeta:
                self._vacio("No encuentro esa carpeta", f"Revisa la ruta: {carpeta}")
            else:
                self._vacio("Suelta aquí la carpeta del lote",
                            "O pega la ruta arriba. Nada se escribe hasta que pulses Aplicar cambios, "
                            "y antes ves línea por línea qué cambia en cada XML.")
            self._actualizar_botones()
            return

        self.cfg.setValue("carpeta", str(carpeta))
        patron = self.ed_patron.text().strip() or "*.xml"
        try:
            archivos = listar(carpeta, patron)
        except OSError as e:
            self._vacio("No se pudo abrir la carpeta", str(e))
            self._actualizar_botones()
            return
        if not archivos:
            self._vacio("Esta carpeta no tiene comprobantes",
                        f"Busqué archivos llamados {patron}. Si los tuyos se llaman distinto, "
                        "cámbialo en «Archivos que se leen», a la izquierda.")
            self._actualizar_botones()
            return

        self._recordar(carpeta)
        self._lote_info = self._leer_lote(archivos)
        detectado = next((k for k, _ in self._lote_info["paises"].most_common() if k), "")
        if detectado and not self.perfil_manual and detectado != self.perfil:
            self._poner_perfil(detectado)
        self._ajustar_opciones()
        self._pintar_nota_pais()
        op = self.opciones()
        for i, p in enumerate(archivos):
            self.resultados.append(analizar_archivo(p, op, self.numeros.get(p), self.salida(), revisar_aduana=True))
            if i % 40 == 39:
                self.decir(f"Analizando {i + 1} de {len(archivos)}…", 0)
                QApplication.processEvents()
        for r in self.resultados:
            if r.pais and r.pais != self.perfil:
                r.avisos.append(f"Este XML es de {PERFILES[r.pais]['nombre']}, no de {self.perfil_actual()['nombre']}")
        veces = {}
        for r in self.resultados:
            veces[(r.tipo, r.numero_final)] = veces.get((r.tipo, r.numero_final), 0) + 1
        for r in self.resultados:
            if r.numero_nuevo and veces[(r.tipo, r.numero_final)] > 1:
                r.avisos.append(f"El N° {r.numero_final} está repetido en el lote")
        primera = self.pila.currentIndex() != 1
        if primera:
            self._det_clave = "lote"                       # la página entera entra con fundido; el detalle no
        self.pila.setCurrentIndex(1)
        self.poblar()
        if primera:
            self.tabla.setFocus()
            self._fundir(self.pila.widget(1), 380)
        if self._mensaje_fijo and self._mensaje_fijo[0].startswith("Analizando"):
            self._mensaje_fijo = None
        self._actualizar_botones()

    def _vacio(self, titulo, texto):
        self.zona.poner(titulo, texto, self.recientes())
        self.pila.setCurrentIndex(0)

    def _pintar_nota_fecha(self):
        hoy = date.today()
        P = self.perfil_actual()
        if P["hora"] is not None:
            self.nota_fecha.setText(f"Se sella al aplicar · el {P['ente']} da 3 minutos")
            self.nota_fecha.setObjectName("alerta")
        elif self.fecha == hoy:
            self.nota_fecha.setText("Es la fecha de hoy")
            self.nota_fecha.setObjectName("suave")
        else:
            dias = (self.fecha - hoy).days
            self.nota_fecha.setText(f"Ojo: {'en' if dias > 0 else 'hace'} {plural(abs(dias), 'día', 'días')}, no es hoy")
            self.nota_fecha.setObjectName("alerta")
        self.nota_fecha.style().unpolish(self.nota_fecha)
        self.nota_fecha.style().polish(self.nota_fecha)
        self.b_hoy.setVisible(self.fecha != hoy and P["hora"] is None)

    def _pintar_nota_pais(self):
        texto, tono = self._nota_pais()
        self.nota_pais.setText(texto)
        self.nota_pais.setObjectName(tono)
        self.nota_pais.style().unpolish(self.nota_pais)
        self.nota_pais.style().polish(self.nota_pais)

    def _tic_bolivia(self):
        """Cuenta regresiva después de aplicar en Bolivia: el SIN da 3 minutos."""
        if self._limite_bo is None:
            self.reloj_cuenta.stop()
            return
        quedan = int(self._limite_bo - time.monotonic())
        if quedan > 0:
            self.decir(f"⏱  {self.perfil_actual()['nombre']}: envía el lote al {self.perfil_actual()['ente']} "
                       f"en los próximos {quedan // 60}:{quedan % 60:02d}", 0, "alerta")
        else:
            self._limite_bo = None
            self.reloj_cuenta.stop()
            self.decir("Pasaron los 3 minutos: vuelve a aplicar para sellar la hora otra vez antes de enviar.", 0, "mal",
                       aviso=True)
            self.analizar()

    def _cambios_de(self, r):
        partes = []
        if r.cambios and any(c.despues is not None for c in r.cambios):
            partes.append("hora" if self.perfil_actual()["hora"] is not None else "fecha")
        if r.borrados or r.vaciados:
            partes.append(plural(len(r.borrados) + len(r.vaciados), "campo", "campos"))
        if r.numero_nuevo:
            partes.append("N°")
        if r.completados:
            partes.append("fecha completada")
        if r.limpiezas:
            partes.append("limpieza")
        return " + ".join(partes).capitalize() if partes else "—"

    def _lotes(self):
        listos = [r for r in self.resultados if r.estado != REVISAR]
        por_tipo = Counter(r.tipo for r in listos)
        return listos, sum(-(-n // TAM_LOTE) for n in por_tipo.values()), por_tipo

    def _actualizar_botones(self):
        n = sum(1 for r in self.resultados if r.cambia)
        if self.c_lotes.isChecked():
            listos, k, _ = self._lotes()
            self.b_aplicar.setEnabled(bool(listos))
            self.b_aplicar.setText(f"Preparar {len(listos)} para Satcom · {plural(k, 'lote', 'lotes')}" if listos
                                   else ("Nada para Satcom" if self.resultados else "Preparar para Satcom"))
            n = len(listos)
        else:
            self.b_aplicar.setEnabled(n > 0)
            if n:
                self.b_aplicar.setText(f"Aplicar cambios a {plural(n, 'archivo', 'archivos')}")
            else:
                self.b_aplicar.setText("Nada por corregir" if self.resultados else "Aplicar cambios")
        self.b_analizar.setEnabled(bool(self.carpeta()))
        self._pulso(n > 0)
        if not self._mensaje_fijo:
            self._pintar_mensaje(*self._estado_lote())

    def _estado_lote(self):
        """Lo que dice la barra de abajo cuando no hay un aviso puntual."""
        if not self.resultados:
            return "Paso a paso: elige la fecha, marca los campos que se borran y revisa el lote antes de aplicar.", "suave"
        n = sum(1 for r in self.resultados if r.cambia)
        revisar = sum(1 for r in self.resultados if r.estado == REVISAR)
        if self.c_lotes.isChecked():
            listos, k, _ = self._lotes()
            if not listos:
                return "Todo el lote necesita revisión: no queda nada para Satcom.", "mal"
            texto = (f"{plural(len(listos), 'archivo va', 'archivos van')} a {CARPETA_LISTOS} en "
                     f"{plural(k, 'lote', 'lotes')} de hasta {TAM_LOTE}")
            texto += f" · {revisar} a {CARPETA_REVISAR}." if revisar else ". Los originales no se tocan."
            return texto, ("alerta" if revisar else "suave")
        if not n:
            if revisar:
                return f"Nada que corregir automáticamente; {plural(revisar, 'archivo necesita', 'archivos necesitan')} revisión a mano.", "mal"
            return "Todo el lote está listo para reenviar.", "bien"
        P = self.perfil_actual()
        texto = (f"{plural(n, 'archivo', 'archivos')} se sellan con la hora de {P['nombre']} al aplicar"
                 if P["hora"] is not None else
                 f"{plural(n, 'archivo', 'archivos')} quedan con fecha de emisión {self.fecha:%d/%m/%Y}")
        texto += ", con respaldo de los originales." if self.c_respaldo.isChecked() else ". Sin respaldo: no se podrá deshacer."
        if revisar:
            texto += f"  {plural(revisar, 'archivo necesita', 'archivos necesitan')} revisión."
        return texto, ("suave" if self.c_respaldo.isChecked() and not revisar else "alerta")

    # ── tabla ───────────────────────────────────────────────────────────────

    def poblar(self):
        elegido = self._resultado_actual()
        elegido = elegido.path if elegido else None
        t = self.tabla
        t.setSortingEnabled(False)
        t.blockSignals(True)
        t.setRowCount(len(self.resultados))
        mono = fuente(F_MONO, 12)
        fila_elegida = -1
        for fila, r in enumerate(self.resultados):
            notas = r.problemas + r.avisos
            celdas = [ESTADOS[r.estado][0], r.tipo, r.numero_final, r.id_req, r.fecha_actual,
                      self._cambios_de(r),
                      "  ·  ".join(notas) if len(notas) > 1 else (notas[0] if notas else "")]
            for c, texto in enumerate(celdas):
                it = QTableWidgetItem(texto)
                it.setData(Qt.ItemDataRole.UserRole, fila)
                it.setData(Qt.ItemDataRole.UserRole + 1, r.estado)
                it.setData(Qt.ItemDataRole.UserRole + 2, bool(r.numero_nuevo))
                it.setToolTip(r.path.name if c < 5 else
                              (self._tip_cambios(r) if c == 5 else self._tip_avisos(r)))
                if c == 2 and r.numero_nuevo:
                    it.setToolTip(f"Número nuevo. En el archivo todavía dice {r.numero}")
                editable = c == 2 and self.c_numero.isChecked() and r.numero != "—"
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsEditable if editable
                            else it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if c in (2, 3, 4):
                    it.setFont(mono)
                t.setItem(fila, c, it)
            if r.path == elegido:
                fila_elegida = fila
        t.blockSignals(False)
        t.setSortingEnabled(True)
        total = len(self.resultados)
        cuenta = {e: sum(1 for r in self.resultados if r.estado == e) for e in ESTADOS}
        for clave, fb in self.filtros.items():
            fb.poner(total if clave == "todos" else cuenta[clave], total)
        self.barra_lote.poner([(cuenta[PENDIENTE], PENDIENTE), (cuenta[LISTO], LISTO), (cuenta[REVISAR], REVISAR)])
        for clave, ch in self.chips.items():
            n = sum(1 for r in self.resultados if (r.limpiezas if clave == "limpieza" else r.completados))
            ch.setText(f"{ch.base} · {n}")
            if not n and ch.isChecked():
                ch.blockSignals(True)
                ch.setChecked(False)
                ch._poner(0.0)
                ch.blockSignals(False)
            ch.setVisible(n > 0)
            ch.updateGeometry()
        self.pintar_filas()
        self.refrescar_filas()
        if fila_elegida >= 0:
            for f in range(t.rowCount()):
                if t.item(f, 0).data(Qt.ItemDataRole.UserRole) == fila_elegida:
                    t.selectRow(f)
                    break
        self.mostrar_detalle()

    def _tip_avisos(self, r):
        """Tooltip de la columna Avisos: el texto completo, uno por línea (la celda se recorta)."""
        if not (r.problemas or r.avisos):
            return ""
        filas = ([f'<span style="font-weight:600">Revisar:</span> {html.escape(p)}' for p in r.problemas]
                 + [html.escape(a) for a in r.avisos])
        return "<p style='margin:0'>" + "<br>".join("• " + f for f in filas) + "</p>"

    def _tip_cambios(self, r):
        filas = []
        if r.borrados:
            filas.append("Se borran: " + ", ".join(r.borrados))
        if r.vaciados:
            filas.append("Se vacían: " + ", ".join(r.vaciados))
        if r.completados:
            filas.append("Fecha completada: " + "; ".join(r.completados))
        if r.limpiezas:
            filas.append("Limpieza: " + "; ".join(r.limpiezas))
        return "<p style='margin:0'>" + "<br>".join("• " + html.escape(f) for f in filas) + "</p>" if filas else ""

    def pintar_filas(self):
        if not hasattr(self, "tabla"):
            return
        suave, tinta, malo = QColor(self.tema["muted"]), QColor(self.tema["ink"]), QColor(self.tema["bad"])
        acento = QColor(self.tema["accent"])
        self.tabla.blockSignals(True)       # cambiar colores no es editar
        for f in range(self.tabla.rowCount()):
            for c in range(self.tabla.columnCount()):
                it = self.tabla.item(f, c)
                if not it:
                    continue
                revisar = it.data(Qt.ItemDataRole.UserRole + 1) == REVISAR
                if c == 2 and it.data(Qt.ItemDataRole.UserRole + 2):
                    it.setForeground(acento)
                else:
                    it.setForeground(malo if (c == 6 and revisar) else (suave if c in (1, 5, 6) else tinta))
        self.tabla.blockSignals(False)
        self.tabla.viewport().update()

    # ── número de documento ─────────────────────────────────────────────────

    def permitir_numero(self, activo):
        if self.resultados:
            self.poblar()
        if activo:
            self.decir("Doble clic en un N° de documento para escribir el nuevo. Déjalo vacío para volver al original.", 8000)

    def numero_editado(self, it):
        if it.column() != 2 or self.tabla.signalsBlocked():
            return
        r = self.resultados[it.data(Qt.ItemDataRole.UserRole)]
        nuevo = it.text().strip()
        if nuevo == r.numero_final:
            return
        if nuevo.isdigit() and r.numero.isdigit():
            nuevo = nuevo.zfill(len(r.numero))          # 946 -> 000000946
        if nuevo and re.search(r"[<>&\s]", nuevo):
            self.decir("El número no puede llevar espacios ni los símbolos < > &.", 6000, "alerta")
            nuevo = self.numeros.get(r.path, "")
        if not nuevo or nuevo == r.numero:
            self.numeros.pop(r.path, None)
        else:
            self.numeros[r.path] = nuevo
        QTimer.singleShot(0, self.analizar)             # fuera del evento de edición

    def filtrar(self, clave):
        self.filtro_activo = clave
        self.refrescar_filas()

    def refrescar_filas(self):
        aguja = self.buscar.text().strip().lower()
        visibles = 0
        for f in range(self.tabla.rowCount()):
            r = self.resultados[self.tabla.item(f, 0).data(Qt.ItemDataRole.UserRole)]
            ok = self.filtro_activo in ("todos", r.estado)
            prendidos = [k for k, ch in self.chips.items() if ch.isChecked()]
            if ok and prendidos:                         # nuevo: chips de novedad de origen
                ok = ("limpieza" in prendidos and bool(r.limpiezas)) or ("completa" in prendidos and bool(r.completados))
            if ok and aguja:
                ok = aguja in f"{r.numero} {r.numero_final} {r.id_req} {r.path.name} {r.tipo}".lower()
            self.tabla.setRowHidden(f, not ok)
            visibles += ok
        if self.resultados and visibles == 0:
            self.decir("Ninguna fila coincide con el filtro o la búsqueda.", 4000, "alerta")

    def _resultado_actual(self):
        if not hasattr(self, "tabla"):
            return None
        filas = self.tabla.selectionModel().selectedRows() if self.tabla.selectionModel() else []
        if len(filas) != 1:
            return None
        i = self.tabla.item(filas[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        return self.resultados[i] if i is not None and i < len(self.resultados) else None

    def _filas_objetivo(self):
        """Seleccionadas si hay más de una; si no, todas las visibles en su orden."""
        t = self.tabla
        elegidas = sorted(i.row() for i in t.selectionModel().selectedRows())
        filas = elegidas if len(elegidas) > 1 else [f for f in range(t.rowCount()) if not t.isRowHidden(f)]
        return [self.resultados[t.item(f, 0).data(Qt.ItemDataRole.UserRole)] for f in filas]

    # ── detalle ─────────────────────────────────────────────────────────────

    def _fila_resumen(self, etiqueta, valor, color=None):
        t = self.tema
        return (f'<tr><td width="165" nowrap style="color:{t["muted"]}; padding:5px 12px 5px 0" valign="top">{etiqueta}</td>'
                f'<td style="color:{color or t["ink"]}; padding:5px 0">{valor}</td></tr>')

    def _html_resumen(self, lista):
        """Qué le va a pasar al lote (o a las filas elegidas) antes de aplicar."""
        t = self.tema
        mono = ", ".join(f"'{f}'" for f in F_MONO)

        def span(texto, color=None, fija=False, negrita=False):
            estilo = (f"color:{color};" if color else "") + (f"font-family:{mono};" if fija else "")
            texto = f"<b>{texto}</b>" if negrita else texto
            return f'<span style="{estilo}">{texto}</span>'

        def enlace(href, texto, color=None):
            return (f'<a href="{href}" style="color:{color or t["accent"]}; text-decoration:none">{texto}</a>')

        n = sum(1 for r in lista if r.cambia)
        revisar = [r for r in lista if r.estado == REVISAR]
        op = self.opciones()
        if self.c_lotes.isChecked():                     # nuevo: el titular dice lo mismo que la barra y la nota
            van = len(lista) - len(revisar)
            titular = (f"Se van a preparar {span(van, t['accent'], negrita=True)} de {len(lista)} archivos"
                       + (" (" + enlace("filtro:revisar", plural(len(revisar), "pasa a revisión", "pasan a revisión"), t["bad"])
                          + ")." if revisar else ".")) if van else "Ningún archivo queda listo para Satcom."
        else:
            titular = ((f"Se van a corregir {span(n, t['accent'], negrita=True)} de {len(lista)} archivos"
                        + (" (" + enlace("filtro:revisar", plural(len(revisar), "necesita revisión", "necesitan revisión"),
                                         t["bad"]) + ")." if revisar else "."))
                       if n else "No hay nada por corregir en estos archivos.")
        partes = [f'<p style="font-size:17px; color:{tk(t, "ink_alto")}; margin:2px 0 12px">{titular}</p>']
        filas = []
        fechas = {}
        for r in lista:
            fechas[r.fecha_actual] = fechas.get(r.fecha_actual, 0) + 1
        actuales = ", ".join(span(f, fija=True) + (" " + span(f"({c})", t["muted"]) if len(fechas) > 1 else "")
                             for f, c in sorted(fechas.items(), key=lambda x: -x[1])[:4])
        P = self.perfil_actual()
        filas.append(self._fila_resumen("País", f"{P['nombre']} {span('· ' + P['ente'], t['muted'])}"))
        if op.hora:
            nuevo = span(f"hora actual de {P['nombre']} al aplicar", t["accent"], negrita=True)
            campos = " · ".join(tuple(op.campos_fecha) + tuple(op.fechas_si_hay))
            filas.append(self._fila_resumen(campos, f"{actuales} {span('&nbsp;→&nbsp;', t['muted'])} {nuevo}"))
        else:
            filas.append(self._fila_resumen("Fecha de emisión",
                                            f"{actuales} {span('&nbsp;→&nbsp;', t['muted'])} "
                                            + span(op.fecha, t["accent"], fija=True, negrita=True)))
            if tuple(op.campos_fecha) != CAMPOS_FECHA:
                filas.append(self._fila_resumen("Campos de fecha", ", ".join(span(c, fija=True) for c in op.campos_fecha)
                                                + span(" (los demás no se tocan)", t["muted"])))
        cuenta = {}
        for r in lista:
            for tag in r.borrados:
                cuenta[tag] = cuenta.get(tag, 0) + 1
        if cuenta:
            campos = "<br>".join(span(f"&lt;{html.escape(k)}&gt;", fija=True) + " "
                                 + span(f"en {plural(v, 'archivo', 'archivos')}", t["muted"])
                                 for k, v in sorted(cuenta.items(), key=lambda x: -x[1]))
        else:
            campos = span("Ninguno de los marcados aparece en estos archivos", t["muted"])
        filas.append(self._fila_resumen("Campos que se borran", campos))
        vacios = {}
        for r in lista:
            for tag in r.vaciados:
                vacios[tag] = vacios.get(tag, 0) + 1
        if op.vaciar:
            filas.append(self._fila_resumen("Campos que se vacían", "<br>".join(
                span(f"&lt;{html.escape(k)} /&gt;", fija=True) + " "
                + span(f"en {plural(vacios.get(k, 0), 'archivo', 'archivos')}", t["muted"]) for k in op.vaciar)))
        if self._ver_ts:
            filas.append(self._fila_resumen("Timestamp", ("pasa a " + span(op.fecha_iso, fija=True))
                                            if op.timestamp else "no se toca", None if op.timestamp else t["muted"]))
        completos = sum(1 for r in lista if r.completados)
        if completos:
            filas.append(self._fila_resumen("Fechas completadas", enlace("chip:completa", plural(completos, "archivo", "archivos"))
                                            + span(" · venían vacías o sin etiqueta", t["muted"])))
        nc = sum(1 for r in lista if r.tipo == "Nota de crédito")
        if nc and self._ver_asoc:
            filas.append(self._fila_resumen("Notas de crédito",
                                            f"{nc} · el documento asociado "
                                            + ("queda intacto" if op.proteger_asociados else "<b>también se edita</b>"),
                                            None if op.proteger_asociados else t["warn"]))
        con_numero = sum(1 for r in lista if r.numero_nuevo)
        if con_numero:
            filas.append(self._fila_resumen("N° de documento", f"cambia en {plural(con_numero, 'archivo', 'archivos')}",
                                            t["accent"]))
        if self.c_lotes.isChecked():
            listos, k, por_tipo = self._lotes()
            dentro = {id(r) for r in lista}
            listos = [r for r in listos if id(r) in dentro]
            filas.append(self._fila_resumen("Salida", f"{span(len(listos), t['accent'], negrita=True)} a "
                                            f"{span(CARPETA_LISTOS, fija=True)} en {plural(k, 'lote', 'lotes')} de hasta {TAM_LOTE}"
                                            + "<br>" + span(" · ".join(f"{PLURAL_TIPO.get(x, x)}: {plural(-(-c // TAM_LOTE), 'lote', 'lotes')}"
                                                                       for x, c in por_tipo.items()), t["muted"])))
            sal = self.salida()
            formato = [x for x, si in (("XML legible", sal.formatear), ("UTF-8 sin BOM", sal.utf8)) if si]
            filas.append(self._fila_resumen("Formato", " · ".join(formato) or "como vienen", None if formato else t["muted"]))
            limpios = sum(1 for r in lista if r.limpiezas)
            if sal.limpiar or limpios:
                filas.append(self._fila_resumen("Limpieza de origen", enlace("chip:limpieza", f"{plural(limpios, 'archivo', 'archivos')} con datos sucios")
                                                if limpios else "nada que limpiar", None if limpios else t["muted"]))
            filas.append(self._fila_resumen("Originales", "no se tocan", t["ok"]))
        else:
            filas.append(self._fila_resumen("Respaldo",
                                            "sí, en una subcarpeta respaldo_… (se puede deshacer)"
                                            if self.c_respaldo.isChecked() else "<b>no</b> · el cambio no se podrá deshacer",
                                            t["ok"] if self.c_respaldo.isChecked() else t["warn"]))
        partes.append('<table cellspacing="0" width="100%">' + "".join(filas) + "</table>")
        if revisar:
            partes.append(f'<p style="color:{t["bad"]}; margin:16px 0 4px"><b>'
                          f'{plural(len(revisar), "archivo necesita", "archivos necesitan")} revisión a mano</b></p>')
            indice = {id(r): i for i, r in enumerate(self.resultados)}
            for r in revisar[:6]:
                nombre = span(enlace(f"fila:{indice.get(id(r), -1)}", html.escape(r.path.name), t["ink"]), fija=True)
                partes.append(f'<p style="margin:3px 0">{nombre} '
                              f'{span("· " + html.escape("; ".join(r.problemas)), t["muted"])}</p>')
            if len(revisar) > 6:
                partes.append(f'<p style="color:{t["muted"]}; margin:3px 0">… y {len(revisar) - 6} más '
                              f'({enlace("filtro:revisar", "ver todos")}).</p>')
        partes.append(f'<p style="color:{t["muted"]}; margin:18px 0 0">Elige un archivo de la tabla para ver, '
                      f'línea por línea, qué cambia.</p>')
        return "".join(partes)

    def _enlace(self, url):
        """Clic en el resumen: lleva a la fila del archivo o prende el filtro."""
        destino = url.toString()
        tipo, _, valor = destino.partition(":")
        if tipo == "filtro" and valor == "revisar":
            self.filtros[REVISAR].setChecked(True)
            self.filtrar(REVISAR)
        elif tipo == "chip" and valor in self.chips:
            self.chips[valor].setChecked(True)
        elif tipo == "fila" and valor.lstrip("-").isdigit():
            self.ir_a_resultado(int(valor))

    def ir_a_resultado(self, i):
        """Selecciona la fila del resultado i (quitando filtros si la tapan) y muestra su detalle."""
        if not 0 <= i < len(self.resultados):
            return
        t = self.tabla
        fila = next((f for f in range(t.rowCount()) if t.item(f, 0).data(Qt.ItemDataRole.UserRole) == i), -1)
        if fila < 0:
            return
        if t.isRowHidden(fila):
            self.buscar.clear()
            for ch in self.chips.values():
                ch.setChecked(False)
            estado = self.resultados[i].estado
            self.filtros[estado].setChecked(True)
            self.filtrar(estado)
        t.selectRow(fila)
        t.scrollToItem(t.item(fila, 0), QAbstractItemView.ScrollHint.PositionAtCenter)
        t.setFocus()

    def mostrar_detalle(self):
        if not hasattr(self, "detalle"):
            return
        r = self._resultado_actual()
        elegidas = len(self.tabla.selectionModel().selectedRows()) if self.tabla.selectionModel() else 0
        clave = str(r.path) if r else ("varias" if elegidas > 1 else "lote")
        self._pintar_detalle()
        if clave != self._det_clave:
            self._det_clave = clave
            self._fundir(self.detalle, 220)

    def _pintar_detalle(self):
        t = self.tema
        r = self._resultado_actual()
        self.b_abrir.setVisible(r is not None)
        if r is None:
            elegidas = len(self.tabla.selectionModel().selectedRows()) if self.tabla.selectionModel() else 0
            if elegidas > 1:
                self.det_titulo.setText(f"Resumen de {elegidas} filas")
                self.det_archivo.setText("")
                self.detalle.setHtml(self._html_resumen(self._filas_objetivo()))
            else:
                self.det_titulo.setText("Resumen del lote")
                self.det_archivo.setText(self.carpeta().name if self.carpeta() else "")
                self.detalle.setHtml(self._html_resumen(self.resultados) if self.resultados else "")
            return
        self.det_titulo.setText("Qué cambia")
        self.det_archivo.setText(r.path.name)
        self.det_archivo.setToolTip(str(r.path))
        mono = ", ".join(f"'{f}'" for f in F_MONO)
        texto_estado, color = ESTADOS[r.estado]
        partes = [f'<p style="margin:0 0 8px"><span style="background:{t[color + "_soft"]}; color:{t[color]}">'
                  f'&nbsp;<b>{texto_estado}</b>&nbsp;</span>'
                  f'<span style="color:{t["muted"]}">&nbsp;&nbsp;{html.escape(r.tipo)} · '
                  f'<span style="font-family:{mono}">{html.escape(r.numero_final)}</span> · '
                  f'IdReq <span style="font-family:{mono}">{html.escape(r.id_req)}</span></span></p>']
        for p in r.problemas:
            if AV:                                       # n32: no se envía hasta corregirlo (02_REVISAR)
                partes.append(AV.html(f"Revisar: {html.escape(p)}", AV.BLOQUEA))
            else:
                partes.append(f'<p style="color:{t["bad"]}; margin:4px 0"><b>Revisar:</b> {html.escape(p)}</p>')
        for a in r.avisos:
            partes.append(f'<p style="color:{t["warn"]}; margin:4px 0">{html.escape(a)}</p>')
        if not r.cambios:
            if not r.problemas:
                partes.append(f'<p style="color:{t["ok"]}; margin:8px 0"><b>Listo para reenviar.</b> '
                              f'La fecha de emisión ya es {r.fecha_actual} y no tiene campos de reproceso.</p>')
        else:
            mod = sum(1 for c in r.cambios if c.despues is not None)
            bor = len(r.cambios) - mod
            partes.append(f'<p style="color:{t["muted"]}; margin:4px 0 8px">'
                          f'{plural(mod, "línea modificada", "líneas modificadas")} · '
                          f'{plural(bor, "línea borrada", "líneas borradas")}</p>')
            filas = []
            for c in r.cambios:
                antes = html.escape(c.antes.strip())
                num = (f'<td width="40" align="right" valign="top" style="color:{t["muted"]}; '
                       f'padding:3px 10px 3px 0">{c.linea}</td>')
                filas.append(f'<tr>{num}<td bgcolor="{t["bad_soft"]}" style="color:{t["bad"]}; padding:3px 8px">'
                             f'−&nbsp;&nbsp;{antes if c.despues is not None else "<s>" + antes + "</s>"}</td></tr>')
                if c.despues is not None:
                    filas.append(f'<tr><td></td><td bgcolor="{t["ok_soft"]}" style="color:{t["ok"]}; padding:3px 8px">'
                                 f'+&nbsp;&nbsp;{html.escape(c.despues.strip())}</td></tr>')
            partes.append(f'<table width="100%" cellspacing="0" style="font-family:{mono}; font-size:12px">'
                          + "".join(filas) + "</table>")
        self.detalle.setHtml("".join(partes))

    # ── mensajes ────────────────────────────────────────────────────────────

    def _pintar_mensaje(self, texto, tono="suave"):
        self.mensaje.setText(texto)
        self.mensaje.setObjectName(tono)
        self.mensaje.style().unpolish(self.mensaje)
        self.mensaje.style().polish(self.mensaje)

    # ── animación ───────────────────────────────────────────────────────────

    def _fundir(self, widget, ms):
        """El widget aparece con un fundido corto; al terminar se quita el efecto (texto nítido)."""
        if not ANIMAR[0] or not widget.isVisible():
            return
        ef = QGraphicsOpacityEffect(widget)
        ef.setOpacity(0.15)
        widget.setGraphicsEffect(ef)
        animar(widget, "fundido", 0.15, 1.0, ms, ef.setOpacity, fin=lambda: widget.setGraphicsEffect(None))

    def _pulso(self, activo):
        """El botón de aplicar 'respira' mientras hay cambios pendientes."""
        ef = self.b_aplicar.graphicsEffect()
        if not isinstance(ef, QGraphicsDropShadowEffect):
            return
        if activo and ANIMAR[0]:
            if self._an_pulso is None:
                an = QVariantAnimation(self)
                an.setStartValue(0.0)
                an.setKeyValueAt(0.5, 1.0)
                an.setEndValue(0.0)
                an.setDuration(2400)
                an.setLoopCount(-1)
                an.setEasingCurve(QEasingCurve.Type.InOutSine)

                def paso(v, ef=ef):
                    ef.setBlurRadius(14 + 22 * float(v))
                    ef.setColor(alfa(self.tema.get("cta", self.tema["accent"]), 0.25 + 0.4 * float(v)))      # v3.2: halo rojo del CTA
                an.valueChanged.connect(paso)
                an.start()
                self._an_pulso = an
        elif self._an_pulso is not None:
            self._an_pulso.stop()
            self._an_pulso = None
            ef.setBlurRadius(22)
            ef.setColor(alfa(self.tema.get("cta", self.tema["accent"]), 80 / 255))

    def alternar_animacion(self):
        ANIMAR[0] = not ANIMAR[0]
        self.cfg.setValue("animar", ANIMAR[0])
        if ST and hasattr(ST, "poner_animaciones"):      # vale también para los demás módulos
            ST.poner_animaciones(ANIMAR[0])
        self._texto_anim()
        self._pulso(False)
        self._actualizar_botones()
        self.zona.resaltar(False)
        icono = self.zona.findChild(IconoCarpeta)
        if icono and ANIMAR[0] and icono.isVisible():
            icono.reloj.start(33)
        self.aviso.mostrar("Animaciones " + ("activas" if ANIMAR[0] else "apagadas"), "bien", 2200)

    def _texto_anim(self):
        self.b_anim.setText("Animación: " + ("sí" if ANIMAR[0] else "no"))

    def decir(self, texto, ms=7000, tono="suave", aviso=False):
        """Aviso en la barra de abajo (y flotante si aviso=True). Con ms=0 se queda hasta el próximo."""
        if texto and aviso:
            self.aviso.mostrar(texto, tono)
        if not texto:
            self._mensaje_fijo = None
            self._pintar_mensaje(*self._estado_lote())
            return
        self._mensaje_fijo = (texto, tono)
        self._pintar_mensaje(texto, tono)
        if ms:
            QTimer.singleShot(ms, lambda m=self._mensaje_fijo: self._mensaje_fijo == m and self.decir(""))

    # ── acciones ────────────────────────────────────────────────────────────

    def aplicar(self):
        if self.c_lotes.isChecked():
            return self.preparar_satcom()
        pendientes = [r for r in self.resultados if r.cambia]
        if not pendientes:
            return
        op = self.opciones()
        n = len(pendientes)
        caja = QMessageBox(self)
        caja.setIcon(QMessageBox.Icon.Question)
        caja.setWindowTitle("Aplicar cambios")
        P = self.perfil_actual()
        caja.setText(f"Se van a sobrescribir {plural(n, 'archivo', 'archivos')} "
                     + (f"con la hora actual de {P['nombre']}." if op.hora else f"con fecha de emisión {op.fecha}."))
        con_numero = sum(1 for r in pendientes if r.numero_nuevo)
        detalle = "Se guarda un respaldo de los originales en una subcarpeta." if self.c_respaldo.isChecked() \
            else "No se guardará respaldo: este cambio no se podrá deshacer."
        if con_numero:
            detalle += f"\n\n{con_numero} archivo{'s' if con_numero != 1 else ''} también cambia{'n' if con_numero != 1 else ''} de N° de documento."
        if op.hora:
            detalle += f"\n\nEl {P['ente']} da 3 minutos desde la hora sellada: envía el lote apenas termine."
        elif self.fecha != date.today():
            detalle += "\n\nOjo: la fecha elegida no es la de hoy."
        caja.setInformativeText(detalle)
        si = caja.addButton("Aplicar cambios", QMessageBox.ButtonRole.AcceptRole)
        caja.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        caja.exec()
        if caja.clickedButton() is not si:
            return

        if op.hora:                                      # la hora se toma justo antes de escribir
            op = self.opciones()
        respaldo = None
        if self.c_respaldo.isChecked():
            respaldo = self.carpeta() / f"respaldo_{datetime.now():%Y-%m-%d_%H%M%S}"
        hechos, fallos = [], []
        self.b_aplicar.setEnabled(False)
        self._pulso(False)
        for i, r in enumerate(pendientes, 1):
            try:
                if aplicar_archivo(r.path, op, respaldo, self.numeros.get(r.path), self.salida()):
                    hechos.append(r.path)
                    self.numeros.pop(r.path, None)
            except OSError as e:
                fallos.append(f"{r.path.name}: {e.strerror or e}")
            self.progreso.poner(i / n)                     # progreso real mientras escribe
            self.b_aplicar.setText(f"Escribiendo {i} de {n}…")
            QApplication.processEvents()
        self.progreso.terminar()
        self.ultimo_respaldo = (respaldo, hechos) if respaldo and hechos else None
        self.ultima_salida = None
        self.b_deshacer.setVisible(self.ultimo_respaldo is not None)
        self.b_respaldo.setText("Abrir respaldo")
        self.b_respaldo.setVisible(self.ultimo_respaldo is not None)
        self.b_revisar.hide()
        self.analizar()
        quedan = sum(1 for r in self.resultados if r.estado != LISTO)
        texto = f"✓ {plural(len(hechos), 'archivo corregido', 'archivos corregidos')}."
        texto += (" Todo el lote quedó listo para reenviar." if not quedan else
                  f" {plural(quedan, 'archivo todavía necesita', 'archivos todavía necesitan')} atención.")
        if respaldo and hechos:
            texto += f" Respaldo en {respaldo.name}."
        if hechos:
            P = self.perfil_actual()
            self.ultima_salida = None
            self.ultima_nota = nota_ticket(P["nombre"], P["ente"], self.carpeta(), op, None, pendientes, en_sitio=True)
            self.b_nota.show()
            anotar_bitacora(f"{P['nombre']} · {len(hechos)} XML corregidos en su carpeta · {self.carpeta().name}",
                            self.ultima_nota, dict(pais=P["nombre"], carpeta=str(self.carpeta()), modo="en_sitio",
                                                   corregidos=[r.numero_final for r in pendientes]))
        self.decir(texto, 0, "bien" if not quedan else "alerta")
        if hechos and op.hora:                           # Bolivia: arranca la cuenta regresiva
            self._limite_bo = time.monotonic() + TOLERANCIA_HORA
            self.reloj_cuenta.start(1000)
            self._tic_bolivia()
        if hechos:
            self.aviso.mostrar(f"✓ {plural(len(hechos), 'archivo corregido', 'archivos corregidos')}"
                               + ("" if not quedan else f" · {quedan} por revisar"), "bien" if not quedan else "alerta")
        if fallos:
            QMessageBox.warning(self, "Algunos archivos no se pudieron escribir",
                                "Ciérralos si están abiertos en otro programa y vuelve a intentar:\n\n"
                                + "\n".join(fallos[:15]))

    def preparar_satcom(self):
        """Arma la carga para Satcom: lotes de 10 por tipo en 01_LISTOS_SATCOM y lo que rebotaría en 02_REVISAR."""
        listos, k, por_tipo = self._lotes()
        revisar = [r for r in self.resultados if r.estado == REVISAR]
        if not listos:
            return
        op = self.opciones()
        P = self.perfil_actual()
        caja = QMessageBox(self)
        caja.setIcon(QMessageBox.Icon.Question)
        caja.setWindowTitle("Preparar para Satcom")
        caja.setText(f"Se prepara la carga para Satcom: {plural(len(listos), 'archivo', 'archivos')} en "
                     f"{plural(k, 'lote', 'lotes')} de hasta {TAM_LOTE}.")
        detalle = (f"Todo queda en {self.carpeta().name}\\Satcom_<fecha>\\{CARPETA_LISTOS}, separado por tipo de "
                   f"documento. Los originales no se tocan.")
        if revisar:
            detalle += f"\n\n{plural(len(revisar), 'archivo va', 'archivos van')} a {CARPETA_REVISAR} con sus motivos."
        if op.hora:
            detalle += (f"\n\n{P['nombre']}: la hora se sella ahora y el {P['ente']} da 3 minutos. Sube los lotes "
                        f"enseguida; si no alcanzas, vuelve a preparar.")
        elif self.fecha != date.today():
            detalle += "\n\nOjo: la fecha elegida no es la de hoy."
        caja.setInformativeText(detalle)
        si = caja.addButton("Preparar", QMessageBox.ButtonRole.AcceptRole)
        caja.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        caja.exec()
        if caja.clickedButton() is not si:
            return
        if op.hora:                                      # la hora se toma justo antes de escribir
            op = self.opciones()
        self.b_aplicar.setEnabled(False)
        self._pulso(False)

        def avance(i, total):
            self.progreso.poner(i / total)
            self.b_aplicar.setText(f"Preparando {i} de {total}…")
            QApplication.processEvents()
        try:
            salida = preparar_lotes(self.resultados, self.carpeta(), op, self.numeros, self.salida(), avance=avance)
        except OSError as e:
            self.progreso.terminar()
            self._actualizar_botones()
            return QMessageBox.warning(self, "No se pudo preparar la carga", str(e.strerror or e))
        self.progreso.terminar()
        hechos = [r for _, _, h in salida["lotes"] for r in h]
        self.ultima_salida = salida["raiz"]
        self.ultimo_respaldo = None
        self.ultima_nota = nota_ticket(P["nombre"], P["ente"], self.carpeta(), op, salida, self.resultados)
        anotar_bitacora(f"{P['nombre']} · {len(hechos)} listos en {plural(len(salida['lotes']), 'lote', 'lotes')} · "
                        f"{len(salida['revisar'])} a revisar · {self.carpeta().name}", self.ultima_nota,
                        dict(pais=P["nombre"], carpeta=str(self.carpeta()), salida=str(salida["raiz"]), modo="lotes",
                             lotes=[dict(carpeta=str(ruta.relative_to(salida["raiz"])), numeros=[r.numero_final for r in h])
                                    for _, ruta, h in salida["lotes"]],
                             revisar=[dict(numero=r.numero_final, archivo=r.path.name, motivos=r.problemas)
                                      for r in salida["revisar"]]))
        self.b_deshacer.hide()
        self.b_respaldo.setText("Abrir carga")
        self.b_respaldo.show()
        self.b_revisar.setText(f"Abrir revisar ({len(salida['revisar'])})")
        self.b_revisar.setVisible(bool(salida["revisar"]))
        self.b_nota.show()
        self._actualizar_botones()
        tono = "alerta" if salida["revisar"] else "bien"
        self.decir(f"✓ Carga lista en {salida['raiz'].name}\\{CARPETA_LISTOS}: {plural(len(hechos), 'archivo', 'archivos')} en "
                   f"{plural(len(salida['lotes']), 'lote', 'lotes')}" + (f" · {len(salida['revisar'])} en {CARPETA_REVISAR}"
                                                                    if salida["revisar"] else "") + ".", 0, tono)
        self.aviso.mostrar(f"✓ {len(hechos)} listos en {plural(len(salida['lotes']), 'lote', 'lotes')}"
                           + (f" · {len(salida['revisar'])} a revisar" if salida["revisar"] else ""), tono)
        if op.hora:                                      # Bolivia: arranca la cuenta regresiva
            self._limite_bo = time.monotonic() + TOLERANCIA_HORA
            self.reloj_cuenta.start(1000)
            self._tic_bolivia()
        if salida["fallos"]:
            QMessageBox.warning(self, "Algunos archivos no se pudieron escribir", "\n".join(salida["fallos"][:15]))

    def copiar_nota(self):
        if getattr(self, "ultima_nota", ""):
            QApplication.clipboard().setText(self.ultima_nota)
            self.decir("Nota del ticket copiada: pégala tal cual (solo párrafos).", 6000, "bien", aviso=True)

    def deshacer(self):
        if not self.ultimo_respaldo:
            return
        respaldo, archivos = self.ultimo_respaldo
        fallos = []
        for destino in archivos:
            try:
                shutil.copy2(respaldo / destino.name, destino)
            except OSError as e:
                fallos.append(f"{destino.name}: {e.strerror or e}")
        self.ultimo_respaldo = None
        self.b_deshacer.hide()
        self.b_respaldo.hide()
        self.b_revisar.hide()
        self.analizar()
        if fallos:
            QMessageBox.warning(self, "No se pudo restaurar todo", "\n".join(fallos[:15]))
        else:
            self.decir(f"Se restauraron {len(archivos)} archivos desde {respaldo.name}.", 0, aviso=True)

    def abrir_respaldo(self):
        if getattr(self, "ultima_salida", None):
            destino = self.ultima_salida / CARPETA_LISTOS
            return QDesktopServices.openUrl(QUrl.fromLocalFile(str(destino if destino.exists() else self.ultima_salida)))
        if self.ultimo_respaldo and self.ultimo_respaldo[0]:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ultimo_respaldo[0])))

    def abrir_revisar(self):
        if getattr(self, "ultima_salida", None) and (self.ultima_salida / CARPETA_REVISAR).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ultima_salida / CARPETA_REVISAR)))

    def copiar(self, campo, nombre):
        valores = [getattr(r, campo) for r in self._filas_objetivo() if getattr(r, campo) != "—"]
        if not valores:
            self.decir("No hay nada que copiar con el filtro actual.", 5000, "alerta")
            return
        QApplication.clipboard().setText("\n".join(valores))
        self.decir(f"{len(valores)} {nombre} copiados al portapapeles.", 5000, "bien", aviso=True)

    def exportar(self):
        if not self.resultados:
            return
        sugerido = str((self.carpeta() or Path.home()) / f"reporte_reproceso_{datetime.now():%Y%m%d_%H%M}.csv")
        ruta, _ = QFileDialog.getSaveFileName(self, "Exportar reporte", sugerido, "CSV (*.csv)")
        if not ruta:
            return
        try:
            with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["Estado", "Tipo", "NumeroDocumento", "NumeroNuevo", "IdRequerimiento", "FechaEmision",
                            "CamposPorBorrar", "Avisos", "Archivo"])
                for r in self._filas_objetivo():
                    w.writerow([ESTADOS[r.estado][0], r.tipo, r.numero, r.numero_nuevo or "", r.id_req, r.fecha_actual,
                                ", ".join(r.borrados), " | ".join(r.problemas + r.avisos), r.path.name])
        except OSError as e:
            QMessageBox.warning(self, "No se pudo guardar el reporte", str(e))
            return
        self.decir(f"Reporte guardado en {Path(ruta).name}.", 6000, "bien", aviso=True)

    def abrir_archivo(self):
        r = self._resultado_actual()
        if r:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(r.path)))

    def menu_fila(self, pos):
        if self.tabla.itemAt(pos) is None:
            return
        m = QMenu(self)
        uno = self._resultado_actual()
        if uno:
            a = QAction("Abrir archivo", m)
            a.triggered.connect(self.abrir_archivo)
            m.addAction(a)
            a = QAction("Abrir la carpeta", m)
            a.triggered.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(uno.path.parent))))
            m.addAction(a)
            m.addSeparator()
        a = QAction("Copiar IdRequerimiento", m)
        a.triggered.connect(lambda: self._copiar_seleccion("id_req"))
        m.addAction(a)
        a = QAction("Copiar N° de documento", m)
        a.triggered.connect(lambda: self._copiar_seleccion("numero_final"))
        m.addAction(a)
        m.exec(self.tabla.viewport().mapToGlobal(pos))

    def _copiar_seleccion(self, campo):
        t = self.tabla
        filas = sorted(i.row() for i in t.selectionModel().selectedRows())
        valores = [getattr(self.resultados[t.item(f, 0).data(Qt.ItemDataRole.UserRole)], campo) for f in filas]
        QApplication.clipboard().setText("\n".join(valores))
        self.decir(f"{len(valores)} valor{'es' if len(valores) != 1 else ''} copiado{'s' if len(valores) != 1 else ''}.",
                   5000, "bien", aviso=True)


def main():
    if "--sin-animacion" in sys.argv:                    # equipos lentos o escritorio remoto
        SIN_ANIMACION[0] = True
        ANIMAR[0] = False
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    if ST:
        ST.preparar(app)
    rutas = [a for a in sys.argv[1:] if not a.startswith("--")]
    carpeta = rutas[0] if rutas else None
    v = Ventana(carpeta)
    v.showMaximized()                                    # siempre lo mas grande posible (se ve la barra de tareas)
    sys.exit(app.exec())


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Reprocesos")
    main()
