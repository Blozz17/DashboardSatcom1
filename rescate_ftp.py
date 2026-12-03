#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rescate_ftp.py - Genera el script PowerShell para ubicar archivos en la carpeta FTP de
mySatcom y juntarlos en una carpeta de Descargas, para pegarlo (o transcribirlo) en el
servidor del cliente. Qué se hace después con ellos lo decides tú.

Por qué un generador y no un programa que lo haga directo: en los servidores de los clientes
no hay Python y no se pueden pasar archivos; PowerShell sí está siempre. Aquí llenas los datos
del caso y sale el script exacto, sin partes que no uses.

Qué hace el script que sale:
    1. Origen     detecta el servicio Satcom habilitado (sender, Envio.Tramas, Api.Integracion...)
                  y su carpeta FTP, en C: o D:, o usa la ruta que le pongas.
    2. Búsqueda   lee cada XML como la vista previa: <NumeroDocumento>, <FechaEmision>, Establecimiento,
                  Punto, EstadoComprobante y total. Filtra por fecha de emisión (o la de la ruta/nombre
                  o la del archivo), números de factura exactos o rangos (3750-3760), est./punto,
                  estado, tipos de archivo y carpetas/archivos a excluir. Muestra la tabla en consola.
    3. Rescate    copia a Descargas\\Rescate_fecha_hora con _indice.csv (la misma tabla); los nombres repetidos
                  van a _repetidos\\ para revisarlos a mano. Los originales no se tocan.
Con "Simular" solo cuenta y lista: no copia nada.

v1.5: "Desde Excel..." toma la columna de números / IdRequerimiento / IdExterno de un .xlsx, .csv o .txt (sin
librerías extra) y la pone en Documentos; el script busca esos XML en la carpeta FTP como siempre.

Perfiles: guarda los datos de cada cliente (equipo, rutas, filtros) y los recuperas
con un clic. "Desde otro equipo de la red" arma las rutas como \\\\EQUIPO\\C$\\... y consulta los
servicios con -ComputerName.

