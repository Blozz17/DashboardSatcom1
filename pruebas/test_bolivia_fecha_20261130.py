# -*- coding: utf-8 -*-
"""Pruebas del arreglo del 30/11/2026 (Bolivia, reproceso por la web):
  1. Al sellar la hora de Bolivia cambian FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais (antes solo FechaEmision).
  2. La aduana no marca "FechaEmision en el futuro" por comparar la hora de Bolivia (UTC-4) con la del PC (Colombia, UTC-5).
  3. La aduana no marca "Los pagos suman 0" cuando el <Pago> no trae monto (Bolivia solo manda la forma de pago)."""
import os
import unittest
from datetime import datetime, timedelta

import _base
import doctor_tramas as DT
import reproceso_comprobantes as RC

# Lo esencial del DTO 269155307786532158 (Los Tajibos, 04/11/2026), tal como lo bajó el Reproceso web
DTO = ("<Requerimiento><Codigo>1</Codigo><NumeroDocumento>25764</NumeroDocumento>"
       "<FechaEmision>2026-11-04T22:00:07.137</FechaEmision><FechaEmisionPais>2026-11-04T22:00:07.137</FechaEmisionPais>"
       "<FechaEmisionFormatoPais>2026-11-04T22:00:07.137</FechaEmisionFormatoPais><Cuf /><Cufd />"
       "<ResumenComprobante><MontoTotalSujetoIva>200.00</MontoTotalSujetoIva><CodigoMoneda>BOLIVIANO</CodigoMoneda>"
       "<TotalDescuentos>0</TotalDescuentos><TotalVenta>200.00</TotalVenta><TotalComprobante>200.00</TotalComprobante>"
       "<DescuentoAdicional>0.00</DescuentoAdicional></ResumenComprobante>"
       "<Pagos><Pago><CodigoFormaPago>1</CodigoFormaPago><Plazo>0</Plazo><Descripcion>EFECTIVO</Descripcion>"
       "<NumeroTarjeta /><MontoGiftCard /></Pago></Pagos><Propina>0</Propina><DescuentoAdicional>0.00</DescuentoAdicional>"
       "<Pais>Bolivia</Pais><IdRequerimiento>269155307786532158</IdRequerimiento><RucEmisor>1015531026</RucEmisor>"
       "<TotalConImpuestos>200.00</TotalConImpuestos><TotalSinImpuestos>200.00</TotalSinImpuestos>"
       "<Cliente><RazonSocial>S/N</RazonSocial><TipoIdentificacion>1</TipoIdentificacion>"
       "<NumeroIdentificacion>7777777</NumeroIdentificacion></Cliente>"
       "<Detalles><Detalle id=\"1\"><Cantidad>1.000</Cantidad><Descuento>0.00</Descuento><SubTotal>200.00</SubTotal>"
       "<Producto><Codigo>1610703</Codigo><Descripcion>PINA COLADA</Descripcion><UnidadMedida>58</UnidadMedida>"
       "<ValorUnitario>200.000</ValorUnitario></Producto><Impuestos><Impuesto><CodigoImpuesto>2</CodigoImpuesto>"
       "<Porcentaje>13.00</Porcentaje><BaseImponible>200.00</BaseImponible><Valor>26.00</Valor></Impuesto></Impuestos>"
       "</Detalle></Detalles></Requerimiento>")

AHORA = datetime(2026, 11, 30, 9, 33, 49, 167000)          # hora de Bolivia


class SelloDoctor(unittest.TestCase):                      # lo usa el Reproceso web antes de subir y el Doctor
    def test_sella_las_tres_fechas(self):
        t = DT.sellar_texto(DTO, AHORA)
        for campo in ("FechaEmision", "FechaEmisionPais", "FechaEmisionFormatoPais"):
            self.assertIn("<%s>2026-11-30T09:33:49.167</%s>" % (campo, campo), t)
        self.assertNotIn("2026-11-04", t)

    def test_no_toca_la_fija_0001(self):
        dto = DTO.replace("<FechaEmisionPais>2026-11-04T22:00:07.137", "<FechaEmisionPais>0001-01-01T00:00:00")
        t = DT.sellar_texto(dto, AHORA)
        self.assertIn("<FechaEmisionPais>0001-01-01T00:00:00</FechaEmisionPais>", t)
        self.assertIn("<FechaEmision>2026-11-30T09:33:49.167</FechaEmision>", t)

    def test_formato_dia_mes(self):
        dto = DTO.replace("<FechaEmisionFormatoPais>2026-11-04T22:00:07.137", "<FechaEmisionFormatoPais>04/11/2026 22:00:07")
        t = DT.sellar_texto(dto, AHORA)
        self.assertIn("<FechaEmisionFormatoPais>30/11/2026 09:33:49</FechaEmisionFormatoPais>", t)

    def test_vacia_queda_vacia(self):
        dto = DTO.replace("<FechaEmisionPais>2026-11-04T22:00:07.137</FechaEmisionPais>", "<FechaEmisionPais></FechaEmisionPais>")
        self.assertIn("<FechaEmisionPais></FechaEmisionPais>", DT.sellar_texto(dto, AHORA))


