# -*- coding: utf-8 -*-
import os, shutil, sys, tempfile, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import satcom_dashboard as D
import satcom_app as A
import ediciones as E


def _importar_base():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _base
    return _base


def claves(ed):
    D.cargar_modulos(tempfile.mkdtemp(), ed)
    return {m["clave"] for m in D.cargar_modulos.todos}


class Modulos(unittest.TestCase):
    def test_servidor_sin_reproceso_web(self):
        c = claves("servidor")
        self.assertNotIn("reproceso_web", c)
        self.assertIn("pendientes", c)

    def test_escritorio_sin_pendientes(self):
        c = claves("escritorio")
        self.assertNotIn("pendientes", c)
        self.assertIn("reproceso_web", c)
        self.assertIn("brujula", c)

    def test_sin_edicion_trae_todo(self):          # compatibilidad: quien no pasa edicion no filtra
        c = claves(None)
        self.assertTrue({"pendientes", "reproceso_web"} <= c)

    def test_modulos_json_extra_se_conserva(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "modulos.json"), "w", encoding="utf-8") as f:
            f.write('[{"clave":"mio","script":"mio.py","nombre":"Mio"}]')
        D.cargar_modulos(d, "servidor")
        self.assertIn("mio", {m["clave"] for m in D.cargar_modulos.todos})

    def test_foco1_escritorio_sin_pendientes_no_falla(self):
        mods, _ = D.cargar_modulos(tempfile.mkdtemp(), "escritorio")
        for s in D.SISTEMAS:
            lista = D.de_sistema(D.cargar_modulos.todos, s)
            self.assertNotIn("pendientes", [m["clave"] for m in lista])
        import resumen_hoy as RH
        r = RH.resumen([tempfile.mkdtemp()])            # sin datos: no lanza
        self.assertTrue(r is None or isinstance(r, dict))
        import pulso_centro as PC
        self.assertTrue(PC)


class Propios(unittest.TestCase):
    def test_propios_por_edicion(self):
        s = A.propios("servidor")
        self.assertIn("pendientes.py", s)
        self.assertNotIn("reproceso_web.py", s)
        e = A.propios("escritorio")
        self.assertIn("reproceso_web.py", e)
        self.assertNotIn("pendientes.py", e)

    def test_alias_propios(self):
        self.assertEqual(A.PROPIOS, A.propios())

    def test_ejecutar_fuera_de_la_edicion_se_rechaza(self):
        d = tempfile.mkdtemp()
        for n in ("pendientes.py", "reproceso_web.py"):
            with open(os.path.join(d, n), "w") as f:
                f.write("pass\n")
        viejo_dest, viejo_env = A._destino, os.environ.get("SATCOM_EDICION")
        A._destino = lambda: d
        try:
            os.environ["SATCOM_EDICION"] = "servidor"
            self.assertTrue(A.permitido(os.path.join(d, "pendientes.py")))
            self.assertFalse(A.permitido(os.path.join(d, "reproceso_web.py")))
            os.environ["SATCOM_EDICION"] = "escritorio"
            self.assertTrue(A.permitido(os.path.join(d, "reproceso_web.py")))
            self.assertFalse(A.permitido(os.path.join(d, "pendientes.py")))
        finally:
            A._destino = viejo_dest
            if viejo_env is None:
                os.environ.pop("SATCOM_EDICION", None)
            else:
                os.environ["SATCOM_EDICION"] = viejo_env


class VentanaSinPendientes(unittest.TestCase):
    """Foco 1: el Escritorio no tiene Pendientes y el Inicio, resumen, Ctrl+K y Seguir no fallan."""
    def test_ventana_escritorio(self):
        try:
            from PySide6.QtWidgets import QApplication  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        _base = _importar_base()
        bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        with open(bit, "rb") as f:
            copia = f.read() if os.path.isfile(bit) else None
        antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS", "SATCOM_EDICION")}
        os.environ.update(SATCOM_PORTABLE="1", SATCOM_DATOS=_base.temporal(), SATCOM_EDICION="escritorio")
        try:
            _app, v = D.gui(carpeta=os.path.dirname(D.__file__), animar=False, ejecutar=False)
            self.assertNotIn("pendientes", v.tarjetas)
            self.assertIn("brujula", v.tarjetas)
            v.pintar_hoy(True)
            v.comandos()
            v._pintar_seguir(True)
            for s in D.SISTEMAS:
                v.abrir_sistema(s)
            v.revisar_hoy()                      # avisa, no lanza
            v.close()
        finally:
            for k, x in antes.items():
                if x is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = x
            if copia is not None:
                with open(bit, "rb") as f:
                    igual = f.read() == copia
                if not igual:
                    with open(bit, "wb") as f:
                        f.write(copia)


if __name__ == "__main__":
    unittest.main()


class SinEdicionFijada(unittest.TestCase):
    """En una carpeta de desarrollo (sin SATCOM_EDICION ni edicion.txt) se ve todo, como siempre."""
    def setUp(self):
        self.viejo = os.environ.pop("SATCOM_EDICION", None)

    def tearDown(self):
        if self.viejo is not None:
            os.environ["SATCOM_EDICION"] = self.viejo

    def test_no_filtra(self):
        self.assertEqual(E.edicion_explicita(), "")
        self.assertIsNone(D._edicion_activa())
        self.assertIn("pendientes.py", A.propios())
        self.assertIn("reproceso_web.py", A.propios())

    def test_fijada_por_entorno_filtra(self):
        os.environ["SATCOM_EDICION"] = "servidor"
        self.assertEqual(D._edicion_activa(), "servidor")
        self.assertNotIn("reproceso_web.py", A.propios())
