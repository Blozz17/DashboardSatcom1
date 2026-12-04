#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pulso_centro.py 1.0 (04/12/2026) - El «cerebro» del Centro de control (pedido de Julian: que el tablero decida, no solo muestre).

Nuevo 04/12. Cruza lo que ya está en la PC (no se conecta a nada):
  - el seguimiento_<servidor>.json de Pendientes (cada revisión: qué documentos había, desde cuándo, país, causa, acción),
  - el resumen de la última revisión (resumen_hoy: urgentes, atascados),
  - el radar de rechazos por hotel y día (logs del OFIS y Conciliador),
  - las resoluciones de los hoteles (vencen / vencidas).
Y da cuatro cosas:
  1. indice_salud()      Índice de salud 0-100 con su desglose (qué resta y cuánto).
  2. alertas_tempranas() Lo que va a ser problema si nada cambia: proyección a 30 días, hotel con rechazos fuera de lo normal,
                         documentos que mañana pasan a «atascados», resoluciones que vencen en 30 días.
  3. simular()           ¿Qué pasa si resuelvo N por día? Días para quedar en cero, con el ritmo real de entrada.
                         desglose() cruza país x acción para filtrar.
  4. siguientes_acciones() Qué hacer hoy, en orden, cada una con la herramienta que la resuelve; resumen_ejecutivo() en texto.
