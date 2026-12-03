#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mapa_buckets.py - Mapa de buckets de OPERA (Centro de herramientas SatcomLa).

Problema: un TrxCode que no está en ningún bucket FLIP_TRX_BY_GRP hace fallar el folio (caso Metrotel: 5130, 5131
y 5132 del minimarket). Hoy se descubre folio por folio, cuando ya hay varios en error.

Qué hace:
    Lee uno o varios logs del OFIS Adapter (o RX sueltos) con el mismo lector de flip_rx.py y arma, por hotel,
    la matriz TrxCode -> bucket con cuántos folios y cuánta plata mueve cada código. Marca:
        SIN GRUPO        cargo que no está en ningún FLIP_TRX_BY_GRP (el folio falla)
        VARIOS GRUPOS    el mismo TrxCode cae en grupos distintos según el folio (cambió la config de OPERA)
        MEZCLA IMPUESTOS un bucket FLIP_TAX_CODES con dos TaxCodeNo o dos tasas (la factura sale mal)
    y entrega:
        - el bloque "GruposExtra" para trama_config.json (con GROUP_?? donde el hotel debe confirmar el grupo),
        - el párrafo para el hotel (qué configurar en OPERA),
        - el mismo análisis en T-SQL sobre sat_logging.dbo.log_tramas_flip, para servidores sin el .exe,
        - CSV y resumen para captura.

Uso:
    python mapa_buckets.py                      ventana
    python mapa_buckets.py LOG [LOG ...]        consola (--csv salida.csv, --json para GruposExtra)
    python mapa_buckets.py --sql [DIAS]         imprime el T-SQL
