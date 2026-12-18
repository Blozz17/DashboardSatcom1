-- 3_borrar_carga.sql  ·  Quita SOLO lo que cargó 1_carga_logs.sql (marca [carga_log] en detalle_proceso)
USE sat_logging;
SELECT COUNT(*) a_borrar FROM dbo.log_tramas_flip WHERE detalle_proceso LIKE '%[[]carga_log %';
BEGIN TRAN;
DELETE FROM dbo.log_tramas_flip WHERE detalle_proceso LIKE '%[[]carga_log %';
PRINT 'Borradas: ' + CAST(@@ROWCOUNT AS varchar(10)) + '  -> revisa y ejecuta COMMIT (o ROLLBACK)';
-- COMMIT;
-- ROLLBACK;
