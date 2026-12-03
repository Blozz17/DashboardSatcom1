#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
informe_dia.py 1.2 (02/12/2026) - «Informe del día» de Pendientes en HTML (un archivo, se abre en el navegador).

Lo arma pendientes.py (botón «Informe del día», --ensayo --html y «Revisión diaria.bat»): cuántos pendientes hay, qué se
hace solo, qué es del hotel, qué hay que revisar, y lo que está por vencer (numeración, resolución, firma). Lo de
arriba es lo urgente. Es de uso interno (trae el mensaje de error recortado); al cliente va el correo de cierre.
No se conecta a nada.
"""
import html
from collections import Counter
from datetime import datetime

VERSION = "1.2"

ESTILO = """
:root{--bg:#0b0b0a;--sf:#151410;--sf2:#1d1b15;--ln:#2f2a1a;--ink:#f3ecd8;--mut:#a39a82;--acc:#d4af37;--ok:#7bc47f;
--av:#e0b85a;--err:#e07a6a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 "Segoe UI",system-ui,sans-serif}
.w{max-width:1100px;margin:0 auto;padding:22px 26px 30px}h1{margin:0;color:var(--acc);font-size:24px;font-weight:600}
.sub{color:var(--mut);margin:4px 0 18px}.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px}
.kpi{background:var(--sf);border:1px solid var(--ln);border-radius:14px;padding:12px 14px}
.kpi .n{font-size:28px;font-weight:600}.kpi .t{color:var(--mut);font-size:13px}
.kpi.err .n{color:var(--err)}.kpi.av .n{color:var(--av)}.kpi.ok .n{color:var(--ok)}
h2{font-size:16px;margin:24px 0 8px;color:var(--acc);font-weight:600}
.g{background:var(--sf);border:1px solid var(--ln);border-radius:14px;margin:10px 0;overflow:hidden}
.g .cab{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:10px 14px;background:var(--sf2)}
.g .cab b{font-size:15px}.pill{font-size:12px;border:1px solid var(--ln);border-radius:20px;padding:1px 9px;color:var(--mut)}
.pill.auto{color:var(--ok);border-color:var(--ok)}.pill.hotel{color:var(--av);border-color:var(--av)}
.pill.rev{color:var(--err);border-color:var(--err)}
.g .ex{padding:8px 14px;color:var(--mut)}table{width:100%;border-collapse:collapse;font-size:12.5px;table-layout:fixed}
table.d th:nth-child(1){width:12%}table.d th:nth-child(2){width:17%}table.d th:nth-child(3){width:12%}
table.d th:nth-child(4){width:9%}table.d th:nth-child(6){width:19%}table.v td:first-child{width:28%}td{overflow-wrap:anywhere}
th,td{text-align:left;padding:5px 14px;border-top:1px solid var(--ln);vertical-align:top}th{color:var(--mut);font-weight:500}
td.m{color:var(--mut);font-family:Consolas,monospace;font-size:12px}.vacio{color:var(--ok);padding:14px}
.pie{color:var(--mut);font-size:12px;margin-top:22px}.nuevo{color:var(--acc);font-weight:600}.viejo{color:var(--err)}
.seg{color:var(--mut);margin:-8px 0 14px}
.hoy{background:var(--sf);border:1px solid var(--acc);border-radius:14px;padding:10px 16px 10px 34px;margin:14px 0 0}
.hoy li{margin:4px 0}.hoy b{color:var(--acc)}
@media print{body{background:#fff;color:#000}.kpi,.g,.g .cab{background:#fff}.sub,.pie,th,td.m,.g .ex{color:#444}}
"""
AUTOMATICAS = ("mismo", "nuevo", "web")
DEL_HOTEL = ("opera", "perfil_opera")
ATASCADO = 3


def _tendencia(seg):
    try:
        import seguimiento
        return seguimiento.tendencia(seg)
    except Exception:
        return ""


def _texto_seg(seg):
    try:
        import seguimiento
        return seguimiento.texto(seg)
    except Exception:
        return ""


def _e(x):
    return html.escape(str(x if x is not None else ""))


def _clase(accion):
    return "auto" if accion in AUTOMATICAS else ("hotel" if accion in DEL_HOTEL else
                                                   ("" if accion in ("no_reenviar", "reemision_cr") else "rev"))


def _desde(k, seg):
    """v1.1: «nuevo» / «hace N días» según seguimiento.py."""
    if not seg:
        return ""
    if k in seg.get("nuevos_set", ()):
        return "<span class='nuevo'>nuevo</span>"
    d = seg.get("desde", {}).get(k)
    if d is None or seg.get("primera_vez"):
        return ""
    if d <= 0:
        return "hoy"
    return "<span class='%s'>%d día%s</span>" % ("viejo" if d >= ATASCADO else "", d, "" if d == 1 else "s")


def para_hoy(docs, vencer, c, seg=None):
    """v1.2: los pasos del día, del más urgente al menos (HTML ya escapado). c: Counter de acciones."""
    pasos = []
    vencidos = [p for p in vencer if "vencid" in str(p.get("mensaje", "")).lower() or "agotad" in str(p.get("mensaje", "")).lower()]
    if vencidos:
        pasos.append("<b>Ya dejó de facturar:</b> %s. Pedir al hotel/ente la nueva resolución o firma hoy mismo." % _e(
            "; ".join(str(p.get("serie") or "punto") for p in vencidos[:4])))
    if len(vencer) > len(vencidos):
        pasos.append("<b>Por vencer:</b> %d aviso(s) de numeración o firma. Avisar al hotel con tiempo: el borrador del "
                     "correo quedó en correo_cliente.txt, junto a este informe."
                     % (len(vencer) - len(vencidos)))
    viejos = sum(1 for d in ((seg or {}).get("desde") or {}).values() if d >= ATASCADO) if seg and not seg.get("primera_vez") else 0
    if viejos:
        pasos.append("<b>Atascados:</b> %d documento(s) llevan %d días o más sin resolverse. Empezar por esos." % (viejos, ATASCADO))
    auto = sum(c[a] for a in AUTOMATICAS)
    if auto:
        pasos.append("<b>Un solo OK:</b> abrir Pendientes, «Buscar pendientes» y «Aplicar» para %d documento(s) que se arreglan solos "
                     "(revisa justo antes de enviar y no sube secuenciales)." % auto)
    if c.get("reemision_cr"):
        pasos.append("<b>Costa Rica:</b> %d para Reemisión CR (consecutivo nuevo; primero en testing). Botón «Abrir Reemisión CR»." % c["reemision_cr"])
    hotel = sum(c[a] for a in DEL_HOTEL)
    if hotel:
        pasos.append("<b>Del hotel:</b> %d folio(s) que el hotel debe reenviar desde Opera o corregir el perfil. "
                     "El borrador del correo quedó en correo_cliente.txt, junto a este informe." % hotel)
    rev = len(docs) - auto - hotel - c.get("no_reenviar", 0) - c.get("reemision_cr", 0)
    if rev > 0:
        pasos.append("<b>A mano:</b> %d documento(s); cada grupo de abajo dice la causa y qué hacer." % rev)
    if not pasos:
        pasos.append("<b>Nada pendiente.</b> Todo al día.")
    return pasos


def armar(pendientes, grupos, titulos, paises, resultados=None, cliente="", dias=7, ctx=None, seg=None):
    """HTML completo. grupos: pendientes.agrupar(...); titulos: TITULO_ACCION; paises: PAISES; seg: seguimiento.py."""
    if seg:
        seg = dict(seg, nuevos_set=set(seg.get("nuevos", ())))
    resultados = resultados or {}
    docs = [p for p in pendientes if p.get("tipo") != "POR VENCER"]
    vencer = [p for p in pendientes if p.get("tipo") == "POR VENCER"]
    c = Counter(p["accion"] for p in docs)
    k_auto = sum(c[a] for a in AUTOMATICAS)
    k_hotel = sum(c[a] for a in DEL_HOTEL)
    k_rev = len(docs) - k_auto - k_hotel - c["no_reenviar"]
    ahora = datetime.now()
    out = ["<!DOCTYPE html><html lang='es'><head><meta charset='utf-8'><title>Informe del día · %s</title><style>%s</style>"
           "</head><body><div class='w'>" % (_e(cliente or ahora.strftime("%d/%m/%Y")), ESTILO)]
    out.append("<h1>Informe del día%s</h1>" % (" · " + _e(cliente) if cliente else ""))
    out.append("<div class='sub'>%s · últimos %d días%s</div>" % (
        ahora.strftime("%d/%m/%Y %H:%M"), dias,
        " · %d folio(s) revisados" % ctx["folios"] if ctx and ctx.get("folios") else ""))
    if seg:
        out.append("<div class='seg'>%s</div>" % _e(_texto_seg(seg)))
        t = _tendencia(seg)
        if t:
            out.append("<div class='seg'>%s</div>" % _e(t))
    out.append("<div class='kpis'>")
    for n, t, cl in ((len(docs), "documentos con novedad", "err" if docs else "ok"),
                     (k_auto, "se arreglan con un OK", "ok" if k_auto else ""),
                     (k_hotel, "dependen del hotel", "av" if k_hotel else ""),
                     (max(k_rev, 0), "para revisar a mano", "err" if k_rev > 0 else ""),
                     (len(vencer), "por vencer", "err" if vencer else "ok")) + ((
                     (len(seg["nuevos"]), "nuevos desde la última revisión", "av" if seg["nuevos"] else "ok"),
                     (len(seg["resueltos"]), "resueltos desde la última", "ok" if seg["resueltos"] else "")) if seg and not seg.get("primera_vez") else ()):
        out.append("<div class='kpi %s'><div class='n'>%d</div><div class='t'>%s</div></div>" % (cl, n, t))
    out.append("</div>")
    pasos = para_hoy(docs, vencer, c, seg)
    if pasos:
        out.append("<h2>Para hoy, en este orden</h2><ol class='hoy'>%s</ol>" % "".join("<li>%s</li>" % x for x in pasos))
    if vencer:
        out.append("<h2>Por vencer (antes de que deje de facturar)</h2><div class='g'><table class='v'>")
        out += ["<tr><td><b>%s</b></td><td>%s</td></tr>" % (_e(p.get("serie") or "punto"), _e(p.get("mensaje")))
                for p in vencer]
        out.append("</table></div>")
    out.append("<h2>Documentos, por causa</h2>")
    gs = [g for g in grupos if not all(p.get("tipo") == "POR VENCER" for p in g["items"])]
    if not gs:
        out.append("<div class='g'><div class='vacio'>Sin documentos con error ni folios sin enviar. Todo al día.</div></div>")
    for g in gs:
        out.append("<div class='g'><div class='cab'><b>%s</b><span class='pill %s'>%s</span><span class='pill'>%s</span>"
                   "<span class='pill'>%d</span></div><div class='ex'>%s</div><table class='d'>"
                   "<tr><th>Folio / cheque</th><th>Número</th><th>Fecha</th><th>Desde</th><th>Mensaje</th><th>Resultado</th></tr>" % (
                       _e(g["titulo"]), _clase(g["accion"]), _e(titulos.get(g["accion"], g["accion"])),
                       _e(paises.get(g["pais"], g["pais"] or "?")), g["cantidad"], _e(g["explicacion"])))
        for p in g["items"][:300]:
            k = "|".join(str(p.get(c, "")) for c in ("origen", "id", "id_externo", "numero", "bill", "tipo"))
            r = resultados.get(k, "")
            out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class='m'>%s</td><td>%s</td></tr>" % (
                _e(p.get("bill") or p.get("id_externo")), _e(p.get("numero")), _e(str(p.get("fecha", ""))[:16]), _desde(k, seg),
                _e(str(p.get("mensaje", ""))[:140]), _e(r)))
        if len(g["items"]) > 300:
            out.append("<tr><td colspan='6'>… y %d más</td></tr>" % (len(g["items"]) - 300))
        out.append("</table></div>")
    if seg and (seg.get("resueltos") or seg.get("fuera_de_rango")):
        out.append("<h2>Ya no aparecen desde la revisión anterior</h2><div class='g'><table class='d'>"
                   "<tr><th>Folio</th><th>Número</th><th>Fecha</th><th>Estado</th><th>Causa</th><th></th></tr>")
        for i, est in [(i, "resuelto") for i in seg.get("resueltos", [])[:200]] + \
                      [(i, "salió del rango de días") for i in seg.get("fuera_de_rango", [])[:100]]:
            out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td></td></tr>" % (
                _e(i.get("bill") or i.get("id_externo") or i.get("serie")), _e(i.get("numero")),
                _e(str(i.get("fecha", ""))[:16]), _e(est), _e(i.get("titulo_causa") or i.get("tipo"))))
        out.append("</table></div>")
    out.append("<div class='pie'>Pendientes · informe_dia.py %s · solo lectura: este informe no envió nada.</div>"
               "</div></body></html>" % VERSION)
    return "".join(out)