"""
import csv
import json
import os
import sys
from collections import OrderedDict, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flip_rx as FR                                     # mismo lector de logs y mismas reglas de buckets

VERSION = "1.0.1"                                        # cambio: CSV en carpeta nueva; abre aunque lo lancen desde otra carpeta

GRUPO = "FLIP_TRX_BY_GRP"
IMPUESTOS = "FLIP_TAX_CODES"


# --------------------------------------------------------------------------
# Lógica
# --------------------------------------------------------------------------
def _hotel(t):
    return t.get("hotel") or "(sin hotel)"


def mapear(txs):
    """txs de flip_rx.leer_logs. Devuelve dict(hoteles={hotel: {...}}, folios=n, sin_json=n)."""
    hoteles = OrderedDict()
    sin_json = 0
    for t in txs:
        js = t.get("json")
        if not isinstance(js, dict):
            sin_json += 1
            continue
        h = hoteles.setdefault(_hotel(t), dict(codigos=OrderedDict(), grupos=OrderedDict(), mezclas=OrderedDict(),
                                               folios=0, folios_sin_grupo=set()))
        h["folios"] += 1
        fi = js.get("FolioInfo", {})
        trx = {str(x.get("Code")): x for x in FR.lista(fi.get("TrxInfo"))}
        buckets = FR.lista(fi.get("RevenueBucketInfo"))
        imp_de = {str(c) for b in buckets if b.get("BucketType") == IMPUESTOS for c in FR.lista(b.get("TrxCode"))}
        grupo_de = defaultdict(set)
        for b in buckets:
            if b.get("BucketType") == GRUPO:
                cod = str(b.get("BucketCode"))
                h["grupos"].setdefault(cod, b.get("Description") or "")
                for c in FR.lista(b.get("TrxCode")):
                    grupo_de[str(c)].add(cod)
        sin = FR.cargos_sin_grupo(js)
        folio = t.get("bill") or t.get("folio") or t.get("fiscalid") or "?"
        for p in FR.lista(fi.get("Postings")):
            c = str(p.get("TrxCode"))
            if p.get("TrxType") == "FC" or FR._es_impuesto(c, trx, imp_de):
                continue
            monto = FR.num(p.get("GrossAmount")) or FR.num(p.get("GuestAccountDebit"))
            if not monto and not FR.num(p.get("NetAmount")):
                continue
            x = h["codigos"].setdefault(c, dict(codigo=c, descripcion=trx.get(c, {}).get("Description", ""),
                                                grupos=set(), folios=set(), folios_sin=set(), monto=0.0))
            x["grupos"] |= grupo_de.get(c, set())
            x["folios"].add(folio)
            x["monto"] += monto
            if c in sin:
                x["folios_sin"].add(folio)
                h["folios_sin_grupo"].add(folio)
        for b, det in FR.impuestos_de_bucket(js):
            nos = sorted({no for no, _, _ in det.values() if no})
            tasas = sorted({v for _, ts, _ in det.values() for v in ts})
            if len(nos) > 1 or len(tasas) > 1:
                m = h["mezclas"].setdefault(str(b.get("BucketCode")), dict(bucket=str(b.get("BucketCode")),
                                                                           descripcion=b.get("Description") or "",
                                                                           taxcodes=set(), tasas=set(), folios=set()))
                m["taxcodes"] |= set(nos)
                m["tasas"] |= set(tasas)
                m["folios"].add(folio)
    return dict(hoteles=hoteles, folios=sum(h["folios"] for h in hoteles.values()), sin_json=sin_json)


def estado_codigo(x):
    if x["folios_sin"] and not x["grupos"]:
        return "SIN GRUPO"
    if x["folios_sin"]:
        return "SIN GRUPO (a veces)"
    if len(x["grupos"]) > 1:
        return "VARIOS GRUPOS"
    return "OK"


def filas(mapa):
    """[dict] listo para tabla / CSV, problemas primero."""
    out = []
    for hotel, h in mapa["hoteles"].items():
        for x in h["codigos"].values():
            out.append(dict(hotel=hotel, codigo=x["codigo"], descripcion=x["descripcion"],
                            grupos=", ".join(sorted(x["grupos"])) or "-", folios=len(x["folios"]),
                            folios_sin=len(x["folios_sin"]), monto=round(x["monto"], 2), estado=estado_codigo(x)))
        for m in h["mezclas"].values():
            out.append(dict(hotel=hotel, codigo=m["bucket"], descripcion="bucket de impuestos " + m["descripcion"],
                            grupos="TaxCodeNo " + "/".join(sorted(m["taxcodes"])) + " tasas " +
                                   "/".join(FR.tasa(v) for v in sorted(m["tasas"])),
                            folios=len(m["folios"]), folios_sin=len(m["folios"]), monto=0.0, estado="MEZCLA IMPUESTOS"))
    peso = {"SIN GRUPO": 0, "MEZCLA IMPUESTOS": 1, "SIN GRUPO (a veces)": 2, "VARIOS GRUPOS": 3, "OK": 9}
    return sorted(out, key=lambda f: (peso.get(f["estado"], 5), f["hotel"], -f["folios"], f["codigo"]))


def grupos_extra(mapa, hotel):
    """Bloque GruposExtra para trama_config.json: lo que ya está en la config se respeta; lo nuevo va con GROUP_??."""
    h = mapa["hoteles"].get(hotel)
    if not h:
        return {}
    ya = {str(k): v for k, v in (FR.trama_config(hotel).get("GruposExtra") or {}).items()}
    out = OrderedDict()
    for x in h["codigos"].values():
        if x["folios_sin"]:
            out[x["codigo"]] = ya.get(x["codigo"]) or ["GROUP_??", "confirmar con el hotel (%s)" % x["descripcion"]]
    return out


def mensaje_hotel(mapa, hotel):
    """Párrafo formal para el hotel (sin tablas)."""
    h = mapa["hoteles"].get(hotel)
    if not h:
        return ""
    sin = [x for x in h["codigos"].values() if x["folios_sin"]]
    partes = []
    if sin:
        cods = "; ".join("%s (%s)" % (x["codigo"], x["descripcion"] or "sin descripción") for x in sin)
        partes.append("En la revisión de los folios enviados por OPERA para la propiedad %s se identificaron los "
                      "códigos de transacción %s, los cuales no se encuentran asociados a ningún grupo de "
                      "facturación (bucket %s) en la configuración de la interfaz fiscal. Los folios que incluyen "
                      "estos cargos (%d en el periodo revisado) no pueden ser facturados hasta que dichos códigos sean "
                      "asociados a un grupo." % (hotel, cods, GRUPO, len(h["folios_sin_grupo"])))
        if h["grupos"]:
            partes.append("Los grupos configurados actualmente son: %s. Se solicita confirmar a cuál de ellos debe "
                          "asociarse cada código, o si debe crearse un grupo nuevo." % "; ".join(
                              "%s %s" % (k, v) for k, v in h["grupos"].items()))
    for m in h["mezclas"].values():
        partes.append("Adicionalmente, el grupo de impuestos %s (%s) agrupa los códigos de impuesto %s con tasas %s; "
                      "cada grupo de impuestos debe contener un único impuesto y una única tasa, por lo que se solicita "
                      "separarlo." % (m["bucket"], m["descripcion"], "/".join(sorted(m["taxcodes"])),
                                      "/".join(FR.tasa(v) for v in sorted(m["tasas"]))))
    if not partes:
        partes.append("En la revisión de los folios de la propiedad %s no se encontraron códigos de transacción sin "
                      "grupo de facturación ni grupos de impuestos con más de un impuesto." % hotel)
    return "\n\n".join(partes)


def sql_mapa(dias=7, top=2000):
    """El mismo análisis sobre log_tramas_flip (SQL Server 2016+, compatibilidad 130). Solo lectura."""
    return "\n".join([
        "-- Mapa de buckets desde log_tramas_flip (solo lectura). Cargos sin grupo FLIP_TRX_BY_GRP por hotel.",
        ("DECLARE @desde datetime = DATEADD(day, -%d, GETDATE());" % int(dias)) if dias and int(dias) > 0
        else "DECLARE @desde datetime = '19000101';   -- Todo",
        ";WITH t AS (",
        "  SELECT TOP (%d) l.id_externo," % int(top),
        "    CAST(DECOMPRESS(SUBSTRING(CAST('' AS XML).value('xs:base64Binary(sql:column(\"l.trama\"))','varbinary(max)'),5,2147483647)) AS varchar(max)) j",
        "  FROM sat_logging.dbo.log_tramas_flip l WITH (NOLOCK) WHERE l.fecha_in >= @desde ORDER BY l.fecha_in DESC),",
        "b AS (SELECT t.id_externo, JSON_VALUE(r.value,'$.BucketType') tipo,",
        "        ISNULL(JSON_QUERY(r.value,'$.TrxCode'), '[\"' + JSON_VALUE(r.value,'$.TrxCode') + '\"]') cods",
        "      FROM t CROSS APPLY OPENJSON(t.j,'$.FolioInfo.RevenueBucketInfo') r WHERE ISJSON(t.j) = 1),",
        "g AS (SELECT b.id_externo, c.value TrxCode FROM b CROSS APPLY OPENJSON(b.cods) c",
        "      WHERE b.tipo IN ('FLIP_TRX_BY_GRP','FLIP_TAX_CODES')),",
        "p AS (SELECT t.id_externo, JSON_VALUE(t.j,'$.DocumentInfo.HotelCode') hotel, x.TrxCode, x.TrxType, x.Gross",
        "      FROM t CROSS APPLY OPENJSON(t.j,'$.FolioInfo.Postings')",
        "      WITH (TrxCode varchar(20) '$.TrxCode', TrxType varchar(5) '$.TrxType', Gross decimal(18,2) '$.GrossAmount') x",
        "      WHERE ISJSON(t.j) = 1)",
        "SELECT p.hotel, p.TrxCode, COUNT(DISTINCT p.id_externo) folios, SUM(p.Gross) monto",
        "FROM p WHERE ISNULL(p.TrxType,'') <> 'FC' AND ISNULL(p.Gross,0) <> 0",
        "  AND NOT EXISTS (SELECT 1 FROM g WHERE g.id_externo = p.id_externo AND g.TrxCode = p.TrxCode)",
        "GROUP BY p.hotel, p.TrxCode ORDER BY folios DESC;",
    ])


def captura(mapa):
    fs = [f for f in filas(mapa) if f["estado"] != "OK"]
    lineas = [(f["estado"], f["hotel"], f["codigo"], f["descripcion"][:28], "%d folio(s)" % f["folios_sin"])
              for f in fs] or ["Sin codigos sin grupo ni mezclas de impuestos."]
    lineas.append("%d folio(s) revisados en %d hotel(es)" % (mapa["folios"], len(mapa["hoteles"])))
    try:
        import satcom_sesion
        return satcom_sesion.para_captura("Mapa de buckets", lineas)
    except ImportError:
        return "\n".join(" ".join(map(str, x)) if isinstance(x, tuple) else x for x in lineas)


CAMPOS_CSV = ("hotel", "codigo", "descripcion", "grupos", "folios", "folios_sin", "monto", "estado")


def exportar_csv(mapa, ruta):
    if os.path.dirname(os.path.abspath(ruta)):           # cambio: la carpeta del CSV puede no existir
        os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, CAMPOS_CSV, delimiter=";")
        w.writeheader()
        for fila in filas(mapa):
            w.writerow(fila)
    return ruta


def analizar(rutas):
    return mapear(FR.leer_logs(FR.expandir(rutas)))


# --------------------------------------------------------------------------
# Interfaz
# --------------------------------------------------------------------------
try:
    import satcom_theme as ST
except ImportError:
    ST = None
try:
    import satcom_sesion as SS
except ImportError:
    SS = None

QSS = """
#tarjeta { background: @surface; border: 1px solid @line; border-radius: 16px; }
QPlainTextEdit { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px; font-family: @f_mono;
                 font-size: 12px; color: @ink; }
