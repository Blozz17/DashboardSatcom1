#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
visor_json.py - Visor de JSON a pantalla completa con búsqueda (Centro de herramientas SatcomLa).

La misma idea del «Pantalla completa» del Reprocesador FLIP/OPERA, para usarla desde cualquier herramienta
(Diagnóstico de SP, Extractor RX...): el JSON desofuscado y formateado, con colores, buscar con siguiente /
anterior, todas las coincidencias resaltadas y el contador «3 de 12». Solo lectura.

    import visor_json
    visor_json.abrir(padre, texto_o_trama, "RX folio 1660570")

Atajos: Ctrl+F buscar · Enter / F3 siguiente · Shift+Enter / Shift+F3 anterior · Esc cerrar.
"""
import base64
import gzip
import json
import re

VERSION = "1.0"


# --------------------------------------------------------------------------
# Lógica pura
# --------------------------------------------------------------------------
def desofuscar(texto):
    """JSON legible desde: JSON plano, o trama Base64 (4 bytes de largo + GZip, o GZip solo). Devuelve el texto
    tal cual si no es ninguna de las dos."""
    t = (texto or "").strip()
    if not t:
        return ""
    if not t.startswith(("{", "[")):
        solo = re.sub(r"\s+", "", t)
        if re.fullmatch(r"[A-Za-z0-9+/]{16,}={0,2}", solo):
            try:
                raw = base64.b64decode(solo + "=" * (-len(solo) % 4))
                for datos in (raw[4:], raw):
                    try:
                        t = gzip.decompress(datos).decode("utf-8", "replace").strip()
                        break
                    except (OSError, EOFError):
                        continue
            except (ValueError, TypeError):
                pass
    return formatear(t)


def formatear(t):
    try:
        return json.dumps(json.loads(t), ensure_ascii=False, indent=2)
    except (ValueError, TypeError):
        return t


def coincidencias(texto, buscado, mayusculas=False):
    """Posiciones (inicio, fin) de buscado en texto. Sin distinguir mayúsculas ni tildes salvo que se pida."""
    if not buscado:
        return []
    import unicodedata

    def plano(s):                          # un caracter por caracter: las posiciones no cambian
        if mayusculas:
            return s
        return "".join((unicodedata.normalize("NFD", c)[:1] or c) for c in s.lower()) if len(s.lower()) == len(s) \
            else s
    base, b = plano(texto), plano(buscado)
    out, i = [], base.find(b)
    while i >= 0 and b:
        out.append((i, i + len(b)))
        i = base.find(b, i + max(1, len(b)))
    return out


# --------------------------------------------------------------------------
# Ventana
# --------------------------------------------------------------------------
def abrir(padre, texto, titulo="JSON", modal=True):
    from PySide6.QtCore import Qt, QRegularExpression
    from PySide6.QtGui import (QColor, QFont, QKeySequence, QShortcut, QSyntaxHighlighter, QTextCharFormat,
                               QTextCursor, QTextFormat)
    from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                                   QTextEdit, QVBoxLayout, QApplication)
    try:
        import satcom_theme as ST
        T = ST.TEMA
    except Exception:
        T = {}

    class Resalta(QSyntaxHighlighter):
        def __init__(self, doc):
            super().__init__(doc)
            def fmt(color, negrita=False):
                f = QTextCharFormat()
                f.setForeground(QColor(color))
                if negrita:
                    f.setFontWeight(QFont.Weight.Bold)
                return f
            self.reglas = [(QRegularExpression(r'"(?:[^"\\]|\\.)*"(?=\s*:)'), fmt("#4FA3FF", True)),
                           (QRegularExpression(r':\s*"(?:[^"\\]|\\.)*"'), fmt("#E06C75")),
                           (QRegularExpression(r'\b-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b'), fmt("#2EAD6B")),
                           (QRegularExpression(r'\b(?:true|false|null)\b'), fmt("#B07CFF", True))]

        def highlightBlock(self, txt):
            for rx, f in self.reglas:
                it = rx.globalMatch(txt)
                while it.hasNext():
                    m = it.next()
                    self.setFormat(m.capturedStart(), m.capturedLength(), f)

    d = QDialog(padre)
    d.setWindowTitle("%s · visor JSON v%s" % (titulo, VERSION))
    v = QVBoxLayout(d)
    cab = QHBoxLayout()
    l = QLabel(titulo, objectName="dialogoTitulo")
    cab.addWidget(l)
    cab.addStretch(1)
    b_copiar = QPushButton("Copiar todo", objectName="plano")
    b_cerrar = QPushButton("Cerrar (Esc)", objectName="secundario")
    cab.addWidget(b_copiar)
    cab.addWidget(b_cerrar)
    v.addLayout(cab)
    fb = QHBoxLayout()
    e = QLineEdit()
    e.setPlaceholderText("Buscar en el JSON (Ctrl+F) · Enter siguiente · Shift+Enter anterior")
    e.setMinimumWidth(360)
    b_ant = QPushButton("◀ Anterior", objectName="plano")
    b_sig = QPushButton("Siguiente ▶", objectName="plano")
    c_may = QCheckBox("Mayúsculas")
    l_res = QLabel("", objectName="suave")
    l_pos = QLabel("Ln 1, Col 1", objectName="suave")
    for w in (e, b_ant, b_sig, c_may, l_res):
        fb.addWidget(w)
    fb.addStretch(1)
    fb.addWidget(l_pos)
    v.addLayout(fb)
    ed = QPlainTextEdit()
    ed.setReadOnly(True)
    ed.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    f = QFont("Consolas")
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setPointSize(11)
    ed.setFont(f)
    ed.setPlainText(desofuscar(texto))
    Resalta(ed.document())
    v.addWidget(ed, 1)
    estado = {"hits": [], "i": -1}
    color_todas = QColor(T.get("warn", "#F5B53D"))
    color_todas.setAlpha(90)
    color_actual = QColor(T.get("ok", "#B8E600"))

    def pintar():
        sels = []
        for k, (a, b) in enumerate(estado["hits"]):
            s = QTextEdit.ExtraSelection()
            s.format.setBackground(color_actual if k == estado["i"] else color_todas)
            if k == estado["i"]:
                s.format.setForeground(QColor("#000000"))
            c = ed.textCursor()
            c.setPosition(a)
            c.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            s.cursor = c
            sels.append(s)
        ed.setExtraSelections(sels)
        n = len(estado["hits"])
        l_res.setText(("%d de %d" % (estado["i"] + 1, n)) if n else ("Sin coincidencias" if e.text() else ""))

    def recalcular():
        estado["hits"] = coincidencias(ed.toPlainText(), e.text(), c_may.isChecked())
        estado["i"] = 0 if estado["hits"] else -1
        ir()

    def ir(paso=0):
        n = len(estado["hits"])
        if n:
            estado["i"] = (estado["i"] + paso) % n
            a, b = estado["hits"][estado["i"]]
            c = ed.textCursor()
            c.setPosition(a)
            ed.setTextCursor(c)
            ed.centerCursor()
        pintar()

    e.textChanged.connect(lambda _: recalcular())
    c_may.toggled.connect(lambda _: recalcular())
    e.returnPressed.connect(lambda: ir(-1 if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier else 1))
    b_sig.clicked.connect(lambda: ir(1))
    b_ant.clicked.connect(lambda: ir(-1))
    b_cerrar.clicked.connect(d.accept)
    b_copiar.clicked.connect(lambda: QApplication.clipboard().setText(ed.toPlainText()))
    ed.cursorPositionChanged.connect(lambda: l_pos.setText(
        "Ln %d, Col %d" % (ed.textCursor().blockNumber() + 1, ed.textCursor().positionInBlock() + 1)))
    QShortcut(QKeySequence("Ctrl+F"), d, activated=lambda: (e.setFocus(), e.selectAll()))
    QShortcut(QKeySequence("F3"), d, activated=lambda: ir(1))
    QShortcut(QKeySequence("Shift+F3"), d, activated=lambda: ir(-1))
    d.showMaximized()
    e.setFocus()
    if modal:
        d.exec()
    return d
