# -*- coding: utf-8 -*-
"""07/12/2026 (Julian, caso HRI Ecuador): «Buscar en EnvioTrama» (envio_trama.py 1.0).
Config del servicio sin claves, carpetas Entrada/Procesados, logs logRoot (también rotados), búsqueda por factura,
folio, huésped e IdComprobante. Las tramas y el log imitan los del HRI (mismos números, folios e IdComprobante);
los nombres de los huéspedes son inventados."""
import io
import os
import time
import unittest
from datetime import datetime, timedelta

import _base  # noqa: F401
import envio_trama as E

SECRETOS = ("CLAVE_API_SECRETA", "USUARIO_API_SECRETO", "CLAVE_PROXY_SECRETA", "CADENA_LOGS_SECRETA")

CONFIG = """\ufeff<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <appSettings>
    <add key="patronBusqueda" value="*.xml|*.txt|*.json" />
    <add key="canalEnvio" value="ApiClient" />
    <add key="procesaOnline" value="false" />
    <add key="pathRecibidos" value="{entrada}" />
    <add key="pais" value="Ecuador" />
    <add key="establecimiento" value="001" />
    <add key="punto" value="011" />
    <add key="habilitaProxy" value="false" />
    <add key="userProxy" value="USUARIO_PROXY" />
    <add key="passwordProxy" value="CLAVE_PROXY_SECRETA" />
    <add key="apiClientUrl" value="http://webapi.ejemplo/client/" />
    <add key="userApi" value="USUARIO_API_SECRETO" />
    <add key="passwordApi" value="CLAVE_API_SECRETA" />
    <add key="timerProceso" value="5" />
    <add key="timerConsulta" value="180" />
    <add key="cliente" value="HRI" />
    <add key="ConLogs" value="CADENA_LOGS_SECRETA" />
  </appSettings>
</configuration>
"""


def trama(numero, folio, huesped, id_externo, emitida="07/12/2026 12:46:10"):
    return """<?xml version="1.0" encoding="utf-8"?>
<Requerimiento xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" id="1">
  <InformacionAdicional>
    <Campo id="1">
      <Descripcion>CAJERO</Descripcion>
      <Valor>600663966117406</Valor>
    </Campo>
    <Campo id="1">
      <Descripcion>FOLIO</Descripcion>
      <Valor>%s</Valor>
    </Campo>
    <Campo id="1">
      <Descripcion>HUESPED</Descripcion>
      <Valor>%s</Valor>
    </Campo>
    <Campo id="1">
      <Descripcion>ROOM</Descripcion>
    </Campo>
  </InformacionAdicional>
  <Descripcion>Factura</Descripcion>
  <NumeroDocumento>%s</NumeroDocumento>
  <FechaEmision>%s</FechaEmision>
  <ResumenComprobante>
    <TotalComprobante>124.44</TotalComprobante>
  </ResumenComprobante>
  <Pais>Ecuador</Pais>
  <IdExterno>%s</IdExterno>
  <RazonSocialEmisor>País=Ecuador;Nemonico=HRI;HOTEL DE PRUEBA S.A.</RazonSocialEmisor>
  <Establecimiento>001</Establecimiento>
  <Punto>011</Punto>
  <Cliente id="39554317">
    <RazonSocial>%s  </RazonSocial>
    <NumeroIdentificacion>XX0000001</NumeroIdentificacion>
  </Cliente>
</Requerimiento>
""" % (folio, huesped, numero, emitida, id_externo, huesped)


FACTURAS = [  # numero, folio, huesped, archivo, IdComprobante, hilo del RX
    ("54577", "14228", "José Pérez Núñez", "FLIP-HRI-62345969+07DIC26-[105225323].xml", "263019340523097927", "20"),
    ("54578", "14229", "Ana María López", "FLIP-HRI-67346631+07DIC26-[115225520].xml", "263019340523100328", "19"),
    ("54579", "14230", "Carlos Ruiz", "FLIP-HRI-84547165+07DIC26-[125225539].xml", "263019340523102129", "20"),
]


