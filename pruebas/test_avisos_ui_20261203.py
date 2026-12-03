# -*- coding: utf-8 -*-
"""03/12/2026 (Julian): «Las alertas y advertencias siempre deslumbrantes». avisos_ui: 3 niveles con fondo sólido,
negrita e icono; el Reprocesador Simphony pone el choque de país como BLOQUEA; Pendientes y la brújula usan las franjas.
Sin BD real."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _base  # noqa: F401
import avisos_ui as AV


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class Niveles(unittest.TestCase):
    def test_tonos(self):
        self.assertEqual(AV.nivel_de("bad"), AV.BLOQUEA)
        self.assertEqual(AV.nivel_de("warn"), AV.ATENCION)
        self.assertEqual(AV.nivel_de("ok"), AV.LISTO)
        self.assertEqual(AV.nivel_de(AV.BLOQUEA), AV.BLOQUEA)
        self.assertIsNone(AV.nivel_de("muted"))
        self.assertEqual(AV.con_icono("✖  ya", AV.BLOQUEA), "✖  ya")      # no repite el icono

    def test_cada_nivel_su_estilo(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        from PySide6.QtWidgets import QLabel
        _app()
        for nivel, fondo, icono in ((AV.BLOQUEA, "#C62828", "✖"), (AV.ATENCION, "#FFB300", "⚠"), (AV.LISTO, "#2E7D32", "✔")):
            et = QLabel()
            AV.aplicar(et, "Algo que decir", nivel)
            self.assertTrue(et.text().startswith(icono), et.text())
            hoja = et.styleSheet()
            self.assertIn("background: %s" % fondo, hoja)
            self.assertIn("font-weight: 800", hoja)
            self.assertIn("border-left: 8px", hoja)
            self.assertFalse(et.isHidden())
            self.assertEqual(et._avisos_ui[0], nivel)
            AV.aplicar(et, "", nivel)                                    # sin texto: se esconde
            self.assertTrue(et.isHidden())

    def test_celda(self):
        try:
            from PySide6.QtWidgets import QTableWidgetItem
        except ImportError:
            self.skipTest("sin PySide6")
        _app()
        it = AV.celda(QTableWidgetItem("No reenviar: el ente ya lo tiene"), "bad")
        self.assertTrue(it.text().startswith("✖"))
        self.assertEqual(it.background().color().name().upper(), "#C62828")
        self.assertTrue(it.font().bold())


class ReprocesadorPais(unittest.TestCase):
    def test_choque_de_pais_es_bloquea(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        import reprocesador_simphony as R
        t = tempfile.mkdtemp()
        try:
            with mock.patch.object(R, "RUTA_APPSETTINGS", os.path.join(t, "no_existe_appsettings.json")):
                app, v = R.gui()
            v.cfg = {"emisor": "", "ambiente_pruebas": False, "ruta": ""}
            v._conn = lambda: object()
            v.pais_cfg = 57                                              # config de Colombia
            ruta = os.path.join(t, "PayloadSec_00002-0000000007-30-11-2026-13_59_14.xml")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write('<OraPayloadEntity><Check CheckNum="11785"><Header><FieldList>'
                        '<OraPayloadEntityField field="Pais" value="CR"/>'
                        '<OraPayloadEntityField field="DocumentType" value="01"/></FieldList></Header></Check>'
                        '</OraPayloadEntity>')
            v.encontrados = [dict(ruta=ruta, tipo="payload", cheque="", factura="")]
            v.tb_enc.setRowCount(1)
            v.tb_enc.setCurrentCell(0, 0)
            with mock.patch.object(R, "listar_secuenciales", return_value=[]):
                v.abrir_encontrado()
                app.processEvents()
            self.assertEqual(v.l_choque_doc._avisos_ui[0], AV.BLOQUEA)
            self.assertIn("#C62828", v.l_choque_doc.styleSheet())
            self.assertTrue(v.l_choque_doc.text().startswith("✖"))
            self.assertIn("Costa Rica", v.l_choque_doc.text())
            v.c_prueba.setChecked(False)
            with self.assertRaises(ValueError):
                v.enviar()
            self.assertEqual(v.l_choque_env._avisos_ui[0], AV.BLOQUEA)
            self.assertIn("Envío real bloqueado", v.l_choque_env.text())
            v.close()
        finally:
            shutil.rmtree(t, ignore_errors=True)


class Brujula(unittest.TestCase):
    def test_semaforo_rojo_es_franja_bloquea(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        import brujula as B
        from PySide6.QtWidgets import QLabel
        app, v = B.gui(ejecutar=False)
        niveles = {}
        for color in (B.ROJO, B.AMARILLO, B.VERDE):
            f = v.tarjeta(dict(B.analizar(B.EJEMPLO)[0], color=color, frase=B.FRASE[color]))
            sem = [l for l in f.findChildren(QLabel) if getattr(l, "_avisos_ui", None)]
            self.assertEqual(len(sem), 1)
            niveles[color] = sem[0]._avisos_ui[0]
            if color == B.ROJO:
                self.assertIn("#C62828", sem[0].styleSheet())
                self.assertTrue(sem[0].text().startswith("✖"))
                self.assertIn("NO REENVIAR", sem[0].text())
        self.assertEqual(niveles, {B.ROJO: AV.BLOQUEA, B.AMARILLO: AV.ATENCION, B.VERDE: AV.LISTO})
        v.close()


class PendientesVentana(unittest.TestCase):
    def test_no_reenviar_y_revisar_resaltados(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        import pendientes as PN
        with open(PN.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertIn('AV.celda(it, "bad" if g["accion"] == A_NO else "warn")', src)
        self.assertIsNotNone(PN.AV)


if __name__ == "__main__":
    unittest.main()
