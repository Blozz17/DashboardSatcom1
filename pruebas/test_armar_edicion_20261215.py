# -*- coding: utf-8 -*-
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import armar_edicion as AE

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def pares(args, opcion):
    return [args[i + 1] for i, x in enumerate(args) if x == opcion and i + 1 < len(args)]


def leer(n):
    with open(os.path.join(RAIZ, n), encoding="utf-8", errors="replace") as f:
        return f.read()


class Listas(unittest.TestCase):
    def test_nombres(self):
        self.assertEqual(AE.nombre_exe("escritorio"), "SatcomHerramientas_Escritorio")
        self.assertEqual(AE.nombre_exe("servidor"), "SatcomHerramientas_Servidor")
        with self.assertRaises(ValueError):
            AE.nombre_exe("otra")

    def test_servidor(self):
        a = AE.argumentos_pyinstaller("servidor")
        ocultos = pares(a, "--hidden-import")
        datos = pares(a, "--add-data")
        self.assertIn("pendientes", ocultos)
        self.assertIn("reprocesador_tramas", ocultos)
        self.assertNotIn("reproceso_web", ocultos)
        self.assertNotIn("satcom_app", ocultos)
        self.assertIn("pyodbc", ocultos)
        self.assertIn("pendientes.py;app", datos)
        self.assertIn("ediciones.json;app", datos)
        self.assertNotIn("reproceso_web.py;app", datos)

    def test_escritorio(self):
        a = AE.argumentos_pyinstaller("escritorio")
        ocultos = pares(a, "--hidden-import")
        datos = pares(a, "--add-data")
        self.assertIn("reproceso_web", ocultos)
        self.assertIn("brujula", ocultos)
        self.assertNotIn("micros_carga", ocultos)
        self.assertNotIn("diagnostico_sp.py;app", datos)
        self.assertIn("desofuscador.html;app", datos)
        self.assertIn("fuentes;app/fuentes", datos)

    def test_cada_archivo_existe(self):
        for ed in ("escritorio", "servidor"):
            self.assertEqual(AE.faltan(ed), [], ed)

    def test_linea_con_comillas(self):
        l = AE.linea("servidor")
        self.assertIn('--add-data "pendientes.py;app"', l)
        self.assertIn("--hidden-import pendientes", l)

    def test_separador_de_otro_sistema(self):
        self.assertIn("pendientes.py:app", pares(AE.argumentos_pyinstaller("servidor", ":"), "--add-data"))


class Armado(unittest.TestCase):
    def test_bat_usa_la_edicion_y_conserva_opciones(self):
        b = leer("Construir exe.bat")
        for x in ("/edicion", "armar_edicion.py", "/unico", "/sin-pruebas", "/bootloader", "edicion.txt"):
            self.assertIn(x, b, x)

    def test_notas_de_referencia_al_dia(self):
        import ediciones
        todos = set(ediciones.archivos_de("escritorio")) | set(ediciones.archivos_de("servidor"))
        for n in ("Construir exe.bat", "SatcomHerramientas.spec"):
            t = leer(n)
            for a in todos:
                self.assertIn(a, t, "%s no nombra %s" % (n, a))

    def test_spec_usa_la_edicion(self):
        self.assertIn("armar_edicion", leer("SatcomHerramientas.spec"))


if __name__ == "__main__":
    unittest.main()
