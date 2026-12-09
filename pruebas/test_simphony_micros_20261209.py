# -*- coding: utf-8 -*-
"""09/12/2026: revisor_simphony (secuencial cruzado), micros_carga (codificacion) y reprocesador_simphony (no_reenviar)."""
import os
import unittest
import _base  # noqa: F401


class Cruce(unittest.TestCase):
    def test_cheque_repetido(self):
        import revisor_simphony as R
        fs = [dict(cheque="1500", fecha="2026-12-01 10:00", guid="a", rvc="1"),
              dict(cheque="01500", fecha="2026-12-01 11:00", guid="b", rvc="2"),
              dict(cheque="1501", fecha="2026-12-01 11:00", guid="c", rvc="2")]
        out = R.cruces(fs)
        self.assertEqual(len(out), 2)
        self.assertIn("1500", out[0][1])

    def test_mismo_guid_no_cruza(self):
        import revisor_simphony as R
        fs = [dict(cheque="7", fecha="2026-12-01", guid="a", rvc="1"), dict(cheque="7", fecha="2026-12-01", guid="a", rvc="1")]
        self.assertEqual(R.cruces(fs), [])

    def test_otro_dia_no_cruza(self):
        import revisor_simphony as R
        fs = [dict(cheque="7", fecha="2026-12-01", guid="a"), dict(cheque="7", fecha="2026-12-02", guid="b")]
        self.assertEqual(R.cruces(fs), [])

    def test_version(self):
        import revisor_simphony as R
        self.assertEqual(R.VERSION, "1.3")


class Codificacion(unittest.TestCase):
    def _arch(self, datos):
        ruta = os.path.join(_base.temporal(), "m.csv")
        open(ruta, "wb").write(datos)
        return ruta

    def test_utf8_sin_aviso(self):
        import micros_carga as M
        self.assertIn("Año", M.leer_texto(self._arch("Año;1".encode("utf-8"))))
        self.assertEqual(M.AVISO_TEXTO, "")

    def test_ansi_avisa(self):
        import micros_carga as M
        t = M.leer_texto(self._arch("Año;Habitación".encode("cp1252")))
        self.assertIn("Habitación", t)
        self.assertIn("cp1252", M.AVISO_TEXTO)

    def test_doble_codificacion(self):
        import micros_carga as M
        M.leer_texto(self._arch("Año".encode("utf-8").decode("cp1252").encode("utf-8")))
        self.assertIn("doble codificación", M.AVISO_TEXTO)

    def test_utf16(self):
        import micros_carga as M
        self.assertIn("Año", M.leer_texto(self._arch("Año;1".encode("utf-16"))))
        self.assertIn("UTF-16", M.AVISO_TEXTO)


class SimphonyNoReenviar(unittest.TestCase):
    def test_no_reenviar_del_catalogo(self):
        try:
            import reprocesador_simphony as R
        except ImportError:
            self.skipTest("reprocesador_simphony no esta en esta carpeta")
        f = {"estado": "1", "mensaje": "el documento electrónico que se deseaba hacer NC no existía en el ente fiscal",
             "trama": "", "numero": "", "estado_comprobante": ""}
        self.assertEqual(R.decidir(f, "cr")["camino"], "NADA")


if __name__ == "__main__":
    unittest.main()
