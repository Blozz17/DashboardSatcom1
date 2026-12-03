# -*- coding: utf-8 -*-
"""flip_rx 1.19: buscar folios por nombre (huésped, pagador, empresa)."""
import io
import os
import json
import contextlib
import unittest

import _base
import flip_rx as F

RX = {"DocumentInfo": {"HotelCode": "H1", "BillNo": "77", "QueueName": "FE"},
      "FolioInfo": {"FolioHeaderInfo": {"FolioNo": "5"},
                    "PayeeInfo": {"FirstName": "", "LastName": "Fundación  MarViva", "CompanyName": "FUNDACION MARVIVA S.A."}},
      "ReservationInfo": {"GuestInfo": {"FirstName": "Ana", "LastName": "Pérez"}}}


def folio(rx=None, tx=""):
    t = {"rx": rx if rx is not None else json.dumps(RX), "tx": tx, "resp": None}
    F.indexar(t)
    return t


class Nombre(unittest.TestCase):
    def test_parcial_sin_tildes_ni_mayusculas(self):
        t = folio()
        for q in ("marviva", "FUNDACION MAR", "ana perez", "Pérez"):
            self.assertEqual(F.buscar([t], nombre=q), [t], q)
        self.assertEqual(F.buscar([t], nombre="otra"), [])
        self.assertEqual(t["nombre"], "FUNDACION MARVIVA")

    def test_no_busca_en_nombres_tecnicos(self):
        self.assertEqual(F.buscar([folio()], nombre="FE"), [])

    def test_cualquiera_cae_a_nombre(self):
        t = folio()
        self.assertEqual(F.buscar([t], cualquiera="77"), [t])
        self.assertEqual(F.buscar([t], cualquiera="marviva"), [t])
        self.assertEqual(F.buscar([t], cualquiera="ma"), [])       # menos de 3 letras no busca por nombre

    def test_rx_roto_y_tx(self):
        self.assertIn("MARVIVA", folio(json.dumps(RX)[:-40])["nombres"])
        self.assertIn("GOMEZ", folio("", "<a><LastName>Gómez</LastName></a>")["nombres"])

    def test_consola_n(self):
        d = _base.temporal()
        log = os.path.join(d, "rx.json")
        with open(log, "w", encoding="utf-8") as f:
            json.dump(RX, f)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cod = F.main([log, "-n", "marviva", "--no-validar", "-o", d])
        self.assertEqual(cod, 0, out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cod = F.main([log, "-n", "nadie", "-o", d])
        self.assertEqual(cod, 1)
        self.assertIn("Nombre=nadie", out.getvalue())


def _bd(con_request_opera=True, falla_like=False):
    """consultar() falso de log_tramas_flip: (consultar, lista de SQL ejecutados)."""
    import gzip, base64, struct
    otro = json.loads(json.dumps(RX))
    otro["DocumentInfo"]["BillNo"] = "1770"
    otro["FolioInfo"]["PayeeInfo"] = {"LastName": "Otro"}
    crudo = json.dumps(RX).encode()
    trama = base64.b64encode(struct.pack("<I", len(crudo)) + gzip.compress(crudo)).decode()
    vistos = []

    def consultar(sql, params=()):
        vistos.append((sql, params))
        if "sys.columns" in sql:
            cols = ["id", "fecha_in", "estado", "numero_comprobante", "id_externo", "detalle_proceso", "trama"]
            return ["name"], [(c,) for c in cols + (["request_opera"] if con_request_opera else [])]
        if falla_like and "LIKE" in sql:
            raise RuntimeError("ntext")
        if con_request_opera:
            return [], [(1, "2026-12-01 10:00:00", 2, "", "X1", "Error", json.dumps(RX), None),
                        (2, "2026-11-30 10:00:00", 1, "FE1", "X2", "", json.dumps(otro), None)]
        return [], [(1, "2026-12-01 10:00:00", None, "", "X1", "", trama)]
    return consultar, vistos


class BaseDeDatos(unittest.TestCase):                    # flip_rx 1.20
    def test_nombre_con_request_opera(self):
        c, sql = _bd()
        txs = F.leer_bd(None, nombre="Fundación", consultar=c)
        self.assertEqual([(t["bill"], t["estado"], t["origen"]) for t in txs], [("77", "ERROR", "bd")])
        self.assertIn("COLLATE Latin1_General_CI_AI LIKE ?", sql[-1][0])
        self.assertIn("WITH (NOLOCK)", sql[-1][0])
        self.assertEqual(sql[-1][1], ("%FUNDACION%",))
        self.assertTrue(all(q[0].lstrip().upper().startswith("SELECT") for q in sql))

    def test_bill_exacto(self):
        c, _ = _bd()
        self.assertEqual([t["bill"] for t in F.leer_bd(None, bill="77", consultar=c)], ["77"])

    def test_solo_trama_comprimida(self):
        c, sql = _bd(con_request_opera=False)
        txs = F.leer_bd(None, nombre="marviva", consultar=c)
        self.assertEqual([t["nombre"] for t in txs], ["FUNDACION MARVIVA"])
        self.assertNotIn("LIKE", sql[-1][0])

    def test_like_falla_reintenta(self):
        c, sql = _bd(falla_like=True)
        self.assertEqual(len(F.leer_bd(None, nombre="marviva", consultar=c)), 1)
        self.assertNotIn("LIKE", sql[-1][0])

    def test_comprobante_en_sql(self):
        c, sql = _bd()
        F.leer_bd(None, comprobante="6642", consultar=c)
        self.assertIn("[numero_comprobante] = ? OR [numero_comprobante] LIKE ?", sql[-1][0])
        self.assertIn("[id_externo] = ?", sql[-1][0])
        self.assertEqual(sql[-1][1], ("6642", "%6642", "6642", "%6642"))

    def test_trama_con_prefijo_de_largo(self):           # como la del cliente: "A1YAAB+LCAAAAAAABAD..."
        import gzip, base64, struct
        crudo = json.dumps(RX).encode()
        tr = base64.b64encode(struct.pack("<I", len(crudo)) + gzip.compress(crudo)).decode()
        self.assertEqual(json.loads(F._rx_de_trama(tr))["DocumentInfo"]["BillNo"], "77")
        self.assertEqual(json.loads(F._rx_de_trama(base64.b64encode(gzip.compress(crudo)).decode()))["DocumentInfo"]["BillNo"], "77")

    def test_config_inexistente(self):
        with self.assertRaises(ValueError):
            F.conexion_bd(os.path.join(_base.temporal(), "no.config"))


if __name__ == "__main__":
    unittest.main()
