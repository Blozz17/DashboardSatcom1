-- 2_verificar_carga.sql  ·  Qué quedó cargado (solo lectura)
-- v2: estado en tu tabla es numérico (smallint), así que aquí no se compara con texto.
--     Los rechazos se reconocen porque llevan el mensaje antes de la marca [carga_log ...].
USE sat_logging;

-- 1) Por día y estado (el estado de lo cargado queda NULL hasta correr 4_estado_real.sql)
SELECT CAST(fecha_in AS date) dia, estado,
       SUM(CASE WHEN detalle_proceso LIKE '[[]carga_log %' THEN 0 ELSE 1 END) con_mensaje_rechazo,
       COUNT(*) filas
FROM dbo.log_tramas_flip WITH (NOLOCK)
WHERE detalle_proceso LIKE '%[[]carga_log %'
GROUP BY CAST(fecha_in AS date), estado ORDER BY 1, 2;

-- 2) Los rechazos (deben ser 11: 9 CHECKOUT con identificación 0 y 2 facturas con Object reference)
SELECT fecha_in, id_externo, numero_comprobante, estado, LEFT(detalle_proceso, 120) detalle
FROM dbo.log_tramas_flip WITH (NOLOCK)
WHERE detalle_proceso LIKE '%[[]carga_log %' AND detalle_proceso NOT LIKE '[[]carga_log %'
ORDER BY fecha_in;

-- 3) La trama se lee bien (desofuscada): hotel, bill y comando de las 5 primeras
SELECT TOP (5) l.fecha_in, l.numero_comprobante,
       JSON_VALUE(j.txt, '$.DocumentInfo.HotelCode') hotel, JSON_VALUE(j.txt, '$.DocumentInfo.BillNo') bill,
       JSON_VALUE(j.txt, '$.DocumentInfo.Command') comando
FROM dbo.log_tramas_flip l WITH (NOLOCK)
CROSS APPLY (SELECT CAST(DECOMPRESS(SUBSTRING(CAST('' AS XML).value('xs:base64Binary(sql:column("l.trama"))', 'varbinary(max)'),
                                              5, 2147483647)) AS varchar(max)) txt) j
WHERE l.detalle_proceso LIKE '%[[]carga_log %' ORDER BY l.fecha_in;

-- 4) Huecos en la numeración FS-01 (deben salir 62458 y 62470)
;WITH n AS (SELECT DISTINCT TRY_CONVERT(int, RIGHT(numero_comprobante, CHARINDEX('-', REVERSE(numero_comprobante)) - 1)) num
            FROM dbo.log_tramas_flip WITH (NOLOCK)
            WHERE detalle_proceso LIKE '%[[]carga_log %' AND numero_comprobante LIKE '001-FS-01-%')
SELECT a.num + 1 AS falta FROM n a
WHERE NOT EXISTS (SELECT 1 FROM n b WHERE b.num = a.num + 1) AND a.num < (SELECT MAX(num) FROM n) ORDER BY 1;
