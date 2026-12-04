#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reenvio_simphony.py - Reenvío de comprobantes de Simphony por el API de mySatcom (Centro de herramientas SatcomLa).

Problema: con Opera se reprocesa tomando la trama de sat_logging.dbo.log_tramas_flip y mandándola al API de FLIP.
Con Simphony (Harmony + Satcom.POS.API, o el servicio nuevo Api Integraciones) la trama queda en el CAPS, en
fiscalDB.dbo.TRANSACCION_FE:
    TF_TRAMA_SAT        el <Requerimiento> ya armado (XML plano), con NumeroDocumento, Establecimiento y Punto
    TF_PAYLOAD_REQUEST  el payload original de Harmony
    TF_ESTADO           0 OK, 1 error, -1 pendiente
y se reenvía a ApiClientV5  POST /api/integraciones/Comprobante/ProcesarArchivoSender  (Basic, usuario = emisor)
con el cuerpo DtoComprobanteSender {tramaIn, parametros[{key,value}], canal, procesaOnline}.
Así NO se saca un número nuevo (la trama ya trae el suyo). Reenviar el PAYLOAD a POS.API / Api Integraciones sí
numera de nuevo si GenerarSecuencialSimphony = true: por eso esta herramienta nunca lo hace.
(Fuente: SARA 27/11/2026 y el Swagger del ApiClientV5 del laboratorio; ver docs_satcom/simphony.md, sección 13.)

En el CAPS no hay Python: esto ARMA los scripts (T-SQL para revisar y PowerShell 5.1 para enviar), en ASCII,
para pegarlos por la herramienta remota. Las credenciales se piden con Get-Credential, nunca van en el texto.

Uso:
    python reenvio_simphony.py                                   ventana
    python reenvio_simphony.py --numeros 001-001-000000012,13 --url http://localhost:9040/   imprime el kit