class ReprocesoComprobantes(unittest.TestCase):            # pantalla "Reproceso de comprobantes", país Bolivia
    def _op(self, ahora=AHORA):
        P = RC.PERFILES["BO"]
        return RC.Opciones(fecha=ahora.strftime("%d/%m/%Y"), tags=list(P["borrar"]), timestamp=False,
                           campos_fecha=tuple(P["fechas"]), fechas_si_hay=tuple(P["fechas_si_hay"]),
                           reemplazo_global=P["global_"], vaciar=list(P["vaciar"]), hora=ahora)

    def test_cambian_las_tres_fechas(self):
        op = self._op()
        t = RC.transformar(DTO, op)
        for campo in ("FechaEmision", "FechaEmisionPais", "FechaEmisionFormatoPais"):
            self.assertIn("<%s>2026-11-30T09:33:49.167</%s>" % (campo, campo), t)
        self.assertEqual(RC.verificar(t, op), [])

    def test_pais_0001_no_se_toca_ni_se_exige(self):
        dto = DTO.replace("<FechaEmisionPais>2026-11-04T22:00:07.137", "<FechaEmisionPais>0001-01-01T00:00:00")
        op = self._op()
        t = RC.transformar(dto, op)
        self.assertIn("<FechaEmisionPais>0001-01-01T00:00:00</FechaEmisionPais>", t)
        self.assertEqual(RC.verificar(t, op), [])

    def test_verificar_avisa_pais_vieja(self):
        op = self._op()
        t = RC.transformar(DTO, op).replace("<FechaEmisionPais>2026-11-30", "<FechaEmisionPais>2026-11-04")
        self.assertTrue(any("FechaEmisionPais" in p for p in RC.verificar(t, op)))

    def test_colombia_sigue_igual(self):                    # Colombia: FechaEmisionPais fija, no se toca
        P = RC.PERFILES["CO"]
        self.assertNotIn("FechaEmisionPais", P["fechas"])
        self.assertFalse(P.get("fechas_si_hay"))


class Aduana(unittest.TestCase):
    def setUp(self):
        self.tmp = _base.temporal()

    def _diag(self, texto):
        ruta = os.path.join(self.tmp, "DTO.xml")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(texto)
        return [h["titulo"] for h in DT.diagnosticar(ruta)["hallazgos"]]

    def test_pago_sin_monto_no_es_error(self):
        self.assertFalse([h for h in self._diag(DTO) if "pagos suman" in h])

    def test_pago_con_monto_se_sigue_revisando(self):
        dto = DTO.replace("<Pago><CodigoFormaPago>", "<Pago><Total>100.00</Total><CodigoFormaPago>")
        self.assertTrue([h for h in self._diag(dto) if "pagos suman" in h])

    def test_hora_bolivia_no_es_futuro(self):
        # recién sellada con la hora de Bolivia: con el PC en Colombia (1 h menos) antes salía "en el futuro"
        recien = DT.sellar_texto(DTO, DT.hora_bolivia().replace(tzinfo=None))
        self.assertFalse([h for h in self._diag(recien) if "futuro" in h])

    def test_futuro_de_verdad_se_marca(self):
        futuro = DT.sellar_texto(DTO, DT.hora_bolivia().replace(tzinfo=None) + timedelta(minutes=30))
        self.assertTrue([h for h in self._diag(futuro) if "futuro" in h])

    def test_regla_usa_hora_del_pais(self):
        import xml.etree.ElementTree as ET
        ahora_utc = datetime(2026, 11, 30, 13, 40, 0)       # 09:40 en Bolivia, 08:40 en Colombia
        raiz = ET.fromstring(DTO.replace("2026-11-04T22:00:07.137", "2026-11-30T09:33:49.167"))
        titulos = [h["titulo"] for h in DT.reglas_pais(raiz, "BO", ahora_utc=ahora_utc)]
        self.assertFalse([x for x in titulos if "futuro" in x], titulos)


if __name__ == "__main__":
    unittest.main()
