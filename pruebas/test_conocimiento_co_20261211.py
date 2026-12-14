# -*- coding: utf-8 -*-
"""Base de Conocimientos Colombia (11/12/2026) -> catalogo de mensajes de reglas_pais.json v23.
Cada muestra (texto de error inventado/recortado, sin datos de clientes) debe ser reconocida por su regla
y salir en el Doctor como 'Mensaje del ente fiscal'. Tambien se revisa que no haya patrones rotos o demasiado anchos."""
import json
import os
import re
import tempfile
import unittest

import _base  # noqa: F401
import doctor_tramas as D

AQUI = os.path.dirname(os.path.abspath(__file__))
RUTA = os.path.join(os.path.dirname(AQUI), "reglas_pais.json")
MUESTRAS = json.load(open(os.path.join(AQUI, "muestras_co.json"), encoding="utf-8"))
DATOS = json.load(open(RUTA, encoding="utf-8"))
TRAMA = """<?xml version="1.0" encoding="utf-8"?>
<Requerimiento><Codigo>01</Codigo><NumeroDocumento>0000000001</NumeroDocumento><Pais>Colombia</Pais><Procesar>true</Procesar>
<EstadoComprobante>%s</EstadoComprobante></Requerimiento>"""


class Catalogo(unittest.TestCase):
    def test_version_y_json(self):
        self.assertGreaterEqual(DATOS["version"], 23)
        for m in DATOS["mensajes"]:
            re.compile(m["patron"])
            self.assertTrue(m["causa"] and m["accion"])

    def test_cada_muestra_se_reconoce(self):
        for id_, patron, texto in MUESTRAS:
            reg = [m for m in DATOS["mensajes"] if m["patron"] == patron]
            self.assertEqual(len(reg), 1, id_)
            self.assertTrue(re.search(patron, texto, re.I), id_)

    def test_doctor_carga_y_los_usa(self):
        D.cargar_mensajes(RUTA)
        for id_, patron, texto in MUESTRAS:
            self.assertTrue(any(re.search(p, texto, re.I) and p == patron for p, *_ in D.MENSAJES), id_)

    def test_no_son_demasiado_anchos(self):
        """Los patrones nuevos no deben dispararse con respuestas normales de la DIAN."""
        normales = ["Documento autorizado por la DIAN", "Regla: FAD09, Notificación, Fecha fuera de rango",
                    "Procesado Correctamente", "Rechazo FAJ26 forma de pago", "ZE02 firma", "Autorizado"]
        nuevos = [(i, p) for i, p, _ in MUESTRAS]
        for t in normales:
            for i, p in nuevos:
                if i in ("seq",) and "Error BDD" in t:
                    continue
                self.assertFalse(re.search(p, t, re.I), "%s dispara con %r" % (i, t))

    def test_extremo_a_extremo(self):
        """El Doctor muestra causa y accion cuando el mensaje viene en la trama."""
        D.cargar_mensajes(RUTA)
        _, _, texto = [m for m in MUESTRAS if m[0] == "e0098"][0]
        ruta = os.path.join(tempfile.mkdtemp(), "t.xml")
        open(ruta, "w", encoding="utf-8").write(TRAMA % texto)
        d = D.diagnosticar(ruta)
        h = [h for h in d["hallazgos"] if "Mensaje del ente fiscal" in h["titulo"] and "DE_SATCOM" in h["titulo"]]
        self.assertTrue(h)
        self.assertIn("Menu Item", h[0]["detalle"])
        self.assertIn("Prevención:", h[0]["detalle"])


if __name__ == "__main__":
    unittest.main()