QComboBox { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 6px 10px; min-height: 18px; }
"""


def gui(rutas=None, ejecutar=True):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QFileDialog, QFrame,
                                   QHBoxLayout, QLabel, QMainWindow, QPlainTextEdit, QPushButton, QTableWidget,
                                   QTableWidgetItem, QVBoxLayout, QWidget)
    T = ST.TEMA if ST else {"ok": "#B8E600", "warn": "#F5B53D", "bad": "#F2555A", "muted": "#9BA8BE"}
    TONO = {"SIN GRUPO": "bad", "MEZCLA IMPUESTOS": "bad", "SIN GRUPO (a veces)": "warn", "VARIOS GRUPOS": "warn",
            "OK": "ok"}

    def boton(texto, tipo="secundario", fn=None):
        b = QPushButton(texto, objectName=tipo)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if fn:
            b.clicked.connect(lambda _=False: fn())
        return b

    def ver_texto(padre, titulo, texto, ayuda=""):
        QApplication.clipboard().setText(texto)
        d = QDialog(padre)
        d.setWindowTitle(titulo)
        d.resize(900, 460)
        v = QVBoxLayout(d)
        if ayuda:
            l = QLabel(ayuda, objectName="suave")
            l.setWordWrap(True)
            v.addWidget(l)
        e = QPlainTextEdit(texto)
        e.setReadOnly(True)
        v.addWidget(e, 1)
        v.addWidget(boton("Cerrar", "primario", d.accept), 0, Qt.AlignmentFlag.AlignRight)
        d.exec()

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Mapa de buckets  v%s" % VERSION)
            self.setMinimumSize(820, 560)
            self.setAcceptDrops(True)
            self.mapa = None
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(26, 18, 26, 10)
            col.setSpacing(10)
            col.addWidget(QLabel("Mapa de buckets", objectName="titulo"))
            l = QLabel("Arrastra uno o varios logs del OFIS Adapter (o RX sueltos). Muestra, por hotel, los TrxCode sin "
                       "grupo FLIP_TRX_BY_GRP, los que caen en grupos distintos y los buckets de impuestos mezclados.",
                       objectName="suave")
            l.setWordWrap(True)
            col.addWidget(l)
            fila = QHBoxLayout()
            fila.addWidget(boton("Abrir logs...", "primario", self.abrir))
            self.c_hotel = QComboBox()
            self.c_hotel.setMinimumWidth(160)
            self.c_hotel.currentTextChanged.connect(lambda _: self.pintar())
            fila.addWidget(QLabel("Hotel", objectName="suave"))
            fila.addWidget(self.c_hotel)
            for txt, fn in (("GruposExtra", self.ver_grupos), ("Mensaje al hotel", self.ver_mensaje),
                            ("T-SQL (sin .exe)", self.ver_sql), ("Copiar para captura", self.copiar_captura),
                            ("CSV...", self.csv), ("Agregar al incidente", self.al_incidente)):
                fila.addWidget(boton(txt, "secundario" if txt != "Agregar al incidente" else "plano", fn))
            fila.addStretch(1)
            col.addLayout(fila)
            self.l_res = QLabel("", objectName="conteo")
            col.addWidget(self.l_res)
            caja = QFrame(objectName="tarjeta")
            cv = QVBoxLayout(caja)
            self.t = QTableWidget(0, 7)
            self.t.setHorizontalHeaderLabels(["Estado", "Hotel", "TrxCode / bucket", "Descripción", "Grupo(s)",
                                              "Folios (sin grupo)", "Monto"])
            self.t.verticalHeader().setVisible(False)
            self.t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.t.horizontalHeader().setStretchLastSection(True)
            for i, w in enumerate((150, 90, 130, 260, 200, 130)):
                self.t.setColumnWidth(i, w)
            cv.addWidget(self.t)
            col.addWidget(caja, 1)
            pie = QHBoxLayout()
            self.l_estado = QLabel("", objectName="suave")
            pie.addWidget(self.l_estado, 1)
            pie.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma"))
            col.addLayout(pie)
            if rutas:
                self.cargar(rutas)

        def dragEnterEvent(self, e):
            if e.mimeData().hasUrls():
                e.acceptProposedAction()

        def dropEvent(self, e):
            self.cargar([u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()])

        def abrir(self):
            r, _ = QFileDialog.getOpenFileNames(self, "Logs del OFIS / RX", "", "Logs y RX (*.log *.txt *.json);;Todos (*)")
            if r:
                self.cargar(r)

        def cargar(self, rutas):
            self.l_estado.setText("Leyendo %d archivo(s)..." % len(rutas))
            QApplication.processEvents()
            try:
                self.mapa = analizar(rutas)
            except Exception as ex:
                self.l_estado.setText("No se pudo leer: %s" % ex)
                return
            self.c_hotel.blockSignals(True)
            self.c_hotel.clear()
            self.c_hotel.addItems(["Todos"] + list(self.mapa["hoteles"]))
            self.c_hotel.blockSignals(False)
            self.pintar()
            self.l_estado.setText("%d archivo(s) · %d folio(s) · %d sin RX legible" % (
                len(rutas), self.mapa["folios"], self.mapa["sin_json"]))

        def _hotel(self):
            h = self.c_hotel.currentText()
            return "" if h in ("", "Todos") else h

        def pintar(self):
            if not self.mapa:
                return
            fs = [f for f in filas(self.mapa) if not self._hotel() or f["hotel"] == self._hotel()]
            self.t.setRowCount(len(fs))
            for r, f in enumerate(fs):
                vals = (f["estado"], f["hotel"], f["codigo"], f["descripcion"], f["grupos"],
                        "%d (%d)" % (f["folios"], f["folios_sin"]), FR.plata(f["monto"]) if f["monto"] else "")
                for c, v in enumerate(vals):
                    it = QTableWidgetItem(str(v))
                    if c == 0:
                        it.setForeground(QColor(T.get(TONO.get(f["estado"], "muted"), T["muted"])))
                    self.t.setItem(r, c, it)
            malos = sum(1 for f in fs if f["estado"] != "OK")
            self.l_res.setText("%d código(s) · %d con problema" % (len(fs), malos))

        def _pedir_hotel(self):
            h = self._hotel() or (list(self.mapa["hoteles"])[0] if self.mapa and len(self.mapa["hoteles"]) == 1 else "")
            if not h:
                self.l_estado.setText("Elige un hotel arriba.")
            return h

        def ver_grupos(self):
            h = self.mapa and self._pedir_hotel()
            if h:
                ver_texto(self, "GruposExtra de %s" % h, json.dumps({h: {"GruposExtra": grupos_extra(self.mapa, h)}},
                                                                    ensure_ascii=False, indent=2),
                          "Copiado. Reemplaza GROUP_?? por el grupo que confirme el hotel y súmalo a trama_config.json "
                          "(el Extractor RX lo usa en 'Reproceso en lote' para corregir el RX).")

        def ver_mensaje(self):
            h = self.mapa and self._pedir_hotel()
            if h:
                ver_texto(self, "Mensaje para %s" % h, mensaje_hotel(self.mapa, h), "Copiado. Párrafos, sin tablas.")

        def ver_sql(self):
            ver_texto(self, "Mapa de buckets en T-SQL", sql_mapa(),
                      "Copiado. Solo lectura, para SSMS en el servidor (SQL 2016+). Cambia los días en @desde.")

        def copiar_captura(self):
            if self.mapa:
                QApplication.clipboard().setText(captura(self.mapa))
                self.l_estado.setText("Resumen copiado.")

        def csv(self):
            if not self.mapa:
                return
            r, _ = QFileDialog.getSaveFileName(self, "Guardar CSV", "mapa_buckets.csv", "CSV (*.csv)")
            if r:
                exportar_csv(self.mapa, r)
                self.l_estado.setText("Guardado %s" % r)

        def al_incidente(self):
            if not self.mapa:
                return
            if not SS or not SS.incidente_actual():
                self.l_estado.setText("No hay un incidente abierto en el Centro de herramientas.")
                return
            sin = sorted({f["codigo"] for f in filas(self.mapa) if f["estado"].startswith("SIN GRUPO")})
            frase = ("Se revisó la configuración de grupos de facturación de OPERA en %d folio(s)" % self.mapa["folios"])
            frase += (" y se identificaron los códigos de transacción %s sin grupo asociado" % ", ".join(sin)
                      if sin else ", sin códigos pendientes de asociar")
            SS.anotar_evidencia("Mapa de buckets", "Mapa de buckets", frase, captura(self.mapa))
            self.l_estado.setText("Agregado al incidente.")

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    if ST:
        ST.preparar(app)
        app.setStyleSheet(ST.hoja(QSS, ST.TEMA))
    v = Ventana()
    if ST:
        ST.pulir(v, tema=T)
    v.showMaximized()
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Mapa de buckets de OPERA: TrxCode sin grupo y buckets de impuestos mezclados.")
    ap.add_argument("logs", nargs="*", help="logs del OFIS Adapter o RX sueltos (sin nada abre la ventana)")
    ap.add_argument("--csv", metavar="RUTA", help="guarda la matriz en CSV")
    ap.add_argument("--json", action="store_true", help="imprime GruposExtra por hotel")
    ap.add_argument("--sql", metavar="DIAS", nargs="?", const=7, type=int, help="imprime el T-SQL y sale")
    ap.add_argument("--gui", action="store_true", help="abre la ventana con los logs cargados")
    ap.add_argument("--sin-animacion", action="store_true", help="interfaz sin animaciones")
    a = ap.parse_args(argv)
    if a.sql is not None:
        print(sql_mapa(a.sql))
        return 0
    if a.sin_animacion and ST and hasattr(ST, "sin_animacion"):
        ST.sin_animacion()
    if a.logs and not a.gui:
        m = analizar(a.logs)
        print(captura(m))
        if a.json:
            print(json.dumps({h: {"GruposExtra": grupos_extra(m, h)} for h in m["hoteles"]}, ensure_ascii=False, indent=2))
        if a.csv:
            print("CSV: %s" % exportar_csv(m, a.csv))
        return 1 if any(f["estado"] != "OK" for f in filas(m)) else 0
    try:
        gui(a.logs or None)
    except ImportError:
        print("Falta la libreria de la interfaz:  pip install PySide6-Essentials")
        return 1
    return 0


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # cambio: aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Mapa de buckets")
    sys.exit(main())
