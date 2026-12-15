# -*- coding: utf-8 -*-
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import satcom_sesion as SS


class TipoCliente(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.r = os.path.join(self.d, "perfil_sesion.json")

    def test_fijar_y_leer(self):
        for v in ("hosting", "inhouse"):
            SS.fijar_tipo_cliente(v, self.r)
            with open(self.r, encoding="utf-8") as f:
                self.assertEqual(SS.tipo_cliente(json.load(f)), v)

    def test_conserva_el_resto_del_perfil(self):
        with open(self.r, "w", encoding="utf-8") as f:
            json.dump({"equipo": "X", "servicios": [1]}, f)
        SS.fijar_tipo_cliente("hosting", self.r)
        with open(self.r, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["equipo"], "X")
        self.assertEqual(d["tipo_cliente"], "hosting")

    def test_valor_invalido(self):
        with self.assertRaises(ValueError):
            SS.fijar_tipo_cliente("nube", self.r)
        self.assertFalse(os.path.exists(self.r))

    def test_vacio_borra_la_eleccion(self):
        SS.fijar_tipo_cliente("hosting", self.r)
        SS.fijar_tipo_cliente("", self.r)
        with open(self.r, encoding="utf-8") as f:
            self.assertEqual(SS.tipo_cliente(json.load(f)), "")

    def test_sin_perfil_o_danado_devuelve_vacio(self):
        self.assertEqual(SS.tipo_cliente({}), "")
        self.assertEqual(SS.tipo_cliente({"tipo_cliente": "raro"}), "")
        viejo = os.environ.get(SS.ENV_DATOS)
        os.environ[SS.ENV_DATOS] = self.d
        try:
            self.assertEqual(SS.tipo_cliente(), "")                 # archivo ausente
            with open(self.r, "w") as f:
                f.write("{roto")
            self.assertEqual(SS.tipo_cliente(), "")                 # archivo danado
            SS.fijar_tipo_cliente("inhouse", self.r)                # y se repara
            self.assertEqual(SS.tipo_cliente(), "inhouse")
        finally:
            if viejo is None:
                os.environ.pop(SS.ENV_DATOS, None)
            else:
                os.environ[SS.ENV_DATOS] = viejo

    def test_guardar_perfil_no_pierde_el_tipo(self):
        viejo = os.environ.get(SS.ENV_DATOS)
        os.environ[SS.ENV_DATOS] = self.d
        try:
            SS.fijar_tipo_cliente("hosting", self.r)
            SS.guardar_perfil({"equipo": "Y"})                      # un descubrimiento nuevo
            self.assertEqual(SS.tipo_cliente(), "hosting")
        finally:
            if viejo is None:
                os.environ.pop(SS.ENV_DATOS, None)
            else:
                os.environ[SS.ENV_DATOS] = viejo

    def test_no_guarda_claves(self):
        SS.fijar_tipo_cliente("hosting", self.r)
        with open(self.r, encoding="utf-8") as f:
            self.assertEqual(list(json.load(f)), ["tipo_cliente"])


if __name__ == "__main__":
    unittest.main()


class Barra(unittest.TestCase):
    def test_selector_en_la_barra(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        import satcom_dashboard as D
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import _base
        bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        with open(bit, "rb") as f:
            copia = f.read() if os.path.isfile(bit) else None
        datos = _base.temporal()
        antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS")}
        os.environ.update(SATCOM_PORTABLE="1", SATCOM_DATOS=datos)
        try:
            _app, v = D.gui(carpeta=os.path.dirname(D.__file__), animar=False, ejecutar=False)
            self.assertIn("sin definir", v.b_tipo.text())
            v._fijar_tipo_cliente("hosting")
            self.assertIn("Hosting", v.b_tipo.text())
            self.assertEqual(SS.tipo_cliente(), "hosting")
            v._fijar_tipo_cliente("inhouse")
            self.assertIn("In-house", v.b_tipo.text())
            v.close()
        finally:
            for k, x in antes.items():
                if x is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = x
            if copia is not None:
                with open(bit, "wb") as f:
                    f.write(copia)
