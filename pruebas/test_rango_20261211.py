# -*- coding: utf-8 -*-
"""Rango de numeros en el Reprocesador de tramas 2.9.4 (11/12/2026). Numeros inventados."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _base  # noqa: F401
import reprocesador_tramas as R


class Rangos(unittest.TestCase):
    def v(self, t):
        return R.separar_valores(t, rangos=True)

    def test_completo_y_corto(self):
        esperado = [str(n) for n in range(244046, 244079)]
        self.assertEqual(self.v("244046..244078"), esperado)
        self.assertEqual(self.v("244046..78"), esperado)
        self.assertEqual(self.v("244046-78"), esperado)
        self.assertEqual(self.v("244046-244078"), esperado)
        self.assertEqual(self.v("244046 hasta 78"), esperado)
        self.assertEqual(self.v("desde 244046 hasta 244078"), esperado)
        self.assertEqual(self.v("del 244046 al 244078"), esperado)
        self.assertEqual(len(esperado), 33)

    def test_prefijo_y_ceros(self):
        self.assertEqual(self.v("002-001-000244046..48"),
                         ["002-001-000244046", "002-001-000244047", "002-001-000244048"])
        self.assertEqual(self.v("0098..0101"), ["0098", "0099", "0100", "0101"])

    def test_mezcla_con_sueltos_y_sin_repetidos(self):
        self.assertEqual(self.v("500, 244046..48 244047 900"), ["500", "244046", "244047", "244048", "900"])

    def test_numeros_con_guiones_no_son_rango(self):
        for t in ("001-001-000000100", "002-001-000244046", "001-002", "46-78", "000145098"):
            self.assertEqual(self.v(t), [t], t)

    def test_errores(self):
        with self.assertRaises(ValueError):
            self.v("244078..244046")
        with self.assertRaises(ValueError):
            self.v("244046..30")            # 244030 < 244046: no se adivina
        with self.assertRaises(ValueError):
            self.v("1..100000")
        self.assertEqual(len(self.v("1..500")), 500)
        with self.assertRaises(ValueError):
            self.v("1..501")

    def test_sin_rangos_todo_igual(self):
        self.assertEqual(R.separar_valores("a,b c;a"), ["a", "b", "c"])
        self.assertEqual(R.separar_valores("244046..48"), ["244046..48"])   # el filtro de logs no cambia

    def test_consulta(self):
        cols = ["id", "numero_comprobante", "trama", "fecha_in", "id_emisor", "estado"]
        f = dict(valores=self.v("244046..48"), campo="numero_comprobante", modo="Automática",
                 desde="", hasta="", emisor="", estado=R.ESTADOS_FILTRO[2])
        sql, params = R.construir_query("log_tramas", cols, "trama", 200, f)
        self.assertEqual(params, ["%244046", "%244047", "%244048"])   # Termina en: solo SELECT, nada se envía
        self.assertTrue(sql.lstrip().startswith("SELECT"))


class Pantalla(unittest.TestCase):
    def test_poner_rango(self):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("sin PySide6")
        app = QApplication.instance() or QApplication([])
        v = R.Ventana()
        v.e_rg_pref.setText("2440"); v.e_rg_desde.setText("46"); v.e_rg_hasta.setText("78")
        v._poner_rango()
        self.assertEqual(v.txt_comp.toPlainText(), "244046..78")
        self.assertIn("33 valor", v.lbl_valores.text())
        filtros, sql, params = v._leer_filtros() if v.columnas else (None, None, None)
        v._limpiar_filtros()
        self.assertEqual(v.e_rg_pref.text(), "")
        v.close()


if __name__ == "__main__":
    unittest.main()
