# -*- coding: utf-8 -*-
"""
in_a_dto.py - Convierte la trama In (InComprobante_*.txt que manda el POS) al DTO de mySatcom
(Comprobante_<Id>.xml) listo para reprocesar.

Caso que lo origina (BK SUCRE, Bolivia, 17/11/2026): Simphony manda el plato del combo como Campo de
InformacionAdicional ("CM Whopper Jr MD" = "1 | 46.00") y no como Detalle. Si era el unico producto, la trama
llega SIN <Detalles>, mySatcom guarda un DTO vacio ("Sin detalles") y falla con NullReference / Fonet
"Unable to retrieve graphic".

Uso:
    python in_a_dto.py InComprobante_X.txt [--dto Comprobante_X.xml] [--ref Comprobante_bueno.xml] [--no-sellar]
  --dto  el DTO vacio/erroneo de la plataforma: de ahi salen IdRequerimiento, CodigoEmisor y Version
         (si no se da, se busca Comprobante_<Id>.xml junto a la trama In)
  --ref  un DTO bueno de la misma propiedad: de ahi salen Ambiente, Leyenda y la plantilla de linea
         (CodigoAuxiliar, UnidadMedida, Actividad). Sin --ref se usa la plantilla BK SUCRE.
Salida: Comprobante_<Id>_desdeIn.xml junto a la trama In.
"""
import argparse
import copy
import glob
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import doctor_tramas as DT  # noqa: E402

VERSION = "1.1.1" # 1.1.1: aviso claro para la trama In en formato de barras. Revision 27/11/2026: no revienta si la In no trae TipoCambio, ConceptoEmision o impuestos en la linea;
                  # archivo inexistente o que no es trama In -> error claro; el lote sigue si una falla

XSI = "http://www.w3.org/2001/XMLSchema-instance"
ET.register_namespace("xsi", XSI)
ET.register_namespace("xsd", "http://www.w3.org/2001/XMLSchema")

ORDEN_DTO = ['InformacionAdicional', 'ConceptoEmision', 'Codigo', 'NumeroDocumento', 'FechaEmision', 'FechaEmisionPais',
             'FechaEmisionFormatoPais', 'TasaCambioPrincipal', 'TasaCambioAlternativa', 'ValorMinimoPrincipal',
             'ValorMinimoAlternativo', 'Cuf', 'Cufd', 'CondicionVenta', 'CodigoReferencia', 'ResumenComprobante',
             'DetallesProceso', 'CodigoPagoLocalizacionExtranjera', 'CodigoTipoRegimenFiscalExterior', 'CodigoPaisEfectuaPago',
             'AplicaConvenioDobleTributacion', 'EsPagoExteriorSujetoRetencionNormaLegal', 'Impuestos', 'Pagos',
             'InformacionCUFE', 'DescuentoAdicional', 'Pais', 'IdRequerimiento', 'IdReqAsociado', 'IdExterno',
             'ReprocesoManual', 'CodigoEmisor', 'RucEmisor', 'TipoEmision', 'NaturalezaOperacion', 'Operacion',
             'Establecimiento', 'Punto', 'Moneda', 'Ambiente', 'Version', 'TotalConImpuestos', 'TotalSinImpuestos',
             'TotalTributos', 'Cliente', 'Transporte', 'Detalles', 'DetalleExportacion', 'Canal', 'TotalIsc', 'TotalIgv',
             'Gravadas', 'TotalDetraccion', 'Procesar', 'Leyenda']
# EstadoComprobante, ClaveAcceso y FechaIN no se ponen: es un envio nuevo (igual que la correccion "reproceso")

PLANTILLA_BK = DT.PLANTILLA_BK
LEYENDA_BO = "LEY N° 453: PUEDES ACCEDER A LA RECLAMACIÓN CUANDO TUS DERECHOS HAN SIDO VULNERADOS."


def _parse(ruta):
    texto, _ = DT.leer_texto(ruta)
    return ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", texto.lstrip("﻿")).encode("utf-8"))


def _el(tag, texto=None):
    e = ET.Element(tag)
    if texto is not None:
        e.text = texto
    return e


def _sin_nil(padre):
    if padre is None:                                    # cambio v1.1: la linea de la In puede venir sin Impuestos
        return
    for h in list(padre):
        if h.get("{%s}nil" % XSI) == "true":
            padre.remove(h)