Nunca lanza: con datos faltantes devuelve vacío o neutro.
"""
import math
from collections import Counter, OrderedDict
from datetime import datetime, timedelta

VERSION = "1.0"
ATASCADO = 3
DIAS_PROYECCION = 30

PAISES = {"EC": "Ecuador", "CR": "Costa Rica", "CO": "Colombia", "BO": "Bolivia", "PA": "Panamá"}
AUTOMATICAS = ("mismo", "nuevo", "web")
DEL_HOTEL = ("opera", "perfil_opera")
NOMBRE_ACCION = OrderedDict([
    ("mismo", "Reenviar con su mismo número"), ("nuevo", "Reenviar con número nuevo"), ("web", "Reproceso web"),
    ("reemision_cr", "Reemisión CR (consecutivo nuevo)"), ("opera", "Reenviar desde Opera"),
    ("perfil_opera", "Corregir perfil en Opera"), ("no_reenviar", "No reenviar"), ("revisar", "Revisar a mano"),
    ("", "Sin clasificar")])


def _dt(s):
    for fmt, n in (("%Y-%m-%dT%H:%M:%S", 19), ("%Y%m%d_%H%M%S", 15), ("%Y-%m-%d", 10), ("%d/%m/%Y", 10)):
        try:
            return datetime.strptime(str(s or "")[:n].replace(" ", "T") if n == 19 else str(s or "")[:n], fmt)
        except ValueError:
            pass
    return None


def _entero(x):
    try:
        return int(str(x).strip() or 0)
    except (TypeError, ValueError):
        return 0


# ── datos ────────────────────────────────────────────────────────────────
def actuales(seg):
    """Los documentos de la última revisión: lista de dict(llave, dias, info)."""
    try:
        corr = seg.get("corridas") or []
        if not corr:
            return []
        fecha = _dt(corr[-1].get("fecha")) or datetime.now()
        out = []
        for k in corr[-1].get("llaves") or []:
            v = (seg.get("vistos") or {}).get(k) or {}
            prim = _dt(v.get("primera"))
            out.append({"llave": k, "dias": (fecha - prim).days if prim else 0, "info": v.get("info") or {}})
        return out
    except Exception:
        return []


def ritmo(seg, dias=14):
    """Entradas y salidas por día entre las revisiones de los últimos 'dias' (con al menos 2 revisiones).
    dict(entran, salen, neto, span_dias, revisiones) o {}."""
    try:
        corr = [c for c in seg.get("corridas") or [] if _dt(c.get("fecha"))]
        if len(corr) < 2:
            return {}
        fin = _dt(corr[-1]["fecha"])
        corr = [c for c in corr if _dt(c["fecha"]) >= fin - timedelta(days=dias)] or corr[-2:]
        if len(corr) < 2:
            corr = [c for c in seg["corridas"] if _dt(c.get("fecha"))][-2:]
        entran = salen = 0
        for a, b in zip(corr, corr[1:]):
            la, lb = set(a.get("llaves") or []), set(b.get("llaves") or [])
            entran += len(lb - la)
            salen += len(la - lb)
        span = max((_dt(corr[-1]["fecha"]) - _dt(corr[0]["fecha"])).total_seconds() / 86400.0, 1.0)
        return {"entran": entran / span, "salen": salen / span, "neto": (entran - salen) / span,
                "span_dias": span, "revisiones": len(corr)}
    except Exception:
        return {}


def desglose(seg, pais=""):
    """Counter de (pais, accion) de los documentos actuales (sin los avisos POR VENCER); 'pais' filtra."""
    c = Counter()
    for d in actuales(seg):
        i = d["info"]
        if i.get("tipo") == "POR VENCER":
            continue
        if pais and i.get("pais", "") != pais:
            continue
        c[(i.get("pais", ""), i.get("accion", ""))] += 1
    return c


def paises_presentes(seg):
    return sorted({d["info"].get("pais", "") for d in actuales(seg) if d["info"].get("pais")})


def anomalias(radar):
    """Hoteles con rechazos hoy fuera de lo normal: más de media + 2 desvíos de sus días anteriores (o rechazos
    cuando antes no había). Lista de dict(hotel, hoy, media, texto)."""
    out = []
    try:
        por = {}
        for f in radar or []:
            por.setdefault(f.get("hotel", ""), []).append((str(f.get("dia", ""))[:10], _entero(f.get("rech"))))
        hoy = (datetime.now().strftime("%Y-%m-%d"), datetime.now().strftime("%d/%m/%Y"))
        for hotel, filas in por.items():
            h = sum(n for d, n in filas if d in hoy)
            antes = [n for d, n in filas if d not in hoy]
            if not h:
                continue
            if len(antes) < 2:
                if not antes or antes[0] == 0:
                    out.append({"hotel": hotel, "hoy": h, "media": 0.0,
                                "texto": "%s: %d rechazo(s) hoy y antes no tenía" % (hotel or "?", h)})
                continue
            media = sum(antes) / float(len(antes))
            desv = math.sqrt(sum((x - media) ** 2 for x in antes) / len(antes))
            if h > media + 2 * max(desv, 0.5):
                out.append({"hotel": hotel, "hoy": h, "media": media,
                            "texto": "%s: %d rechazo(s) hoy, lo normal es %.1f por día" % (hotel or "?", h, media)})
        out.sort(key=lambda x: -(x["hoy"] - x["media"]))
    except Exception:
        return []
    return out


# ── 1. índice compuesto ──────────────────────────────────────────────────
def indice_salud(r, seg, radar=None, hoteles=None):
    """Índice de salud 0-100 (100 = todo al día) cruzando urgencia, antigüedad, volumen, tendencia y rechazos.
    dict(puntaje, tono, titulo, componentes=[(nombre, puntos_que_resta, detalle)], sin_datos)."""
    r, seg, hoteles = r or {}, seg or {}, hoteles or []
    comp = []
    urg = r.get("urgentes") or []
    vencido = [u for u in urg if "AGOTADO" in u or "VENCIDA" in u.upper()]
    vencido += [h for h in hoteles if h.get("tono") == "bad" and h.get("dias") is not None]
    if vencido:
        comp.append(("Dejó de facturar", 35, "%d rango/firma/resolución vencido o agotado" % len(vencido)))
    elif urg:
        comp.append(("Vence en 7 días", 15, "%d aviso(s) urgente(s)" % len(urg)))
    docs = [d for d in actuales(seg) if d["info"].get("tipo") != "POR VENCER"]
    atasc = sum(1 for d in docs if d["dias"] >= ATASCADO)
    if atasc:
        comp.append(("Atascados", min(25, 4 * atasc), "%d con %d+ días sin resolver" % (atasc, ATASCADO)))
    if docs:
        comp.append(("Pendientes", min(15, len(docs)), "%d documento(s) por resolver" % len(docs)))
    rt = ritmo(seg)
    if rt and rt["neto"] > 0.2:
        comp.append(("Tendencia", 10, "entran %.1f/día y salen %.1f/día" % (rt["entran"], rt["salen"])))
    an = anomalias(radar)
    if an:
        comp.append(("Rechazos fuera de lo normal", min(15, 8 * len(an)), "; ".join(a["texto"] for a in an[:2])))
    else:
        hoy = (datetime.now().strftime("%Y-%m-%d"), datetime.now().strftime("%d/%m/%Y"))
        rh = sum(_entero(f.get("rech")) for f in radar or [] if str(f.get("dia", ""))[:10] in hoy)
        if rh:
            comp.append(("Rechazos de hoy", min(10, rh), "%d en el radar" % rh))
    sin_datos = not r
    if r and not r.get("hoy"):
        comp.append(("Revisión vieja", 5, "la última revisión no es de hoy"))
    puntaje = max(0, 100 - sum(c[1] for c in comp))
    tono = "muted" if sin_datos else "ok" if puntaje >= 85 else "warn" if puntaje >= 60 else "bad"
    titulo = ("Sin revisión: corre «Revisar hoy»" if sin_datos else
              "Al día" if puntaje >= 85 else "Atención" if puntaje >= 60 else "Crítico")
    return {"puntaje": puntaje, "tono": tono, "titulo": titulo, "componentes": comp, "sin_datos": sin_datos}


# ── 2. alerta temprana ───────────────────────────────────────────────────
def proyeccion(seg, dias=DIAS_PROYECCION):
    """Cuántos pendientes habrá en 'dias' si el ritmo sigue igual. dict(hoy, en_n, dias, rt) o {}."""
    rt = ritmo(seg)
    if not rt:
        return {}
    hoy = len([d for d in actuales(seg) if d["info"].get("tipo") != "POR VENCER"])
    return {"hoy": hoy, "en_n": max(0, int(round(hoy + rt["neto"] * dias))), "dias": dias, "rt": rt}


def alertas_tempranas(r, seg, radar=None, hoteles=None):
    """Lista de (tono, texto) ordenada de lo más grave a lo menos."""
    out = []
    try:
        p = proyeccion(seg)
        if p and p["rt"]["neto"] > 0.2:
            out.append(("bad" if p["en_n"] >= 2 * max(p["hoy"], 1) else "warn",
                        "Si sigue así, en %d días habrá ~%d pendientes (hoy %d): entran %.1f/día y salen %.1f/día."
                        % (p["dias"], p["en_n"], p["hoy"], p["rt"]["entran"], p["rt"]["salen"])))
        for a in anomalias(radar)[:3]:
            out.append(("bad", "Rechazos fuera de lo normal · " + a["texto"] + ". Revisar si cambió algo en el hotel "
                               "(buckets, resolución, servicio)."))
        manana = [d for d in actuales(seg) if d["dias"] == ATASCADO - 1 and d["info"].get("tipo") != "POR VENCER"]
        if manana:
            out.append(("warn", "Mañana %d documento(s) cumplen %d días sin resolver (pasan a atascados): %s."
                        % (len(manana), ATASCADO, ", ".join(_nombre_doc(d["info"]) for d in manana[:4]))))
        for h in sorted([h for h in hoteles or [] if h.get("dias") is not None and 0 <= h["dias"] <= 30],
                        key=lambda h: h["dias"])[:3]:
            out.append(("bad" if h["dias"] <= 7 else "warn",
                        "%s: la resolución vence en %d día(s)%s. Pedir la nueva ya." % (
                            h.get("hotel", "?"), h["dias"], " (" + str(h.get("vence")) + ")" if h.get("vence") else "")))
        for u in (r or {}).get("urgentes") or []:
            out.append(("bad", "Por vencer · " + u))
    except Exception:
        pass
    orden = {"bad": 0, "warn": 1, "ok": 2}
    return sorted(out, key=lambda x: orden.get(x[0], 3))


def _nombre_doc(i):
    return str(i.get("numero") or i.get("bill") or i.get("serie") or i.get("id_externo") or "?")


# ── 3. qué pasa si ───────────────────────────────────────────────────────
def simular(pendientes, entran_dia, resuelvo_dia, dias=DIAS_PROYECCION):
    """¿Qué pasa si resuelvo 'resuelvo_dia' por día y siguen entrando 'entran_dia'?
    dict(dias_a_cero (None = nunca), en_n, serie=[pendientes por día], texto)."""
    try:
        n, serie, cero = float(max(pendientes, 0)), [], None
        e, s = max(float(entran_dia or 0), 0.0), max(float(resuelvo_dia or 0), 0.0)
        for d in range(1, dias + 1):
            n = max(0.0, n + e - s)
            serie.append(int(round(n)))
            if cero is None and n <= 0.0:
                cero = d
        if pendientes <= 0:
            cero = 0
        if cero == 0:
            texto = "Ya estás en cero."
        elif cero:
            texto = "Con %s por día quedas en cero en %d día(s)." % (_num(s), cero)
        elif s <= e:
            texto = ("Con %s por día no se baja: entran %s por día. Hace falta resolver más de %s por día."
                     % (_num(s), _num(e), _num(e)))
        else:
            texto = "Con %s por día, en %d días quedarían %d." % (_num(s), dias, serie[-1])
        return {"dias_a_cero": cero, "en_n": serie[-1] if serie else int(pendientes), "serie": serie, "texto": texto}
    except Exception:
        return {"dias_a_cero": None, "en_n": pendientes, "serie": [], "texto": ""}


def _num(x):
    return ("%d" % x) if float(x).is_integer() else ("%.1f" % x)


# ── 4. siguiente mejor acción ────────────────────────────────────────────
def siguientes_acciones(r, seg, radar=None, hoteles=None):
    """Qué hacer hoy, en orden. Lista de dict(tono, texto, clave, boton). 'clave' es el módulo del Centro que lo resuelve
    ('pendientes', 'reemision_cr', 'diagnostico', 'rx', 'mas_tarde'...) o '__revisar__' (correr la revisión de hoy)."""
    r = r or {}
    out = []
    try:
        if not r or not r.get("hoy"):
            out.append({"tono": "warn", "clave": "__revisar__", "boton": "Revisar hoy",
                        "texto": "Correr la revisión de hoy (solo lectura): sin ella el resto de los números es de otro día."})
        urg = r.get("urgentes") or []
        venc = [h for h in hoteles or [] if h.get("tono") == "bad" and h.get("dias") is not None]
        if any("AGOTADO" in u or "VENCIDA" in u.upper() for u in urg) or venc:
            out.append({"tono": "bad", "clave": "diagnostico", "boton": "Salud del servidor",
                        "texto": "Algo ya dejó de facturar (rango, firma o resolución vencida). Confirmar y pedir la nueva al hotel hoy."})
        elif urg:
            out.append({"tono": "warn", "clave": "diagnostico", "boton": "Salud del servidor",
                        "texto": "%d aviso(s) vencen en 7 días o menos: avisar al hotel hoy." % len(urg)})
        docs = [d for d in actuales(seg) if d["info"].get("tipo") != "POR VENCER"]
        atasc = [d for d in docs if d["dias"] >= ATASCADO]
        if atasc:
            out.append({"tono": "bad", "clave": "pendientes", "boton": "Abrir Pendientes",
                        "texto": "Empezar por los %d atascados (%d+ días): %s." % (
                            len(atasc), ATASCADO, ", ".join(_nombre_doc(d["info"]) for d in atasc[:5]))})
        c = Counter(d["info"].get("accion", "") for d in docs)
        auto = sum(c[a] for a in AUTOMATICAS)
        if auto:
            out.append({"tono": "ok", "clave": "pendientes", "boton": "Un solo OK",
                        "texto": "%d se arreglan con un solo OK en Pendientes (revisa antes de enviar y no sube secuenciales)." % auto})
        if c.get("reemision_cr"):
            out.append({"tono": "warn", "clave": "reemision_cr", "boton": "Reemisión CR",
                        "texto": "%d de Costa Rica van con consecutivo nuevo (Reemisión CR, testing primero)." % c["reemision_cr"]})
        hotel = sum(c[a] for a in DEL_HOTEL)
        if hotel:
            out.append({"tono": "warn", "clave": "pendientes", "boton": "Correo al hotel",
                        "texto": "%d los tiene que reenviar o corregir el hotel en Opera: mandar el correo (Pendientes > cierre)." % hotel})
        an = anomalias(radar)
        if an:
            out.append({"tono": "bad", "clave": "rx", "boton": "Buscar folio",
                        "texto": "Mirar qué cambió en %s (rechazos fuera de lo normal)." % ", ".join(a["hotel"] or "?" for a in an[:3])})
        rev = c.get("revisar", 0) + c.get("", 0)
        if rev:
            out.append({"tono": "warn", "clave": "brujula", "boton": "¿Qué hago?",
                        "texto": "%d a mano: pegar el error en «¿Qué hago con este rechazo?»." % rev})
        if not out:
            out.append({"tono": "ok", "clave": "", "boton": "",
                        "texto": "Nada pendiente. Todo al día."})
    except Exception:
        pass
    return out


def resumen_ejecutivo(r, seg, radar=None, hoteles=None, cliente=""):
    """Texto en párrafos (la herramienta de tickets no acepta tablas) para el jefe o el ticket."""
    i = indice_salud(r, seg, radar, hoteles)
    p = proyeccion(seg)
    docs = [d for d in actuales(seg) if d["info"].get("tipo") != "POR VENCER"]
    por_pais = Counter(PAISES.get(d["info"].get("pais", ""), d["info"].get("pais", "") or "sin país") for d in docs)
    lineas = ["Estado de facturación electrónica%s al %s." % (" de " + cliente if cliente else "",
                                                             datetime.now().strftime("%d/%m/%Y %H:%M")),
              "Índice de salud: %d de 100 (%s)." % (i["puntaje"], i["titulo"])]
    if docs:
        lineas.append("Se encuentran %d documento(s) pendientes de resolver%s." % (
            len(docs), " (" + ", ".join("%s %d" % (k, v) for k, v in por_pais.most_common()) + ")" if por_pais else ""))
    else:
        lineas.append("No se encuentran documentos pendientes.")
    for nombre, pts, det in i["componentes"]:
        lineas.append("- %s: %s." % (nombre, det))
    if p and p["rt"]["neto"] > 0.2:
        lineas.append("De mantenerse el ritmo actual, en %d días se acumularían cerca de %d pendientes." % (p["dias"], p["en_n"]))
    acc = [a["texto"] for a in siguientes_acciones(r, seg, radar, hoteles) if a.get("clave") != "__revisar__"]
    if acc:
        lineas.append("Acciones para hoy, en orden:")
        lineas += ["%d. %s" % (n, t) for n, t in enumerate(acc, 1)]
    return "\n".join(lineas)
