# -*- coding: utf-8 -*-
"""Diagnóstico de SP (caso HRSJ 26/11/2026: spflip_cr_info_cliente_44 no devolvía el cliente -> Consumidor Final)
y visor JSON con búsqueda. Sin BD: las funciones de base se reemplazan."""
import base64
import gzip
import json
import struct
import unittest
import _base  # noqa: F401
import diagnostico_sp as D
import visor_json as VJ

SP_ANTES = """CREATE proc [dbo].[spflip_cr_info_cliente_44]
@i_id_trx bigint
as
begin
  declare @cliente t_req_cliente
  insert into @cliente(id_sat, NombreComercial)
  select top 1 cliente.id_sat, cliente.lastname from x cliente
  inner join dir on dir.id = cliente.id and dir.[primary]='true'
  select * from @cliente
end"""
SP_SECUENCIAL = "CREATE PROCEDURE dbo.spflip_cr_info_comprobante @i bigint AS BEGIN EXEC spflip_actualizar_foliosecuencialinfo END"
SP_ESCRIBE = "CREATE PROCEDURE dbo.spflip_cr_detalles @i bigint AS BEGIN UPDATE dbo.tabla_real SET a=1; INSERT INTO @t SELECT 1; SELECT 1 a END"

EMISOR_8 = {"fl_id": 4, "fl_id_emisor": 8, "fl_info_cliente": "spflip_cr_info_cliente_44", "fl_info_emisor": None,
            "fl_info_comprobante": "spflip_cr_info_comprobante_recalculado_44", "fl_impuestos_globales":
            "spflip_cr_imp_globales_recalculado_wa", "fl_detalles": "spflip_cr_detalles_recalculado_wa", "fl_estado": 0}
PROCS = ["spflip_cr_info_cliente", "spflip_cr_info_cliente_44", "spflip_cr_detalles", "spflip_cr_imp_globales",
         "spflip_cr_info_comprobante", "spflip_cr_info_comprobante_recalculado_44",
         "spflip_cr_imp_globales_recalculado_wa", "spflip_cr_detalles_recalculado_wa", "spflip_ec_info_cliente"]
CLIENTE_OK = [(["id", "id_sat", "Identidad", "NombreComercial", "RazonSocial", "NumeroIdentificacion"],
               [(1, 97331590, 43446952, "Fernandez Canales Luis", "Canales Luis Fernandez", "L59646437")])]


def api(cliente, textos=None):
    textos = textos or {}
    return {"peso_bases": lambda c: D.evaluar_peso([("sat_catalogo", 4769.38, 4800, 4), ("sat_logging", 9800, 9900, 4)]),
            "buscar_caso": lambda c, v: [{"id": 48408, "id_apiclient": 97331590, "id_emisor": 8,
                                          "numero_comprobante": "0010000104000084652", "fecha_in": "2026-11-26 08:46:30"}],
            "fila_emisor": lambda c, i: dict(EMISOR_8),
            "procedimientos": lambda c: list(PROCS),
            "definicion": lambda c, sp: textos.get(sp, "CREATE PROCEDURE dbo.%s @i bigint AS SELECT 1 a" % sp),
            "ejecutar_seguro": lambda c, sp, i: cliente if "cliente" in sp else [(["a"], [(1,)])]}


