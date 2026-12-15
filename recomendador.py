# -*- coding: utf-8 -*-
"""Recomendador: de un texto de ticket (pegado) a la herramienta que conviene abrir. Solo Escritorio.

No ejecuta nada y nunca lanza: ante texto vacio, en otro idioma o enorme devuelve sin sugerencias y seguro=False.
Las contrasenas, claves, usuarios de acceso remoto y tokens del texto se ocultan ANTES de leerlo y nunca salen en
`datos`, en los motivos ni en la bitacora (el dashboard solo anota «sugerencia X, abrio Y»).
"""
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field

import ediciones

VERSION = "1.0"
MAX_TEXTO = 20000                  # se lee hasta aqui; mas que esto = seguro False
CONFIANZA_SEGURA = 0.6
MAX_SUGERENCIAS = 4
_AQUI = os.path.dirname(os.path.abspath(__file__))


@dataclass
class Sugerencia:
    clave: str
    motivo: str
    confianza: float


@dataclass
class Recomendacion:
    sugerencias: list = field(default_factory=list)
    datos: dict = field(default_factory=dict)
    seguro: bool = False


# ----------------------------------------------------------------------------- secretos
_OCULTO = "[oculto]"
_SECRETOS = [
    # etiqueta: valor  (contrasena, password, pin, token, secret, api key, usuario/user/login de acceso)
    re.compile(r"(?i)\b(contrase[nñ]a|password|passwd|pwd|pass|pin|token|secret|secreto|api[ _-]?key|apikey|"
               r"clave(?!\s*(?:de\s+acceso|num[eé]rica|numerica|t[eé]cnica|tecnica|fiscal))|"
               r"usuario|user(?:name)?|login|usr)\b(\s*(?:de\s+\w+)?\s*[:=]\s*|\s+es\s+|\s+)(?!\[oculto\])(\S+)"),
    re.compile(r"(?i)\b(id|c[oó]digo)\s+(?:de\s+)?(anydesk|teamviewer|ammyy|zoho\s*assist|beyondtrust|rustdesk)\s*[:=]?\s*[\d \-]{6,}"),
    re.compile(r"(?i)\b(anydesk|teamviewer|beyondtrust|zoho\s*assist)\b\s*[:=]\s*\S+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"\b[A-Za-z0-9+/_\-]{32,}={0,2}\b(?<![0-9])"),       # cadenas largas tipo token/base64 (no solo digitos)
]


def ocultar_secretos(texto):
    """Reemplaza por [oculto] contrasenas, claves, usuarios de acceso remoto y tokens (espanol e ingles)."""
    t = str(texto or "")
    t = _SECRETOS[0].sub(lambda m: "%s%s%s" % (m.group(1), m.group(2) if ":" in m.group(2) or "=" in m.group(2) else " ", _OCULTO)
                         if not _es_clave_numerica(m.group(3)) else m.group(0), t)
    for r in _SECRETOS[1:]:
        t = r.sub(_OCULTO, t)
    return t


def _es_clave_numerica(v):
    return len(re.sub(r"\D", "", v)) >= 40


# ----------------------------------------------------------------------------- texto
def _norm(texto):
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", t)


SISTEMAS = (("opera", r"\b(opera|ofis|flip|folio history|cashiering)\b"),
            ("simphony", r"\b(simphony|harmony|caps|noauthorized|api integraciones)\b"),
            ("micros", r"\b(micros|dba\.documento|sybase|sql anywhere)\b"))
PAISES = (("CO", r"\b(colombia|dian|cufe)\b"), ("CR", r"\b(costa rica|hacienda)\b"),
          ("EC", r"\b(ecuador|sri)\b"), ("BO", r"\b(bolivia|siat|cuf)\b"), ("PA", r"\b(panama|dgi)\b"))


def extraer_datos(texto):
    """folio, cheque, comprobante, pais, sistema (las que se encuentren). El texto se limpia de secretos antes."""
    try:
        orig = ocultar_secretos(str(texto or "")[:MAX_TEXTO])
        n = _norm(orig)
        d = {}
        m = re.search(r"(?i)\b(?:folio|bill\s*(?:no|number)?)\s*(?:no\.?|numero|n[ºo°]|#|:)?\s*[:#]?\s*(\d{3,})", orig)
        if m:
            d["folio"] = m.group(1)
        m = re.search(r"(?i)\b(?:cheque|check|chk)\s*(?:no\.?|numero|n[ºo°]|#|:)?\s*[:#]?\s*(\d{2,})", orig)
        if m:
            d["cheque"] = m.group(1)
        m = (re.search(r"\b\d{3}-\d{3,5}-(?:\d{2}-)?\d{6,10}\b", orig) or re.search(r"\b\d{20}\b", orig)
             or re.search(r"\b[A-Z]{1,4}\d{4,}\b", orig))
        if m:
            d["comprobante"] = m.group(0)
        for pais, pat in PAISES:
            if re.search(pat, n) or re.search(r"\b%s\b" % pais, orig):
                d["pais"] = pais
                break
        for sis, pat in SISTEMAS:
            if re.search(pat, n):
                d["sistema"] = sis
                break
        return d
    except Exception:
        return {}


# ----------------------------------------------------------------------------- reglas
def _cargar_reglas(ruta=None):
    try:
        with open(ruta or os.path.join(_AQUI, "recomendador_reglas.json"), encoding="utf-8-sig") as f:
            d = json.load(f)
        return [r for r in d.get("reglas", []) if r.get("clave") and r.get("palabras")]
    except (OSError, ValueError):
        return []


def _mensajes_pais():
    try:
        with open(os.path.join(_AQUI, "reglas_pais.json"), encoding="utf-8-sig") as f:
            return json.load(f).get("mensajes", [])
    except (OSError, ValueError):
        return []


def _herramientas_de(edicion):
    try:
        return set(ediciones.claves_de(edicion))
    except Exception:
        return set()


def recomendar(texto, tipo_cliente="", edicion="escritorio"):
    """Herramientas sugeridas para el texto del ticket. Nunca lanza."""
    try:
        return _recomendar(texto, tipo_cliente, edicion)
    except Exception:
        return Recomendacion([], {}, False)


def _recomendar(texto, tipo_cliente, edicion):
    crudo = str(texto or "")
    demasiado = len(crudo) > MAX_TEXTO
    limpio = ocultar_secretos(crudo[:MAX_TEXTO])
    datos = extraer_datos(limpio)
    n = _norm(limpio)
    if not n.strip():
        return Recomendacion([], datos, False)
    candidatos = {}                                   # clave -> (score, motivo)

    def sumar(clave, score, motivo):
        if clave not in candidatos or score > candidatos[clave][0]:
            candidatos[clave] = (min(score, 0.95), motivo)

    for r in _cargar_reglas():
        hits = [p for p in r["palabras"] if re.search(p, n)]
        if not hits:
            continue
        sis = r.get("sistemas") or []
        if sis and datos.get("sistema") and datos["sistema"] not in sis:
            continue
        score = float(r.get("confianza", 0.5)) + 0.08 * (len(hits) - 1)
        if sis and datos.get("sistema") in sis:
            score += 0.1
        if r.get("tipo_cliente") and r["tipo_cliente"] == tipo_cliente:
            score += 0.05
        sumar(r["clave"], score, r.get("motivo", ""))
    for m in _mensajes_pais():                         # mensajes de rechazo conocidos (reglas_pais.json)
        try:
            if m.get("pais") not in (None, "*", datos.get("pais")) and datos.get("pais"):
                continue
            if m.get("patron") and re.search(m["patron"], limpio, re.I):
                causa = str(m.get("causa") or "Rechazo conocido")[:140]
                sumar("brujula", 0.9, "Rechazo conocido: " + causa)
                sumar("doctor", 0.65, "Rechazo conocido: el Doctor dice el campo exacto y corrige lo que se puede")
                break
        except re.error:
            continue
    aqui = _herramientas_de(edicion)
    fuera = [k for _s, k in sorted(((v[0], k) for k, v in candidatos.items() if aqui and k not in aqui), reverse=True)]
    sugs = sorted(((s, k, mot) for k, (s, mot) in candidatos.items() if (not aqui or k in aqui)), reverse=True)
    sugerencias = [Sugerencia(k, mot, round(s, 2)) for s, k, mot in sugs[:MAX_SUGERENCIAS]]
    if fuera:
        datos["en_otra_edicion"] = fuera               # de mayor a menor confianza; p. ej. Pendientes se usa en el servidor
    seguro = bool(sugerencias) and sugerencias[0].confianza >= CONFIANZA_SEGURA and not demasiado
    return Recomendacion(sugerencias, datos, seguro)


# ----------------------------------------------------------------------------- abrir con datos
ARGS_POR_HERRAMIENTA = {"pendientes": ("folio", "comprobante")}      # las que aceptan el folio como argumento


def abrir_con_datos(clave, datos):
    """Argumentos para lanzar_proceso. No ejecuta nada. [] si la herramienta no acepta argumentos."""
    try:
        for campo in ARGS_POR_HERRAMIENTA.get(clave, ()):
            v = (datos or {}).get(campo)
            if v:
                return [str(v)]
    except Exception:
        pass
    return []


def para_portapapeles(clave, datos):
    """Si la herramienta no acepta argumentos: el folio (o comprobante, o cheque) a copiar para pegarlo alla. '' si no hay."""
    if abrir_con_datos(clave, datos):
        return ""
    d = datos or {}
    return str(d.get("folio") or d.get("comprobante") or d.get("cheque") or "")
