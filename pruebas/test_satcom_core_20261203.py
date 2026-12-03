# -*- coding: utf-8 -*-
"""satcom_core 1.0 (03/12/2026): núcleo común. Ofuscación y mySatcom.config en un solo lugar,
y las herramientas que lo usan dan lo mismo que antes."""
import os
import unittest

import _base

import satcom_core as SC

CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<Configuracion><Keys>
  <myKey><Nombre>Transaccional</Nombre><Valor>Server=SRV\\SQL;Initial Catalog=sat_catalogo;User ID=usr;Password=pw1</Valor><Encriptado>false</Encriptado></myKey>
  <myKey><Nombre>PivotConsulta</Nombre><Valor>Data Source=OTRO;Database=x;Integrated Security=SSPI</Valor><Encriptado>false</Encriptado></myKey>
  <myKey><Nombre>ApiUrl</Nombre><Valor>http://localhost:9010/</Valor><Encriptado>false</Encriptado></myKey>
  <myKey><Nombre>UsuarioAPI</Nombre><Valor>czBhMXQwYzFvMG0xJjBBMUQwTTFJME4x</Valor><Encriptado>false</Encriptado></myKey>
  <myKey><Nombre>ClaveAPI</Nombre><Valor>enclaro</Valor><Encriptado>false</Encriptado></myKey>
  <myKey><Nombre>ClaveAPI</Nombre><Valor>repetida</Valor><Encriptado>false</Encriptado></myKey>
</Keys></Configuracion>"""


def escribir_config():
    ruta = os.path.join(_base.temporal(), "mySatcom.config")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(CONFIG)
    return ruta


class Ofuscacion(unittest.TestCase):
    def test_igual_que_clsstring(self):
        self.assertEqual(SC.ofuscar("satcom&ADMIN"), "czBhMXQwYzFvMG0xJjBBMUQwTTFJME4x")
        self.assertEqual(SC.desofuscar("czBhMXQwYzFvMG0xJjBBMUQwTTFJME4x"), "satcom&ADMIN")

    def test_no_ofusca_dos_veces_y_claro_queda_igual(self):
        o = SC.ofuscar("serviciossat2&SCOL")
        self.assertEqual(SC.ofuscar(o), o)
        self.assertEqual(SC.desofuscar("apiuser"), "apiuser")
        self.assertEqual(SC.ofuscar(""), "")

    def test_relleno_de_ceros_tambien(self):
        import base64
        ceros = base64.b64encode(b"c0l0a0v0e010").decode()       # así viene RabbitPassword en la prueba del Diagnóstico
        self.assertEqual(SC.desofuscar(ceros), "clave1")
        otro = base64.b64encode(b"a2b3").decode()                # relleno que no es 0/1: queda igual
        self.assertEqual(SC.desofuscar(otro), otro)

    def test_version2_ida_y_vuelta(self):
        self.assertEqual(SC.desofuscar2(SC.ofuscar2("usuario&NEMO")), "usuario&NEMO")
        self.assertEqual(SC.desofuscar2("texto normal"), "texto normal")


class Config(unittest.TestCase):
    def test_cadena(self):
        c = SC.parsear_cadena("Server=A\\B;Initial Catalog=c;UID=u;PWD=p;Trusted_Connection=yes")
        self.assertEqual(c, {"servidor": "A\\B", "base": "c", "usuario": "u", "clave": "p", "win_auth": True})

    def test_mysatcom_config(self):
        c = SC.leer_mysatcom_config(escribir_config())
        self.assertEqual(c["key_usada"], "Transaccional")
        self.assertEqual(c["conn"]["servidor"], "SRV\\SQL")
        self.assertEqual(c["conn"]["clave"], "pw1")
        self.assertEqual(c["api"]["url"], "http://localhost:9010/")
        self.assertEqual(c["api"]["usuario"], "satcom&ADMIN")
        self.assertEqual(c["api"]["clave"], "repetida")       # gana la última

    def test_llaves_en_orden_con_repetidas(self):
        ll = SC.leer_llaves(escribir_config())
        self.assertEqual([n for n, _, _ in ll].count("ClaveAPI"), 2)
        self.assertEqual(ll[0][0], "Transaccional")


class LasHerramientasUsanElNucleo(unittest.TestCase):
    def test_diagnostico(self):
        import diagnostico_mysatcom as D
        self.assertEqual(D.desofuscar("czBhMXQwYzFvMG0xJjBBMUQwTTFJME4x"), "satcom&ADMIN")
        self.assertEqual(D.ofuscar(" satcom&ADMIN "), "czBhMXQwYzFvMG0xJjBBMUQwTTFJME4x")
        c = D.cadena("Server=s;User ID=u;Password=secreta")
        self.assertNotIn("clave", c)
        self.assertTrue(c["tiene_clave"])
        self.assertEqual(D.leer_config(escribir_config()), SC.leer_llaves(escribir_config()))

    def test_simphony(self):
        import reprocesador_simphony as R
        self.assertIs(R.desofuscar, SC.desofuscar)
        self.assertIs(R.ofuscar2, SC.ofuscar2)


if __name__ == "__main__":
    unittest.main()
