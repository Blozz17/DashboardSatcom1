#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
brujula.py 1.0 (02/12/2026) - «¿Qué hago con este rechazo?» (Brújula de reenvíos). Centro de herramientas SatcomLa.

Pegas el mensaje de error, uno o varios, tal como lo da el ente, mySatcom, el log o el correo del hotel. Por cada
mensaje responde en lenguaje simple:
    - SEMÁFORO: verde = se reenvía ya · amarillo = corregir primero o lo hace el hotel · rojo = NO reenviar;
    - qué pasó (la causa), si llegó al ente y si gasta un número nuevo;
    - los pasos, en orden, y la herramienta exacta (con un botón para abrirla);
    - el texto para el cliente, sin jerga ni datos del huésped.

Usa las mismas reglas que Pendientes (pendientes.clasificar / regla_pais), el catálogo de rechazos del Doctor
(doctor_tramas.MENSAJES + reglas_pais.json) y los textos del correo de cierre (cierre.py). No se conecta a nada y no
envía nada: solo lee el texto que pegas.

    python brujula.py                                 ventana
    python brujula.py --texto "FAD09a ..." [--pais CO] [--origen bd|web|simphony] [--sin-numero]
"""
import argparse
import os
import re
import sys
from collections import OrderedDict

VERSION = "1.2"  # cambio 1.1 (03/12/2026): errores de los SP de FLIP (id_apiclient repetido, sin datos de resumen, VAL_ERROR) no toman numero

try:
    import satcom_theme as ST
except Exception:
    ST = None

import pendientes as PN

NOMBRE_PAIS = OrderedDict([("EC", "Ecuador"), ("CR", "Costa Rica"), ("CO", "Colombia"), ("BO", "Bolivia"),
                           ("PA", "Panamá")])
# pistas para adivinar el país por el texto del mensaje (solo si no se eligió)
PISTAS_PAIS = [
    ("CO", r"\bDIAN\b|\bCUFE\b|\b(?:FA[A-Z]|CA[A-Z]|DA[A-Z]|Z[A-E]|CTG)\d{2}[a-z]?\b|Regla\s*:\s*\w+|StatusCode"),
    ("CR", r"Hacienda|clave num[eé]rica|\bCABYS\b|\bATV\b|EXONET|PlazoCredito|CondicionVenta|\bBCCR\b"),
    ("BO", r"\bSIN\b|\bSIAT\b|\bCUFD?\b|\bCAFC\b|ADSIB|\bOBSERVADA\b|Bolivia"),
    ("PA", r"\bDGI\b|ITBMS|\bPAC\b|e-?Tax|\bdDV\b|Panam[aá]"),
    ("EC", r"\bSRI\b|CLAVE (DE )?ACCESO|Ecuador"),
]
ORIGENES = OrderedDict([("bd", "Opera / FLIP (log o base de datos)"), ("web", "Web de mySatcom"),
                        ("simphony", "Simphony (cheque del POS)")])

VERDE, AMARILLO, ROJO = "verde", "amarillo", "rojo"
FRASE = {VERDE: "Se puede reenviar ya", AMARILLO: "Corregir primero", ROJO: "No reenviar"}

# acción de Pendientes -> herramienta del Centro (clave del módulo, nombre en el dashboard, script)
HERRAMIENTA = {
    PN.A_MISMO: ("pendientes", "Pendientes", "pendientes.py"),
    PN.A_NUEVO: ("pendientes", "Pendientes", "pendientes.py"),
    PN.A_WEB: ("reproceso_web", "Reproceso web mySatcom", "reproceso_web.py"),
    PN.A_CR: ("reemision_cr", "Reemisión Costa Rica", "reemision_cr.py"),
    PN.A_REVISAR: ("doctor", "Doctor de tramas", "doctor_tramas.py"),
}
SIMPHONY = ("reprocesador_simphony", "Simphony: reenviar o reprocesar", "reprocesador_simphony.py")
PASO_HERRAMIENTA = {
    PN.A_MISMO: "Abrir Pendientes, «Buscar pendientes» y «Aplicar»: lo reenvía con su mismo número (revisa justo antes "
                "de enviar y no sube secuenciales).",
    PN.A_NUEVO: "Abrir Pendientes, «Buscar pendientes» y «Aplicar»: el API le da el siguiente número (es su primera "
                "emisión).",
    PN.A_WEB: "Abrir Reproceso web mySatcom: baja el DTO, el Doctor lo corrige y se reprocesa (por defecto es ensayo).",
    PN.A_CR: "Abrir Reemisión Costa Rica con el Excel del cliente: consecutivo nuevo, primero en testing y luego en "
             "producción.",
    PN.A_REVISAR: "Abrir el Doctor de tramas con la trama: dice el campo exacto y corrige los casos conocidos.",
    PN.A_OPERA: "Lo hace el hotel: reenviar el folio desde Opera (Cashiering > Folio History).",
    PN.A_PERFIL: "Lo hace el hotel: corregir la identificación en el perfil del huésped en Opera y reenviar el folio.",
    PN.A_NO: "No reenviar: consultar el estado del documento en el ente (reenviarlo lo duplica).",
}


def pais_del_texto(texto):
    """País por las pistas del mensaje ('' si no se sabe o si hay pistas de dos países)."""
    hallados = [p for p, patron in PISTAS_PAIS if re.search(patron, texto or "", re.I)]
    return hallados[0] if len(set(hallados)) == 1 else ""


def separar(texto):
    """Mensajes del texto pegado: por bloques (separados por una línea vacía) o, sin líneas vacías, uno por línea.
    Los repetidos se juntan: [(mensaje, veces)]."""
    texto = (texto or "").replace("\r\n", "\n").strip()
    if not texto:
        return []
    partes = re.split(r"\n\s*\n", texto) if re.search(r"\n\s*\n", texto) else texto.split("\n")
    lineas = [x for x in partes if x.strip()]
    if 2 <= len(lineas) <= 3 and not re.search(r"\n\s*\n", texto) and \
            any(_cr_consecutivo(x) is not None for x in lineas):    # n27: el rechazo de Hacienda CR partido en líneas
        partes = ["; ".join(x.strip() for x in lineas)]                # es UN mensaje (consecutivo + el otro error)
    vistos = OrderedDict()
    for p in partes:
        m = re.sub(r"\s+", " ", p).strip()
        if m:
            vistos[m] = vistos.get(m, 0) + 1
    return list(vistos.items())


def _doctor(msg):
    """[(causa, acción)] específicas del catálogo del Doctor (sin los genéricos repetidos)."""
    try:
        import doctor_tramas as DR
    except Exception:
        return []
    out, vistos = [], set()
    for patron, causa, accion, _fix in DR.MENSAJES:
        try:
            if re.search(patron, msg, re.I) and causa not in vistos:
                vistos.add(causa)
                out.append((causa, accion))
        except re.error:
            continue
    return out[:3]


def _prevencion(msg):
    """[(patrón, texto)] de «prevencion» en reglas_pais.json para este mensaje (doctor_tramas.PREVENCION)."""
    try:
        import doctor_tramas as DR
        return [(p, t) for p, t in getattr(DR, "PREVENCION", {}).items() if re.search(p, msg, re.I)]
    except Exception:
        return []


def _cr_consecutivo(msg):
    """Hacienda CR, consecutivo ya usado (doctor_tramas.cr_consecutivo_usado): None si no aplica, "" si es el único
    error, o el texto del otro error."""
    try:
        import doctor_tramas as DR
        return DR.cr_consecutivo_usado(msg) if hasattr(DR, "cr_consecutivo_usado") else None
    except Exception:
        return None


def _para_cliente(causa, pais):
    try:
        import cierre as CI
        que, evitar = CI._causa_txt({"causa": causa, "pais": pais})
        return que + ((" " + evitar) if evitar else "")
    except Exception:
        return ""


def analizar_uno(msg, pais="", origen="bd", tiene_numero=True, veces=1):
    """Plan para un mensaje. pais: '' = adivinar por el texto."""
    pais_auto = not pais
    pais = PN.pais_de(pais) or (pais_del_texto(msg) if pais_auto else "")
    p = PN.pendiente("web" if origen == "web" else "bd", "POR REPROCESAR" if tiene_numero else "SIN NUMERO", msg, "2",
                     pais, numero="1" if tiene_numero else "")
    accion = p["accion"]
    if PN.clasificar(msg, "2")[0] == "reintento_auto":   # sin fecha no se sabe hace cuánto: no reenviar encima
        accion = PN.A_NO
        p.update(causa="reintento_auto", titulo_causa="En cola o reintento automático de mySatcom", llego=False)
        p["explicacion"] = ("mySatcom lo tiene en cola o lo reintenta solo: no se reenvía encima. Si en %d horas sigue "
                            "igual, se reenvía con su mismo número." % PN.HORAS_REINTENTO)
    color = VERDE if accion in PN.AUTOMATICAS else (ROJO if accion == PN.A_NO else AMARILLO)
    frase = FRASE[color]
    if accion in (PN.A_OPERA, PN.A_PERFIL):
        frase = "Lo hace el hotel"
    elif accion == PN.A_CR:
        frase = "Va con consecutivo nuevo"
    herr = HERRAMIENTA.get(accion)
    if origen == "simphony" and accion not in (PN.A_NO, PN.A_PERFIL, PN.A_OPERA):
        herr = SIMPHONY
    especificas = _doctor(msg)
    pasos = [p["explicacion"]]
    for causa, acc in especificas[:2]:
        if acc and acc not in pasos:
            pasos.append(acc)
    for _pat, _prev in _prevencion(msg)[:1]:             # nuevo 1.2 (tickets Zoho 09/12/2026): cómo evitar que se repita
        pasos.append("Prevención: " + _prev)
    if origen == "simphony" and herr == SIMPHONY:
        pasos.append("Abrir «Simphony: reenviar o reprocesar» con el cheque: decide si se reenvía con el mismo número "
                     "o se reprocesa (ensayo y modo prueba por defecto).")
    elif accion in PASO_HERRAMIENTA and accion not in (PN.A_OPERA, PN.A_PERFIL) and p["causa"] != "reintento_auto":
        pasos.append(PASO_HERRAMIENTA[accion])
    if not pais:
        pasos.insert(0, "Elige el país arriba: con el país la respuesta es más precisa (cada ente tiene su regla).")
    gasta = {PN.A_NUEVO: "Sí: usa el siguiente número", PN.A_CR: "Sí: consecutivo y clave nuevos",
             PN.A_MISMO: "No: mismo número", PN.A_WEB: "No: el mismo documento"}.get(accion, "—")
    if accion == PN.A_REVISAR and p["causa"] == "validacion" and p.get("llego") is False and tiene_numero:
        gasta = "No: mismo número (no llegó al ente)"     # n31: se corrige el dato y se reprocesa con el mismo número
    if p["causa"] in ("id_repetido", "folio_cero", "sin_detalles") or (p["causa"] == "identificacion" and "VAL_ERROR" in msg.upper()):
        gasta = "No: falló al armar el comprobante (FLIP), no tomó número"    # nuevo 1.1 (HRSJ 03/12)
    if p["causa"] == "diferencias_pago":                 # n32: SRI 52, se corrige y se reenvía con el mismo secuencial
        gasta = "No: mismo secuencial (Ecuador)" if pais == "EC" else "—"
    llego = {True: "Sí, el ente lo rechazó", False: "No llegó al ente"}.get(p.get("llego"), "No se sabe")
    if p["causa"] == "ya_en_ente":
        llego = "Sí, el ente ya lo tiene"
    titulo_accion = PN.TITULO_ACCION.get(accion, accion)
    otro = _cr_consecutivo(msg)                          # Hacienda CR: la numeración consecutiva no se reutiliza
    if otro is not None:
        llego, especificas = "Sí, Hacienda ya tiene ese consecutivo", []
        if not otro:                                     # n27 (Julian): lo único es reemitir con número nuevo
            accion, color, frase, herr = PN.A_CR, AMARILLO, "Reemitir con número nuevo", HERRAMIENTA[PN.A_CR]
            gasta = "Sí: consecutivo y clave nuevos"
            titulo_accion = "Hacienda ya tiene ese consecutivo: reemitir con consecutivo nuevo"
            pasos = ["Adelantar el secuencial y volver a cargar la factura (Reemisión CR, testing primero).",
                     "Nunca reenviar con el mismo número: Hacienda no reutiliza la numeración (aviso oficial)."]
        else:
            accion, color, frase, herr = PN.A_CR, AMARILLO, "Corregir primero", HERRAMIENTA[PN.A_CR]
            gasta = "Sí: consecutivo y clave nuevos"
            titulo_accion = "Corregir el otro error y reemitir con consecutivo nuevo"
            pasos = ["Corregir: «%s»." % otro[:200],
                     "Luego adelantar el secuencial y reemitir con consecutivo nuevo (Reemisión CR, testing primero). "
                     "El número viejo no se reutiliza."]
        pais = pais or "CR"
    return dict(mensaje=msg, veces=veces, pais=pais, pais_nombre=NOMBRE_PAIS.get(pais, "país sin identificar"),
                pais_auto=pais_auto and bool(pais), causa=p["causa"], titulo_causa=p["titulo_causa"],
                especificas=especificas, accion=accion, titulo_accion=titulo_accion,
                color=color, frase=frase, gasta_numero=gasta, llego=llego, pasos=pasos,
                herramienta=herr, para_cliente=_para_cliente(p["causa"], pais))


def analizar(texto, pais="", origen="bd", tiene_numero=True):
    return [analizar_uno(m, pais, origen, tiene_numero, n) for m, n in separar(texto)]


def resumen(planes):
    if not planes:
        return "Pega un mensaje de error para empezar."
    c = OrderedDict([(VERDE, 0), (AMARILLO, 0), (ROJO, 0)])
    for p in planes:
        c[p["color"]] += p["veces"]
    total = sum(c.values())
    partes = ["%d se reenvía%s ya" % (c[VERDE], "n" if c[VERDE] != 1 else "")] if c[VERDE] else []
    if c[AMARILLO]:
        partes.append("%d piden corregir algo primero" % c[AMARILLO] if c[AMARILLO] != 1 else "1 pide corregir algo primero")
    if c[ROJO]:
        partes.append("%d NO se reenvía%s" % (c[ROJO], "n" if c[ROJO] != 1 else ""))
    return "%d mensaje%s: %s." % (total, "s" if total != 1 else "", ", ".join(partes))


def texto_plan(planes):
    """El plan en texto (para copiar a un ticket o al chat)."""
    L = [resumen(planes), ""]
    for i, p in enumerate(planes, 1):
        L.append("%d) [%s] %s%s" % (i, p["frase"].upper(), p["titulo_accion"], " (x%d)" % p["veces"] if p["veces"] > 1 else ""))
        L.append("   Mensaje: %s" % p["mensaje"][:220])
        L.append("   País: %s%s · Causa: %s · ¿Llegó al ente? %s · ¿Número nuevo? %s" % (
            p["pais_nombre"], " (por el texto)" if p["pais_auto"] else "", p["titulo_causa"], p["llego"], p["gasta_numero"]))
        for c, _a in p["especificas"]:
            L.append("   Detalle: %s" % c)
        for k, paso in enumerate(p["pasos"], 1):
            L.append("   Paso %d: %s" % (k, paso))
        if p["para_cliente"]:
            L.append("   Para el cliente: %s" % p["para_cliente"])
        L.append("")
    return "\n".join(L).rstrip() + "\n"


def orden_abrir(script):
    """La orden para abrir otro módulo: dentro del .exe va con --ejecutar (como lo abre el Centro)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--ejecutar", script]
    return [sys.executable, script]


