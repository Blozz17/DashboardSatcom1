# -*- coding: utf-8 -*-
"""03/12/2026 (Julian): Reprocesador Simphony 3 · Documento guía solo (siguiente paso, choque de país, «Traer de la BD»
con la casilla vacía) y 4 · Secuencial (carga sola, fila del documento, clic llena, aviso de tipo). Sin BD real."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _base  # noqa: F401
import reprocesador_simphony as R


def payload(pais="CR", cheque="11785", codigo="01", est="001", pto="00002", amb="2"):
    campos = "".join('<OraPayloadEntityField field="%s" value="%s"/>' % kv for kv in (
        ("Pais", pais), ("Ambiente", amb), ("DocumentType", codigo), ("Establecimiento", est), ("PuntoEmision", pto),
        ("CurrentDateTime", "2025-07-10T13:59:14")))
    return ('<OraPayloadEntity><Check CheckNum="%s"><Header><FieldList>%s</FieldList></Header></Check></OraPayloadEntity>'
            % (cheque, campos))


REQ_NUMERADO = ('<Requerimiento><InformacionAdicional><Campo><Descripcion>CHECKNUMBER</Descripcion><Valor>5501</Valor>'
                '</Campo></InformacionAdicional><Codigo>01</Codigo><NumeroDocumento>0000000007</NumeroDocumento>'
                '<Establecimiento>001</Establecimiento><Punto>00002</Punto><Pais>CR</Pais><Ambiente>1</Ambiente>'
                '</Requerimiento>')
SECS = [dict(Id=1, Tipo="Factura", RucEmisor="3101", CodigoTipo="04", Establecimiento="001", Punto="00002", Secuencia=9,
             RangoFinSecuencia=None),
        dict(Id=2, Tipo="Factura", RucEmisor="3101", CodigoTipo="01", Establecimiento="001", Punto="00002", Secuencia=7,
             RangoFinSecuencia=None),
        dict(Id=3, Tipo="NC", RucEmisor="3101", CodigoTipo="03", Establecimiento="001", Punto="00001", Secuencia=2,
             RangoFinSecuencia=None)]


class Guia(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("sin PySide6")
        with mock.patch.object(R, "RUTA_APPSETTINGS", os.path.join(tempfile.gettempdir(), "no_existe_appsettings.json")):
            cls.app, cls.v = R.gui()                     # sin config: no se conecta a la BD al abrir
        cls.v.cfg = {"emisor": "", "ambiente_pruebas": False, "ruta": ""}
        cls.v._conn = lambda: object()                    # BD falsa

    def setUp(self):
        self.t = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def _abrir(self, texto, tipo="payload", pais_cfg=57):
        v = self.v
        v.pais_cfg = pais_cfg
        ruta = os.path.join(self.t, "PayloadSec_00002-0000000007-30-11-2026-13_59_14.xml")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(texto)
        v.encontrados = [dict(ruta=ruta, tipo=tipo, cheque="", factura="")]
        v.tb_enc.setRowCount(1)
        v.tb_enc.setCurrentCell(0, 0)
        v.tabs.setCurrentWidget(v.p_carpetas)
        with mock.patch.object(R, "listar_secuenciales", return_value=list(SECS)):
            v.abrir_encontrado()
            self.app.processEvents()

    def test_choque_de_pais_aviso_y_bloqueo(self):
        v = self.v
        self._abrir(payload())
        self.assertIn("Costa Rica", v.l_choque_doc.text())
        self.assertIn("Colombia", v.l_choque_doc.text())
        self.assertIn("Costa Rica", v.l_choque_env.text())
        self.assertIs(v.tabs.currentWidget(), v.p_doc)              # con algo que revisar, se queda en Documento
        v.c_prueba.setChecked(False)
        with self.assertRaises(ValueError) as cm:
            v.enviar()
        self.assertIn("bloqueado", str(cm.exception))
        v.c_prueba.setChecked(True)                                 # el ensayo sí: llega a la confirmación (se dice No)
        with mock.patch.object(v.QMessageBox, "question", return_value=v.QMessageBox.StandardButton.No) as q, \
                mock.patch.object(R, "preparar_envio", return_value=("payload", "xslt", [])), \
                mock.patch.object(R, "enviar") as env:
            v.enviar()
        self.assertTrue(q.called)
        self.assertFalse(env.called)

    def test_traer_bd_casilla_vacia_usa_el_cheque(self):
        v = self.v
        self._abrir(payload())
        v.e_buscar.setText("")
        with mock.patch.object(R, "traer_documentos", return_value=None) as td:
            with self.assertRaises(ValueError):
                v.traer_bd()
        self.assertEqual(td.call_args[0][1], "11785")
        v.t_doc.setPlainText("")
        v.e_buscar.setText("")
        with mock.patch.object(R, "traer_documentos") as td:
            v.traer_bd()                                             # sin documento: aviso suave, sin ERROR
        self.assertFalse(td.called)
        self.assertIn("Escribe el cheque o abre un documento", v.l_paso.text())
        self.assertNotIn("ERROR", v.l_paso.text())

    def test_pasa_a_la_pestana_siguiente(self):
        v = self.v
        self._abrir(payload(), pais_cfg=506)                         # mismo país: sin avisos
        self.assertIs(v.tabs.currentWidget(), v.p_sec)
        self.assertTrue(v.l_paso.text().lstrip("✔⚠✖ ").startswith("Listo: cheque 11785 (Costa Rica). Siguiente: 4 · Secuencial"))
        self._abrir(REQ_NUMERADO, tipo="requerimiento", pais_cfg=506)
        self.assertIs(v.tabs.currentWidget(), v.p_envio)            # requerimiento numerado: Enviar
        self.assertTrue(v.c_mantener.isChecked())


class Secuencial(unittest.TestCase):
    def test_carga_sola_fila_del_documento_clic_y_aviso_tipo(self):
        v = Guia.v if hasattr(Guia, "v") else None
        if v is None:
            self.skipTest("sin ventana")
        v.pais_cfg = 506
        v.t_doc.setPlainText(payload())
        v.e_tipo.setText("04")
        v.tabs.setCurrentWidget(v.p_doc)
        with mock.patch.object(R, "listar_secuenciales", return_value=list(SECS)) as ls:
            v.tabs.setCurrentWidget(v.p_sec)                         # b) al entrar, carga sola
        self.assertTrue(ls.called)
        self.assertEqual(v.tb_sec.rowCount(), 3)
        self.assertEqual(v.tb_sec.currentRow(), 1)                   # la fila 01 / 001 / 00002 del documento
        self.assertEqual((v.e_tipo.text(), v.e_est.text(), v.e_pto.text()), ("01", "001", "00002"))
        self.assertFalse(v.l_tipo_aviso.isVisibleTo(v))
        v._fila_sec_a_form(0)                                        # c) clic en otra fila llena el formulario
        self.assertEqual(v.e_tipo.text(), "04")
        self.assertIn("El documento es tipo 01 y vas a reservar tipo 04", v.l_tipo_aviso.text())   # d)
        self.assertTrue(v.c_ens_sec.isChecked())                     # e) ensayo por defecto


class Funciones(unittest.TestCase):
    def test_puras(self):
        self.assertEqual(R.codigo_pais("CostaRica"), 506)
        self.assertEqual(R.codigo_pais("col"), 57)
        ch = R.choques_documento({"pais": "CR", "ambiente": "2"}, {"ambiente_pruebas": True}, 57)
        self.assertTrue(ch[0]["bloquea"])
        self.assertFalse(ch[-1]["bloquea"])                          # el ambiente solo avisa
        self.assertEqual(R.choques_documento({"pais": "CR"}, None, None), [])
        self.assertEqual(R.fila_de_documento(SECS, {"codigo": "01", "establecimiento": "1", "punto": "2"}), 1)
        self.assertEqual(R.aviso_tipo("01", {"codigo": "1"}), "")


if __name__ == "__main__":
    unittest.main()