Requisito (una sola vez):  pip install PySide6-Essentials
Uso:                       python rescate_ftp.py
"""
import json
import os
import re
import sys
from datetime import date, datetime

VERSION = "1.5"                                          # cambio: documentos desde un Excel / CSV

SERVICIOS = {                                            # patrón contra Name + DisplayName + PathName
    "auto": "satcom",
    "envio": r"envio\.?tramas|sender",
    "api": r"api\.?integracion",
}


# --------------------------------------------------------------------------
# Generador (sin interfaz)
# --------------------------------------------------------------------------
def q(texto):
    """Cadena literal de PowerShell entre comillas simples."""
    return "'" + str(texto).replace("'", "''") + "'"


def es_absoluta(ruta):
    return bool(re.match(r"^([A-Za-z]:|\\\\)", ruta or ""))


def a_unc(ruta, equipo):
    """C:\\x -> \\\\EQUIPO\\C$\\x (para correr desde otro equipo de la red)."""
    m = re.match(r"^([A-Za-z]):(.*)$", ruta or "")
    return "\\\\%s\\%s$%s" % (equipo, m.group(1).upper(), m.group(2)) if m and equipo else ruta


def regex_carpetas(nombres):
    """Regex .NET que coincide con cualquiera de esas carpetas dentro de la ruta."""
    limpias = [re.sub(r"([\\.^$|?*+()\[\]{}])", r"\\\1", n.strip().strip("\\/")) for n in nombres if n.strip().strip("\\/")]
    return r"\\(%s)(\\|$)" % "|".join(limpias) if limpias else ""


def separar(texto):
    """Números o patrones separados por coma, punto y coma, espacio o salto de línea."""
    vistos, out = set(), []
    for x in re.split(r"[\s,;]+", texto or ""):
        if x and x not in vistos:
            vistos.add(x)
            out.append(x)
    return out


# --------------------------------------------------------------------------
# Excel / CSV -> documentos (nuevo v1.5). El .xlsx es un ZIP con XML: se lee sin openpyxl.
# --------------------------------------------------------------------------
PISTAS_EXCEL = [("idreq", r"id\s*_?req|requerimiento"), ("idext", r"id\s*_?ext|externo"),
                ("numdoc", r"n[uú]m|documento|factura|consecutivo|comprobante|folio|fiscal")]


def _col_indice(ref):
    """'AB12' -> 27 (base 0)."""
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


class _Danado(str):
    """Número de Excel con más de 15 cifras: los últimos dígitos ya se perdieron al guardarlo."""
    danado = True


def leer_xlsx(ruta, hoja=0):
    """Filas (listas de texto) de la hoja indicada de un .xlsx."""
    import zipfile
    import xml.etree.ElementTree as ET
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(ruta) as z:
        compartidos = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
                compartidos.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
        hojas = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        if not hojas:
            return []
        hojas.sort(key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        raiz = ET.fromstring(z.read(hojas[min(hoja, len(hojas) - 1)]))
    filas = []
    for fila in raiz.iter("{%s}row" % ns["m"]):
        valores = {}
        for c in fila.findall("m:c", ns):
            tipo, v = c.get("t"), c.find("m:v", ns)
            if tipo == "s" and v is not None:
                txt = compartidos[int(v.text)]
            elif tipo == "inlineStr":
                txt = "".join(t.text or "" for t in c.iter("{%s}t" % ns["m"]))
            else:
                txt = v.text if v is not None else ""
            if re.fullmatch(r"-?\d+\.0+", txt or ""):           # 3741.0 -> 3741 (numeros guardados como float)
                txt = txt.split(".")[0]
            if tipo not in ("s", "inlineStr", "str") and re.fullmatch(r"\d{16,}|\d(\.\d+)?E\+\d+", txt or "", re.I):
                valores[_col_indice(c.get("r", "A1"))] = _Danado(txt)
                continue
            valores[_col_indice(c.get("r", "A1"))] = (txt or "").strip()
        if valores:
            filas.append([valores.get(i, "") for i in range(max(valores) + 1)])
    return filas


def leer_tabla_docs(ruta):
    """Filas de un .xlsx, .csv o .txt (separador ; , tab o |)."""
    if ruta.lower().endswith((".xlsx", ".xlsm")):
        return leer_xlsx(ruta)
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(ruta, encoding=enc) as f:
                texto = f.read()
            break
        except UnicodeDecodeError:
            continue
    sep = max(";,\t|", key=lambda c: texto.count(c))
    return [[x.strip().strip('"') for x in l.split(sep)] for l in texto.splitlines() if l.strip()]


def columnas_docs(filas):
    """[(nombre, valores, campo_sugerido)]. Si la primera fila es encabezado se usa como nombre.
    La primera de la lista es la que más parece de documentos."""
    if not filas:
        return []
    ancho = max(len(f) for f in filas)
    cab = filas[0]
    tiene_cab = any(re.search(r"[a-z]", x, re.I) and not re.search(r"\d{3,}", x) for x in cab)
    datos = filas[1:] if tiene_cab else filas
    out = []
    for i in range(ancho):
        vals = [f[i] for f in datos if i < len(f) and f[i]]
        if not vals:
            continue
        nombre = cab[i] if tiene_cab and i < len(cab) and cab[i] else "Columna %d" % (i + 1)
        campo = next((c for c, p in PISTAS_EXCEL if re.search(p, nombre, re.I)), "")
        if not campo and all(re.fullmatch(r"\d{15,}", v) for v in vals[:20]):
            campo = "idreq"                               # numeros largos: IdRequerimiento
        puntos = (2 if campo else 0) + sum(1 for v in vals[:50] if re.search(r"\d", v)) / max(len(vals[:50]), 1)
        out.append((nombre, vals, campo or "numdoc", puntos))
    out.sort(key=lambda x: -x[3])
    return [x[:3] for x in out]


def expandir(texto, numeros=True):
    """Documentos a buscar: '3741, 3745 3750-3760' -> lista; los rangos se expanden.
    Con numeros=True quita ceros a la izquierda (el script compara igual). Devuelve (lista, aviso)."""
    out, vistos, aviso = [], set(), ""
    for x in separar(texto):
        m = re.fullmatch(r"(\d+)-(\d+)", x)
        if m and int(m.group(2)) >= int(m.group(1)):
            a, b = int(m.group(1)), int(m.group(2))
            if b - a > 5000:
                aviso = "El rango %s es muy grande (más de 5000): solo tomo los primeros 5000." % x
                b = a + 5000
            items = [str(n) for n in range(a, b + 1)]
        else:
            items = [(x.lstrip("0") or "0") if numeros and x.isdigit() else x]
        for it in items:
            if it not in vistos:
                vistos.add(it)
                out.append(it)
    if len(out) > 1500 and not aviso:
        aviso = "%d documentos: el script queda largo; si puedes, acota por fechas o por rango." % len(out)
    return out, aviso


def _fecha(v):
    if isinstance(v, date):
        return v
    return datetime.strptime(str(v), "%Y-%m-%d").date()


DEFECTO = dict(cliente="", equipo="", remoto=False, servicio="auto", ftp="", sub="", desde=None, hasta=None,
               fecha_modo="emision", tipos="*.xml", docs="", campo_doc="numdoc", est="", pto="", estado="", excluir="", excluir_nombres="", destino="",
               simular=True, compacto=False)


class Script:
    """Acumula líneas; en modo compacto se van los comentarios."""

    def __init__(self, compacto):
        self.compacto, self.lineas = compacto, []

    def nota(self, texto):
        if not self.compacto:
            self.lineas.append("# " + texto)

    def __call__(self, codigo, nota=""):
        self.lineas.append(codigo + ("   # " + nota if nota and not self.compacto else ""))

    def texto(self):
        return "\n".join(self.lineas) + "\n"


def _origen(s, p, avisos):
    """Bloque que deja $ftp (y $svc si se detecta por servicio)."""
    eq = p["equipo"] if p["remoto"] else ""
    if p["ftp"].strip():
        ruta = a_unc(p["ftp"].strip(), eq)
        s.nota("1. Origen: ruta fija")
        s("$ftp = %s" % q(ruta))
        s("if (!(Test-Path -LiteralPath $ftp)) { Write-Warning \"No existe $ftp\"; return }")
        return
    s.nota("1. Origen: servicio Satcom habilitado y su carpeta FTP")
    remoto = " -ComputerName %s" % q(eq) if eq else ""
    s("$svc = @(Get-WmiObject Win32_Service%s | ? { \"$($_.Name) $($_.DisplayName) $($_.PathName)\" -match %s "
      "-and $_.Name -notmatch 'update' -and $_.StartMode -ne 'Disabled' } | sort { $_.State -ne 'Running' })[0]"
      % (remoto, q(SERVICIOS.get(p["servicio"], "satcom"))))
    s("if (!$svc) { Write-Warning 'No hay un servicio Satcom habilitado que coincida'; return }")
    s("$exe = if ($svc.PathName -match '^\"([^\"]+)\"') { $Matches[1] } else { ($svc.PathName -split ' ')[0] }")
    if eq:
        s("$exe = $exe -replace '^(\\w):', %s" % q("\\\\%s\\$1$" % eq), "ruta vista desde este equipo")
    s("$d = Split-Path $exe; $ftp = $null")
    s("foreach ($n in 1..4) { if (!$ftp -and (Test-Path \"$d\\FTP\")) { $ftp = \"$d\\FTP\" }; if ($d.Length -gt 3) { $d = Split-Path $d } }",
      "sube hasta 4 niveles buscando FTP")
    s("if (!$ftp) { Write-Warning \"No encontre la carpeta FTP cerca de $exe\"; return }")
    s("\"Servicio: $($svc.Name) [$($svc.State)]  FTP: $ftp\"")


def _ruta_bajo_ftp(p, valor):
    """Expresión PowerShell para una ruta absoluta o relativa a $ftp."""
    valor = valor.strip()
    if es_absoluta(valor):
        return q(a_unc(valor, p["equipo"] if p["remoto"] else ""))
    return "(Join-Path $ftp %s)" % q(valor.strip("\\/")) if valor else "$ftp"


def generar(datos, ahora=None):
    """Devuelve (script, avisos). datos: dict con las llaves de DEFECTO."""
    p = dict(DEFECTO, **{k: v for k, v in (datos or {}).items() if v is not None})
    ahora = ahora or datetime.now()
    avisos = []
    if p["remoto"] and not p["equipo"].strip():
        avisos.append("Marcaste 'desde otro equipo' pero falta el nombre del equipo: se genera como local.")
        p["remoto"] = False
    p["equipo"] = p["equipo"].strip()
    s = Script(p["compacto"])
    cab = "Rescate FTP" + (" - %s" % p["cliente"] if p["cliente"] else "") + \
          (" - equipo %s" % p["equipo"] if p["equipo"] else "") + " - %s" % ahora.strftime("%d/%m/%Y %H:%M")
    s.nota(cab)
    s("& {")

    desde = _fecha(p["desde"] or ahora.date())
    hasta = _fecha(p["hasta"] or ahora.date())
    if desde > hasta:
        avisos.append("La fecha 'desde' es posterior a 'hasta': no va a encontrar nada.")
    s("$Simular = %s" % ("$true" if p["simular"] else "$false"), "$true: solo cuenta y lista; $false: copia")
    s("$ini = [datetime]%s; $fin = [datetime]%s" % (q(desde.strftime("%Y-%m-%d")), q(hasta.strftime("%Y-%m-%d") + " 23:59:59")))
    _origen(s, p, avisos)
    s("$src = %s" % _ruta_bajo_ftp(p, p["sub"]))

    s.nota("2. Busqueda")
    tipos = separar(p["tipos"]) or ["*"]
    excl = regex_carpetas(re.split(r"[,;]+", p["excluir"]))
    filtro = " -Filter %s" % q(tipos[0]) if len(tipos) == 1 and tipos[0] != "*" else ""
    s("$f = @(gci -Path $src -Recurse -File%s -EA 0)" % filtro)
    if len(tipos) > 1:
        s("$tipos = %s" % ", ".join(q(t) for t in tipos))
        s("$f = @($f | ? { $n = $_.Name; @($tipos | ? { $n -like $_ }).Count })")
    if excl:
        s("$f = @($f | ? { $_.DirectoryName -notmatch %s })" % q(excl), "carpetas que no se tocan")
    sin = separar(p["excluir_nombres"])
    if sin:
        s("$sin = %s" % ", ".join(q(x) for x in sin))
        s("$f = @($f | ? { $n = $_.Name; !@($sin | ? { $n -like $_ }).Count })", "archivos que no se tocan")
    if p["fecha_modo"] == "emision":
        s("$f = @($f | ? { $_.LastWriteTime -ge $ini })", "el archivo no puede ser anterior a su emision: no lee los viejos")
    elif p["fecha_modo"] == "carpeta":
        s("$fd = { param($x) $r = $x.DirectoryName.Substring([math]::Min($src.Length, $x.DirectoryName.Length)) + '\\' + $x.Name",
          "fecha en la carpeta o en el nombre; si no hay, la del archivo")
        s("  if ($r -match '(?<!\\d)(0[1-9]|[12]\\d|3[01])[-_.](0[1-9]|1[0-2])[-_.](20\\d\\d)(?!\\d)') { [datetime]\"$($Matches[3])-$($Matches[2])-$($Matches[1])\" }")
        s("  elseif ($r -match '(?<!\\d)(20\\d\\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\\d|3[01])(?!\\d)') { [datetime]\"$($Matches[1])-$($Matches[2])-$($Matches[3])\" }")
        s("  else { $x.LastWriteTime } }")
        s("$f = @($f | ? { $t = & $fd $_; $t -ge $ini -and $t -le $fin })")
    else:
        s("$f = @($f | ? { $_.LastWriteTime -ge $ini -and $_.LastWriteTime -le $fin })")

    s.nota("Lee cada XML (lo que hoy se mira con la vista previa): numero, est., punto, emision, estado, total")
    s("$v = { param($t, $n) if ($t -match \"<$n>([^<]*)</$n>\") { $Matches[1] } }")
    s("$pf = { param($x) $x = \"$x\" -replace '\\.\\d+', '' -replace '([+-]\\d\\d:\\d\\d|Z)$', ''; $d = [datetime]::MinValue",
      "2026-11-16T19:35:01.000 o 18/11/2026 12:54:24")
    s("  if ([datetime]::TryParseExact($x, [string[]]('yyyy-MM-ddTHH:mm:ss', 'dd/MM/yyyy HH:mm:ss', 'yyyy-MM-dd', 'dd/MM/yyyy'), "
      "[Globalization.CultureInfo]::InvariantCulture, 'None', [ref]$d)) { $d } }")
    s("$rows = @(foreach ($x in $f) { $t = [IO.File]::ReadAllText($x.FullName)")
    s("  [pscustomobject]@{ Archivo = $x.BaseName; Doc = & $v $t NumeroDocumento; Est = & $v $t Establecimiento; Pto = & $v $t Punto")
    s("    Fecha = & $pf (& $v $t FechaEmision); Estado = & $v $t EstadoComprobante; Total = & $v $t TotalComprobante")
    s("    IdReq = & $v $t IdRequerimiento; IdExt = & $v $t IdExterno; F = $x } })")
    if p["fecha_modo"] == "emision":
        s("$rows = @($rows | ? { $_.Fecha -and $_.Fecha -ge $ini -and $_.Fecha -le $fin })", "por fecha de emision")
    for campo, etiqueta in (("est", "Est"), ("pto", "Pto")):
        val = p[campo].strip()
        if val:
            val = val.lstrip("0") or "0"
            s("$rows = @($rows | ? { (\"$($_.%s)\".TrimStart('0')) -eq %s })" % (etiqueta, q(val)))
    if p["estado"].strip():
        s("$rows = @($rows | ? { \"$($_.Estado)\" -like %s })" % q("*%s*" % p["estado"].strip()))
    docs, aviso = expandir(p["docs"], p["campo_doc"] == "numdoc")
    if aviso:
        avisos.append(aviso)
    if docs:
        pred = {
            "numdoc": "\"$($r.Doc)\".TrimStart('0') -eq $d -or $r.Doc -eq $d",
            "idreq": "$r.IdReq -eq $d -or $r.F.Name.Contains($d)",
            "idext": "$r.IdExt -eq $d -or $r.F.Name.Contains($d)",
            "texto": "Select-String -LiteralPath $r.F.FullName -Pattern $d -SimpleMatch -Quiet",
        }.get(p["campo_doc"], "")
        s("$docs = %s" % ", ".join(q(x) for x in docs))
        s("$rows = @($rows | ? { $r = $_; @($docs | ? { $d = $_; %s }).Count })" % pred,
          {"numdoc": "por NumeroDocumento", "idreq": "por IdRequerimiento", "idext": "por IdExterno",
           "texto": "texto en cualquier parte"}.get(p["campo_doc"], ""))
        s("$falta = @($docs | ? { $d = $_; !@($rows | ? { $r = $_; %s }).Count })" % pred)
        s("if ($falta.Count) { Write-Warning \"No aparecieron ($($falta.Count)): $(($falta | select -First 30) -join ', ')\" }")
    s("\"Encontrados: $($rows.Count)  nombres repetidos: $(@($rows | group { $_.F.Name } | ? Count -gt 1).Count)\"")
    s("$rows | sort Est, Pto, { [decimal]('0' + ($_.Doc -replace '\\D', '')) } | select -First 40 Archivo, Doc, Est, Pto, Fecha, Estado, Total | ft -Auto")
    s("if ($rows.Count -gt 40) { \"... y $($rows.Count - 40) mas (todos quedan en _indice.csv al copiar)\" }")
    s("if ($Simular) { 'SIMULACION: no se copio nada. Cambia $Simular a $false para copiar.'; return }")
    s("if (!$rows.Count) { return }")

    s.nota("3. Rescate a una carpeta de trabajo, con indice")
    if p["destino"].strip():
        s("$dst = %s" % q(p["destino"].strip()))
    else:
        s("$dst = Join-Path $env:USERPROFILE ('Downloads\\Rescate_' + (Get-Date -f yyyyMMdd_HHmm))")
    s("New-Item -ItemType Directory -Force $dst | Out-Null")
    s("$log = foreach ($r in $rows) { $x = $r.F")
    s("  $t = Join-Path $dst $x.Name")
    s("  if (Test-Path -LiteralPath $t) { $k = Join-Path $dst ('_repetidos\\' + $x.Directory.Name); "
      "New-Item -ItemType Directory -Force $k | Out-Null; $t = Join-Path $k $x.Name }")
    s("  Copy-Item -LiteralPath $x.FullName -Destination $t")
    s("  $r | select Archivo, Doc, Est, Pto, Fecha, Estado, Total, IdReq, IdExt, @{ n = 'Origen'; e = { $x.DirectoryName } }, @{ n = 'Copia'; e = { $t } } }")
    s("$log | Export-Csv (Join-Path $dst '_indice.csv') -NoTypeInformation -Encoding UTF8")
    s("\"Copiados $(@($log).Count) a $dst\"")
    s("ii $dst", "abre la carpeta para revisar")

    s("}")
    return s.texto(), avisos


def diagnostico(equipo="", remoto=False):
    """Script corto para ver los servicios Satcom, su ruta y el árbol de FTP."""
    eq = equipo.strip() if remoto else ""
    c = " -ComputerName %s" % q(eq) if eq else ""
    lineas = [
        "$s = @(Get-WmiObject Win32_Service%s | ? { \"$($_.Name) $($_.PathName)\" -match 'satcom' -and $_.Name -notmatch 'update' })" % c,
        "$s | sort StartMode | ft Name, State, StartMode, PathName -Auto",
        "foreach ($x in $s) { $e = if ($x.PathName -match '^\"([^\"]+)\"') { $Matches[1] } else { ($x.PathName -split ' ')[0] }",
    ]
    if eq:
        lineas.append("  $e = $e -replace '^(\\w):', %s" % q("\\\\%s\\$1$" % eq))
    lineas += [
        "  $d = Split-Path $e; foreach ($n in 1..4) { if (Test-Path \"$d\\FTP\") { gci \"$d\\FTP\" -Directory | % { \"{0}  [{1}]\" -f $_.FullName, @(gci $_.FullName -File -Recurse).Count }; break }; if ($d.Length -gt 3) { $d = Split-Path $d } } }",
    ]
    return "\n".join(lineas) + "\n"


# --------------------------------------------------------------------------
# Perfiles y bitácora
# --------------------------------------------------------------------------
def carpeta_propia():
    return os.path.dirname(os.path.abspath(sys.argv[0] or __file__))


def _ruta_datos(nombre, defecto):                        # nuevo: carpeta de la sesion (portable) o la de siempre
    try:
        import satcom_sesion
        return satcom_sesion.ruta(nombre, defecto)
    except ImportError:
        return os.path.join(defecto, nombre)


def anotar(accion, detalle):
    """Misma bitácora que el dashboard (bitacora.jsonl junto a los scripts)."""
    try:
        with open(_ruta_datos("bitacora.jsonl", carpeta_propia()), "a", encoding="utf-8") as f:   # cambio: portable
            f.write(json.dumps(dict(t=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), accion=accion, detalle=detalle),
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# Interfaz
# --------------------------------------------------------------------------
try:
    import satcom_theme as ST
except ImportError:
    ST = None

RESPALDO = dict(canvas="#07080B", surface="#0E1016", surface2="#13161E", line="#1D2128", line_fuerte="#323A44",
                ink_alto="#E8F1FC", ink="#D3E2F7", muted="#9BA8BE", ayuda="#76839A", eyebrow="#9BA8BE",
                accent="#1373E7", accent_hover="#4A97F2", accent_soft="#08172A", on_accent="#FFFFFF",
                cta="#E52521", cta_hover="#D21F1B", on_cta="#FFFFFF", ok="#B8E600", warn="#F5B53D", bad="#F2555A")

QSS_BASE = """
QWidget { color: @ink; font-family: "Segoe UI"; font-size: 13px; }
QMainWindow, #raiz { background: @canvas; }
#titulo { font-size: 26px; font-weight: 600; color: @ink_alto; }
#seccion { font-family: Consolas; font-size: 11px; color: @eyebrow; letter-spacing: 1.4px; }
#suave { color: @muted; } #firma { color: @ayuda; font-size: 11px; }
QLineEdit { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 7px 10px; }
QLineEdit:focus { border-color: @accent; }
QPushButton#primario { background: @cta; color: @on_cta; border: none; border-radius: 6px; padding: 9px 20px; font-weight: 600; }
QPushButton#secundario { background: @surface2; border: 1px solid @line_fuerte; border-radius: 14px; padding: 7px 16px; }
QPushButton#secundario:hover { border-color: @accent; color: @accent_hover; }
QPushButton#plano { background: transparent; border: none; color: @accent_hover; padding: 4px 8px; font-weight: 600; }
QPushButton#opcion { background: transparent; border: 1px solid @line; color: @muted; padding: 6px 12px; border-radius: 13px; }
QPushButton#opcion:checked { background: @accent_soft; border-color: @accent; color: @accent_hover; font-weight: 600; }
QPlainTextEdit { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px; }
QScrollArea { border: none; background: transparent; }
"""

QSS_PROPIO = """
QDateEdit, QSpinBox, QComboBox { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 6px 8px; min-height: 18px; }
QDateEdit:hover, QSpinBox:hover, QComboBox:hover { border-color: @line_fuerte; }
QDateEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: @accent; }
QComboBox QAbstractItemView { background: @surface2; border: 1px solid @line; selection-background-color: @accent_soft; }
QComboBox QLineEdit { border: none; padding: 0; background: transparent; }
QPlainTextEdit#script { font-family: @f_mono; font-size: 12px; color: @ink; }
QPlainTextEdit#docs { font-family: @f_mono; font-size: 12px; color: @ink; }
QCheckBox { spacing: 8px; padding: 3px 0; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid @line_fuerte; border-radius: 4px; background: @surface2; }
QCheckBox::indicator:checked { background: @accent; border-color: @accent; }
#etiqueta { color: @muted; font-size: 12px; }
#avisos { color: @warn; font-size: 12px; }
#medida { color: @ayuda; font-family: @f_mono; font-size: 11px; }
#tarjeta { background: @surface; border: 1px solid @line; border-radius: 16px; }
"""


def hoja():
    if ST:
        return ST.hoja(QSS_PROPIO, ST.TEMA)
    texto = QSS_BASE + QSS_PROPIO
    valores = dict(RESPALDO, f_mono='"Cascadia Mono", Consolas', f_texto='"Segoe UI"', f_display='"Segoe UI"')
    for k in sorted(valores, key=len, reverse=True):
        texto = texto.replace("@" + k, valores[k])
    return texto


def gui(ejecutar=True):
    from PySide6.QtCore import QDate, QSettings, Qt
    from PySide6.QtGui import QFont, QKeySequence, QShortcut
    from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QFileDialog, QFrame,
                                   QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
                                   QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget)

    T = ST.TEMA if ST else RESPALDO

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.cfg = ST.ajustes("SatcomLa", "RescateFTP") if ST and hasattr(ST, "ajustes") else QSettings("SatcomLa", "RescateFTP")   # cambio: modo portable
            self.cargando = False
            self.setWindowTitle("Rescate FTP  v%s" % VERSION)
            self.resize(1280, 820)
            self.setMinimumSize(760, 520)                       # v1.4: el splitter se apila si no cabe
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(28, 20, 28, 12)
            col.setSpacing(10)

            cab = QHBoxLayout()
            tit = QVBoxLayout()
            tit.setSpacing(2)
            tit.addWidget(QLabel("Rescate FTP", objectName="titulo"))
            sub = QLabel("Arma el script PowerShell que ubica archivos en el FTP de mySatcom y los junta en una carpeta de Descargas. "
                         "Lo pegas o lo transcribes en el servidor del cliente.", objectName="suave")
            sub.setWordWrap(True)
            tit.addWidget(sub)
            cab.addLayout(tit, 1)
            col.addLayout(cab)

            self.div = div = QSplitter(Qt.Orientation.Horizontal)
            div.setChildrenCollapsible(False)
            div.addWidget(self._formulario())
            div.addWidget(self._vista())
            div.setSizes([620, 660])
            col.addWidget(div, 1)

            pie = QHBoxLayout()
            self.l_estado = QLabel("", objectName="suave")
            pie.addWidget(self.l_estado, 1)
            if ST:
                pie.addWidget(ST.boton_animacion())
            pie.addSpacing(12)
            pie.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma"))
            col.addLayout(pie)

            QShortcut(QKeySequence("Ctrl+Shift+C"), self, self.copiar)
            QShortcut(QKeySequence("Ctrl+S"), self, self.guardar_ps1)
            self.aviso = ST.aviso(raiz, T) if ST else None
            self.refrescar_perfiles()
            ultimo = str(self.cfg.value("ultimo", "") or "")
            if ultimo and ultimo in self.perfiles():
                self.c_perfil.setCurrentText(ultimo)
                self.cargar_perfil(ultimo)
            self.regenerar()
            pant = QApplication.primaryScreen()                 # v1.4: en pantallas angostas arranca apilado
            self._orientar(pant.availableGeometry().width() if pant else 1280)

        def _orientar(self, ancho):
            """Responsive: formulario y script lado a lado si caben; si no, uno encima del otro."""
            vertical = ancho < 1180
            o = Qt.Orientation.Vertical if vertical else Qt.Orientation.Horizontal
            if self.div.orientation() != o:
                self.div.setOrientation(o)
                self.div.setSizes([560, 420] if vertical else [620, 660])

        def resizeEvent(self, e):
            super().resizeEvent(e)
            if hasattr(self, "div"):
                self._orientar(self.width())

        # ── construcción ─────────────────────────────────────────────
        def desde_excel(self):                               # nuevo v1.5
            from PySide6.QtWidgets import QFileDialog, QInputDialog
            ruta, _ = QFileDialog.getOpenFileName(self, "Excel o CSV con los documentos", "",
                                                  "Excel o CSV (*.xlsx *.xlsm *.csv *.txt);;Todos (*)")
            if not ruta:
                return
            try:
                cols = columnas_docs(leer_tabla_docs(ruta))
            except Exception as ex:
                QMessageBox.warning(self, "Excel", "No se pudo leer %s:\n%s\n\nSi es .xls viejo, guárdalo como .xlsx o .csv."
                                    % (os.path.basename(ruta), ex))
                return
            if not cols:
                QMessageBox.information(self, "Excel", "El archivo no trae datos.")
                return
            elegida = cols[0]
            if len(cols) > 1:
                nombres = ["%s  (%d valores, p. ej. %s)" % (n, len(v), v[0]) for n, v, _ in cols]
                txt, ok = QInputDialog.getItem(self, "¿Qué columna busco?", "Columna", nombres, 0, False)
                if not ok:
                    return
                elegida = cols[nombres.index(txt)]
            nombre, valores, campo = elegida
            danados = [v for v in valores if getattr(v, "danado", False) or re.fullmatch(r"\d(\.\d+)?E\+\d+", v, re.I)]
            if danados:                                      # Excel guarda hasta 15 cifras: el IdReq ya viene cortado
                QMessageBox.warning(self, "Excel", "%d valor(es) de «%s» vienen como número largo (p. ej. %s): Excel solo "
                                    "guarda 15 cifras y los últimos dígitos ya se perdieron.\n\nEn Excel ponle formato "
                                    "Texto a esa columna antes de pegar los IdRequerimiento (o usa un .csv), y vuelve a "
                                    "cargarlo. Esos valores no se agregaron." % (len(danados), nombre, danados[0]))
                valores = [v for v in valores if v not in danados]
                if not valores:
                    return
            self.t_docs.setPlainText("\n".join(dict.fromkeys(valores)))
            if campo in self.o_campo:
                self.o_campo[campo].setChecked(True)
            self.regenerar()

        def _opciones(self, pares, al_cambiar):
            fila = QHBoxLayout()
            fila.setSpacing(6)
            grupo = QButtonGroup(self)
            botones = {}
            for valor, texto in pares:
                b = QPushButton(texto, objectName="opcion")
                b.setCheckable(True)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(al_cambiar)
                grupo.addButton(b)
                botones[valor] = b
                fila.addWidget(b)
            fila.addStretch(1)
            botones[pares[0][0]].setChecked(True)
            return fila, botones

        def _campo(self, rejilla, fila, etiqueta, w, ayuda=""):
            et = QLabel(etiqueta, objectName="etiqueta")
            rejilla.addWidget(et, fila, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            if isinstance(w, QHBoxLayout):
                rejilla.addLayout(w, fila, 1)
            else:
                rejilla.addWidget(w, fila, 1)
            if ayuda:
                et.setToolTip(ayuda)
                if not isinstance(w, QHBoxLayout):
                    w.setToolTip(ayuda)

        def _seccion(self, col, texto):
            col.addSpacing(6)
            col.addWidget(QLabel(texto, objectName="seccion"))

        def _rejilla(self, col):
            g = QGridLayout()
            g.setHorizontalSpacing(14)
            g.setVerticalSpacing(8)
            g.setColumnStretch(1, 1)
            g.setColumnMinimumWidth(0, 120)
            col.addLayout(g)
            return g

        def _formulario(self):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setMinimumWidth(560)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
            area.viewport().setAutoFillBackground(False)
            w = QWidget()
            w.setAutoFillBackground(False)
            area.setWidget(w)
            col = QVBoxLayout(w)
            col.setContentsMargins(0, 0, 14, 0)
            col.setSpacing(6)
            cambio = self.regenerar

            self._seccion(col, "Cliente")
            g = self._rejilla(col)
            fila = QHBoxLayout()
            self.c_perfil = QComboBox()
            self.c_perfil.setEditable(True)
            self.c_perfil.lineEdit().setPlaceholderText("Nombre del cliente o propiedad")
            self.c_perfil.textActivated.connect(self.cargar_perfil)
            self.c_perfil.editTextChanged.connect(cambio)
            fila.addWidget(self.c_perfil, 1)
            b = QPushButton("Guardar", objectName="secundario")
            b.setToolTip("Guarda equipo, rutas y filtros de este cliente")
            b.clicked.connect(self.guardar_perfil)
            fila.addWidget(b)
            b = QPushButton("Borrar", objectName="plano")
            b.clicked.connect(self.borrar_perfil)
            fila.addWidget(b)
            self._campo(g, 0, "Perfil", fila)
            self.e_equipo = QLineEdit(placeholderText="Nombre del servidor (opcional)")
            self.e_equipo.textChanged.connect(cambio)
            self._campo(g, 1, "Equipo", self.e_equipo, "Solo informativo, salvo que marques la opción de abajo")
            self.k_remoto = QCheckBox("Correr desde otro equipo de la red  (\\\\EQUIPO\\C$\\...)")
            self.k_remoto.toggled.connect(cambio)
            g.addWidget(self.k_remoto, 2, 1)

            self._seccion(col, "Origen")
            g = self._rejilla(col)
            fila, self.o_servicio = self._opciones([("auto", "Auto"), ("envio", "Envío tramas / sender"),
                                                    ("api", "API integración")], cambio)
            self._campo(g, 0, "Servicio", fila, "Auto toma el servicio Satcom habilitado (primero el que está corriendo)")
            self.e_ftp = QLineEdit(placeholderText="Vacío = la detecta el script por el servicio")
            self.e_ftp.textChanged.connect(cambio)
            self._campo(g, 1, "Ruta FTP", self.e_ftp, "Pega aquí la ruta si ya la conoces, p. ej. D:\\mySatcom\\FTP")
            self.e_sub = QLineEdit(placeholderText="Opcional: subcarpeta dentro de FTP donde buscar")
            self.e_sub.textChanged.connect(cambio)
            self._campo(g, 2, "Buscar en", self.e_sub, "Relativa a FTP (p. ej. Procesados) o ruta completa")

            self._seccion(col, "Qué buscar")
            g = self._rejilla(col)
            fila = QHBoxLayout()
            hoy = QDate.currentDate()
            self.d_desde = QDateEdit(hoy.addDays(-1), calendarPopup=True, displayFormat="dd/MM/yyyy")
            self.d_hasta = QDateEdit(hoy, calendarPopup=True, displayFormat="dd/MM/yyyy")
            for d in (self.d_desde, self.d_hasta):
                d.dateChanged.connect(cambio)
            fila.addWidget(self.d_desde)
            fila.addWidget(QLabel("a", objectName="etiqueta"))
            fila.addWidget(self.d_hasta)
            fila.addStretch(1)
            self._campo(g, 0, "Fechas", fila)
            fila, self.o_fecha = self._opciones([("emision", "Emisión (XML)"), ("carpeta", "Ruta o nombre"), ("archivo", "Del archivo")], cambio)
            self._campo(g, 1, "Fecha según", fila, "Emisión: lee <FechaEmision> de cada XML, la fecha que te manda el cliente. "
                                                    "Ruta o nombre: 15-11-2026, 20261115... en carpetas o nombre")
            self.e_tipos = QLineEdit("*.xml")
            self.e_tipos.textChanged.connect(cambio)
            self._campo(g, 2, "Archivos", self.e_tipos, "Uno o varios patrones: *.xml, *.txt, Comprobante_*")
            self.t_docs = QPlainTextEdit(objectName="docs")
            self.t_docs.setPlaceholderText("Opcional: números de factura que te mandaron, p. ej. 3741, 3745 o rangos 3750-3760 "
                                           "(uno por línea o separados por coma)")
            self.t_docs.setFixedHeight(76)
            self.t_docs.textChanged.connect(cambio)
            caja_docs = QHBoxLayout()                        # nuevo v1.5: documentos desde un Excel / CSV
            caja_docs.addWidget(self.t_docs, 1)
            b_excel = QPushButton("Desde Excel…", objectName="secundario")
            b_excel.setToolTip("Toma la columna de números, IdRequerimiento o IdExterno de un .xlsx, .csv o .txt")
            b_excel.clicked.connect(self.desde_excel)
            caja_docs.addWidget(b_excel, 0, Qt.AlignmentFlag.AlignTop)
            self._campo(g, 3, "Documentos", caja_docs)
            fila, self.o_campo = self._opciones([("numdoc", "N.º documento"), ("idreq", "IdReq"), ("idext", "IdExterno"), ("texto", "Texto")], cambio)
            self._campo(g, 4, "Buscar por", fila, "N.º de documento compara exacto contra <NumeroDocumento> (el 3 no coincide con el 3741)")
            fila = QHBoxLayout()
            self.e_est = QLineEdit(placeholderText="Est.")
            self.e_pto = QLineEdit(placeholderText="Punto")
            self.e_estado = QLineEdit(placeholderText="Estado (p. ej. Error)")
            for w, ancho in ((self.e_est, 70), (self.e_pto, 70), (self.e_estado, 170)):
                w.setMaximumWidth(ancho)
                w.textChanged.connect(cambio)
                fila.addWidget(w)
            fila.addStretch(1)
            self._campo(g, 5, "Solo de", fila, "El número de documento se repite entre puntos: acota por Establecimiento y Punto")
            self.e_excluir = QLineEdit(placeholderText="Opcional: carpetas a ignorar, separadas por coma (p. ej. Entrada, Error)")
            self.e_excluir.textChanged.connect(cambio)
            self._campo(g, 6, "Excluir carpetas", self.e_excluir)
            self.e_sin = QLineEdit(placeholderText="Opcional: archivos a ignorar (p. ej. *_corregido*, *.bak)")
            self.e_sin.textChanged.connect(cambio)
            self._campo(g, 7, "Excluir archivos", self.e_sin)

            self._seccion(col, "Qué hacer")
            g = self._rejilla(col)
            self.e_destino = QLineEdit(placeholderText="Vacío = Descargas\\Rescate_fecha_hora")
            self.e_destino.textChanged.connect(cambio)
            self._campo(g, 0, "Destino", self.e_destino, "Carpeta donde quedan las copias")
            self.k_simular = QCheckBox("Simular primero (solo cuenta y lista, no copia)")
            self.k_simular.setChecked(True)
            self.k_simular.toggled.connect(cambio)
            g.addWidget(self.k_simular, 1, 1)
            col.addStretch(1)
            return area

        def _vista(self):
            caja = QFrame(objectName="tarjeta")
            col = QVBoxLayout(caja)
            col.setContentsMargins(18, 14, 18, 14)
            col.setSpacing(8)
            fila = QHBoxLayout()
            fila.addWidget(QLabel("Script", objectName="seccion"), 1)
            self.k_compacto = QCheckBox("Compacto (sin comentarios, para transcribir)")
            self.k_compacto.toggled.connect(self.regenerar)
            fila.addWidget(self.k_compacto)
            col.addLayout(fila)
            self.t_script = QPlainTextEdit(objectName="script")
            self.t_script.setReadOnly(True)
            self.t_script.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            col.addWidget(self.t_script, 1)
            self.l_medida = QLabel("", objectName="medida")
            col.addWidget(self.l_medida)
            self.l_avisos = QLabel("", objectName="avisos")
            self.l_avisos.setWordWrap(True)
            col.addWidget(self.l_avisos)
            fila = QHBoxLayout()
            b = QPushButton("Copiar script", objectName="primario")
            b.setToolTip("Ctrl+Shift+C · pégalo en PowerShell del servidor")
            b.clicked.connect(self.copiar)
            fila.addWidget(b)
            b = QPushButton("Guardar .ps1", objectName="secundario")
            b.setToolTip("Ctrl+S")
            b.clicked.connect(self.guardar_ps1)
            fila.addWidget(b)
            b = QPushButton("Script de diagnóstico", objectName="secundario")
            b.setToolTip("Muestra los servicios Satcom, sus rutas y las carpetas de FTP con cuántos archivos tienen")
            b.clicked.connect(self.ver_diagnostico)
            fila.addWidget(b)
            fila.addStretch(1)
            col.addLayout(fila)
            return caja

        # ── datos ────────────────────────────────────────────────────
        def _elegido(self, botones):
            return next((v for v, b in botones.items() if b.isChecked()), next(iter(botones)))

        def datos(self):
            return dict(cliente=self.c_perfil.currentText().strip(), equipo=self.e_equipo.text(), remoto=self.k_remoto.isChecked(),
                        servicio=self._elegido(self.o_servicio), ftp=self.e_ftp.text(), sub=self.e_sub.text(),
                        desde=self.d_desde.date().toPython(), hasta=self.d_hasta.date().toPython(),
                        fecha_modo=self._elegido(self.o_fecha), tipos=self.e_tipos.text(), docs=self.t_docs.toPlainText(),
                        campo_doc=self._elegido(self.o_campo), est=self.e_est.text(), pto=self.e_pto.text(), estado=self.e_estado.text(),
                        excluir=self.e_excluir.text(), excluir_nombres=self.e_sin.text(), destino=self.e_destino.text(),
                        simular=self.k_simular.isChecked(), compacto=self.k_compacto.isChecked())

        def regenerar(self, *_):
            if self.cargando or not hasattr(self, "t_script"):
                return
            d = self.datos()
            texto, avisos = generar(d)
            barra = self.t_script.verticalScrollBar().value()
            self.t_script.setPlainText(texto)
            self.t_script.verticalScrollBar().setValue(barra)
            n = texto.count("\n")
            self.l_medida.setText("%d líneas · %d caracteres%s" % (n, len(texto), "" if d["compacto"] else "  ·  compacto: menos líneas para transcribir"))
            self.l_avisos.setText("\n".join("⚠ " + a for a in avisos))
            self.l_avisos.setVisible(bool(avisos))

        # ── acciones ─────────────────────────────────────────────────
        def decir(self, texto, tono="bien"):
            self.l_estado.setText(texto)
            if self.aviso:
                self.aviso.mostrar(texto, tono)

        def _resumen(self):
            d = self.datos()
            partes = [d["cliente"] or "sin cliente", "%s a %s" % (d["desde"].strftime("%d/%m"), d["hasta"].strftime("%d/%m"))]
            if separar(d["docs"]):
                partes.append("%d documentos" % len(separar(d["docs"])))
            if d["simular"]:
                partes.append("simulación")
            return " · ".join(partes)

        def copiar(self):
            QApplication.clipboard().setText(self.t_script.toPlainText())
            anotar("rescate", "Script copiado · " + self._resumen())
            self.decir("Script copiado. Pégalo en PowerShell del servidor (clic derecho pega en la consola).")

        def guardar_ps1(self):
            nombre = "rescate_%s_%s.ps1" % (re.sub(r"\W+", "_", self.c_perfil.currentText().strip() or "ftp").strip("_"),
                                             datetime.now().strftime("%Y%m%d_%H%M"))
            ruta, _ = QFileDialog.getSaveFileName(self, "Guardar script", os.path.join(os.path.expanduser("~"), nombre), "PowerShell (*.ps1)")
            if not ruta:
                return
            try:
                with open(ruta, "w", encoding="utf-8-sig", newline="\r\n") as f:   # BOM: PowerShell 5 lo lee bien
                    f.write(self.t_script.toPlainText())
            except OSError as ex:
                return QMessageBox.warning(self, "No se pudo guardar", str(ex))
            anotar("rescate", "Script guardado en %s · %s" % (ruta, self._resumen()))
            self.decir("Guardado en %s" % ruta)

        def ver_diagnostico(self):
            texto = diagnostico(self.e_equipo.text(), self.k_remoto.isChecked())
            QApplication.clipboard().setText(texto)
            caja = QMessageBox(self)
            caja.setWindowTitle("Script de diagnóstico (ya está en el portapapeles)")
            caja.setText("Pégalo en PowerShell del servidor: muestra los servicios Satcom, cuál está habilitado, "
                         "su ruta y las carpetas de FTP con cuántos archivos tienen.")
            caja.setDetailedText(texto)
            caja.setInformativeText(texto)
            caja.setFont(QFont("Consolas", 10))
            caja.exec()

        # ── perfiles ─────────────────────────────────────────────────
        CAMPOS_PERFIL = ("equipo", "remoto", "servicio", "ftp", "sub", "fecha_modo", "tipos", "excluir", "excluir_nombres", "destino",
                         "campo_doc", "est", "pto", "estado")

        def perfiles(self):
            try:
                return json.loads(str(self.cfg.value("perfiles", "{}") or "{}"))
            except ValueError:
                return {}

        def refrescar_perfiles(self):
            actual = self.c_perfil.currentText()
            self.c_perfil.blockSignals(True)
            self.c_perfil.clear()
            self.c_perfil.addItems(sorted(self.perfiles(), key=str.lower))
            self.c_perfil.setCurrentText(actual)
            self.c_perfil.blockSignals(False)

        def guardar_perfil(self):
            nombre = self.c_perfil.currentText().strip()
            if not nombre:
                return self.decir("Escribe el nombre del cliente para guardar el perfil.", "alerta")
            d = self.datos()
            todos = self.perfiles()
            todos[nombre] = {k: d[k] for k in self.CAMPOS_PERFIL}
            self.cfg.setValue("perfiles", json.dumps(todos, ensure_ascii=False))
            self.cfg.setValue("ultimo", nombre)
            self.refrescar_perfiles()
            self.decir("Perfil «%s» guardado." % nombre)

        def borrar_perfil(self):
            nombre = self.c_perfil.currentText().strip()
            todos = self.perfiles()
            if nombre not in todos:
                return self.decir("No hay un perfil guardado con ese nombre.", "alerta")
            if QMessageBox.question(self, "Borrar perfil", "¿Borrar el perfil «%s»?" % nombre) != QMessageBox.StandardButton.Yes:
                return
            todos.pop(nombre)
            self.cfg.setValue("perfiles", json.dumps(todos, ensure_ascii=False))
            self.refrescar_perfiles()
            self.c_perfil.setCurrentText("")
            self.decir("Perfil «%s» borrado." % nombre)

        def cargar_perfil(self, nombre):
            p = self.perfiles().get(nombre)
            if not p:
                return
            self.cargando = True
            try:
                self.e_equipo.setText(p.get("equipo", ""))
                self.k_remoto.setChecked(bool(p.get("remoto")))
                self.o_servicio.get(p.get("servicio", "auto"), self.o_servicio["auto"]).setChecked(True)
                self.e_ftp.setText(p.get("ftp", ""))
                self.e_sub.setText(p.get("sub", ""))
                self.o_fecha.get(p.get("fecha_modo", "emision"), self.o_fecha["emision"]).setChecked(True)
                self.o_campo.get(p.get("campo_doc", "numdoc"), self.o_campo["numdoc"]).setChecked(True)
                self.e_est.setText(p.get("est", ""))
                self.e_pto.setText(p.get("pto", ""))
                self.e_estado.setText(p.get("estado", ""))
                self.e_tipos.setText(p.get("tipos", "*.xml"))
                self.e_excluir.setText(p.get("excluir", ""))
                self.e_sin.setText(p.get("excluir_nombres", ""))
                self.e_destino.setText(p.get("destino", ""))
            finally:
                self.cargando = False
            self.cfg.setValue("ultimo", nombre)
            self.regenerar()
            self.decir("Perfil «%s» cargado." % nombre)

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    if ST:
        ST.preparar(app)
    app.setStyleSheet(hoja())
    v = Ventana()
    if ST:
        ST.pulir(v)
    v.showMaximized()                    # siempre lo mas grande posible
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Genera el script PowerShell que junta en Descargas archivos del FTP de mySatcom.")
    ap.add_argument("--diagnostico", action="store_true", help="imprime el script de diagnóstico y sale")
    a = ap.parse_args(argv)
    if a.diagnostico:
        print(diagnostico())
        return 0
    try:
        gui()
    except ImportError:
        print("Falta la librería de la interfaz. Instálela una vez con:")
        print("    pip install PySide6-Essentials")
        return 1
    return 0


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Rescate FTP")
    sys.exit(main())
