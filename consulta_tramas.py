# -*- coding: utf-8 -*-
"""Generador de la consulta SQL de tramas FLIP desofuscadas (solo lectura).

Recibe una lista de numeros de comprobante (pegada tal cual: con prefijo o sin el, con comillas,
comas, saltos...) y arma un T-SQL para SSMS que trae de dbo.log_tramas_flip la trama ya desofuscada
(Base64 + GZip -> JSON). Este modulo NO se conecta a ninguna base: solo produce texto.
Requiere SQL Server 2016+ (compatibilidad 130) por DECOMPRESS.
"""
import re

VERSION = "1.0"
_SEPARADORES = re.compile(r"[\r\n,;\t]+")
_SOLO_VALIDOS = re.compile(r"[^A-Z0-9-]")
_BASE_VALIDA = re.compile(r"^[A-Za-z0-9_]+$")
CORTO_MAX = 4          # un nucleo de este largo o menos coincide con muchas filas


def _limpiar(texto):
    t = str(texto or "").strip().strip("'\"`").strip()
    return _SOLO_VALIDOS.sub("", t.upper())


def leer_lista(texto):
    """Separa por salto de linea, coma, punto y coma o tab; limpia comillas y espacios; MAYUSCULAS;
    solo letras, digitos y guion; sin vacios ni repetidos (conserva el orden)."""
    vistos, salida = set(), []
    for trozo in _SEPARADORES.split(str(texto or "")):
        # tambien separa por espacios internos: "A B" son dos numeros
        for p in trozo.split():
            n = _limpiar(p)
            if n and n not in vistos:
                vistos.add(n)
                salida.append(n)
    return salida


def nucleo(numero):
    """Sin prefijo de letras ni ceros a la izquierda: 'JWH000174025' -> '174025'.
    Si trae guiones (001-FE-01-6642) se deja completo, solo en mayusculas."""
    n = _limpiar(numero)
    if "-" in n:
        return n
    sin = re.sub(r"^[A-Z]+", "", n).lstrip("0")
    if sin:
        return sin
    if n and set(n) == {"0"}:
        return "0"
    return n.lstrip("0") or n


def _es_corto(n):
    return len(re.sub(r"\D", "", n)) <= CORTO_MAX


def _bloques(filas, trozo):
    trozo = max(1, int(trozo or 1000))
    partes = []
    for i in range(0, len(filas), trozo):
        grupo = filas[i:i + trozo]
        vals = ",\n".join("(%s)" % ",".join(f) for f in grupo)
        partes.append("SELECT n, pedido, corto, ord FROM (VALUES\n%s\n) v(n, pedido, corto, ord)" % vals)
    return "\nUNION ALL\n".join(partes)


def armar_consulta(numeros, base="sat_logging", modo="flexible", ultimo_intento=False, trozo=1000):
    """T-SQL de solo lectura. modo 'exacto' = igualdad; 'flexible' = LIKE '%' + nucleo."""
    if not _BASE_VALIDA.match(str(base or "")):
        raise ValueError("Nombre de base no valido")
    if modo not in ("exacto", "flexible"):
        raise ValueError("modo debe ser 'exacto' o 'flexible'")
    lista = []
    for x in numeros or []:
        n = _limpiar(x)
        if n and n not in lista:
            lista.append(n)
    if not lista:
        raise ValueError("No hay numeros de comprobante")
    filas = []
    for i, n in enumerate(lista, 1):
        clave = nucleo(n) if modo == "flexible" else n
        filas.append(("'%s'" % clave, "'%s'" % n, "1" if (modo == "flexible" and _es_corto(clave)) else "0", str(i)))
    if modo == "exacto":
        union = "l.numero_comprobante = k.n"
        como = "CASE WHEN l.numero_comprobante IS NULL THEN 'sin coincidencia' ELSE 'exacta' END"
    else:
        union = "l.numero_comprobante LIKE '%' + k.n"
        como = ("CASE WHEN l.numero_comprobante IS NULL THEN 'sin coincidencia' "
                "WHEN l.numero_comprobante = k.pedido THEN 'exacta' ELSE 'por el final del numero' END")
    cuenta = "COUNT(l.numero_comprobante) OVER (PARTITION BY k.pedido)"
    filtro = "WHERE rn = 1\n" if ultimo_intento else ""
    return (
        "-- Tramas FLIP desofuscadas de %d comprobante(s) (solo lectura, modo %s%s)\n"
        "-- Requiere SQL Server 2016+ (compatibilidad 130). No modifica datos.\n"
        "USE %s;\n\n"
        ";WITH k(n, pedido, corto, ord) AS (\n%s\n)\n"
        "SELECT x.comprobante, x.numero_comprobante, x.id_externo, x.estado, x.detalle_proceso, x.fecha_in,\n"
        "  x.trama_texto, x.como_coincidio, x.filas_encontradas, x.aviso\nFROM (\n"
        "SELECT k.pedido AS comprobante, l.numero_comprobante, l.id_externo, l.estado, l.detalle_proceso, l.fecha_in,\n"
        "  (SELECT CASE WHEN LTRIM(l.trama) LIKE '{%%' THEN CAST(l.trama AS varchar(max))\n"
        "          ELSE CAST(DECOMPRESS(SUBSTRING(b.bin, 5, 2147483647)) AS varchar(max))\n"
        "     END AS [processing-instruction(json)] FOR XML PATH(''), TYPE) AS trama_texto,\n"
        "  %s AS como_coincidio,\n"
        "  %s AS filas_encontradas,\n"
        "  CASE WHEN k.corto = 1 AND %s > 1 THEN 'AVISO: numero corto, coincide con varias filas' ELSE '' END AS aviso,\n"
        "  ROW_NUMBER() OVER (PARTITION BY k.pedido ORDER BY l.fecha_in DESC) AS rn,\n"
        "  k.ord\n"
        "FROM k\n"
        "LEFT JOIN dbo.log_tramas_flip l WITH (NOLOCK)\n"
        "  ON %s\n"
        "OUTER APPLY (\n"
        "  SELECT CASE WHEN LTRIM(l.trama) NOT LIKE '{%%' THEN\n"
        "    CAST(N'' AS xml).value('xs:base64Binary(sql:column(\"l.trama\"))','varbinary(max)') END AS bin\n"
        ") b\n"
        ") x\n"
        "%s"
        "ORDER BY x.ord, x.fecha_in DESC;\n"
    ) % (len(lista), modo, ", ultimo intento" if ultimo_intento else "", base,
         _bloques(filas, trozo), como, cuenta, cuenta, union, filtro)
