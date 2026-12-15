# -*- coding: utf-8 -*-
import os, re, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import consulta_tramas as C

REF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "datos", "consulta_tramas_referencia.sql")
PIEZAS = ["USE sat_logging;", ";WITH k(", "LEFT JOIN dbo.log_tramas_flip l WITH (NOLOCK)", "OUTER APPLY (",
          "CAST(N'' AS xml).value('xs:base64Binary(sql:column(\"l.trama\"))','varbinary(max)')",
          "DECOMPRESS(SUBSTRING(b.bin, 5, 2147483647))", "[processing-instruction(json)] FOR XML PATH(''), TYPE",
          "LTRIM(l.trama) LIKE '{%'", "LTRIM(l.trama) NOT LIKE '{%'"]


class LeerLista(unittest.TestCase):
    def test_basura(self):
        self.assertEqual(C.leer_lista(" jwh174025;\nJWH174030, 'JWH174030'\t"), ["JWH174025", "JWH174030"])

    def test_comillas_dobles_vacios_y_orden(self):
        self.assertEqual(C.leer_lista('"b2",,\r\n a1 ;; B2'), ["B2", "A1"])

    def test_caracteres_raros_se_quitan(self):
        self.assertEqual(C.leer_lista("AB'; DROP TABLE x--"), ["AB", "DROP", "TABLE", "X--"])
        self.assertEqual(C.leer_lista(""), [])
        self.assertEqual(C.leer_lista(None), [])


class Nucleo(unittest.TestCase):
    def test_prefijo_y_ceros(self):
        self.assertEqual(C.nucleo("JWH000174025"), "174025")
        self.assertEqual(C.nucleo("174025"), "174025")
        self.assertEqual(C.nucleo("jwh0007"), "7")
        self.assertEqual(C.nucleo("0000"), "0")


class Consulta(unittest.TestCase):
    def test_piezas_de_referencia(self):
        with open(REF, encoding="utf-8") as f:
            ref = f.read()
        sql = C.armar_consulta(["JWH1", "JWH2", "JWH3"])
        for p in PIEZAS:
            self.assertIn(p, ref, p)
            self.assertIn(p, sql, p)
        self.assertIn("ORDER BY", sql)
        self.assertIn("fecha_in", sql)

    def test_trozos(self):
        nums = ["JWH%d" % i for i in range(100000, 102500)]
        sql = C.armar_consulta(nums, trozo=1000)
        self.assertEqual(sql.count("FROM (VALUES"), 3)
        self.assertEqual(sql.count("UNION ALL"), 2)

    def test_modo_exacto_sin_like(self):
        sql = C.armar_consulta(["JWH174025"], modo="exacto")
        self.assertNotIn("numero_comprobante LIKE", sql)
        self.assertIn("l.numero_comprobante = k.n", sql)
        self.assertIn("'JWH174025'", sql)

    def test_modo_flexible_usa_nucleo(self):
        sql = C.armar_consulta(["JWH000174025"])
        self.assertIn("l.numero_comprobante LIKE '%' + k.n", sql)
        self.assertIn("('174025','JWH000174025',0,1)", sql)

    def test_inyeccion(self):
        sql = C.armar_consulta(["A'B;C--", "x');DROP TABLE t;--"])
        self.assertNotIn("'B", sql.replace("'AB", ""))
        self.assertNotIn(";DROP", sql)
        self.assertNotIn("DROP TABLE t;", sql)
        self.assertNotIn("INSERT", sql.upper())
        self.assertNotIn("UPDATE ", sql.upper())
        self.assertNotIn("DELETE", sql.upper())

    def test_base_invalida(self):
        with self.assertRaises(ValueError):
            C.armar_consulta(["1"], base="x; DROP DATABASE y")
        with self.assertRaises(ValueError):
            C.armar_consulta([])

    def test_foco3_numero_corto_avisa(self):
        sql = C.armar_consulta(["JWH42", "JWH174025"])
        self.assertIn("('42','JWH42',1,1)", sql)
        self.assertIn("('174025','JWH174025',0,2)", sql)
        self.assertIn("AVISO", sql)
        self.assertIn("filas_encontradas", sql)

    def test_ultimo_intento(self):
        a = C.armar_consulta(["JWH174025"], ultimo_intento=True)
        b = C.armar_consulta(["JWH174025"])
        self.assertIn("WHERE rn = 1", a)
        self.assertNotIn("WHERE rn = 1", b)
        self.assertIn("ROW_NUMBER() OVER (PARTITION BY k.pedido ORDER BY l.fecha_in DESC)", a)

    def test_solo_lectura(self):
        sql = C.armar_consulta(["JWH174025"]).upper()
        for mal in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "EXEC", "TRUNCATE", "ALTER "):
            self.assertNotIn(mal, sql)


if __name__ == "__main__":
    unittest.main()