def log_hri(procesados="C:\\MySatcom\\FTP\\Procesados", estados=None):
    estados = estados or {}
    L = ["2026-12-07 14:25:52,874 [1] INFO  general [(null)] - Carga de Información del Config",
         "2026-12-07 14:25:53,142 [5] INFO  general [(null)] - PARAMETROS CONFIGURADOS => {",
         '  "userApi": "USUARIO_API_SECRETO",',
         '  "passwordApi": "CLAVE_API_SECRETA",',
         '  "passwordProxy": "CLAVE_PROXY_SECRETA",',
         "}",
         "2026-12-07 14:30:53,204 [9] INFO  general [(null)] - Procesando archivos patron *.xml, cantidad 3. "
         "Path: C:\\MySatcom\\FTP\\Entrada\\"]
    for i, (num, folio, hues, arch, idc, hilo) in enumerate(FACTURAS):
        h = "9" if i == 0 else "20" if i == 1 else "19"
        L.append("2026-12-07 14:30:5%d,244 [%s] INFO  general [(null)] - XmlComprobante: %s" % (
            3 + i, h, trama(num, folio, hues, arch.split("-")[2].split("+")[0]).rstrip("\n")))
        L.append("2026-12-07 14:30:5%d,245 [%s] INFO  general [(null)] - Secuencia Documento XML: %s" % (3 + i, h, num))
        L.append("2026-12-07 14:30:5%d,246 [%s] DEBUG general [(null)] - TX PROCESAR: %s" % (
            3 + i, h, arch.replace(".xml", "..xml")))
        est = estados.get(num, "RecibidoMySatcom - ")
        if est is None:                                   # sin respuesta
            continue
        L.append("2026-12-07 14:30:5%d,176 [%s] INFO  general [(null)] - RX PROCESAR: %s; ESTADO: %s; IdComprobante %s" % (
            5 + i, hilo, arch.replace(".xml", "..xml"), est, idc))
        L.append("2026-12-07 14:30:5%d,177 [%s] INFO  general [(null)] - MoverArchivoProcesados: C:\\MySatcom\\FTP\\Entrada\\%s. "
                 "Hacia:%s. IdComprobante:%s" % (5 + i, hilo, arch, procesados, idc))
    L.append("2026-12-07 14:30:55,601 [20] INFO  general [(null)] - fin ejecución de Procesos")
    return "\r\n".join(L) + "\r\n"


def escribir(ruta, texto, enc="utf-8"):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with io.open(ruta, "w", encoding=enc, newline="") as f:
        f.write(texto)


class Servicio(object):
    """Carpeta de prueba con la forma del servidor del hotel: EnvioTrama\\(config, logs) y FTP\\(Entrada, Procesados)."""

    def armar(self, en_procesados=True, log=None, enc_xml="cp1252"):
        self.raiz = _base.temporal()
        self.serv = os.path.join(self.raiz, "EnvioTrama")
        self.entrada = os.path.join(self.raiz, "FTP", "Entrada")
        self.proc = os.path.join(self.raiz, "FTP", "Procesados")
        os.makedirs(self.entrada)
        os.makedirs(self.proc)
        escribir(os.path.join(self.serv, "Satcom.EnvioTrama.WinService.exe.config"),
                 CONFIG.format(entrada=self.entrada + os.sep))
        escribir(os.path.join(self.serv, "logs", "logRoot.txt"), log if log is not None else log_hri(self.proc), "cp1252")
        if en_procesados:
            for num, folio, hues, arch, _idc, _h in FACTURAS:   # como en HRI: dice utf-8 pero viene en latin-1
                escribir(os.path.join(self.proc, arch), trama(num, folio, hues, arch.split("-")[2].split("+")[0]), enc_xml)
        return E.fuentes(self.serv)


class Config(unittest.TestCase, Servicio):
    def test_solo_llaves_permitidas(self):
        f = self.armar()
        cfg = f["cfg"]
        self.assertEqual((cfg["pais"], cfg["establecimiento"], cfg["punto"], cfg["timerProceso"]), ("Ecuador", "001", "011", "5"))
        self.assertTrue(cfg["pathRecibidos"].startswith(self.entrada))
        for k in ("userApi", "passwordApi", "passwordProxy", "userProxy", "ConLogs", "apiClientUrl"):
            self.assertNotIn(k, cfg)
        self.assertFalse(any(s in repr(f) for s in SECRETOS))

    def test_carpetas_y_logs(self):
        f = self.armar()
        self.assertEqual([n for n, _r in f["carpetas"]], ["Entrada", "Procesados"])
        self.assertEqual([os.path.basename(r) for r in f["logs"]], ["logRoot.txt"])
        self.assertEqual(f["avisos"], [])

    def test_config_por_nombre(self):
        self.assertTrue(E.es_config("Satcom.EnvioTrama.WinService.exe.config"))
        self.assertTrue(E.es_config(r"C:\MySatcom\EnvioTramas\Satcom.EnvioTramas.WinService.exe.config"))
        self.assertFalse(E.es_config("mysatcom.sender.service.exe.config"))

    def test_sin_servicio_avisa(self):
        d = _base.temporal()
        f = E.fuentes(d)
        self.assertTrue(any("config de EnvioTrama" in a for a in f["avisos"]))
        self.assertTrue(any("logs" in a for a in f["avisos"]))


