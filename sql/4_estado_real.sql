-- 4_estado_real.sql  ·  El estado de log_tramas_flip es numérico (smallint): lo cargado quedó con estado NULL.
-- PASO A (solo lectura): qué código usa tu instalación para cada caso. Mándame la captura de este resultado.
USE sat_logging;
SELECT estado, COUNT(*) filas,
       MIN(LEFT(ISNULL(detalle_proceso, ''), 80)) ejemplo_detalle,
       SUM(CASE WHEN ISNULL(numero_comprobante, '') NOT IN ('', '--') THEN 1 ELSE 0 END) con_numero
FROM dbo.log_tramas_flip WITH (NOLOCK)
WHERE ISNULL(detalle_proceso, '') NOT LIKE '%[[]carga_log %'
GROUP BY estado ORDER BY estado;
-- Si hay una tabla o SP que describe los estados, aparece aquí:
SELECT TOP (20) SCHEMA_NAME(o.schema_id) + '.' + o.name objeto, o.type_desc
FROM sys.objects o WHERE o.name LIKE '%estado%' AND o.type IN ('U', 'P', 'FN', 'V') ORDER BY 1;

/* PASO B: cuando sepamos los códigos, pon los valores y quita el comentario.
DECLARE @ok smallint = 1, @error smallint = 2;          -- <- los de tu instalación
BEGIN TRAN;
UPDATE dbo.log_tramas_flip
   SET estado = CASE WHEN detalle_proceso LIKE '[[]carga_log %' THEN @ok ELSE @error END
 WHERE detalle_proceso LIKE '%[[]carga_log %';
PRINT 'Actualizadas: ' + CAST(@@ROWCOUNT AS varchar(10));
-- COMMIT;
-- ROLLBACK;
*/