"""
import argparse
import os
import re
import sys
import unicodedata

VERSION = "1.2.5"  # cambio 1.2.5 (03/12/2026): SQL 1b con los TF_ESTADO 0 rechazados/error (no se envian). Antes: cambio: LEN sobre columnas xml (error 8116) y busqueda por TF_NUM

RUTA_SENDER = "api/integraciones/Comprobante/ProcesarArchivoSender"
RUTA_PENDIENTES = "api/Harmony/ProcesarComprobantesPendientes"          # nuevo v1.1: reproceso nativo de Api Integraciones
DESTINOS = (("integraciones", "Api Integraciones (8098): reproceso propio, por TF_NUM"),
            ("crudo", "Sin requerimiento: payload crudo de Oracle -> /api/Harmony/<país>"),   # nuevo v1.2
            ("apiclient", "ApiClientV5 (9040): manda TF_TRAMA_SAT (Satcom.POS.API)"))
URL_DESTINO = {"integraciones": "http://localhost:8098/", "crudo": "http://localhost:8098/",
               "apiclient": "http://localhost:9040/"}
PAISES_HARMONY = ("col", "cr", "ec", "pa", "pe", "hn", "py", "BOV2")             # nuevo v1.2: rutas del Swagger 2.5.1.1
CARPETAS_CRUDOS = (r"C:\MySatcom\Satcom.Api.Integracion\NoAuthorizedPayloads",        # 1.2.5: la que usa Julian
                   r"C:\MySatcom\Satcom.Api.Integracion\Api\NoAuthorizedPayloads")   # v1.2 (SARA)
CARPETA_CRUDOS = next((c for c in CARPETAS_CRUDOS if os.path.isdir(c)), CARPETAS_CRUDOS[0])
LOTE = 20
DEFECTO = {"servidor": "localhost", "win_auth": True, "base": "fiscalDB", "tabla": "dbo.TRANSACCION_FE",
           "url": "http://localhost:9040/", "canal": 202, "estados": "1,-1", "numeros": "",
           "por": "TF_NUMERO_DOCUMENTO", "pausa_ms": 500, "destino": "apiclient", "pais": "col", "carpeta": CARPETA_CRUDOS,
           "ensayo": True, "basic_8098": False, "ignorar_ssl": False, "ofuscar": True, "top": 200}
CAMPOS_BUSQUEDA = (("TF_NUMERO_DOCUMENTO", "Número de documento"), ("TF_CHECK_NUM", "Número de cheque"),
                   ("TF_GUID", "GUID de la transacción"), ("TF_NUM", "TF_NUM (fila)"))
MAX_KIT = 500


def _ascii(t):
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode("ascii")


def _ps(t):
    return "'" + str(t).replace("'", "''") + "'"


def _q(nombre):
    partes = [p.strip("[]") for p in str(nombre).split(".") if p.strip()]
    if not partes or any(not re.fullmatch(r"[A-Za-z_][\w$#@ ]{0,127}", p) for p in partes):
        raise ValueError("Nombre de base o tabla no válido: %r" % nombre)
    return ".".join("[%s]" % p for p in partes)


def _lit(v):
    # cambio: siempre como texto; SQL Server lo convierte si la columna es numerica y no rompe si es varchar
    return "N'" + v.replace("'", "''") + "'"


def separar(texto):
    """Números pegados desde Excel, por coma, punto y coma o línea; sin repetidos."""
    return list(dict.fromkeys(x.strip() for x in re.split(r"[\s,;]+", texto or "") if x.strip()))


def url_sender(base, ruta=RUTA_SENDER):
    base = (base or "").strip()
    if not base.lower().startswith(("http://", "https://")):
        raise ValueError("La URL del ApiClient debe empezar por http:// o https://")
    if ruta.rsplit("/", 1)[-1] in base:
        return base
    return base.rstrip("/") + "/" + ruta


def armar_kit(k):
    """Devuelve {"sql_antes", "powershell", "sql_despues", "avisos"}; ValueError si falta algo.
    k: ver DEFECTO. Si 'numeros' está vacío, toma los de TF_ESTADO en 'estados' (hasta 'top')."""
    k = dict(DEFECTO, **{a: b for a, b in k.items() if b is not None})
    for c, n in (("servidor", "el servidor SQL del CAPS"), ("base", "la base"), ("tabla", "la tabla")):
        if not str(k[c]).strip():
            raise ValueError("Falta " + n + ".")
    tabla = _q(k["base"]) + "." + _q(k["tabla"])
    if k["destino"] == "crudo":
        return _kit_crudo(k, tabla)
    integ = k["destino"] == "integraciones"                     # nuevo v1.1
    url = url_sender(k["url"], RUTA_PENDIENTES if integ else RUTA_SENDER)
    por = k["por"] if k["por"] in dict(CAMPOS_BUSQUEDA) else "TF_NUMERO_DOCUMENTO"
    numeros = separar(k["numeros"]) if isinstance(k["numeros"], str) else list(k["numeros"])
    if len(numeros) > MAX_KIT:
        raise ValueError("Son %d: el kit admite hasta %d por envío." % (len(numeros), MAX_KIT))
    estados = [e for e in separar(str(k["estados"])) if re.fullmatch(r"-?\d", e)]
    try:
        top = max(1, min(int(k["top"]), MAX_KIT))
        pausa = max(0, int(k["pausa_ms"]))
        canal = int(k["canal"])
    except (TypeError, ValueError):
        raise ValueError("TOP, pausa y canal deben ser números.")
    if numeros:
        donde = "%s IN (%s)" % (por, ", ".join(_lit(n) for n in numeros))
    elif estados:
        donde = "TF_ESTADO IN (%s)" % ", ".join(estados)
    else:
        raise ValueError("Escribe los números a reenviar o los estados a tomar (1 error, -1 pendiente).")
    cols = "TF_NUM, TF_CHECK_NUM, TF_NUMERO_DOCUMENTO, TF_TIPO_DOCUMENTO, TF_ESTADO, TF_FECHA_ENVIO"

    antes = ["-- 1. Revisar ANTES de enviar. TF_ESTADO: 0 OK (NO reenviar: duplica), 1 error, -1 pendiente.",
             "--    Si esta en -1, el servicio (FiscalXMLSender / Api Integraciones) ya lo va a reintentar solo.",
             "SELECT TOP (%d) %s," % (top, cols),
             "       LEN(CAST(TF_TRAMA_SAT AS nvarchar(max))) AS largo_trama",
             "FROM %s WITH (NOLOCK)" % tabla,
             "WHERE %s" % donde,
             "ORDER BY TF_NUM DESC;",
             "",                                        # nuevo 1.2.5 (MARINA 03/12): TF_ESTADO 0 no es autorizado
             "-- 1b. TF_ESTADO 0 NO es autorizado: los rechazados/errores del ente quedan en 0 con TF_ESTADO_COMPROBANTE.",
             "--     Este kit NO los envia (el servicio no los toma). Motivo en el portal; CR rechazado = consecutivo nuevo.",
             "SELECT TOP (%d) %s, TF_ESTADO_COMPROBANTE, TF_CLAVE_ACCESO" % (top, cols),
             "FROM %s WITH (NOLOCK)" % tabla,
             "WHERE TF_ESTADO = 0 AND (TF_ESTADO_COMPROBANTE LIKE '%rechaz%' OR TF_ESTADO_COMPROBANTE LIKE 'Error%')",
             "ORDER BY TF_NUM DESC;"]

    ps = ["Write-Host 'Teclado: {}[]|$@\\<>~' -ForegroundColor Cyan"]
    if url.lower().startswith("https"):
        ps.append("[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12"
                  + (";[Net.ServicePointManager]::ServerCertificateValidationCallback={$true}" if k["ignorar_ssl"] else ""))
    if not integ or k["basic_8098"]:                    # cambio v1.2.2: el 8098 del lab no pide usuario; solo si se marca
        ps.append("$c=Get-Credential -Message " + ("'Usuario y clave del Api Integraciones (Basic)'" if integ
                                                    else "'Usuario y clave del API (usuario&NEMONICO)'"))
    if not k["win_auth"]:
        ps.append("$d=Get-Credential -Message 'Usuario y clave de SQL Server'")
    ps.append("$k=New-Object Data.SqlClient.SqlConnectionStringBuilder;$k['Data Source']=" + _ps(k["servidor"])
              + ";$k['Initial Catalog']=" + _ps(str(k["base"]).strip("[]")))
    ps.append("$k['Integrated Security']=$true" if k["win_auth"]
              else "$k['User ID']=$d.UserName;$k['Password']=$d.GetNetworkCredential().Password")
    ps.append("$cn=New-Object Data.SqlClient.SqlConnection $k.ConnectionString;$cn.Open();$q=$cn.CreateCommand()")
    if integ:                                           # nuevo v1.1: el servicio reenvia TF_TRAMA_SAT con el mismo numero
        consulta = ("SELECT TOP (%d) TF_NUM FROM %s WITH (NOLOCK) WHERE %s AND TF_ESTADO IN (1, -1) ORDER BY TF_NUM"
                    % (top, tabla, donde))
        ps.append("$q.CommandText=" + _ps(consulta))
        ps.append("$r=$q.ExecuteReader();$t=@();while($r.Read()){$t+=[int]$r[0]};$cn.Close()")
        ps.append('Write-Host "TF_NUM para reprocesar: $($t.Count) (solo estados 1 y -1)" -ForegroundColor Cyan')
        if k["basic_8098"]:
            ps.append("$au=$c.UserName;$ac=$c.GetNetworkCredential().Password")
            ps.append("$h=@{Authorization='Basic '+[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($au+':'+$ac))}")
        else:
            ps.append("$h=@{}")
        ps.append("$u=" + _ps(url) + ";$n=0;$e=0")
        ps.append("for($i=0;$i -lt $t.Count;$i+=%d){$l=@($t[$i..([Math]::Min($i+%d,$t.Count)-1)])" % (LOTE, LOTE))
        ps.append("try{$b=@{ids=$l}|ConvertTo-Json -Compress")
        ps.append("$s=Invoke-RestMethod $u -Method Post -Headers $h -ContentType 'application/json; charset=utf-8' "
                  "-Body ([Text.Encoding]::UTF8.GetBytes($b))")
        ps.append("$m=($s|ConvertTo-Json -Compress -Depth 4)+'';if($m.Length -gt 300){$m=$m.Substring(0,300)};$n+=$l.Count"
                  ';Write-Host "Lote $($l -join \',\') OK $m" -ForegroundColor Green')
        ps.append('}catch{$e+=$l.Count;Write-Host "Lote $($l -join \',\') ERROR $($_.Exception.Message) $($_.ErrorDetails.Message)" -ForegroundColor Red}')
        ps.append("Start-Sleep -Milliseconds %d}" % pausa)
    else:
        consulta = ("SELECT TOP (%d) TF_NUMERO_DOCUMENTO, TF_CHECK_NUM, TF_ESTADO, TF_TRAMA_SAT FROM %s WITH (NOLOCK) "
                    "WHERE %s AND TF_ESTADO <> 0 AND TF_TRAMA_SAT IS NOT NULL ORDER BY TF_NUM" % (top, tabla, donde))
        ps.append("$q.CommandText=" + _ps(consulta))
        ps.append("$r=$q.ExecuteReader();$t=@();while($r.Read()){$t+=,@([string]$r[0],[string]$r[1],[string]$r[2],[string]$r[3])};$cn.Close()")
        ps.append('Write-Host "Para enviar: $($t.Count) (los de TF_ESTADO 0 se saltan)" -ForegroundColor Cyan')
        if k["ofuscar"]:                                     # el ApiClient espera usuario&NEMONICO ofuscado (como FLIP)
            ps.append("function Of($s){$r='';for($i=0;$i -lt $s.Length;$i++){$r+=[string]$s[$i]+($i%2)};"
                      "[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($r))}")
            ps.append("$au=$c.UserName;$ac=$c.GetNetworkCredential().Password;if($au -like '*&*'){$au=Of $au;$ac=Of $ac}")
        else:
            ps.append("$au=$c.UserName;$ac=$c.GetNetworkCredential().Password")
        ps.append("$h=@{Authorization='Basic '+[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($au+':'+$ac))}")
        ps.append("$u=" + _ps(url) + ";$n=0;$e=0")
        ps.append("function V($x,$n){$o=$x.SelectSingleNode('//'+$n);if($o){$o.InnerText}else{''}}")
        ps.append("foreach($f in $t){try{[xml]$x=$f[3];$nd=V $x 'NumeroDocumento';$es=V $x 'Establecimiento';$pu=V $x 'Punto'")
        ps.append("$p=@(@{key='NombreArchivo';value=\"simphony_$es-$pu-$nd.xml\"},@{key='NumeroDocumento';value=$nd},"
                  "@{key='Establecimiento';value=$es},@{key='Punto';value=$pu},@{key='CHECKNUMBER';value=$f[1]},"
                  "@{key='comprimido';value='False'})")
        ps.append("$b=@{tramaIn=$f[3];parametros=$p;canal=%d;procesaOnline=$true}|ConvertTo-Json -Depth 4" % canal)
        ps.append("$s=Invoke-RestMethod $u -Method Post -Headers $h -ContentType 'application/json; charset=utf-8' "
                  "-Body ([Text.Encoding]::UTF8.GetBytes($b))")
        ps.append("$m=($s|ConvertTo-Json -Compress -Depth 4)+'';if($m.Length -gt 160){$m=$m.Substring(0,160)};$n++"
                  ';Write-Host "$($f[0]) (cheque $($f[1])) OK $m" -ForegroundColor Green')
        ps.append('}catch{$e++;Write-Host "$($f[0]) ERROR $($_.Exception.Message) $($_.ErrorDetails.Message)" -ForegroundColor Red}')
        ps.append("Start-Sleep -Milliseconds %d}" % pausa)
    ps.append('Write-Host "TOTAL OK $n ERROR $e" -ForegroundColor Yellow')

    despues = ["-- 2. DESPUES: el resultado lo dice mySatcom (Comprobantes emitidos). fiscalDB solo cambia si el servicio",
               "--    local consulta el estado (ConsultarEstadoComprobante). Para ver como quedo aqui:",
               "SELECT TOP (%d) %s" % (top, cols),
               "FROM %s WITH (NOLOCK)" % tabla,
               "WHERE %s" % donde,
               "ORDER BY TF_NUM DESC;",
               "",
               "-- Alternativa nativa, sin API: dejarlos pendientes para que el servicio los reintente con el mismo numero",
               "-- UPDATE %s SET TF_ESTADO = -1 WHERE %s AND TF_ESTADO = 1;" % (tabla, donde)]

    avisos = []
    if not numeros:
        avisos.append("Sin números: se toman los de TF_ESTADO %s (máximo %d). Revisa primero el SQL 1." % (", ".join(estados), top))
    if integ:
        avisos.append("Api Integraciones: reprocesa por TF_NUM, solo estados 1 y -1, y conserva el numero (SARA 27/11; "
                      "por probar en el lab). El usuario Basic del 8098 esta por confirmar.")
        if ":9040" in url:
            avisos.append("Esa URL parece del ApiClientV5 (9040). Para este destino va la del Api Integraciones (8098).")
    elif ":8098" in url or ":8099" in url:
        avisos.append("Esa URL parece de POS.API / Api Integraciones (8098/8099). El reenvío va al ApiClientV5 "
                      "(normalmente 9040), no a POS.API: reenviar el payload ahí saca un número nuevo.")
    avisos.append("Si fiscalDB está en MySQL (algunas instalaciones de Api Integraciones), este PowerShell no sirve: "
                  "usa el SQL en MySQL Workbench y el UPDATE de la alternativa nativa.")
    textos = "\n".join(antes + ps + despues)
    raros = sorted({c for c in textos if ord(c) > 126})
    if raros:
        avisos.append("Se quitaron caracteres no ASCII (" + " ".join(raros) + "): revisa servidor, tabla y números.")
    return {"sql_antes": _ascii("\n".join(antes)), "powershell": _ascii("\n".join(ps)),
            "sql_despues": _ascii("\n".join(despues)), "avisos": avisos}


def _kit_crudo(k, tabla):
    """nuevo v1.2: el cheque no llego a requerimiento (fallo el XSLT o un mapeo): no hay fila en TRANSACCION_FE ni
    secuencial gastado, solo el payload de Oracle en disco (NoAuthorizedPayloads). Se corrige el mapeo y se reenvia
    ese payload a /api/Harmony/<pais>: entra como transaccion nueva y toma el siguiente numero (SARA 27/11 9:14 pm).
    Protecciones: ensayo por defecto; se salta el cheque si ya hay fila en TRANSACCION_FE (ese va por
    ProcesarComprobantesPendientes); los enviados se copian a Reenviados y no se vuelven a mandar."""
    pais = k["pais"] if k["pais"] in PAISES_HARMONY else None
    if not pais:
        raise ValueError("País no válido: " + ", ".join(PAISES_HARMONY))
    carpeta = str(k["carpeta"] or "").strip().rstrip("\\")
    if not carpeta:
        raise ValueError("Falta la carpeta de los payloads crudos.")
    url = url_sender(k["url"], "api/Harmony/" + pais)
    cheques = [c for c in (separar(k["numeros"]) if isinstance(k["numeros"], str) else list(k["numeros"]))]
    if any(not re.fullmatch(r"[\w.-]{1,40}", c) for c in cheques):
        raise ValueError("Los números de cheque solo pueden tener letras, números, punto y guion.")
    if len(cheques) > MAX_KIT:
        raise ValueError("Son %d: el kit admite hasta %d por envío." % (len(cheques), MAX_KIT))
    try:
        top = max(1, min(int(k["top"]), MAX_KIT))
        pausa = max(0, int(k["pausa_ms"]))
    except (TypeError, ValueError):
        raise ValueError("Máximo y pausa deben ser números.")
    ensayo = bool(k["ensayo"])

    antes = ["-- 1. Revisar ANTES: estos cheques NO deben tener fila (si la tienen, ya hay requerimiento:",
             "--    usa el destino Api Integraciones / ProcesarComprobantesPendientes, NO el payload crudo).",
             "SELECT TF_NUM, TF_CHECK_NUM, TF_GUID, TF_NUMERO_DOCUMENTO, TF_ESTADO, TF_FECHA_ENVIO",
             "FROM %s WITH (NOLOCK)" % tabla,
             ("WHERE TF_CHECK_NUM IN (%s)" % ", ".join(_lit(c) for c in cheques)) if cheques
             else "WHERE TF_FECHA_ENVIO >= DATEADD(day, -3, GETDATE())   -- sin cheques: lo de los ultimos 3 dias",
             "ORDER BY TF_NUM DESC;"]

    ps = ["Write-Host 'Teclado: {}[]|$@\\<>~' -ForegroundColor Cyan"]
    ps.append("$dir=" + _ps(carpeta) + ";$ens=" + ("$true" if ensayo else "$false")
              + ";$filtro=@(" + ",".join(_ps(c) for c in cheques) + ")")
    ps.append("if(-not(Test-Path $dir)){Write-Host \"No existe $dir (revisa WebService_NoProcessPayloads_Path en appsettings.json)\" -ForegroundColor Red;return}")
    ps.append("$hecho=Join-Path $dir 'Reenviados';New-Item -ItemType Directory -Force $hecho|Out-Null")
    if ensayo or not k["basic_8098"]:                  # cambio v1.2.2: sin ventana de usuario salvo que se marque
        ps.append("$h=@{}")
    else:
        ps.append("$c=Get-Credential -Message 'Usuario y clave del Api Integraciones (Basic; si no pide, Cancelar)'")
        ps.append("$h=@{};if($c){$h=@{Authorization='Basic '+[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("
                  "$c.UserName+':'+$c.GetNetworkCredential().Password))}}")
    if not k["win_auth"]:
        ps.append("$d=Get-Credential -Message 'Usuario y clave de SQL Server'")
    ps.append("$k=New-Object Data.SqlClient.SqlConnectionStringBuilder;$k['Data Source']=" + _ps(k["servidor"])
              + ";$k['Initial Catalog']=" + _ps(str(k["base"]).strip("[]")))
    ps.append("$k['Integrated Security']=$true" if k["win_auth"]
              else "$k['User ID']=$d.UserName;$k['Password']=$d.GetNetworkCredential().Password")
    ps.append("$cn=New-Object Data.SqlClient.SqlConnection $k.ConnectionString;$cn.Open()")
    ps.append("function Existe($ch){$q=$cn.CreateCommand();$q.CommandText=" + _ps(
        "SELECT TOP (1) CAST(TF_ESTADO AS varchar(5)) + ' ' + ISNULL(CAST(TF_NUMERO_DOCUMENTO AS varchar(40)),'') "
        "FROM %s WITH (NOLOCK) WHERE TF_CHECK_NUM = @c ORDER BY TF_NUM DESC" % tabla)
              + ";[void]$q.Parameters.AddWithValue('@c',$ch);$q.ExecuteScalar()}")
    ps.append("$u=" + _ps(url) + ";$n=0;$e=0;$s0=0;$i=0")
    ps.append("$fs=Get-ChildItem $dir -File|Where-Object{-not(Test-Path (Join-Path $hecho $_.Name))}|Sort-Object LastWriteTime")
    ps.append("foreach($f in $fs){if($i -ge %d){break};$x=[IO.File]::ReadAllText($f.FullName)" % top)
    ps.append("$m=[regex]::Match($x,'(?:name|field)=\"Check(?:Number|Num)\"[^>]*?value=\"([^\"]+)\"');"   # cambio v1.2.1: formato real field=/type=
              "if(-not $m.Success){$m=[regex]::Match($x,'<Check\\b[^>]*?\\sCheckNum(?:ber)?=\"([^\"]+)\"')};"
              "$ch=if($m.Success){$m.Groups[1].Value}else{''}")
    ps.append("if(-not $ch){$i++;$s0++;Write-Host \"$($f.Name): no encuentro CheckNumber, se salta (revisalo a mano)\" -ForegroundColor DarkYellow;continue}")   # cambio v1.2.1: se avisa aunque haya filtro
    ps.append("if($filtro.Count -and $filtro -notcontains $ch){continue};$i++")
    ps.append("$ya=Existe $ch;if($ya){$s0++;Write-Host \"$($f.Name) cheque $ch YA tiene fila (estado/numero $ya): va por ProcesarComprobantesPendientes, se salta\" -ForegroundColor DarkYellow;continue}")
    ps.append("if($ens){$n++;Write-Host \"ENSAYO $($f.Name) cheque $ch -> se mandaria a $u\" -ForegroundColor Cyan;continue}")
    # cambio v1.2.3: /api/Harmony/<pais> recibe multipart/form-data (campo payloadSatcom); por JSON llega nulo y responde 200 vacio
    ps.append("try{$bd=[guid]::NewGuid().ToString('N');$b=\"--$bd`r`nContent-Disposition: form-data; name=`\"payloadSatcom`\"`r`n"
              "Content-Type: text/plain; charset=utf-8`r`n`r`n$x`r`n--$bd--`r`n\"")
    ps.append("$r=Invoke-RestMethod $u -Method Post -Headers $h -ContentType \"multipart/form-data; boundary=$bd\" "
              "-Body ([Text.Encoding]::UTF8.GetBytes($b))")
    ps.append("$t=if($r -is [xml]){$r.OuterXml}elseif($r -is [string]){$r}else{($r|ConvertTo-Json -Compress -Depth 6)+''}")
    ps.append("if(-not $r -or $t.Trim() -in @('','\"\"','{}','null','[]')){throw 'el API respondio 200 vacio: no proceso el payload (revisa que vaya como formulario, mapeos/XSLT/emisor)'}")   # cambio v1.2.1
    ps.append("$rc=[regex]::Match($t,'OraPayloadResponseCode(?:>|\"\\s*:\\s*\"?)(\\d+)').Groups[1].Value;"                       # nuevo v1.2.3: leer el rechazo
              "$rr=[regex]::Match($t,'OraPayloadResponseRejectReason(?:>|\"\\s*:\\s*\")([^<\"]*)').Groups[1].Value;"
              "if($rr.Trim()){throw \"el API rechazo (codigo $rc): $rr\"}")
    ps.append("$n++;if($t.Length -gt 200){$t=$t.Substring(0,200)}"
              ";Copy-Item $f.FullName $hecho;Write-Host \"$($f.Name) cheque $ch OK codigo $rc\" -ForegroundColor Green")
    ps.append('}catch{$e++;Write-Host "$($f.Name) cheque $ch ERROR $($_.Exception.Message) $($_.ErrorDetails.Message)" -ForegroundColor Red}')
    ps.append("Start-Sleep -Milliseconds %d}" % pausa)
    ps.append("$cn.Close()")
    ps.append('Write-Host "TOTAL ' + ("ENSAYO (no se envio nada) " if ensayo else "") + 'OK $n ERROR $e SALTADOS $s0" -ForegroundColor Yellow')

    despues = ["-- 2. DESPUES: cada cheque reenviado debe tener ahora su fila, con numero NUEVO (el siguiente del",
               "--    secuencial: es correcto, ese cheque nunca tuvo numero).",
               "SELECT TF_NUM, TF_CHECK_NUM, TF_GUID, TF_NUMERO_DOCUMENTO, TF_ESTADO, TF_FECHA_ENVIO",
               "FROM %s WITH (NOLOCK)" % tabla,
               ("WHERE TF_CHECK_NUM IN (%s)" % ", ".join(_lit(c) for c in cheques)) if cheques
               else "WHERE TF_FECHA_ENVIO >= DATEADD(hour, -1, GETDATE())",
               "ORDER BY TF_NUM DESC;"]
    avisos = ["Payload crudo: primero corrige el mapeo o el XSLT que fallo; si no, vuelve a fallar igual.",
              "Si el 200 viene vacio, el API no proceso el payload: el kit lo cuenta como ERROR y no lo mueve a Reenviados.",
              "Entra como transaccion nueva y toma el SIGUIENTE numero del secuencial (ese cheque nunca tuvo uno)."]
    avisos.append("ENSAYO: solo lista lo que mandaria. Desmarca 'Ensayo' para enviar de verdad."
                  if ensayo else "ENVIO REAL: cada payload se manda a %s y se copia a Reenviados\\." % url)
    if ":9040" in url:
        avisos.append("Esa URL parece del ApiClientV5 (9040). El payload crudo va al Api Integraciones (8098).")
    avisos.append("En Api Integraciones 2.5.1.1 el servicio NO guarda en disco el payload que falla antes del secuencial "
                  "(probado en el lab 27/11): la carpeta es la que tenga los crudos (copia de Simphony/Harmony u otra).")
    textos = "\n".join(antes + ps + despues)
    raros = sorted({c for c in textos if ord(c) > 126})
    if raros:
        avisos.append("Se quitaron caracteres no ASCII (" + " ".join(raros) + "): revisa carpeta, servidor y cheques.")
    return {"sql_antes": _ascii("\n".join(antes)), "powershell": _ascii("\n".join(ps)),
            "sql_despues": _ascii("\n".join(despues)), "avisos": avisos}


# ======================================================================= ventana
def gui(sin_animacion=False, numeros=""):           # 1.2.6: numeros = lo que ya detectó «Simphony: reenviar o reprocesar»
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                                   QMainWindow, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import satcom_theme as ST
    except Exception:
        ST = None
    app = QApplication.instance() or QApplication(sys.argv)
    QSS = """
    QWidget { font-size: 13px; }
    #titulo { font-size: 26px; font-weight: 600; }
    #suave { color: gray; }
    QPlainTextEdit { font-family: Consolas, 'Cascadia Mono', monospace; font-size: 12px; }
    """
    QSS_TEMA = """
    QComboBox, QSpinBox { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 6px 10px; min-height: 18px; }
    QComboBox:hover, QSpinBox:hover { border-color: @line_fuerte; }
    QComboBox:focus, QComboBox:on, QSpinBox:focus { border-color: @accent; }
    QComboBox::drop-down { border: none; width: 22px; }
    QComboBox QAbstractItemView { background: @surface2; border: 1px solid @line_fuerte; outline: none;
                                  selection-background-color: @accent_soft; selection-color: @ink_alto; }
    QSpinBox::up-button, QSpinBox::down-button { width: 0; border: none; }
    QTabWidget::pane { border: 1px solid @line; border-radius: 12px; background: @surface; top: -1px; }
    QTabBar::tab { background: transparent; color: @muted; border: 1px solid transparent; border-radius: 14px;
                   padding: 6px 14px; margin: 0 6px 6px 0; font-weight: 500; }
    QTabBar::tab:hover { color: @ink; }
    QTabBar::tab:selected { background: @accent_soft; color: @accent_hover; border-color: @accent; font-weight: 600; }
    """
    if ST:
        ST.preparar(app)
        if sin_animacion and hasattr(ST, "poner_animaciones"):
            pass
        app.setStyleSheet(ST.hoja(QSS + QSS_TEMA))
    else:
        app.setStyleSheet(QSS)

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Reenvío Simphony  v%s" % VERSION)
            w = QWidget()
            self.setCentralWidget(w)
            col = QVBoxLayout(w)
            col.setContentsMargins(28, 20, 28, 14)
            col.addWidget(QLabel("Reenvío Simphony", objectName="titulo"))
            col.addWidget(QLabel("Arma el SQL y el PowerShell para reenviar desde el CAPS los comprobantes de "
                                 "fiscalDB.TRANSACCION_FE (Api Integraciones o ApiClientV5), sin sacar números nuevos.", objectName="suave"))
            arriba = QHBoxLayout()
            f1, f2 = QFormLayout(), QFormLayout()
            self.e_srv = QLineEdit(DEFECTO["servidor"])
            self.c_win = QCheckBox("Autenticación de Windows")
            self.c_win.setChecked(True)
            self.e_base = QLineEdit(DEFECTO["base"])
            self.e_tabla = QLineEdit(DEFECTO["tabla"])
            self.e_url = QLineEdit(DEFECTO["url"])
            self.e_url.setToolTip("ApiClientV5 (normalmente 9040). Se completa con /" + RUTA_SENDER)
            self.c_dest = QComboBox()                                   # nuevo v1.1
            for c, n in DESTINOS:
                self.c_dest.addItem(n, c)

            def ver_fila(f, w, ver):                                          # nuevo v1.2 (Qt < 6.4 no tiene setRowVisible)
                if hasattr(f, "setRowVisible"):
                    f.setRowVisible(w, ver)
                else:
                    w.setVisible(ver)
                    if f.labelForField(w):
                        f.labelForField(w).setVisible(ver)

            def cambio_destino(_=0):
                d = self.c_dest.currentData()
                if self.e_url.text().strip() in URL_DESTINO.values() or not self.e_url.text().strip():
                    self.e_url.setText(URL_DESTINO[d])
                self.s_canal.setEnabled(d == "apiclient")
                self.c_of.setEnabled(d == "apiclient")
                cru = d == "crudo"                                          # nuevo v1.2
                for w in (self.c_pais, self.e_carp, self.c_ens):
                    ver_fila(f1, w, cru)
                ver_fila(f1, self.c_basic, d in ("crudo", "integraciones"))
                for w in (self.c_por, self.e_est, self.s_canal, self.c_of):
                    ver_fila(f2, w, not cru)
                self.e_num.setPlaceholderText(
                    "Números de cheque (CheckNumber), uno por línea o separados por coma.\nVacío = todos los payloads "
                    "de la carpeta que no se hayan reenviado." if cru else
                    "Pega los números (uno por línea o separados por coma).\nVacío = los que estén en error o pendientes.")
            self.c_dest.currentIndexChanged.connect(cambio_destino)
            f1.addRow("Destino", self.c_dest)
            f1.addRow("Servidor SQL del CAPS", self.e_srv)
            f1.addRow("", self.c_win)
            f1.addRow("Base", self.e_base)
            f1.addRow("Tabla", self.e_tabla)
            f1.addRow("URL del destino", self.e_url)
            self.c_pais = QComboBox()                                   # nuevo v1.2: solo para el payload crudo
            for c in PAISES_HARMONY:
                self.c_pais.addItem(c, c)
            self.e_carp = QLineEdit(CARPETA_CRUDOS)
            self.e_carp.setToolTip("WebService_NoProcessPayloads_Path del appsettings.json del Api Integraciones")
            self.c_ens = QCheckBox("Ensayo: solo listar, no enviar")
            self.c_ens.setChecked(True)
            f1.addRow("País (ruta Harmony)", self.c_pais)
            f1.addRow("Carpeta de payloads", self.e_carp)
            f1.addRow("", self.c_ens)
            self.c_basic = QCheckBox("El Api Integraciones pide usuario (Basic)")      # nuevo v1.2.2
            self.c_basic.setToolTip("En el lab el 8098 no lo pide; marcalo solo si responde 401")
            f1.addRow("", self.c_basic)
            self.c_por = QComboBox()
            for c, n in CAMPOS_BUSQUEDA:
                self.c_por.addItem(n, c)
            self.e_num = QPlainTextEdit()
            self.e_num.setPlaceholderText("Pega los números (uno por línea o separados por coma).\n"
                                          "Vacío = los que estén en error o pendientes.")
            self.e_num.setMaximumHeight(90)
            self.e_est = QLineEdit(DEFECTO["estados"])
            self.e_est.setToolTip("Sin números: TF_ESTADO a tomar (1 error, -1 pendiente)")
            self.s_canal = QSpinBox()
            self.s_canal.setRange(-1, 999)
            self.s_canal.setValue(DEFECTO["canal"])
            self.s_top = QSpinBox()
            self.s_top.setRange(1, MAX_KIT)
            self.s_top.setValue(DEFECTO["top"])
            self.c_of = QCheckBox("Ofuscar usuario&&NEMONICO (como FLIP)")
            self.c_of.setChecked(True)
            f2.addRow("Buscar por", self.c_por)
            f2.addRow("Números", self.e_num)
            f2.addRow("Estados (sin números)", self.e_est)
            f2.addRow("Canal", self.s_canal)
            f2.addRow("Máximo", self.s_top)
            f2.addRow("", self.c_of)
            self.c_dest.setCurrentIndex(0)
            cambio_destino()
            arriba.addLayout(f1, 1)
            arriba.addSpacing(24)
            arriba.addLayout(f2, 1)
            col.addLayout(arriba)
            fila = QHBoxLayout()
            b = QPushButton("Armar el kit", objectName="primario")
            b.clicked.connect(self.armar)
            fila.addWidget(b)
            self.l_aviso = QLabel("", objectName="suave")
            self.l_aviso.setWordWrap(True)
            fila.addWidget(self.l_aviso, 1)
            col.addLayout(fila)
            self.tabs = QTabWidget()
            self.textos = {}
            for clave, nombre in (("sql_antes", "1 · SQL: revisar"), ("powershell", "2 · PowerShell: enviar"),
                                  ("sql_despues", "3 · SQL: después")):
                p = QWidget()
                pc = QVBoxLayout(p)
                t = QPlainTextEdit(readOnly=True)
                self.textos[clave] = t
                pc.addWidget(t)
                c = QPushButton("Copiar", objectName="secundario")
                c.clicked.connect(lambda _=False, t=t: (QApplication.clipboard().setText(t.toPlainText()),
                                                        self.l_aviso.setText("Copiado.")))
                pc.addWidget(c, 0, Qt.AlignmentFlag.AlignRight)
                self.tabs.addTab(p, nombre)
            col.addWidget(self.tabs, 1)
            firma = QLabel("Powered by: Julian Arroyave", objectName="suave")
            col.addWidget(firma, 0, Qt.AlignmentFlag.AlignRight)
            if ST:
                ST.pulir(self)

        def armar(self):
            try:
                kit = armar_kit(dict(servidor=self.e_srv.text(), win_auth=self.c_win.isChecked(), base=self.e_base.text(),
                                     tabla=self.e_tabla.text(), url=self.e_url.text(), numeros=self.e_num.toPlainText(),
                                     por=self.c_por.currentData(), estados=self.e_est.text(), canal=self.s_canal.value(),
                                     top=self.s_top.value(), ofuscar=self.c_of.isChecked(),
                                     destino=self.c_dest.currentData(), pais=self.c_pais.currentData(),
                                     carpeta=self.e_carp.text(), ensayo=self.c_ens.isChecked(),
                                     basic_8098=self.c_basic.isChecked()))
            except ValueError as ex:
                self.l_aviso.setText(str(ex))
                return
            for clave, t in self.textos.items():
                t.setPlainText(kit[clave])
            self.l_aviso.setText("  ·  ".join(kit["avisos"]))
            self.tabs.setCurrentIndex(0)

    v = Ventana()
    if numeros:                                          # 1.2.6: viene de «Simphony: reenviar o reprocesar»
        v.e_num.setPlainText(numeros)
        if all(re.fullmatch(r"\d{1,9}", x) for x in separar(numeros)):     # cheques sueltos: buscar por cheque
            i = v.c_por.findData("TF_CHECK_NUM") if hasattr(v, "c_por") else -1
            if i >= 0:
                v.c_por.setCurrentIndex(i)
    v.resize(1100, 760)
    v.showMaximized()
    return app, v


def main(argv=None):
    ap = argparse.ArgumentParser(description="Kit de reenvío de comprobantes de Simphony (fiscalDB -> ApiClientV5)")
    ap.add_argument("--numeros", help="números separados por coma (vacío = por estado)")
    ap.add_argument("--por", choices=[c for c, _ in CAMPOS_BUSQUEDA], default="TF_NUMERO_DOCUMENTO")
    ap.add_argument("--estados", default="1,-1")
    ap.add_argument("--servidor", default="localhost")
    ap.add_argument("--destino", choices=[c for c, _ in DESTINOS], default="apiclient")
    ap.add_argument("--url", default=None)
    ap.add_argument("--pais", choices=PAISES_HARMONY, default="col")              # nuevo v1.2 (destino crudo)
    ap.add_argument("--carpeta", default=CARPETA_CRUDOS)
    ap.add_argument("--enviar", action="store_true", help="destino crudo: enviar de verdad (sin esto es ensayo)")
    ap.add_argument("--basic", action="store_true", help="el Api Integraciones (8098) pide usuario: abre Get-Credential")
    ap.add_argument("--canal", type=int, default=202)
    ap.add_argument("--sql-auth", action="store_true", help="usuario y clave de SQL en vez de Windows")
    ap.add_argument("--sin-animacion", action="store_true")
    ap.add_argument("--ventana-con", default=None, help="abre la ventana con estos números ya escritos (1.2.6)")
    a = ap.parse_args(argv)
    if a.ventana_con is not None:                        # 1.2.6: «Reenvío avanzado…» desde el Reprocesador Simphony
        app, _v = gui(a.sin_animacion, a.ventana_con)
        return app.exec()
    if a.numeros is None and not any(x.startswith(("--estados", "--destino")) for x in (argv or sys.argv[1:])):   # cambio v1.2.1: --destino tambien imprime el kit
        app, _v = gui(a.sin_animacion)
        return app.exec()
    try:
        kit = armar_kit(dict(numeros=a.numeros or "", por=a.por, estados=a.estados, servidor=a.servidor,
                             canal=a.canal, win_auth=not a.sql_auth, destino=a.destino,
                             url=a.url or URL_DESTINO[a.destino], pais=a.pais,
                             carpeta=a.carpeta, ensayo=not a.enviar, basic_8098=a.basic))
    except ValueError as ex:
        print("Error:", ex)
        return 2
    for clave, titulo in (("sql_antes", "1. SQL (SSMS): revisar"), ("powershell", "2. PowerShell 5.1: enviar"),
                          ("sql_despues", "3. SQL (SSMS): despues")):
        print("=" * 8, titulo, "=" * 8)
        print(kit[clave])
        print()
    for x in kit["avisos"]:
        print("AVISO:", x)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 1 or "--ventana-con" in sys.argv:   # v1.1: la ventana pide la clave (1.2.6: también --ventana-con)
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import satcom_theme as _acceso
        except ImportError:
            sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
        _acceso.exigir_clave_o_salir("Reenvío Simphony")
    sys.exit(main())
