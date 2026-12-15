# -*- coding: utf-8 -*-
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import reprocesar_opciones as RO
import satcom_dashboard as D


def claves(l):
    return [o["clave"] for o in l]


class Opciones(unittest.TestCase):
    def test_campos(self):
        for o in RO.opciones_reprocesar("servidor"):
            self.assertEqual(sorted(o), ["clave", "orden", "pregunta", "titulo"])

    def test_filtra_por_edicion(self):
        self.assertEqual(set(claves(RO.opciones_reprocesar("escritorio"))), {"reproceso_web", "reprocesos"})
        self.assertEqual(set(claves(RO.opciones_reprocesar("servidor"))),
                         {"reprocesos", "reprocesador", "reprocesador_simphony"})

    def test_hosting_pone_el_portal_primero(self):
        self.assertEqual(claves(RO.opciones_reprocesar("escritorio", "hosting"))[0], "reproceso_web")

    def test_inhouse_pone_xml_y_bd_primero(self):
        self.assertEqual(claves(RO.opciones_reprocesar("escritorio", "inhouse"))[0], "reprocesos")
        self.assertEqual(claves(RO.opciones_reprocesar("servidor", "inhouse"))[:2], ["reprocesos", "reprocesador"])

    def test_orden_consecutivo(self):
        self.assertEqual([o["orden"] for o in RO.opciones_reprocesar("servidor")], [1, 2, 3])

    def test_tipo_raro_o_edicion_vacia_no_lanza(self):
        self.assertEqual(len(RO.opciones_reprocesar("", "raro")), 4)
        self.assertEqual(RO.opciones_reprocesar("marciana"), [])  # edicion desconocida: nada, sin error

    def test_reemision_cr_no_es_opcion(self):
        for ed in ("escritorio", "servidor", ""):
            self.assertNotIn("reemision_cr", claves(RO.opciones_reprocesar(ed)))


class Vista(unittest.TestCase):
    def test_opera_agrupa_en_una_tarjeta(self):
        base = D.de_sistema(D.MODULOS, "opera")
        v = RO.de_sistema_vista(base, "servidor")
        c = [m["clave"] for m in v]
        self.assertEqual(c.count("reprocesar"), 1)
        self.assertNotIn("reprocesos", c)
        self.assertNotIn("reprocesador", c)
        self.assertIn("reemision_cr", c)                       # la tarjeta de CR sigue
        self.assertEqual(c[:2], ["pendientes", "brujula"])
        self.assertEqual(len(base), len(D.de_sistema(D.MODULOS, "opera")))   # la original no se toca

    def test_tarjeta_lleva_las_opciones_del_sistema(self):
        v = RO.de_sistema_vista(D.de_sistema(D.MODULOS, "simphony"), "servidor")
        t = next(m for m in v if m["clave"] == "reprocesar")
        self.assertEqual(claves(t["opciones"]), ["reprocesador_simphony"])
        self.assertEqual(t["especial"], "reprocesar")

    def test_sin_opciones_no_hay_tarjeta(self):
        v = RO.de_sistema_vista(D.de_sistema(D.MODULOS, "micros"), "servidor")
        self.assertNotIn("reprocesar", [m["clave"] for m in v])

    def test_los_modulos_siguen_en_modulos(self):
        c = {m["clave"] for m in D.MODULOS}
        self.assertTrue({"reprocesos", "reprocesador", "reproceso_web", "reprocesador_simphony"} <= c)


class Registro(unittest.TestCase):
    def test_va_en_las_dos_ediciones(self):
        import ediciones
        for ed in ("escritorio", "servidor"):
            self.assertIn("reprocesar_opciones.py", ediciones.archivos_de(ed))


class Ventana(unittest.TestCase):
    def test_una_tarjeta_y_los_demas_siguen_en_ctrl_k(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import _base
        bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        with open(bit, "rb") as f:
            copia = f.read() if os.path.isfile(bit) else None
        antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS", "SATCOM_EDICION")}
        os.environ.update(SATCOM_PORTABLE="1", SATCOM_DATOS=_base.temporal())
        os.environ.pop("SATCOM_EDICION", None)
        try:
            _app, v = D.gui(carpeta=os.path.dirname(D.__file__), animar=False, ejecutar=False)
            v.abrir_sistema("opera")
            botones = [b.property("clave") for b in v.sis_botones]
            self.assertEqual(botones.count("reprocesar"), 1)
            self.assertNotIn("reprocesos", botones)
            self.assertIn("reemision_cr", botones)
            cmds = [c for c, _ in v.comandos()]
            self.assertTrue(any("Reenviar XML sueltos" in c for c in cmds), "Ctrl+K")
            lanzados = []
            v.abrir_original = v.abrir
            tarjeta = next(m for m in v._vista_sistema("opera") if m["clave"] == "reprocesar")
            v.dialogo_reprocesar = lambda t: lanzados.append([o["clave"] for o in t["opciones"]])
            v.abrir(tarjeta)
            self.assertEqual(len(lanzados), 1)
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


if __name__ == "__main__":
    unittest.main()
