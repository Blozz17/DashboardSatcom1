-- Piezas de la consulta de referencia de Julian (desofuscar tramas FLIP, solo lectura).
-- Numeros de ejemplo inventados. La prueba verifica que el generador conserve estas piezas.
USE sat_logging;

;WITH k(n) AS (
  SELECT n FROM (VALUES
('JWH100001'),('JWH100002'),('JWH100003')
  ) v(n)
)
SELECT k.n AS comprobante, l.numero_comprobante, l.id_externo, l.estado, l.detalle_proceso,
  (SELECT CASE WHEN LTRIM(l.trama) LIKE '{%' THEN CAST(l.trama AS varchar(max))
          ELSE CAST(DECOMPRESS(SUBSTRING(b.bin, 5, 2147483647)) AS varchar(max))
     END AS [processing-instruction(json)] FOR XML PATH(''), TYPE) AS trama_texto
FROM k
LEFT JOIN dbo.log_tramas_flip l WITH (NOLOCK)
  ON l.numero_comprobante LIKE '%' + k.n
OUTER APPLY (
  SELECT CASE WHEN LTRIM(l.trama) NOT LIKE '{%' THEN
    CAST(N'' AS xml).value('xs:base64Binary(sql:column("l.trama"))','varbinary(max)') END AS bin
) b
ORDER BY k.n;