EJEMPLO = ("Regla: FAD09a, Rechazo: Fecha de emisión anterior a la fecha de inicio de la autorización de numeración\n\n"
           "Ecuador · Execution Timeout Expired. The timeout period elapsed prior to completion of the operation\n\n"
           "El número de identificación es inválido\n\n"
           "CLAVE DE ACCESO REGISTRADA")


# --------------------------------------------------------------------------
# Ventana
# --------------------------------------------------------------------------
def gui(ejecutar=True):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow,
                                   QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

    T = getattr(ST, "TEMA", None) or {}
    COLORES = {VERDE: T.get("ok", "#3F9E3F"), AMARILLO: T.get("warn", "#C98A00"), ROJO: T.get("bad", "#C0392B")}

    def boton(texto, tipo="secundario", fn=None):
        b = QPushButton(texto, objectName=tipo)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if fn:
            b.clicked.connect(lambda _=False: fn())
        return b

    def etiqueta(texto, nombre="", envolver=True):
        l = QLabel(texto, objectName=nombre) if nombre else QLabel(texto)
        l.setWordWrap(envolver)
        l.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return l

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("¿Qué hago con este rechazo?  v%s" % VERSION)
            self.setMinimumSize(900, 680)
            self.planes = []
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(26, 18, 26, 14)
            col.setSpacing(10)
            col.addWidget(QLabel("¿Qué hago con este rechazo?", objectName="titulo"))
            col.addWidget(etiqueta("Pega el error, uno o varios, tal como llegó: del ente, de mySatcom, del log o del "
                                   "correo del hotel. Te digo si se reenvía, con qué herramienta y qué decirle al "
                                   "cliente. No se conecta a nada ni envía nada.", "suave"))
            self.entrada = QPlainTextEdit()
            self.entrada.setPlaceholderText("Pega aquí el mensaje de error. Si son varios, deja una línea vacía entre "
                                            "uno y otro (o uno por línea).")
            self.entrada.setMaximumHeight(150)
            col.addWidget(self.entrada)
            fila = QHBoxLayout()
            self.c_pais = QComboBox()
            self.c_pais.addItem("País: adivinar por el mensaje", "")
            for k, n in NOMBRE_PAIS.items():
                self.c_pais.addItem(n, k)
            self.c_origen = QComboBox()
            for k, n in ORIGENES.items():
                self.c_origen.addItem("Viene de: " + n, k)
            self.k_num = QCheckBox("Ya tenía número fiscal")
            self.k_num.setChecked(True)
            self.k_num.setToolTip("Desmárcalo si el documento nunca recibió número (falló antes de numerarse).")
            for w in (self.c_pais, self.c_origen):
                w.setMinimumHeight(34)
                w.setStyleSheet("QComboBox { background: %s; color: %s; border: 1px solid %s; border-radius: 8px; "
                                "padding: 4px 10px; } QComboBox QAbstractItemView { background: %s; color: %s; }" % (
                                    T.get("surface2", "#F6F8FC"), T.get("ink", "#141B28"), T.get("line_fuerte", "#B7C3D6"),
                                    T.get("surface2", "#F6F8FC"), T.get("ink", "#141B28")))
            for w in (self.c_pais, self.c_origen, self.k_num):
                fila.addWidget(w)
            fila.addStretch(1)
            fila.addWidget(boton("Ejemplo", fn=lambda: self.entrada.setPlainText(EJEMPLO)))
            fila.addWidget(boton("Limpiar", fn=self.limpiar))
            fila.addWidget(boton("¿Qué hago?", "primario", self.analizar))
            col.addLayout(fila)
            filar = QHBoxLayout()
            self.l_res = etiqueta("Pega un mensaje de error para empezar.", "suave")
            filar.addWidget(self.l_res, 1)
            self.b_copiar = boton("Copiar el plan", fn=self.copiar)
            self.b_copiar.setEnabled(False)
            filar.addWidget(self.b_copiar)
            col.addLayout(filar)
            self.area = QScrollArea()
            self.area.setWidgetResizable(True)
            self.area.setFrameShape(QFrame.Shape.NoFrame)
            self.area.setStyleSheet("QScrollArea { background: transparent; }")
            self.cont = QWidget(objectName="raiz")          # el fondo del tema, no el gris por defecto
            self.lista = QVBoxLayout(self.cont)
            self.lista.setContentsMargins(0, 0, 6, 0)
            self.lista.addStretch(1)
            self.area.setWidget(self.cont)
            col.addWidget(self.area, 1)
            self.estado = etiqueta("", "suave")
            col.addWidget(self.estado)
            if ST:
                try:
                    self.setStyleSheet(ST.hoja())
                except Exception:
                    pass

        def limpiar(self):
            self.entrada.clear()
            self.planes = []
            self.pintar()

        def analizar(self):
            self.planes = analizar(self.entrada.toPlainText(), self.c_pais.currentData(), self.c_origen.currentData(),
                                   self.k_num.isChecked())
            self.pintar()

        def pintar(self):
            while self.lista.count() > 1:
                w = self.lista.takeAt(0).widget()
                if w:
                    w.deleteLater()
            self.l_res.setText(resumen(self.planes))
            self.b_copiar.setEnabled(bool(self.planes))
            for i, p in enumerate(self.planes):
                self.lista.insertWidget(i, self.tarjeta(p))

        def tarjeta(self, p):
            f = QFrame(objectName="tarjeta")
            color = COLORES[p["color"]]
            f.setStyleSheet("QFrame#tarjeta { background: %s; border: 1px solid %s; border-left: 4px solid %s; "
                            "border-radius: 12px; }" % (T.get("surface", "#FFFFFF"), T.get("line", "#D7DEEA"), color))
            v = QVBoxLayout(f)
            v.setContentsMargins(16, 12, 16, 12)
            v.setSpacing(6)
            cab = QHBoxLayout()
            sem = QLabel()
            try:                                                   # n30: el semáforo como franja deslumbrante
                import avisos_ui as AV
                AV.aplicar(sem, p["frase"].upper(), {VERDE: AV.LISTO, AMARILLO: AV.ATENCION, ROJO: AV.BLOQUEA}[p["color"]])
                cab.addWidget(sem, 1)
            except ImportError:
                sem.setText("●  %s" % p["frase"].upper())
                sem.setStyleSheet("color: %s; font-weight: 600; letter-spacing: 1px;" % color)
                cab.addWidget(sem)
                cab.addStretch(1)
            if p["veces"] > 1:
                cab.addWidget(QLabel("se repite %d veces" % p["veces"], objectName="suave"))
            v.addLayout(cab)
            t = etiqueta(p["titulo_accion"])
            t.setStyleSheet("font-size: 16px; font-weight: 600;")
            v.addWidget(t)
            v.addWidget(etiqueta("«%s»" % p["mensaje"][:260], "suave"))
            datos = "País: %s%s   ·   Causa: %s   ·   ¿Llegó al ente? %s   ·   ¿Número nuevo? %s" % (
                p["pais_nombre"], " (por el texto)" if p["pais_auto"] else "", p["titulo_causa"], p["llego"],
                p["gasta_numero"])
            v.addWidget(etiqueta(datos))
            for c, _a in p["especificas"]:
                v.addWidget(etiqueta("Detalle: " + c, "suave"))
            v.addWidget(etiqueta("\n".join("%d. %s" % (k, x) for k, x in enumerate(p["pasos"], 1))))
            if p["para_cliente"]:
                v.addWidget(etiqueta("Para el cliente: " + p["para_cliente"], "suave"))
            fila = QHBoxLayout()
            fila.addStretch(1)
            if p["para_cliente"]:
                fila.addWidget(boton("Copiar para el cliente", fn=lambda t=p["para_cliente"]: self.copiar_texto(t)))
            if p["herramienta"]:
                _k, nombre, script = p["herramienta"]
                fila.addWidget(boton("Abrir %s" % nombre, "primario" if p["color"] == VERDE else "secundario",
                                     lambda s=script, n=nombre: self.abrir(s, n)))
            v.addLayout(fila)
            return f

        def copiar_texto(self, t):
            QApplication.clipboard().setText(t)
            self.estado.setText("Copiado.")

        def copiar(self):
            self.copiar_texto(texto_plan(self.planes))
            self.estado.setText("Plan copiado (pégalo en el ticket o en el chat).")

        def abrir(self, script, nombre):
            try:                                              # edicion: no abrir lo que esta edicion no trae
                import ediciones as _ED
                if script not in _ED.propios_de():
                    self.estado.setText("%s no viene en esta edición del Centro." % nombre)
                    return
            except ImportError:
                pass
            ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), script)
            if not os.path.isfile(ruta):
                self.estado.setText("No encontré %s junto a este archivo: ábrelo desde el Centro (%s)." % (script, nombre))
                return
            import subprocess
            subprocess.Popen(orden_abrir(ruta), cwd=os.path.dirname(ruta))
            self.estado.setText("Abriendo %s…" % nombre)

    app = QApplication.instance() or QApplication(sys.argv)
    if ST:
        try:
            ST.preparar(app)
        except Exception:
            pass
    v = Ventana()
    v.show()
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    ap = argparse.ArgumentParser(description="¿Qué hago con este rechazo? (Brújula de reenvíos).")
    ap.add_argument("--texto", help="el o los mensajes de error (sin ventana)")
    ap.add_argument("--pais", default="", help="EC, CR, CO, BO o PA (vacío = adivinar)")
    ap.add_argument("--origen", default="bd", choices=list(ORIGENES))
    ap.add_argument("--sin-numero", action="store_true", help="el documento nunca recibió número")
    a = ap.parse_args(argv)
    if a.texto is not None:
        sys.stdout.write(texto_plan(analizar(a.texto, a.pais, a.origen, not a.sin_numero)))
        return 0
    try:
        gui()
    except ImportError:
        print("Falta la libreria de la interfaz:  pip install PySide6-Essentials")
        return 1
    return 0


if __name__ == "__main__":
    if "--texto" not in sys.argv and "-h" not in sys.argv and "--help" not in sys.argv:
        try:
            import satcom_theme as _acceso
            _acceso.exigir_clave_o_salir("¿Qué hago con este rechazo?")
        except ImportError:
            sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    sys.exit(main())
