-- lab_secuencial_scol_fe.sql (2026-11-30 14:58)
-- Secuencial de SCOL (Colombia, NIT 9015185272) para factura 01, establecimiento 001, punto FE, prefijo FE (CodigoExterno).
-- Mismo criterio que spfdb_get_secuencial: tipo y establecimiento como numero, punto texto exacto, RUC solo si se pasa.
-- Secuencia = ultimo numero usado en el lab en la serie 100000 (FE100002/03 enviados, FE100004/05 de los casos de prueba):
-- el siguiente que saca es FE100006. FE150001 y FE160001 (pruebas del 27/11, mismo punto) estan mas adelante en la serie.
USE [fiscalDB];
SET XACT_ABORT ON;
BEGIN TRAN;
IF EXISTS (SELECT 1 FROM dbo.SECUENCIALES WHERE TRY_CONVERT(int, CodigoTipo) = 1 AND TRY_CONVERT(int, Establecimiento) = 1 AND Punto = N'FE')
    BEGIN ROLLBACK; RAISERROR('Ya existe un secuencial 01 / 001 / FE.', 16, 1); RETURN; END
INSERT INTO dbo.SECUENCIALES (Tipo, RucEmisor, CodigoTipo, Establecimiento, Punto, EstacionesTrabajo, Secuencia, ValidarRangos,
                              RangoInicioSecuencia, RangoFinSecuencia, RangoInicioFecha, RangoFinFecha, CodigoExterno)
VALUES (N'FACTURA DE VENTA SCOL LAB', N'9015185272', N'01', N'001', N'FE', NULL, 100005, 0, 1, 999999999, '2026-11-30', '2099-12-31', N'FE');
SELECT Id, Tipo, RucEmisor, CodigoTipo, Establecimiento, Punto, Secuencia, ValidarRangos, RangoInicioSecuencia, RangoFinSecuencia, CodigoExterno
FROM dbo.SECUENCIALES WHERE Punto = N'FE';
COMMIT;

-- LIMPIEZA: DELETE FROM [fiscalDB].dbo.SECUENCIALES WHERE Punto = N'FE' AND Tipo = N'FACTURA DE VENTA SCOL LAB';
