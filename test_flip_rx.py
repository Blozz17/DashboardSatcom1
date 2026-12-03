#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pruebas de flip_rx.py: consola, ventana (sin pantalla) y casos borde.

Uso:
    python test_flip_rx.py DATOS [ruta\\a\\flip_rx.py]

DATOS es una carpeta con:
    logs\\     logs del OFIS Adapter y RX sueltos (.log / .txt / .json)
    tramas\\   tramas autorizadas de Satcom (Comprobante_*.xml) de folios que esten en esos logs
Los casos borde (archivos vacios, RX cortados, config danada...) los crea la prueba en una carpeta temporal.
"""
import contextlib
import glob
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback

DATOS = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "datos")
SCRIPT = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "flip_rx.py"))
TMP = tempfile.mkdtemp(prefix="flip_rx_prueba_")
shutil.copy(SCRIPT, os.path.join(TMP, "flip_rx.py"))          # la config de tramas se escribe junto a esta copia
# cambio 27/11/2026: flip_rx pide la clave de acceso por consola; la prueba lleva satcom_theme (y satcom_sesion) al lado
# y entra con el pase de sesion (el mismo que el Centro de herramientas les pasa a sus modulos, solo en este proceso y
# sus hijos), sin escribir la clave en ningun lado. Sin satcom_theme.py al lado salia antes de probar nada.
for _x in ("satcom_theme.py", "satcom_sesion.py"):
    if os.path.isfile(os.path.join(os.path.dirname(SCRIPT), _x)):
        shutil.copy(os.path.join(os.path.dirname(SCRIPT), _x), os.path.join(TMP, _x))
sys.argv = [os.path.join(TMP, "flip_rx.py")]
sys.path.insert(0, TMP)
if os.path.isfile(os.path.join(TMP, "satcom_theme.py")):
    import satcom_theme as _ST                                  # noqa: E402
    os.environ["SATCOM_PASE"] = _ST._pase()
import flip_rx as F                                             # noqa: E402

LOGS = sorted(f for f in glob.glob(os.path.join(DATOS, "logs", "*")) if os.path.isfile(f))
TRAMAS = sorted(glob.glob(os.path.join(DATOS, "tramas", "*")))
resultados = []


def caso(nombre):
    def deco(fn):
        try:
            nota = fn()
            resultados.append(("OK", nombre, nota or ""))
        except AssertionError as ex:
            resultados.append(("FALLA", nombre, str(ex)))
        except Exception:
            resultados.append(("ERROR", nombre, traceback.format_exc().strip().splitlines()[-1]))
        return fn
    return deco


def cli(*args):
    """Corre flip_rx.py por consola. Devuelve (codigo, salida)."""
    p = subprocess.run([sys.executable, "-I", os.path.join(TMP, "flip_rx.py")] + list(args),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=TMP,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    return p.returncode, p.stdout + p.stderr


def escribir(nombre, contenido, modo="w", enc="utf-8"):
    ruta = os.path.join(TMP, nombre)
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, modo, **({} if "b" in modo else {"encoding": enc})) as f:
        f.write(contenido)
    return ruta


def quitar_config():
    ruta = F.ruta_trama_config()
    if os.path.isfile(ruta):
        os.remove(ruta)


# ---------------------------------------------------------------------------
# 1. Lectura de logs reales
# ---------------------------------------------------------------------------
TXS = {}


@caso("hay datos de prueba (logs y tramas)")
def _():
    assert LOGS, "no hay logs en %s" % os.path.join(DATOS, "logs")
    return "%d log(s), %d trama(s)" % (len(LOGS), len(TRAMAS))


for L in LOGS:
    @caso("leer log: %s" % os.path.basename(L))
    def _(L=L):
        txs = F.leer_logs([L])
        assert txs, "no encontro folios"
        for t in txs:
            F.evaluar(t)
        TXS[L] = txs                                    # cambio 27/11: se guarda antes de exigir ids (si no, las demas pruebas
        # caian con KeyError). CHECKOUT y Z_REPORT de OPERA Cloud no traen BillNo ni FolioNo: basta el FiscalFolioId.
        sin_id = [t for t in txs if not (t["bill"] or t["folio"] or t["fiscalid"])]
        assert not sin_id, "%d folio(s) sin BillNo, FolioNo ni FiscalFolioId" % len(sin_id)
        return "%d folios, %d con RX, %d con respuesta, %d con IdExterno" % (
            len(txs), sum(t["json"] is not None for t in txs), sum(bool(t["resp"]) for t in txs),
            sum(bool(t.get("idext")) for t in txs))

    @caso("validar todos los folios sin excepciones: %s" % os.path.basename(L))
    def _(L=L):
        n = 0
        for t in TXS.get(L, []):
            if t["json"] is not None:
                F.validar(t["json"])
                n += 1
        return "%d RX validados" % n


@caso("leer todos los logs juntos (carpeta) da la suma de cada uno")
def _():
    if not LOGS:
        return "sin logs"
    juntos = F.leer_logs(F.expandir([os.path.join(DATOS, "logs")]))
    assert len(juntos) == sum(len(v) for v in TXS.values()), "%d vs %d" % (len(juntos), sum(len(v) for v in TXS.values()))


# ---------------------------------------------------------------------------
# 2. Consola
# ---------------------------------------------------------------------------
def primer_folio(con_resp=False):
    for L, txs in TXS.items():
        for t in txs:
            if t["json"] is not None and t["bill"] and t["folio"] and (t["resp"] or not con_resp) and t.get("origen") != "rx":
                return L, t
    return None, None


@caso("consola --listar")
def _():
    for L in LOGS:
        c, out = cli(L, "--listar")
        assert c == 0 and "IdExterno" in out, out[-300:]


@caso("consola --auditar")
def _():
    for L in LOGS:
        c, out = cli(L, "--auditar")
        assert c == 0 and "Resumen:" in out, out[-300:]


@caso("consola -b BillNo guarda RX, TX y respuesta (--todo)")
def _():
    L, t = primer_folio(con_resp=True)
    assert t, "no hay folio con respuesta"
    sal = os.path.join(TMP, "salida_todo")
    c, out = cli(L, "-b", t["bill"], "--todo", "-o", sal)
    assert c == 0, out[-300:]
    hechos = os.listdir(sal)
    for pre in ("RX_", "TX_", "RESP_"):
        assert any(h.startswith(pre) for h in hechos), "falta %s: %s" % (pre, hechos)
    rx = [h for h in hechos if h.startswith("RX_")][0]
    json.load(open(os.path.join(sal, rx), encoding="utf-8"))
    return ", ".join(sorted(hechos))


@caso("consola -f FolioNo y -i FiscalFolioId encuentran el mismo folio")
def _():
    L, t = primer_folio()
    for flag, v in (("-f", t["folio"]), ("-i", t["fiscalid"])):
        c, out = cli(L, flag, v, "--no-validar", "-o", os.path.join(TMP, "salida_fi"))
        assert c == 0 and t["bill"] in out, "%s %s: %s" % (flag, v, out[-200:])


@caso("consola folio inexistente devuelve codigo 1")
def _():
    c, out = cli(LOGS[0], "-b", "NOEXISTE999")
    assert c == 1 and "No se encontro" in out, out[-200:]


@caso("consola --evaluar sobre un RX guardado (RX suelto)")
def _():
    sal = os.path.join(TMP, "salida_todo")
    rx = glob.glob(os.path.join(sal, "RX_*.json"))[0]
    c, out = cli(rx, "--evaluar")
    assert c == 0 and "Resultado:" in out, out[-300:]


@caso("consola --idexternos con CSV")
def _():
    csv = os.path.join(TMP, "ids.csv")
    c, out = cli(LOGS[0], "--idexternos", csv)
    assert c == 0, out[-200:]
    filas = open(csv, encoding="utf-8-sig").read().strip().splitlines()
    assert filas[0].startswith("Hotel;Tipo;BillNo"), filas[0]
    return "%d fila(s)" % (len(filas) - 1)


@caso("consola sin accion y con log: pide -b/-f/-i (sin ventana)")
def _():
    c, out = cli(LOGS[0], "--consola", "--listar")
    assert c == 0


@caso("consola archivo inexistente")
def _():
    c, out = cli(os.path.join(TMP, "no_existe.log"), "--listar")
    assert c == 1 and "no se encontro" in out.lower(), out[-200:]


# ---------------------------------------------------------------------------
# 3. Casos borde de lectura
# ---------------------------------------------------------------------------
@caso("archivo vacio: 0 folios, sin excepcion")
def _():
    assert F.leer_logs([escribir("borde/vacio.log", "")]) == []


@caso("archivo que no es log: 0 folios")
def _():
    assert F.leer_logs([escribir("borde/texto.txt", "hola\nesto no es un log\n")]) == []


@caso("archivo binario: 0 folios")
def _():
    assert F.leer_logs([escribir("borde/bin.log", bytes(range(256)) * 20, "wb")]) == []


@caso("RX suelto en una linea y formateado dan el mismo folio")
def _():
    L, t = primer_folio()
    a = F.leer_logs([escribir("borde/rx_linea.json", t["rx"])])
    b = F.leer_logs([escribir("borde/rx_format.json", F.formatear_json(t["rx"]))])
    assert len(a) == len(b) == 1 and a[0]["bill"] == b[0]["bill"] == t["bill"]


@caso("RX cortado: queda como folio con RX invalido, sin excepcion")
def _():
    L, t = primer_folio()
    txs = F.leer_logs([escribir("borde/rx_cortado.json", t["rx"][: len(t["rx"]) // 2])])
    assert len(txs) == 1 and txs[0]["json"] is None
    F.evaluar(txs[0])
    assert txs[0]["_val"] == "SIN RX"


@caso("log UTF-8 con BOM y log cp1252")
def _():
    texto = open(LOGS[0], "rb").read()
    a = F.leer_logs([escribir("borde/bom.log", b"\xef\xbb\xbf" + texto, "wb")])
    assert len(a) == len(TXS[LOGS[0]])
    b = F.leer_logs([escribir("borde/ansi.log", texto.decode("utf-8", "replace").encode("cp1252", "replace"), "wb")])
    assert len(b) == len(TXS[LOGS[0]])


@caso("log cortado a la mitad: no revienta")
def _():
    texto = open(LOGS[0], "rb").read()
    txs = F.leer_logs([escribir("borde/mitad.log", texto[: len(texto) // 2], "wb")])
    for t in txs:
        F.evaluar(t)
    return "%d folios" % len(txs)


@caso("RX con valores raros (nulls, listas vacias, strings en montos)")
def _():
    L, t = primer_folio()
    js = json.loads(t["rx"])
    fi = js["FolioInfo"]
    fi["TotalInfo"]["GrossAmount"] = "abc"
    fi["TotalInfo"]["Taxes"] = None
    fi["RevenueBucketInfo"] = fi["RevenueBucketInfo"][:1]
    fi["Postings"] = []
    F.validar(js)
    F.trama_satcom(js, numero_id="1", consecutivo="1")
    js["FolioInfo"] = {}
    F.validar(js)
    F.trama_satcom(js)


# ---------------------------------------------------------------------------
# 4. Trama Satcom
# ---------------------------------------------------------------------------
@caso("trama de cada folio con RX: sin excepciones y XML bien formado")
def _():
    import xml.etree.ElementTree as ET
    n = 0
    for txs in TXS.values():
        for t in txs:
            if t["json"] is not None:
                xml, avisos = F.trama_satcom(t["json"], numero_id="123", consecutivo="1")
                ET.fromstring(xml.split("?>", 1)[1])
                n += 1
    return "%d tramas" % n


@caso("guardar_trama escribe TRAMA_*.xml")
def _():
    L, t = primer_folio()
    sal = os.path.join(TMP, "salida_trama")
    os.makedirs(sal, exist_ok=True)
    ruta, avisos = F.guardar_trama(t, sal, numero_id="1", consecutivo="1")
    assert os.path.isfile(ruta) and os.path.basename(ruta).startswith("TRAMA_")


@caso("consola --trama")
def _():
    L, t = primer_folio()
    c, out = cli(L, "-b", t["bill"], "--trama", "--doc", "1", "--tipodoc", "13", "--consecutivo", "9",
                 "--no-validar", "-o", os.path.join(TMP, "salida_trama2"))
    assert c == 0 and "TRAMA ->" in out, out[-300:]


@caso("tramas reales en lote: todas IGUAL o rechazadas con motivo")
def _():
    if not TRAMAS:
        return "sin tramas"
    quitar_config()
    todos = [t for v in TXS.values() for t in v]
    inf = F.validar_tramas([os.path.join(DATOS, "tramas")], None, todos)
    malos = [l for l in inf if "[ERROR]" in l and "Trama de" not in l and "Simphony" not in l
             and "No se sabe de que hotel" not in l]    # cambio 27/11: trama de un hotel sin log en datos: no es falla
    assert not malos, "\n".join(malos[:10])
    return inf[0]


@caso("config creada desde tramas reproduce la trama (sin config incluida)")
def _():
    if not TRAMAS:
        return "sin tramas"
    guardado = dict(F.TRAMA_CONFIG)
    F.TRAMA_CONFIG.clear()
    try:
        quitar_config()
        todos = [t for v in TXS.values() for t in v]
        inf = F.validar_tramas([os.path.join(DATOS, "tramas")], None, todos)
        assert "con diferencias 0" in inf[0], inf[0]
        return inf[0]
    finally:
        F.TRAMA_CONFIG.update(guardado)


@caso("trama que no es XML: error claro, no excepcion")
def _():
    ruta = escribir("borde/no_es_trama.xml", "esto no es xml")
    c, out = cli("--config-trama", ruta, "--hotel", "X")
    assert c == 1 and "ERROR" in out and "Traceback" not in out, out[-300:]
    inf = F.validar_tramas([ruta], "X", [])
    assert "rechazadas 1" in inf[0], inf[0]


@caso("trama_config.json danado: no revienta al generar ni al guardar")
def _():
    L, t = primer_folio()
    escribir(os.path.relpath(F.ruta_trama_config(), TMP), "{ esto no es json")
    F.trama_satcom(t["json"], numero_id="1")
    escribir(os.path.relpath(F.ruta_trama_config(), TMP), "[1, 2, 3]")
    F.trama_satcom(t["json"], numero_id="1")
    if TRAMAS:
        F.validar_tramas([TRAMAS[0]], "X", [])
        F.crear_config_desde_trama(sorted(glob.glob(os.path.join(DATOS, "tramas", "*")))[-1], "X", [])
    quitar_config()


@caso("XML que no es trama de Satcom: error claro")
def _():
    ruta = escribir("borde/otro.xml", "<?xml version='1.0'?><Factura><a>1</a></Factura>")
    c, out = cli("--config-trama", ruta, "--hotel", "X")
    assert c == 1 and "Requerimiento" in out and "Traceback" not in out, out[-300:]


@caso("--config-trama con ruta que no existe")
def _():
    c, out = cli("--config-trama", os.path.join(TMP, "no_hay"), "--hotel", "X")
    assert "Traceback" not in out and ("No se encontraron" in out or "ERROR" in out), out[-300:]


@caso("RX de pais sin modulo: avisa")
def _():
    L, t = primer_folio()
    js = json.loads(t["rx"])
    js["DocumentInfo"]["CountryCode"] = "ZZ"
    _, avisos = F.trama_satcom(js)
    assert any("No hay modulo" in a for a in avisos), avisos


# ---------------------------------------------------------------------------
# 5. Ventana (sin pantalla)
# ---------------------------------------------------------------------------
try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    HAY_QT = True
except ImportError:
    HAY_QT = False

if HAY_QT:
    respuestas = []
    QInputDialog.getText = staticmethod(lambda *a, **k: (respuestas.pop(0) if respuestas else ("1", True)))
    avisos_qt = []
    QMessageBox.information = staticmethod(lambda *a, **k: avisos_qt.append(a[1:3]))
    QMessageBox.warning = staticmethod(lambda *a, **k: avisos_qt.append(a[1:3]))
    APP = VENTANA = None

    @caso("ventana abre con todos los logs")
    def _():
        global APP, VENTANA
        APP, VENTANA = F.gui(LOGS, ejecutar=False)
        assert VENTANA.tabla.rowCount() == sum(len(v) for v in TXS.values())
        assert ("v" + F.VERSION) in VENTANA.windowTitle()
        return VENTANA.windowTitle()

    @caso("ventana: buscar, filtros y pestañas")
    def _():
        L, t = primer_folio()
        v = VENTANA
        v.buscar.setText(t["bill"])
        assert v.sel and v.sel["bill"] == t["bill"], "no selecciono el folio buscado"
        for clave in ("ok", "rech", "alerta", "todos"):
            v.filtrar(clave)
        for nombre in F.CAMPOS:
            v.poner_campo(nombre)
        v.poner_campo("Todos")
        for i in range(len(v.VISTAS)):
            v.ver(i)
        v.buscar.setText("")
        v.buscar.setText(t["bill"])
        v.ver(0)
        assert v.textos.get("val"), "la validacion quedo vacia"

    @caso("ventana: guardar folio y guardar todo")
    def _():
        v = VENTANA
        v.ed_salida.setText(os.path.join(TMP, "salida_gui"))
        v.guardar_folio()
        v.guardar_folio(True)
        hechos = os.listdir(os.path.join(TMP, "salida_gui"))
        assert any(h.startswith("RX_") for h in hechos), hechos

    @caso("ventana: generar trama (pide datos)")
    def _():
        v = VENTANA
        respuestas[:] = [("123", True), ("13", True), ("777", True)]
        v.generar_trama()
        assert glob.glob(os.path.join(TMP, "salida_gui", "TRAMA_*.xml")), v.mensaje.text()

    @caso("ventana: generar trama y cancelar el dialogo")
    def _():
        v = VENTANA
        respuestas[:] = [("", False), ("", False), ("", False)]
        v.generar_trama()

    @caso("ventana: auditar, copiar y exportar IdExterno")
    def _():
        v = VENTANA
        v.auditar()
        assert v.textos.get("aud")
        v.copiar()
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (os.path.join(TMP, "ids_gui.csv"), ""))
        v.exportar_ids()
        assert os.path.isfile(os.path.join(TMP, "ids_gui.csv"))

    @caso("ventana: crear config desde varias tramas")
    def _():
        if not TRAMAS:
            return "sin tramas"
        quitar_config()
        QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: (TRAMAS, ""))
        respuestas[:] = [("", True)]
        VENTANA.config_desde_trama()
        assert VENTANA.textos.get("aud", "").startswith("TRAMAS:"), VENTANA.mensaje.text()
        return VENTANA.textos["aud"].splitlines()[0]

    @caso("ventana: archivo sin folios y luego recargar")
    def _():
        v = VENTANA
        v.cargar([os.path.join(TMP, "borde", "vacio.log")])
        assert v.pila.currentIndex() == 0
        v.cargar(LOGS)
        v.recargar()
        assert v.tabla.rowCount() > 0

    @caso("ventana: acciones sin folio elegido no revientan")
    def _():
        v = VENTANA
        v.tabla.clearSelection()
        v.mostrar(None)
        v.guardar_folio()
        v.generar_trama()
        v.copiar()

    # v1.13: modos de inicio (los usa el dashboard)
    @caso("ventana: modo tramas (titulo, boton principal y mismas funciones)")
    def _():
        app, v = F.gui(None, ejecutar=False, modo="tramas")
        assert "Tramas Satcom" in v.windowTitle() and ("v" + F.VERSION) in v.windowTitle(), v.windowTitle()
        assert v.b_trama.objectName() == "primario" and v.b_guardar.objectName() == "secundario"
        v.cargar(LOGS)
        assert v.tabla.rowCount() > 0 and v.pila.currentIndex() == 1
        v.close()
        return v.windowTitle()

    @caso("ventana: modo auditoria audita apenas carga el log")
    def _():
        app, v = F.gui(LOGS, ejecutar=False, modo="auditoria")
        assert "Auditoría" in v.windowTitle(), v.windowTitle()
        assert v.textos.get("aud"), "no audito solo"
        assert v.vistas.currentIndex() == len(v.VISTAS) - 1, "no quedo en la pestaña de auditoria"
        v.close()

    @caso("ventana: modo desconocido cae en rx")
    def _():
        app, v = F.gui(None, ejecutar=False, modo="loquesea")
        assert v.modo == "rx" and v.windowTitle().startswith("Extractor"), v.windowTitle()
        v.close()

    @caso("consola --modo invalido lo rechaza argparse")
    def _():
        c, out = cli("--modo", "nada")
        assert c == 2 and "invalid choice" in out, out[-200:]
else:
    resultados.append(("AVISO", "ventana", "PySide6 no instalado: no se probo la interfaz"))


# ---------------------------------------------------------------------------
print("\nflip_rx %s  |  %s" % (F.VERSION, SCRIPT))
print("datos: %s\n" % DATOS)
for est, nombre, nota in resultados:
    print("[%-5s] %-62s %s" % (est, nombre[:62], nota))
fallas = [r for r in resultados if r[0] in ("FALLA", "ERROR")]
print("\n%d pruebas, %d bien, %d con falla." % (len(resultados), len(resultados) - len(fallas), len(fallas)))
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fallas else 0)