class Log(unittest.TestCase):
    def test_lee_envios_del_hri(self):
        p = E.parsear_log(log_hri(), "logRoot.txt")
        self.assertEqual(len(p["envios"]), 3)
        e = p["envios"][E.clave_archivo(FACTURAS[0][3])][0]
        self.assertEqual((e["estado"], e["id_comprobante"], e["datos"]["numero"], e["datos"]["folio"]),
                         ("RecibidoMySatcom", "263019340523097927", "54577", "14228"))
        self.assertEqual(e["enviado"], datetime(2026, 12, 7, 14, 30, 53))
        self.assertEqual(e["destino"], "C:\\MySatcom\\FTP\\Procesados")
        self.assertEqual(p["reinicios"], [datetime(2026, 12, 7, 14, 25, 52)])

    def test_no_guarda_las_claves_del_log(self):
        p = E.parsear_log(log_hri())
        self.assertFalse(any(s in repr(p) for s in SECRETOS))

    def test_nombre_del_log_con_doble_punto(self):
        self.assertEqual(E.clave_archivo("FLIP-HRI-1+07DIC26-[1]..xml"), E.clave_archivo(r"C:\x\FLIP-HRI-1+07DIC26-[1].xml"))

    def test_error_y_sin_respuesta(self):
        p = E.parsear_log(log_hri(estados={"54578": "Error - Timeout del API", "54579": None}))
        e = p["envios"][E.clave_archivo(FACTURAS[1][3])][0]
        self.assertEqual((e["estado"], e["detalle"]), ("Error", "Timeout del API"))
        e3 = p["envios"][E.clave_archivo(FACTURAS[2][3])][0]
        self.assertIsNone(e3["respuesta"])
        self.assertEqual(e3["datos"]["numero"], "54579")


class Buscar(unittest.TestCase, Servicio):
    def setUp(self):
        self.f = self.armar()
        self.ind = E.indice(self.f, dias=None)

    def uno(self, texto):
        res = E.buscar(self.ind["registros"], texto)
        self.assertEqual(len(res), 1)
        return res[0][1]

    def test_por_factura(self):
        h = self.uno("54577")
        self.assertEqual(len(h), 1)
        r, como = h[0]
        self.assertEqual((como, r["carpeta"], r["ultimo"]["id_comprobante"]), ("factura", "Procesados", "263019340523097927"))
        self.assertEqual(E.fila(r)["factura"], "001-011-000054577")

    def test_factura_con_serie(self):
        self.assertEqual(len(self.uno("001-011-000054578")), 1)
        self.assertEqual(self.uno("001-002-000054578"), [])          # otro punto: no es esa

    def test_por_folio(self):
        h = self.uno("14230")
        self.assertEqual((h[0][1], h[0][0]["datos"]["numero"]), ("folio", "54579"))

    def test_por_huesped_sin_tildes(self):
        h = self.uno("jose perez")
        self.assertEqual((h[0][1], h[0][0]["datos"]["numero"]), ("huésped", "54577"))
        self.assertEqual(len(self.uno("MARÍA")), 1)

    def test_por_idcomprobante(self):
        self.assertEqual(self.uno("263019340523100328")[0][1], "IdComprobante")

    def test_varias_y_no_encontrada(self):
        res = E.buscar(self.ind["registros"], "54577, 99999\n14229")
        self.assertEqual([t for t, _h in res], ["54577", "99999", "14229"])
        self.assertEqual([len(h) for _t, h in res], [1, 0, 1])
        txt = E.texto_resultados(res, 7)
        self.assertIn("99999: no está", txt)
        self.assertIn("IdComprobante 263019340523097927", txt)
        self.assertNotIn(self.raiz, txt)                              # sin rutas
        self.assertFalse(any(s in txt for s in SECRETOS))

    def test_terminos(self):
        self.assertEqual(E.terminos("54577 54578"), ["54577", "54578"])
        self.assertEqual(E.terminos("José Pérez; 14228"), ["José Pérez", "14228"])
        self.assertEqual(E.terminos("001-011-000054577"), ["001-011-000054577"])

    def test_recibido_no_es_autorizado(self):
        r = self.uno("54577")[0][0]
        self.assertEqual(r["tono"], "warn")
        self.assertIn("no es la autorización", r["veredicto"])

    def test_alerta_de_cola(self):
        self.assertIn("cola de Satcom", E.alerta_cola(E.buscar(self.ind["registros"], "54577, 54578")))
        self.assertEqual(E.alerta_cola(E.buscar(self.ind["registros"], "54577")), "")


