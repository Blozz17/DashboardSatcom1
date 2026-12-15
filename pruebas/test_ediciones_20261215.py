# -*- coding: utf-8 -*-
import ast, glob, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ediciones as E
import satcom_dashboard as SD

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCALES = {os.path.splitext(os.path.basename(f))[0] for f in glob.glob(os.path.join(RAIZ, "*.py"))
           if not os.path.basename(f).startswith("test_")}


def imports_duros(ruta):
    """Modulos locales importados SIN proteccion (fuera de un try). Los de try/except se toleran."""
    with open(ruta, encoding="utf-8") as f:
        arbol = ast.parse(f.read())
    duros = set()

    def visita(n, guardado):
        if isinstance(n, ast.Import):
            nombres = [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            nombres = [n.module] if n.module else []
        elif isinstance(n, ast.Try):
            for b in n.body:
                visita(b, True)
            for h in n.handlers:
                for b in h.body:
                    visita(b, guardado)
            for b in n.orelse + n.finalbody:
                visita(b, guardado)
            return
        else:
            for h in ast.iter_child_nodes(n):
                visita(h, guardado)
            return
        for x in nombres:
            m = x.split(".")[0]
            if m in LOCALES and not guardado:
                duros.add(m)

    for n in arbol.body:
        visita(n, False)
    duros.discard(os.path.splitext(os.path.basename(ruta))[0])
    return duros


class Manifiesto(unittest.TestCase):
    def setUp(self):
        self.m = E.cargar_manifiesto()

    def test_forma(self):
        self.assertEqual(self.m["version"], 1)
        self.assertTrue(self.m["comunes"])
        for k, h in self.m["herramientas"].items():
            self.assertIn(h["edicion"], ("ambas", "escritorio", "servidor"), k)
            self.assertTrue(h["archivos"], k)

    def test_toda_clave_de_modulos_esta(self):
        faltan = [m["clave"] for m in SD.MODULOS if m["clave"] not in self.m["herramientas"]]
        self.assertEqual(faltan, [])

    def test_todo_archivo_existe(self):
        todos = set(self.m["comunes"]) | {a for h in self.m["herramientas"].values() for a in h["archivos"]}
        for ap in self.m["apoyo"].values():
            todos |= set(ap)
        for a in todos:
            self.assertTrue(os.path.exists(os.path.join(RAIZ, a)), a)

    def test_la_edicion_trae_lo_que_dice_el_plan(self):
        amb = {"rx", "tramas", "auditoria", "buckets", "reprocesos", "doctor", "brujula", "desofuscador"}
        esc, srv = set(E.claves_de("escritorio")), set(E.claves_de("servidor"))
        self.assertTrue(amb <= esc and amb <= srv)
        self.assertIn("reproceso_web", esc)
        self.assertNotIn("reproceso_web", srv)
        for k in ("pendientes", "reprocesador", "reemision_cr", "simphony", "reprocesador_simphony", "diagnostico",
                  "pulso", "conciliador", "rescate", "diagnostico_sp", "micros_carga", "reenvio_simphony"):
            self.assertIn(k, srv, k)
            self.assertNotIn(k, esc, k)

    def test_archivos_sin_repetir_y_estables(self):
        for ed in ("escritorio", "servidor"):
            a = E.archivos_de(ed)
            self.assertEqual(len(a), len(set(a)))
            self.assertEqual(a, E.archivos_de(ed))
            for c in self.m["comunes"]:
                self.assertIn(c, a)
        self.assertIn("reproceso_web.py", E.archivos_de("escritorio"))
        self.assertNotIn("reproceso_web.py", E.archivos_de("servidor"))
        self.assertIn("pendientes.py", E.archivos_de("servidor"))

    def test_servidor_o_comunes_no_importan_solo_escritorio(self):
        solo_esc = {a[:-3] for a in E.archivos_de("escritorio") if a.endswith(".py")} - \
                   {a[:-3] for a in E.archivos_de("servidor") if a.endswith(".py")}
        self.assertIn("reproceso_web", solo_esc)
        for a in E.archivos_de("servidor"):
            if a.endswith(".py"):
                malos = imports_duros(os.path.join(RAIZ, a)) & solo_esc
                self.assertEqual(malos, set(), a)

    def test_cada_edicion_trae_todo_lo_que_importa(self):
        for ed in ("escritorio", "servidor"):
            tiene = {a[:-3] for a in E.archivos_de(ed) if a.endswith(".py")}
            for a in E.archivos_de(ed):
                if a.endswith(".py"):
                    faltan = imports_duros(os.path.join(RAIZ, a)) - tiene
                    self.assertEqual(faltan, set(), "%s (%s)" % (a, ed))

    def test_propios_no_incluyen_el_apoyo(self):
        self.assertIn("pendientes.py", E.propios_de("servidor"))
        self.assertNotIn("reproceso_web.py", E.propios_de("servidor"))
        self.assertNotIn("pendientes.py", E.propios_de("escritorio"))
        self.assertIn("reproceso_web.py", E.propios_de("escritorio"))

    def test_manifiesto_danado_o_ausente_no_lanza(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "x.json")
        self.assertEqual(E.cargar_manifiesto(p)["herramientas"], {})
        with open(p, "w") as f:
            f.write("{no es json")
        self.assertEqual(E.cargar_manifiesto(p)["herramientas"], {})


class EdicionActual(unittest.TestCase):
    def setUp(self):
        self.viejo = os.environ.pop("SATCOM_EDICION", None)

    def tearDown(self):
        os.environ.pop("SATCOM_EDICION", None)
        if self.viejo is not None:
            os.environ["SATCOM_EDICION"] = self.viejo

    def test_por_defecto_escritorio(self):
        self.assertEqual(E.edicion_actual(), "escritorio")

    def test_variable_de_entorno(self):
        os.environ["SATCOM_EDICION"] = "Servidor"
        self.assertEqual(E.edicion_actual(), "servidor")
        os.environ["SATCOM_EDICION"] = "otra"
        self.assertEqual(E.edicion_actual(), "escritorio")


if __name__ == "__main__":
    unittest.main()
