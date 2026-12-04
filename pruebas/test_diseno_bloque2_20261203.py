# -*- coding: utf-8 -*-
"""03/12/2026: bloque 2 de diseño del Centro (v3.13): recientes cortos, bitácora sin rutas y una línea por búsqueda,
Ctrl+K por grupos con «Últimos usados», Centro de control con pendientes / rechazos de hoy / por vencer."""
import os
import unittest
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _base  # noqa: F401
import satcom_dashboard as D

AHORA = datetime(2026, 12, 3, 20, 0)


def _leer(ruta):
    with open(ruta, "rb") as f:
        return f.read()


class Puras(unittest.TestCase):
    def test_reciente_con_numero_y_hora(self):
        self.assertEqual(D.etiqueta_reciente(r"C:\x\Comprobante_262155286419476765.xml", "2026-12-03 14:02", AHORA),
                         "Comprobante …476765 · hoy 14:02")
        self.assertEqual(D.etiqueta_reciente(r"C:\x\pereztamayo.json", "2026-12-02 09:10", AHORA), "pereztamayo · ayer 09:10")
        self.assertEqual(D.etiqueta_reciente(r"C:\x\FE100003.xml", "2026-11-20 08:00", AHORA), "FE 100003 · 20/11 08:00")

    def test_fecha_no_es_folio(self):
        t = D.etiqueta_reciente(r"C:\no\existe\OFIS Adapter 2026-08-28(3).log", None, AHORA)
        self.assertTrue(t.startswith("OFIS Adapter"), t)

    def test_sin_rutas(self):
        self.assertEqual(D.sin_rutas(r"abrir C:\Users\alguien\Music\Dash\flip_rx.log"), "abrir flip_rx.log")
        self.assertEqual(D.sin_rutas(r"lote \\srv\c$\datos\b.xml listo"), "lote b.xml listo")
        self.assertEqual(D.sin_rutas("FE100003 → 1 coincidencia"), "FE100003 → 1 coincidencia")

    def test_grupos_de_la_paleta(self):
        g = D.grupo_paleta
        self.assertEqual(g("Sistema Micros: todas sus herramientas"), "Sistemas")
        self.assertEqual(g("Abrir Pendientes · todos los sistemas"), "Herramientas")
        self.assertEqual(g("Abrir la carpeta de herramientas"), "Acciones")
        self.assertEqual(g("Ir a Bitácora"), "Acciones")


class ConVentana(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("sin PySide6")
        cls.bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        cls.copia = _leer(cls.bit) if os.path.isfile(cls.bit) else None
        cls.antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS")}
        os.environ["SATCOM_PORTABLE"], os.environ["SATCOM_DATOS"] = "1", _base.temporal()
        cls.app, cls.v = D.gui(carpeta=os.path.dirname(D.__file__), animar=False, ejecutar=False)

    @classmethod
    def tearDownClass(cls):
        cls.v.close()
        for k, x in cls.antes.items():
            if x is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = x
        if cls.copia is not None and _leer(cls.bit) != cls.copia:
            open(cls.bit, "wb").write(cls.copia)

    def test_una_linea_por_busqueda(self):
        notas = []
        viejo = D.anotar
        D.anotar = lambda c, a, d: notas.append((a, d))
        try:
            self.v._bit_pend = dict(aguja="FE7", faltan={"buscar", "estado"}, partes={})
            self.v._bit_parte("FE7", "estado", "En la plataforma: autorizado")
            self.assertEqual(notas, [])
            self.v._bit_parte("FE7", "buscar", "FE7 → 1 coincidencia")
            self.assertEqual(notas, [("buscar", "FE7 → 1 coincidencia · Estado: En la plataforma: autorizado")])
            self.v._bit_parte("RX", "estado", "otra cosa")                  # trama pegada: va sola
            self.assertEqual(notas[-1], ("estado", "otra cosa"))
        finally:
            D.anotar = viejo

    def test_kpi_y_sin_modulos_abiertos(self):
        self.assertNotIn("abiertos", self.v.kpi)
        for k in ("pend", "rech_hoy", "venc"):
            self.assertIn(k, self.v.kpi)
        self.v.refrescar_control()
        self.assertFalse(self.v.l_hora_grande.isVisible())

    def test_paleta_grupos_y_usados(self):
        from PySide6.QtCore import Qt
        p = self.v.paleta
        p.abrir()
        textos = [p.lista.item(i).text() for i in range(p.lista.count())]
        self.assertEqual(textos[0], "SISTEMAS")
        self.assertIn("HERRAMIENTAS", textos)
        self.assertIn("ACCIONES", textos)
        self.assertTrue(p._elegible(p.lista.currentRow()))
        fila = textos.index("Ir a Bitácora")
        self.assertEqual(p.lista.item(fila).data(Qt.ItemDataRole.UserRole + 1), "Ctrl+5")
        p.lista.setCurrentRow(fila)
        p.ejecutar()
        p.abrir()
        self.assertEqual([p.lista.item(i).text() for i in range(2)], ["ÚLTIMOS USADOS", "Ir a Bitácora"])
        p.cerrar()


if __name__ == "__main__":
    unittest.main()