def _n(v):
    return "%.2f" % v


def _linea(plantilla, desc, cant, monto, codigo, pct):
    d = copy.deepcopy(plantilla)
    for t in ("Cantidad", "SubTotal", "Total", "Producto", "Producto/Codigo", "Producto/Descripcion",
              "Producto/ValorUnitario", "Impuestos/Impuesto", "Impuestos/Impuesto/BaseImponible", "Impuestos/Impuesto/Valor"):
        if d.find(t) is None:                            # cambio v1.1: plantilla incompleta (linea de la In) -> la de BK
            d = ET.fromstring(PLANTILLA_BK)
            _sin_nil(d.find("Impuestos/Impuesto"))
            break
    pu = monto / cant if cant else monto
    d.find("Cantidad").text = "%g" % cant
    for t in ("SubTotal", "Total"):
        d.find(t).text = _n(monto)
    if d.find("Descuento") is not None:
        d.find("Descuento").text = "0.00"
    p = d.find("Producto")
    p.find("Codigo").text = codigo
    p.find("Descripcion").text = desc
    p.find("ValorUnitario").text = ("%.2f" % pu) if abs(pu * 100 - round(pu * 100)) < 1e-6 else "%.4f" % pu
    i = d.find("Impuestos/Impuesto")
    i.find("BaseImponible").text = _n(monto)
    i.find("Valor").text = _n(round(monto * pct / 100, 2))
    return d


