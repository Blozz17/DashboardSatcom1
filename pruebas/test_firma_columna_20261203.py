# -*- coding: utf-8 -*-
"""Firma por vencer (03/12/2026): sc_firma_emisor trae fe_fecha_expiracion (Sara) o fe_fecha_vigencia_firma (lab).
Pendientes y el Diagnóstico deben leer cualquiera de las dos, y una firma vieja no tapa la renovada."""
import types
import unittest
from datetime import date
from unittest import mock

import _base  # noqa: F401

import pendientes as PN


def rp_falso(columnas, filas):
    vistos = []

    def consultar(conn, base, sql):
        vistos.append(sql)
        if "sys.columns" in sql:
            return None, [(c,) for c in columnas]
        return None, list(filas)
    return types.SimpleNamespace(consultar=consultar), vistos


class Columna(unittest.TestCase):
    def test_preferidas(self):
        self.assertEqual(PN.columna_vence_firma({"fe_id_emisor", "fe_fecha_expiracion", "fe_fecha_vigencia_firma"}),
                         "fe_fecha_expiracion")
        self.assertEqual(PN.columna_vence_firma({"FE_FECHA_VIGENCIA_FIRMA"}), "fe_fecha_vigencia_firma")
        self.assertEqual(PN.columna_vence_firma({"fe_fecha_vence_p12"}), "fe_fecha_vence_p12")

    def test_no_adivina(self):
        self.assertIsNone(PN.columna_vence_firma({"fe_fecha_creacion", "fe_id_emisor"}))


class LeerFirmas(unittest.TestCase):
    def test_lab_vigencia(self):
        cols = ["fe_id_firma", "fe_estado", "fe_id_emisor", "fe_firma", "fe_clave_firma",
                "fe_fecha_vigencia_firma", "fe_fecha_creacion"]
        rp, vistos = rp_falso(cols, [(7, date(2027, 9, 25))])
        with mock.patch.object(PN, "_rp", return_value=rp):
            f = PN.leer_firmas(None)
        self.assertEqual(f, [{"emisor": "7", "vence": date(2027, 9, 25)}])
        self.assertIn("[fe_fecha_vigencia_firma]", vistos[-1])
        self.assertNotIn("fe_firma,", vistos[-1])               # nunca lee la firma ni su clave
        self.assertNotIn("fe_clave", vistos[-1])
        av = PN.avisos_firma(f, hoy=date(2026, 12, 3))
        self.assertEqual(av[0][0], "OK")

    def test_firma_vieja_no_tapa_la_renovada(self):
        rp, _ = rp_falso(["fe_id_emisor", "fe_fecha_expiracion"],
                         [(1, date(2025, 1, 1)), (1, date(2027, 6, 1)), (2, date(2026, 12, 10)), (3, None)])
        with mock.patch.object(PN, "_rp", return_value=rp):
            f = {x["emisor"]: x["vence"] for x in PN.leer_firmas(None)}
        self.assertEqual(f, {"1": date(2027, 6, 1), "2": date(2026, 12, 10)})
        firmas = [dict(emisor=k, vence=v) for k, v in f.items()]
        niveles = {e: n for n, e, _ in PN.avisos_firma(firmas, hoy=date(2026, 12, 3))}
        self.assertEqual(niveles, {"1": "OK", "2": "POR VENCER"})

    def test_sin_columna(self):
        rp, vistos = rp_falso(["fe_id_emisor", "fe_fecha_creacion"], [])
        with mock.patch.object(PN, "_rp", return_value=rp):
            self.assertEqual(PN.leer_firmas(None), [])
        self.assertEqual(len(vistos), 1)


if __name__ == "__main__":
    unittest.main()
