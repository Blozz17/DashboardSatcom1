# -*- coding: utf-8 -*-
"""Reproceso web 2.4 (07/12/2026): «Factura no tiene Detalles» (Colombia 2193, SP de detalles roto en el origen) no
propone corregir ni deja subir un DTO sin líneas; y la lista cargada se ve en la tabla con casillas."""
import os
import unittest

import _base
import reproceso_web as RW

ERROR_2193 = ("[Error 1):  Factura no tiene Detalles Numero 2193 Fecha emisión 05/12/2026 04:14:14 "
              "#Identif. Emisor 806000591")

# DTO de Colombia como lo devuelve la web: con campos de reproceso y SIN <Detalles> (lo que hizo proponer "corregir")
DTO_CO_VACIO = """<?xml version="1.0" encoding="utf-8"?>
<Requerimiento><Codigo>01</Codigo><Pais>Colombia</Pais><NumeroDocumento>2193</NumeroDocumento>
<EstadoComprobante>Error</EstadoComprobante><ClaveAcceso>abc</ClaveAcceso><FechaIN>2026-12-05</FechaIN>
<FechaAutorizacion>2026-12-05</FechaAutorizacion>
<ResumenComprobante><TotalComprobante>0.00</TotalComprobante></ResumenComprobante></Requerimiento>"""

DTO_CO_CON_LINEAS = DTO_CO_VACIO.replace(
    "<ResumenComprobante>", "<Detalles><Detalle><Descripcion>ALOJAMIENTO</Descripcion><Total>100.00</Total></Detalle>"
    "</Detalles><ResumenComprobante>")


def evento(msg, hora="2026-12-05 04:14:20"):
    return dict(hora=hora, evento="Validacion_Error", mensaje=msg)


class Decidir(unittest.TestCase):
    def test_no_propone_corregir_aunque_traiga_campos_de_reproceso(self):
        diag = dict(pais="CO", hallazgos=[dict(nivel="ERROR", fix="reproceso")])
        accion, fixes, motivo = RW.decidir([evento(ERROR_2193)], diag)
        self.assertEqual(accion, "manual")
        self.assertEqual(fixes, [])
        self.assertTrue(motivo.startswith(RW.SIN_DETALLES))
        self.assertIn("spflip_co_detalles_recalculados", motivo)
        self.assertIn("Diagnóstico de SP", motivo)
        self.assertIn("MISMO consecutivo", motivo)          # CO: no llegó a la DIAN
        self.assertNotIn("Quitar EstadoComprobante", motivo)

    def test_sin_dto_todavia_tambien_es_manual(self):
        self.assertEqual(RW.decidir([evento(ERROR_2193)])[0], "manual")

    def test_variantes_del_mensaje(self):
        for m in ("Sin detalles", "Lista sin elementos (Detalle)", "La factura no tiene detalle"):
            self.assertEqual(RW.decidir([evento(m)], dict(pais="EC", hallazgos=[]))[0], "manual", m)

    def test_costa_rica_consecutivo_nuevo(self):
        motivo = RW.decidir([evento(ERROR_2193)], dict(pais="CR", hallazgos=[]))[2]
        self.assertIn("consecutivo nuevo", motivo)

    def test_bolivia_combo_sigue_corrigiendo(self):
        # el combo de Simphony rearma las líneas: ese "sin detalles" sí lo arregla el Doctor
        diag = dict(pais="BO", hallazgos=[dict(nivel="ERROR", fix="bo_combo")])
        accion, fixes, _ = RW.decidir([evento("Sin detalles")], diag)
        self.assertEqual(accion, "corregir")
        self.assertIn("bo_combo", fixes)

    def test_otros_errores_no_cambian(self):
        accion, fixes, _ = RW.decidir([evento("RECHAZADA1013: EL CALCULO DEL MONTO TOTAL ES ERRONEO")],
                                      dict(pais="BO", hallazgos=[]))
        self.assertEqual(accion, "corregir")
        self.assertIn("bo_descuento", fixes)


class RedDeSeguridad(unittest.TestCase):
    def test_lineas(self):
        self.assertEqual(RW.lineas_dto(DTO_CO_VACIO), (0, 0.0))
        self.assertEqual(RW.lineas_dto(DTO_CO_CON_LINEAS)[0], 1)
        self.assertEqual(RW.lineas_dto("no es xml"), (None, None))

    def test_bloquea_dto_sin_lineas(self):
        b = RW.bloqueo_sin_lineas(DTO_CO_VACIO)
        self.assertTrue(b.startswith(RW.BLOQUEO_PAGOS))
        self.assertIn("ninguna línea", b)
        self.assertEqual(RW.bloqueo_sin_lineas(DTO_CO_CON_LINEAS), "")
        self.assertEqual(RW.bloqueo_sin_lineas(""), "")


class ClienteFalso:
    """Lo mínimo de ClienteWeb para procesar_pedido, sin red."""
    def __init__(self, dto, error):
        self.dto, self.error = dto, error
        self.r = {"verificado": "si"}
        self.base, self.ultima = "https://colombia.example", {}
        self.subidas = 0

    def buscar(self, numero, desde, hasta, completo=""):
        return [dict(numero="009-ACTG-01-ACTG2193", estado="Error", id="263225338152995951", total="0",
                     cliente_id="", fecha="")]

    def eventos(self, id_comp):
        return [evento(self.error)]

    def descargar(self, id_comp):
        return self.dto

    def cargar(self, *a, **k):
        self.subidas += 1

    reprocesar = cargar


class Pedido(unittest.TestCase):
    def test_caso_2193_queda_manual_con_pasos_y_no_sube(self):
        cli = ClienteFalso(DTO_CO_VACIO, ERROR_2193)
        r = RW.procesar_pedido(cli, dict(numero="2193"), _base.temporal(), None, None, aplicar=True, log=lambda *_: None)
        self.assertEqual(r["accion"], "manual")
        self.assertTrue(r["resultado"].startswith(RW.SIN_DETALLES), r["resultado"])
        self.assertEqual(cli.subidas, 0)
        self.assertFalse(any(a.endswith("_corregido.xml") for a in r["archivos"]))
        self.assertTrue(any(os.path.basename(a).startswith("DTO_") for a in r["archivos"]))   # el original queda guardado


class Lista(unittest.TestCase):
    def test_fila_de_pedido_web(self):
        f = RW.fila_de_pedido(dict(numero="2193", completo="009-ACTG-01-ACTG2193", estado_web="Error"))
        self.assertEqual((f["numero"], f["comprobante"], f["error"]), ("2193", "009-ACTG-01-ACTG2193", "Error"))
        self.assertEqual(f["resultado"], RW.PENDIENTE)
        self.assertEqual(RW.fila_de_pedido(dict(numero="27349"))["comprobante"], "")

    def test_queda_marcado(self):
        self.assertTrue(RW.queda_marcado(dict(accion="corregir", resultado="ENSAYO: listo")))
        self.assertTrue(RW.queda_marcado(dict(accion="reprocesar", resultado="ENSAYO: listo para reprocesar")))
        self.assertFalse(RW.queda_marcado(dict(accion="manual", resultado=RW.SIN_DETALLES + ": ...")))
        self.assertFalse(RW.queda_marcado(dict(accion="omitido", resultado="ya está autorizado")))
        self.assertFalse(RW.queda_marcado(dict(accion="corregir", resultado=RW.BLOQUEO_PAGOS + ": ...")))
        self.assertFalse(RW.queda_marcado(dict(accion="error", resultado="timeout")))


if __name__ == "__main__":
    unittest.main()