class DiagnosticoSP(unittest.TestCase):
    def test_partes_personalizadas_y_por_defecto(self):
        partes = {p: (sp, propio) for p, sp, propio, _ in D.sp_por_parte(EMISOR_8, "CR", PROCS)}
        self.assertEqual(partes["info_cliente"], ("spflip_cr_info_cliente_44", True))
        self.assertEqual(partes["detalles"], ("spflip_cr_detalles_recalculado_wa", True))
        self.assertNotIn("info_emisor", partes)                    # no hay spflip_cr_info_emisor
        partes = {p: sp for p, sp, _, _ in D.sp_por_parte({}, "CR", PROCS)}
        self.assertEqual(partes["info_cliente"], "spflip_cr_info_cliente")
        self.assertEqual(partes["impuestos_globales"], "spflip_cr_imp_globales")

    def test_pais(self):
        self.assertEqual(D.inferir_pais(EMISOR_8), "CR")
        self.assertEqual(D.inferir_pais({}, "002-001-000035763"), "EC")
        self.assertEqual(D.inferir_pais({}, "0010000104000084652"), "CR")
        self.assertIsNone(D.inferir_pais({}, "ABC", PROCS))

    def test_antes_cliente_vacio_consumidor_final(self):
        rep = D.diagnosticar(None, "0010000104000084652", api=api([], {"spflip_cr_info_cliente_44": SP_ANTES}))
        cli = next(p for p in rep["partes"] if p["parte"] == "info_cliente")
        self.assertEqual(cli["nivel"], "ERROR")
        self.assertIn("Consumidor Final", cli["mensaje"])
        self.assertIn("primary", cli["mensaje"])
        self.assertIn("PayeeInfo", cli["mensaje"])
        self.assertEqual(rep["pais"], "CR")
        self.assertEqual(rep["caso"]["id_apiclient"], 97331590)

    def test_despues_cliente_ok(self):
        rep = D.diagnosticar(None, "0010000104000084652", api=api(CLIENTE_OK))
        cli = next(p for p in rep["partes"] if p["parte"] == "info_cliente")
        self.assertEqual(cli["nivel"], "OK")
        self.assertIn("Fernandez Canales Luis", cli["mensaje"])
        self.assertIn("L59646437", cli["mensaje"])

    def test_peso_express(self):
        p = {x["base"]: x for x in D.evaluar_peso([("a", 9800, 9900, 4), ("b", 8300, 8300, 4), ("c", 100, 100, 4),
                                                   ("d", 50000, 50000, 3)])}
        self.assertEqual((p["a"]["nivel"], p["b"]["nivel"], p["c"]["nivel"], p["d"]["nivel"]),
                         ("ERROR", "AVISO", "OK", "OK"))
        self.assertIn("sat_logging", D.informe_texto(D.diagnosticar(None, "x", api=api(CLIENTE_OK))))

    def test_no_ejecuta_si_toca_secuenciales(self):
        llamados = []
        a = api(CLIENTE_OK, {"spflip_cr_info_comprobante_recalculado_44": SP_SECUENCIAL})
        a["ejecutar_seguro"] = lambda c, sp, i: llamados.append(sp) or [(["a"], [(1,)])]
        rep = D.diagnosticar(None, "x", api=a)
        comp = next(p for p in rep["partes"] if p["parte"] == "info_comprobante")
        self.assertFalse(comp["ejecutado"])
        self.assertNotIn("spflip_cr_info_comprobante_recalculado_44", llamados)
        self.assertIn("secuencial", comp["mensaje"])

    def test_riesgo(self):
        bloq, escribe = D.riesgo_sp(SP_ESCRIBE)
        self.assertEqual(bloq, [])
        self.assertEqual(escribe, ["dbo.tabla_real"])
        self.assertTrue(D.riesgo_sp("CREATE PROCEDURE x AS BEGIN TRAN; COMMIT")[0])
        self.assertEqual(D.riesgo_sp("-- COMMIT en comentario\nCREATE PROCEDURE x AS SELECT 1")[0], [])

    def test_detalles_vacios_y_error(self):
        self.assertEqual(D.evaluar("detalles", [(["a"], [])])[0], "ERROR")
        n, m = D.evaluar("detalles", [], RuntimeError("Invalid column name 'x'"))
        self.assertEqual(n, "ERROR")
        self.assertIn("Invalid column", m)

    def test_scripts_arreglo(self):
        s = D.scripts_arreglo("spflip_cr_info_cliente_44", SP_ANTES, 97331590, hoy=__import__("datetime").date(2026, 12, 3))
        self.assertEqual(list(s), ["1_respaldo", "2_version_test", "3_probar", "4_aplicar", "5_revertir"])
        self.assertIn("CREATE OR ALTER PROCEDURE [dbo].[spflip_cr_info_cliente_44_respaldo_20261203]", s["1_respaldo"])
        self.assertIn("CREATE OR ALTER PROCEDURE [dbo].[spflip_cr_info_cliente_44_test]", s["2_version_test"])
        self.assertIn("BEGIN TRAN", s["3_probar"])
        self.assertIn("ROLLBACK", s["3_probar"])
        self.assertIn("97331590", s["3_probar"])
        self.assertIn("ALTER PROCEDURE [dbo].[spflip_cr_info_cliente_44]", s["5_revertir"])
        self.assertNotIn("CREATE proc [dbo].[spflip_cr_info_cliente_44]", s["2_version_test"])
        with self.assertRaises(ValueError):
            D.scripts_arreglo("x; DROP TABLE y", SP_ANTES, 1)

    def test_ejecutar_seguro_siempre_rollback(self):
        hechos = []

        class Cur:
            description = [("a",)]
            n = 0

            def execute(self, sql, p=()):
                hechos.append(sql)

            def fetchall(self):
                return [(1,)]

            def nextset(self):
                Cur.n += 1
                return Cur.n < 2

        class Cn:
            autocommit = True

            def cursor(self):
                return Cur()

            def rollback(self):
                hechos.append("rollback()")

            def close(self):
                hechos.append("close")

        r = D.ejecutar_seguro(None, "spflip_cr_info_cliente_44", 97331590, conectar=lambda c, b: Cn())
        self.assertEqual(len(r), 2)
        self.assertIn("BEGIN TRAN", hechos[0])
        self.assertTrue(any("ROLLBACK" in h for h in hechos[1:]))
        self.assertIn("rollback()", hechos)
        self.assertEqual(hechos[-1], "close")


class VisorJSON(unittest.TestCase):
    def test_desofuscar_trama(self):
        js = json.dumps({"DocumentInfo": {"BillNo": "37325", "FiscalFolioId": "1660570"}})
        z = gzip.compress(js.encode())
        trama = base64.b64encode(struct.pack("<i", len(js)) + z).decode()
        out = VJ.desofuscar(trama)
        self.assertIn('"BillNo": "37325"', out)
        self.assertIn("\n", out)
        self.assertIn('"FiscalFolioId"', VJ.desofuscar(js))
        self.assertEqual(VJ.desofuscar("no es json"), "no es json")

    def test_buscar_sin_tildes_ni_mayusculas(self):
        t = '{"Nombre": "Canales Luis", "Dirección": "LIMA", "nombre2": "x"}'
        self.assertEqual(len(VJ.coincidencias(t, "nombre")), 2)
        self.assertEqual(len(VJ.coincidencias(t, "direccion")), 1)
        self.assertEqual(len(VJ.coincidencias(t, "nombre", mayusculas=True)), 1)
        a, b = VJ.coincidencias(t, "lima")[0]
        self.assertEqual(t[a:b], "LIMA")
        self.assertEqual(VJ.coincidencias(t, ""), [])


if __name__ == "__main__":
    unittest.main()
