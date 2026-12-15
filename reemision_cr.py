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

# 15/12/2026: la lógica (sin ventana) vive en cr_reemision_nucleo.py; aquí se vuelve a exponer con los mismos nombres.
import cr_reemision_nucleo as _N

globals().update({_k: _v for _k, _v in vars(_N).items() if not _k.startswith("__") and _k != "VERSION"})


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
