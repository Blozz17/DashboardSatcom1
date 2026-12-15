# -*- coding: utf-8 -*-
"""La edicion dentro del .exe: edicion.txt y ediciones.json viven en <_MEIPASS>\\app, no junto al modulo.
Se simula el modo frozen (sys.frozen + sys._MEIPASS) sin compilar nada."""
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock as M

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
sys.path.insert(0, RAIZ)
import armar_edicion as AE   # noqa: E402
import ediciones as ED       # noqa: E402


def _paquete(edicion):
    """Un 'bundle' falso: <mei>/app con ediciones.json + edicion.txt, y una carpeta de trabajo con los .py de la edicion."""
    mei = tempfile.mkdtemp()
    app = os.path.join(mei, "app")
    os.makedirs(app)
    shutil.copy(os.path.join(RAIZ, "ediciones.json"), app)
    shutil.copy(AE.escribir_edicion_empaquetada(edicion, carpeta=tempfile.mkdtemp()), app)
    trabajo = tempfile.mkdtemp()
    for a in AE.archivos(edicion):
        origen = os.path.join(RAIZ, a)
        if os.path.isfile(origen):
            shutil.copy(origen, trabajo)
    exe = tempfile.mkdtemp()                     # carpeta del .exe: SIN edicion.txt (caso de Julian)
    return mei, trabajo, exe


class _Frozen:
    def __init__(self, mei, exe):
        self.mei, self.exe = mei, exe
        self.parches = []

    def __enter__(self):
        vacio = tempfile.mkdtemp()                # el modulo "vive" en el PYZ: sin ediciones.json a su lado
        self.parches = [M.patch.object(sys, "frozen", True, create=True),
                        M.patch.object(sys, "_MEIPASS", self.mei, create=True),
                        M.patch.object(sys, "executable", os.path.join(self.exe, "SatcomHerramientas.exe")),
                        M.patch.object(ED, "_AQUI", vacio),
                        M.patch.dict(os.environ, {"SATCOM_EDICION": ""})]
        for p in self.parches:
            p.start()
        return self

    def __exit__(self, *a):
        for p in reversed(self.parches):
            p.stop()


class Escribe(unittest.TestCase):
    def test_armar_edicion_escribe_el_edicion_txt_empaquetado(self):
        for ed in ("escritorio", "servidor"):
            d = tempfile.mkdtemp()
            ruta = AE.escribir_edicion_empaquetada(ed, carpeta=d)
            with open(ruta, encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), ed)

    def test_va_en_los_argumentos_de_pyinstaller_hacia_app(self):
        for ed in ("escritorio", "servidor"):
            datos = AE.pares_de(AE.argumentos_pyinstaller(ed, ";"), "--add-data")
            self.assertTrue(any(x.endswith("edicion.txt;app") and ed in x for x in datos), datos)
            datas, _ = AE.para_spec(ed)
            self.assertTrue(any(os.path.basename(a) == "edicion.txt" and b == "app" for a, b in datas))


class EnElExe(unittest.TestCase):
    def test_la_edicion_sale_del_paquete_aunque_no_haya_nada_junto_al_exe(self):
        for ed in ("escritorio", "servidor"):
            mei, _t, exe = _paquete(ed)
            with _Frozen(mei, exe):
                self.assertEqual(ED.edicion_explicita(), ed)
                self.assertTrue(ED.cargar_manifiesto()["herramientas"], "el manifiesto debe leerse del paquete")
                self.assertEqual(ED.edicion_actual(), ed)

    def test_prioridad_variable_paquete_junto_al_exe(self):
        mei, _t, exe = _paquete("escritorio")
        with open(os.path.join(exe, "edicion.txt"), "w") as f:
            f.write("servidor\n")
        with _Frozen(mei, exe):
            self.assertEqual(ED.edicion_explicita(), "escritorio")          # el paquete gana al archivo suelto
            with M.patch.dict(os.environ, {"SATCOM_EDICION": "servidor"}):
                self.assertEqual(ED.edicion_explicita(), "servidor")        # la variable gana a todo

    def test_en_desarrollo_sin_nada_no_se_fija_edicion(self):
        with M.patch.dict(os.environ, {"SATCOM_EDICION": ""}):
            if not os.path.isfile(os.path.join(RAIZ, "edicion.txt")):
                self.assertEqual(ED.edicion_explicita(), "")


class Ventana(unittest.TestCase):
    def _ventana(self, ed):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        sys.path.insert(0, AQUI)
        import _base
        import satcom_dashboard as D
        mei, trabajo, exe = _paquete(ed)
        bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        copia = open(bit, "rb").read() if os.path.isfile(bit) else None
        antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS")}
        os.environ.update(SATCOM_PORTABLE="1", SATCOM_DATOS=_base.temporal())
        try:
            with _Frozen(mei, exe):
                _app, v = D.gui(carpeta=trabajo, animar=False, ejecutar=False)
                todo = {
                    "tarjetas": set(v.tarjetas),
                    "claves": [m["clave"] for m in v.todas()],
                    "titulo": v.windowTitle(),
                    "faltan": v.resumen.text() if v.resumen.isVisible() or v.resumen.text() else "",
                    "comandos": [c for c, _ in v.comandos()],
                }
                v.close()
            return todo
        finally:
            for k, x in antes.items():
                if x is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = x
            if copia is not None:
                with open(bit, "wb") as f:
                    f.write(copia)

    def test_escritorio(self):
        t = self._ventana("escritorio")
        self.assertTrue(t["titulo"].startswith("Centro de herramientas SatcomLa  v3.10"), t["titulo"])
        self.assertIn("Escritorio", t["titulo"])
        self.assertEqual(t["faltan"], "", "con el paquete completo no debe avisar de archivos")
        for k in ("pendientes", "reprocesador_simphony", "micros_carga", "diagnostico", "reemision_cr"):
            self.assertNotIn(k, t["claves"])
            self.assertNotIn(k, t["tarjetas"])
        self.assertIn("reproceso_web", t["claves"])
        self.assertEqual(sorted(k for k in t["tarjetas"] if k.startswith("sis_")), ["sis_opera"])
        self.assertFalse([c for c in t["comandos"] if c.startswith(("Abrir Pendientes", "Abrir Cheques de Micros"))])
        self.assertFalse([c for c in t["comandos"] if "Simphony" in c and "Abrir" in c and "·" in c and "Simphony" in c.split("·")[-1]])

    def test_servidor(self):
        t = self._ventana("servidor")
        self.assertIn("Servidor", t["titulo"])
        self.assertEqual(t["faltan"], "")
        self.assertNotIn("reproceso_web", t["claves"])
        self.assertIn("pendientes", t["claves"])
        self.assertEqual(sorted(k for k in t["tarjetas"] if k.startswith("sis_")),
                         ["sis_micros", "sis_opera", "sis_servidor", "sis_simphony"])
        self.assertFalse([c for c in t["comandos"] if "Reproceso web" in c])


if __name__ == "__main__":
    unittest.main()