def convertir(ruta_in, ruta_dto=None, ruta_ref=None, sellar=True):
    """Devuelve (ruta_salida, [avisos])."""
    avisos = []
    if not os.path.isfile(ruta_in):                      # cambio v1.1: antes FileNotFoundError con traceback
        raise ValueError("No existe el archivo: %s" % ruta_in)
    try:
        raiz_in = _parse(ruta_in)
    except ET.ParseError as ex:
        texto = DT.leer_texto(ruta_in)[0].lstrip("\ufeff \r\n")
        if re.match(r"^[A-Z]{2}\|", texto):              # cambio v1.1.1: formato de barras del POS ("VE|...", "IT|...")
            raise ValueError("%s es una trama In en formato de barras (VE|, IT|...), no XML: in_a_dto solo convierte "
                             "la trama In en XML." % os.path.basename(ruta_in))
        raise ValueError("%s no es un XML válido (%s)" % (os.path.basename(ruta_in), ex))
    if raiz_in.tag.split("}")[-1] != "Requerimiento":    # cambio v1.1: p. ej. un XML firmado de Hacienda
        raise ValueError("%s no es una trama In de Satcom: la raíz es <%s>, no <Requerimiento>." % (
            os.path.basename(ruta_in), raiz_in.tag.split("}")[-1]))
    g = lambda t: (raiz_in.findtext(t) or "").strip()
    pais = DT._pais(g("Pais"))

    # DTO vacio de la plataforma (Id, emisor, version)
    carpeta = os.path.dirname(os.path.abspath(ruta_in))
    if not ruta_dto:
        m = re.search(r"(\d{15,})", os.path.basename(ruta_in))
        cands = [x for x in glob.glob(os.path.join(carpeta, "*%s*.xml" % m.group(1))) if "desdeIn" not in x and x != ruta_in] if m else []
        ruta_dto = cands[0] if cands else None
    dto = _parse(ruta_dto) if ruta_dto else None
    gd = (lambda t: (dto.findtext(t) or "").strip()) if dto is not None else (lambda t: "")
    m_id = re.search(r"(\d{15,})", os.path.basename(ruta_in))
    id_req = gd("IdRequerimiento") or (m_id.group(1) if m_id else "")
    if not id_req or id_req == "0":
        avisos.append("No se encontró el IdRequerimiento (pasa --dto con el DTO de la plataforma).")

    # referencia buena de la misma propiedad
    ref = _parse(ruta_ref) if ruta_ref else None
    plantilla = None
    if ref is not None and ref.find("Detalles/Detalle") is not None:
        plantilla = copy.deepcopy(ref.find("Detalles/Detalle"))
    elif raiz_in.find("Detalles/Detalle") is not None:
        plantilla = copy.deepcopy(raiz_in.find("Detalles/Detalle"))
    else:
        plantilla = ET.fromstring(PLANTILLA_BK)
        avisos.append("Sin DTO de referencia: se usó la plantilla de línea de BK SUCRE (CodigoAuxiliar 58|63310|561110).")
    _sin_nil(plantilla.find("Impuestos/Impuesto"))

    # ---- armar el DTO en el orden de mySatcom
    nuevo = ET.Element("Requerimiento")
    ahora = DT.hora_bolivia() if (sellar and pais == "BO") else None
    fecha = ahora.strftime("%d/%m/%Y %H:%M:%S") if ahora else g("FechaEmision")
    valores = {
        "FechaEmision": fecha,
        "FechaEmisionPais": fecha,
        "FechaEmisionFormatoPais": (ahora.strftime("%Y-%m-%dT%H:%M:%S.") + "%03d" % (ahora.microsecond // 1000)) if ahora else "",
        "Cuf": "", "Cufd": "",
        "IdRequerimiento": id_req,
        "CodigoEmisor": gd("CodigoEmisor") or (ref.findtext("CodigoEmisor") if ref is not None else "") or g("CodigoEmisor"),
        "Version": gd("Version") or (ref.findtext("Version") if ref is not None else "") or "2.0",
        "Ambiente": (ref.findtext("Ambiente") if ref is not None else "") or "Ambiente_Produccion",
        "Leyenda": (ref.findtext("Leyenda") if ref is not None else "") or LEYENDA_BO,
    }
    for tag in ORDEN_DTO:
        if tag in valores:
            nuevo.append(_el(tag, valores[tag]))
            continue
        e = raiz_in.find(tag)
        if e is not None:
            nuevo.append(copy.deepcopy(e))
        elif tag in ("Detalles", "ConceptoEmision"):     # cambio v1.1: ConceptoEmision siempre (se llena abajo)
            nuevo.append(_el(tag))
    # limpiezas que hace mySatcom al crear el DTO
    res = nuevo.find("ResumenComprobante")
    if res is not None:
        _sin_nil(res)
        if res.find("TipoCambio") is not None and (res.findtext("TipoCambio") or "").strip() in ("", "0"):
            res.find("TipoCambio").text = "1"            # cambio v1.1: si la In no lo trae, no se inventa (antes AttributeError)
    for p in nuevo.findall("Pagos/Pago"):
        for t in ("Tip", "InformacionAdicional"):
            if p.find(t) is not None:
                p.remove(p.find(t))
    for imp in nuevo.findall("Impuestos/Impuesto"):
        _sin_nil(imp)
    cli = nuevo.find("Cliente")
    if cli is not None and cli.find("RazonSocial") is not None:
        cli.find("RazonSocial").text = (cli.findtext("RazonSocial") or "").strip()
    if nuevo.find("DetallesProceso") is not None:
        nuevo.find("DetallesProceso").clear()

    # ---- Detalles: lo que traiga la In + platos que viajaron como Campo "cant | monto"
    dets = nuevo.find("Detalles")
    total = DT._num(g("ResumenComprobante/TotalComprobante") or g("TotalConImpuestos"))
    desc_ad = DT._num(g("ResumenComprobante/DescuentoAdicional"))
    pct = DT._num(nuevo.findtext("Impuestos/Impuesto/Porcentaje") or "13") or 13.0
    texto_in, _ = DT.leer_texto(ruta_in)
    DT._aprender_catalogo(texto_in)
    if ref is not None:
        DT._aprender_catalogo(DT.leer_texto(ruta_ref)[0])
    items = []
    for c in raiz_in.findall("InformacionAdicional/Campo"):
        m = DT._RX_ITEM.match(c.findtext("Valor") or "")
        if m:
            items.append(((c.findtext("Descripcion") or "").strip(), float(m.group(1)), float(m.group(2))))
    suma = sum(DT._num(d.findtext("SubTotal")) for d in dets.findall("Detalle"))
    falta = round(total + desc_ad - suma, 2)
    if len(dets.findall("Detalle")) == 0 and falta > 0.009:
        if len(items) == 1 and (items[0][2] < 0.009 or abs(items[0][2] - falta) < 0.011) and falta > 0:
            dsc, q, _ = items[0]
            cod = DT.CATALOGO_BO.get(dsc.lower(), DT.SIN_CODIGO)
            if cod == DT.SIN_CODIGO:
                avisos.append("«%s» sin código conocido: va como %s (reemplázalo por el del POS)." % (dsc, cod))
            dets.append(_linea(plantilla, dsc, q, falta, cod, pct))
        elif items:
            avisos.append("Faltan %s en el detalle y hay %d platos en InformacionAdicional: revisar a mano." % (_n(falta), len(items)))
    for n, d in enumerate(dets.findall("Detalle"), 1):
        d.set("id", str(n))
        prod = d.find("Producto")                           # la In trae CineCenter y no trae los campos que agrega mySatcom
        if prod is None or not (prod.findtext("Descripcion") or "").strip():   # nuevo v1.1
            avisos.append("La línea %d del detalle no trae Producto/Descripcion: revisarla antes de subir." % n)
        if prod is not None:
            if prod.find("CineCenter") is not None:
                prod.remove(prod.find("CineCenter"))
            aux = (prod.findtext("CodigoAuxiliar") or "").split("|")
            if len(aux) == 3:
                hijos = [h.tag for h in prod]
                if "CodigoExterno" not in hijos:
                    prod.insert(hijos.index("CodigoAuxiliar") + 1, _el("CodigoExterno", aux[1]))
                hijos = [h.tag for h in prod]
                if "UnidadMedida" not in hijos:
                    prod.insert(hijos.index("Descripcion") + 1, _el("UnidadMedida", aux[0]))
                if "Actividad" not in [h.tag for h in prod]:
                    prod.append(_el("Actividad", aux[2]))
    nuevo.find("ConceptoEmision").text = (
        "%s:%s" % ((dets.findtext("Detalle/Producto/Descripcion") or "").strip(), _n(total)) if len(dets) == 1
        else "Varios detalles:%s" % _n(total)) \
        if len(dets) else "Sin detalles"

    # ---- escribir + correcciones del Doctor (1018, linea basura) y verificacion
    ET.indent(nuevo, "  ")
    xml = '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(nuevo, encoding="unicode")
    xml = re.sub(r"<Requerimiento[^>]*>", '<Requerimiento xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
                 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">', xml, count=1)
    xml = DT._bo_combo(xml) if pais == "BO" else xml
    base = re.sub(r"^In", "", os.path.splitext(os.path.basename(ruta_in))[0])
    if id_req and id_req != "0":
        base = "Comprobante_%s" % id_req
    salida = os.path.join(carpeta, base + "_desdeIn.xml")
    with open(salida, "w", encoding="utf-8") as fh:
        fh.write(xml)
    d = DT.diagnosticar(salida)
    for h in d.get("hallazgos", []):
        nivel, titulo = h["nivel"], h["titulo"]
        if nivel in ("ERROR", "AVISO") and "Cuf/Cufd" not in titulo:
            avisos.append("Doctor: [%s] %s" % (nivel, titulo))
    return salida, avisos


def main(argv=None):
    ap = argparse.ArgumentParser(description="Trama In del POS -> DTO de mySatcom")
    ap.add_argument("ins", nargs="+", help="tramas In (InComprobante_*.txt/.xml)")
    ap.add_argument("--dto", help="DTO vacio de la plataforma (solo con una trama In)")
    ap.add_argument("--ref", help="DTO bueno de la misma propiedad (plantilla)")
    ap.add_argument("--no-sellar", action="store_true", help="Bolivia: no poner la hora actual en FechaEmision")
    a = ap.parse_args(argv)
    fallos = 0
    for x in a.ins:
        try:                                             # cambio v1.1: una In dañada o un archivo malo no corta el lote
            salida, avisos = convertir(x, a.dto if len(a.ins) == 1 else None, a.ref, sellar=not a.no_sellar)
        except (OSError, ET.ParseError, ValueError, AttributeError, TypeError) as ex:
            print("ERROR %s: %s" % (os.path.basename(x), ex))
            fallos += 1
            continue
        print("DTO -> %s" % salida)
        for av in avisos:
            print("   ! " + av)
    return 1 if fallos else 0


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("In a DTO")
    sys.exit(main())