class SoloLog(unittest.TestCase, Servicio):
    def test_sin_los_xml_igual_encuentra_por_el_log(self):
        f = self.armar(en_procesados=False)
        ind = E.indice(f, dias=None)
        h = E.buscar(ind["registros"], "Carlos Ruiz")[0][1]
        self.assertEqual(len(h), 1)
        r = h[0][0]
        self.assertEqual((r["carpeta"], r["datos"]["folio"], r["ultimo"]["id_comprobante"]),
                         ("Solo en el log", "14230", "263019340523102129"))

    def test_carpeta_con_copias(self):
        d = _base.temporal()                                         # el agente copió el log a su PC
        escribir(os.path.join(d, "logRoot.txt"), log_hri(), "cp1252")
        escribir(os.path.join(d, "logRoot.txt.1"), "", "cp1252")     # rotado vacío
        f = E.fuentes(d)
        self.assertEqual(len(f["logs"]), 2)
        ind = E.indice(f, dias=None)
        self.assertEqual(len(E.buscar(ind["registros"], "14228")[0][1]), 1)


class Veredictos(unittest.TestCase, Servicio):
    def test_entrada_vieja_y_reciente(self):
        f = self.armar(log="")
        ruta = os.path.join(self.entrada, "FLIP-HRI-1+07DIC26-[1].xml")
        escribir(ruta, trama("60001", "15000", "Luis Mora", "1"))
        ahora = datetime.fromtimestamp(os.path.getmtime(ruta))
        r = E.buscar(E.indice(f, dias=None, ahora=ahora + timedelta(minutes=3))["registros"], "60001")[0][1][0][0]
        self.assertEqual((r["carpeta"], r["tono"]), ("Entrada", "warn"))
        r = E.buscar(E.indice(f, dias=None, ahora=ahora + timedelta(minutes=40))["registros"], "60001")[0][1][0][0]
        self.assertEqual(r["tono"], "bad")
        self.assertIn("Iniciado", r["veredicto"])

    def test_error_y_sin_respuesta(self):
        self.armar()
        escribir(os.path.join(self.serv, "logs", "logRoot.txt"),
                 log_hri(self.proc, {"54578": "Error - Timeout del API", "54579": None}), "cp1252")
        ind = E.indice(E.fuentes(self.serv), dias=None)
        r = E.buscar(ind["registros"], "54578")[0][1][0][0]
        self.assertEqual(r["tono"], "bad")
        self.assertIn("Timeout del API", r["veredicto"])
        r = E.buscar(ind["registros"], "54579")[0][1][0][0]
        self.assertEqual(r["tono"], "bad")
        self.assertIn("no trae la respuesta", r["veredicto"])

    def test_dias(self):
        f = self.armar()
        viejo = time.time() - 30 * 86400
        for n in os.listdir(self.proc):
            os.utime(os.path.join(self.proc, n), (viejo, viejo))
        os.utime(f["logs"][0], (viejo, viejo))
        self.assertEqual(E.buscar(E.indice(f, dias=7)["registros"], "54577")[0][1], [])
        self.assertEqual(len(E.buscar(E.indice(f, dias=None)["registros"], "54577")[0][1]), 1)
        self.assertIn("Buscar en todo", E.no_encontrado("54577", 7))
        self.assertNotIn("Buscar en todo", E.no_encontrado("54577", None))


class Registro(unittest.TestCase):
    def test_en_el_centro(self):
        import satcom_app
        import satcom_dashboard as D
        self.assertIn("envio_trama.py", satcom_app.PROPIOS)
        m = next(x for x in D.MODULOS if x["clave"] == "envio_trama")
        self.assertEqual((m["script"], m["nombre"]), ("envio_trama.py", "Buscar en EnvioTrama"))
        for s in ("opera", "servidor"):
            self.assertIn("envio_trama", [x["clave"] for x in D.de_sistema(D.MODULOS, s)])
        for nombre in ("SatcomHerramientas.spec", "Construir exe.bat"):
            with io.open(os.path.join(_base.HERRAMIENTAS, nombre), encoding="latin-1") as fh:
                t = fh.read()
            self.assertIn("envio_trama", t, nombre)


class Ventana(unittest.TestCase, Servicio):
    def test_busca_y_copia_el_id(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication  # noqa: F401
            f = self.armar()
            app, v = E.gui(ejecutar=False, carpeta=self.serv)
        except ImportError:
            self.skipTest("sin PySide6")
        v.entrada.setText("14229")
        v.buscar()
        v.trabajo.wait(10000)
        for _ in range(20):
            app.processEvents()
        self.assertEqual(v.tabla.rowCount(), 1)
        v.tabla.selectRow(0)
        v.copiar_id()
        self.assertEqual(app.clipboard().text(), "263019340523100328")
        self.assertIsNotNone(f)
        v.close()


if __name__ == "__main__":
    unittest.main()
