#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
avisos_ui.py 1.0 (03/12/2026) - Un solo estilo de aviso para todas las herramientas (Centro de herramientas SatcomLa).

Pedido de Julian: «Las alertas y advertencias siempre deslumbrantes». Tres niveles, siempre iguales:
    BLOQUEA   rojo intenso, texto blanco, ✖   (no se puede seguir: envío real bloqueado, otro país/emisor, urgente)
    ATENCION  ámbar intenso, texto oscuro, ⚠   (revisar antes de seguir)
    LISTO     verde, texto blanco, ✔          (todo bien: el siguiente paso)
Cada uno es una franja de ancho completo con fondo sólido, borde izquierdo grueso, negrita y letra más grande. Al
aparecer o cambiar pulsa 2 veces (animación corta de opacidad) y queda fija. Sin sonidos ni ventanas.
"""
VERSION = "1.0"

BLOQUEA, ATENCION, LISTO = "bloquea", "atencion", "listo"
NIVELES = {
    BLOQUEA: dict(fondo="#C62828", texto="#FFFFFF", borde="#7F0000", icono="✖"),   # ⛔ en Windows sale como emoji rojo sobre rojo
    ATENCION: dict(fondo="#FFB300", texto="#1A1200", borde="#B26A00", icono="⚠"),
    LISTO: dict(fondo="#2E7D32", texto="#FFFFFF", borde="#1B5E20", icono="✔"),
}
# tonos que ya usan las herramientas -> nivel
DE_TONO = {"bad": BLOQUEA, "rojo": BLOQUEA, "error": BLOQUEA, "warn": ATENCION, "amarillo": ATENCION,
           "ok": LISTO, "verde": LISTO}


def nivel_de(tono):
    """'bad' / 'warn' / 'ok' (o el nivel mismo) -> nivel; None si no es un aviso."""
    t = str(tono or "").lower()
    return t if t in NIVELES else DE_TONO.get(t)


def con_icono(texto, nivel):
    """El texto con el icono del nivel delante (sin repetirlo si ya lo trae)."""
    ic = NIVELES[nivel]["icono"]
    t = str(texto or "").strip()
    return t if t.startswith(ic) or t[:1] in ("✖", "⛔", "⚠", "✔") else "%s  %s" % (ic, t)


_SIMBOLOS = []


def _familia_simbolos():
    """La fuente de los iconos en blanco y negro (Segoe UI Symbol): así ⚠ y ✔ no salen como emoji de color."""
    if _SIMBOLOS:
        return _SIMBOLOS[0]
    fam = None
    try:
        import os
        from PySide6.QtGui import QFontDatabase, QGuiApplication
        if QGuiApplication.instance() is None:           # sin aplicación Qt la base de fuentes se cae: no se pregunta
            return None
        if "Segoe UI Symbol" in QFontDatabase.families():
            fam = "Segoe UI Symbol"
        else:
            ruta = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "seguisym.ttf")
            if os.path.isfile(ruta):
                i = QFontDatabase.addApplicationFont(ruta)
                fams = QFontDatabase.applicationFontFamilies(i) if i >= 0 else []
                fam = fams[0] if fams else None
    except Exception:
        fam = None
    _SIMBOLOS.append(fam)
    return fam


def fuente(f):
    """La misma fuente (QFont) con la de iconos de respaldo."""
    fam = _familia_simbolos()
    if fam:
        fams = list(f.families() or [f.family()])
        if fam not in fams:
            f.setFamilies(fams + [fam])
    return f


def estilo(nivel, tam=15, selector="QLabel"):
    """Hoja de estilo de la franja (para QLabel o QFrame)."""
    n = NIVELES[nivel]
    return ("%s { background: %s; color: %s; border: 1px solid %s; border-left: 8px solid %s; border-radius: 8px;"
            " padding: 10px 14px; font-size: %dpx; font-weight: 800; }" % (selector, n["fondo"], n["texto"], n["borde"],
                                                                             n["borde"], tam))


def pulsar(widget, veces=2, ms=260):
    """Dos pulsos cortos de opacidad y queda fija (no bloquea, no suena)."""
    try:
        from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSequentialAnimationGroup
        from PySide6.QtWidgets import QGraphicsOpacityEffect
    except ImportError:
        return None
    ef = widget.graphicsEffect()
    if not isinstance(ef, QGraphicsOpacityEffect):
        ef = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(ef)
    viejo = getattr(widget, "_avisos_ui_anim", None)
    if viejo is not None:
        viejo.stop()
    grupo = QSequentialAnimationGroup(widget)
    for _ in range(max(1, int(veces))):
        for a, b in ((1.0, 0.35), (0.35, 1.0)):
            an = QPropertyAnimation(ef, b"opacity", widget)
            an.setDuration(ms // 2)
            an.setStartValue(a)
            an.setEndValue(b)
            an.setEasingCurve(QEasingCurve.Type.InOutQuad)
            grupo.addAnimation(an)
    grupo.finished.connect(lambda: ef.setOpacity(1.0))
    widget._avisos_ui_anim = grupo
    grupo.start()
    return grupo


def html(texto, tono, tam=14):
    """La franja como HTML para un QTextBrowser / QLabel con texto enriquecido (tabla: Qt no pinta bordes de <p>).
    texto ya escapado. Con un tono que no es aviso, devuelve un párrafo normal."""
    nivel = nivel_de(tono)
    if not nivel:
        return "<p>%s</p>" % texto
    n = NIVELES[nivel]
    fam = _familia_simbolos()
    icono = ("<span style=\"font-family:'%s'\">%s</span>" % (fam, n["icono"])) if fam else n["icono"]
    return ('<table width="100%%" cellspacing="0" cellpadding="8" style="margin:4px 0"><tr>'
            '<td width="6" bgcolor="%s"></td><td bgcolor="%s"><span style="color:%s; font-size:%dpx; font-weight:800">'
            '%s&nbsp;&nbsp;%s</span></td></tr></table>' % (n["borde"], n["fondo"], n["texto"], tam, icono, texto))


def celda(item, tono):
    """Una celda de tabla (QTableWidgetItem) con el nivel: fondo sólido, texto en negrita y el icono delante."""
    nivel = nivel_de(tono)
    if not nivel:
        return item
    from PySide6.QtGui import QBrush, QColor
    n = NIVELES[nivel]
    item.setText(con_icono(item.text(), nivel))
    item.setBackground(QBrush(QColor(n["fondo"])))
    item.setForeground(QBrush(QColor(n["texto"])))
    f = fuente(item.font())
    f.setBold(True)
    item.setFont(f)
    return item


def aplicar(etiqueta, texto, tono, tam=15, animar=True):
    """Pone el aviso en la etiqueta (QLabel). tono: bloquea/atencion/listo o bad/warn/ok. Sin texto, la esconde.
    Con un tono que no es aviso, queda como texto normal. Pulsa solo si el texto o el nivel cambiaron."""
    nivel = nivel_de(tono)
    texto = str(texto or "")
    if not texto:
        etiqueta.setText("")
        etiqueta.setVisible(False)
        etiqueta._avisos_ui = None
        return
    if not nivel:
        etiqueta.setText(texto)
        etiqueta.setStyleSheet("")
        etiqueta.setVisible(True)
        etiqueta._avisos_ui = None
        return
    final = con_icono(texto, nivel)
    antes = getattr(etiqueta, "_avisos_ui", None)
    etiqueta.setText(final)
    etiqueta.setFont(fuente(etiqueta.font()))
    etiqueta.setWordWrap(True)
    etiqueta.setStyleSheet(estilo(nivel, tam))
    etiqueta.setVisible(True)
    etiqueta._avisos_ui = (nivel, final)
    if animar and antes != (nivel, final):
        pulsar(etiqueta)
