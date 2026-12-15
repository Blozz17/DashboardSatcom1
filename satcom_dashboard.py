#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
satcom_dashboard.py - Centro de herramientas de SatcomLa (negro y dorado).

Un solo lugar desde donde abrir cada modulo:

    Doctor de tramas   doctor_tramas.py
    Reprocesos         reproceso_comprobantes.py
    Extractor RX       flip_rx.py
    Tramas             flip_rx.py --modo tramas
    Auditoria de logs  flip_rx.py --modo auditoria
    Rescate FTP        rescate_ftp.py

Cada tarjeta abre su modulo en una ventana aparte (proceso independiente), asi que
puedes tener varios abiertos a la vez y cerrar el dashboard sin que se cierren.

Vistas (arriba, o con Ctrl+1..5):
    Modulos             tarjetas + bandeja inteligente
    Centro de control   KPIs, radar de rechazos por hotel y dia, ultimos logs
    Hoteles             propiedades configuradas y vencimiento de resoluciones
    Checklist           pasos de reproceso por pais (editable en checklists.json)
    Bitacora            historial de lo que hiciste (bitacora.jsonl)

Bandeja inteligente: arrastra a la ventana un log del OFIS Adapter, un RX (.json), una
trama Comprobante_*.xml, una carpeta o VARIOS archivos a la vez. El dashboard dice que
es, muestra el resumen (o una tabla si es un lote) y ofrece abrirlo en el modulo que
corresponde. Ctrl+O abre el selector; "Copiar resumen / tabla" deja el texto listo para un ticket.

Buscador global (arriba a la derecha, o Ctrl+F): escribe un BillNo, IdRequerimiento,
numero fiscal, IdExterno o FiscalFolioId y lo busca en los logs y tramas recientes.

Paleta de comandos: Ctrl+K.   Pantalla completa: F11.   Bandeja del sistema: icono junto al reloj.
Temas: negro y dorado, negro y plata, crema y dorado. Modo escritorio remoto: sin animacion y letra grande.

Para agregar un modulo nuevo sin tocar el codigo, crea modulos.json junto al dashboard:

    [
      {"clave": "bolivia", "nombre": "Reproceso Bolivia", "script": "reproceso_bo.py",
       "descripcion": "Corrige CUF/CUFD y fecha de emision.", "args": [], "icono": "reproceso", "tecla": "5"}
    ]

Una entrada con la misma "clave" que un modulo de fabrica lo reemplaza; "oculto": true lo esconde.
Iconos disponibles: reproceso, rx, tramas, auditoria, generico.

v3.1 (satcom_sesion.py junto al dashboard):
    --portable / PORTABLE.txt   todo lo que escriben las herramientas va a una carpeta de sesión (nada al registro
                                ni a %TEMP%) y "Sanitizar y salir" lo borra al terminar en el servidor del cliente.
    Candado                     solo lectura: ningún módulo hace POST al API ni cambia secuenciales.
    Incidente                   expediente del ticket: los módulos lo prellenan y le agregan evidencias; arma la nota.
    Perfil                      auto-descubrimiento del servidor (servicios, mySatcom.config, SQL y puertos, sin claves).
    Módulos nuevos              Pulso del servidor (9), Mapa de buckets y Conciliador de consecutivos.

Requisito (una sola vez):  pip install PySide6-Essentials
Uso:                       python satcom_dashboard.py
                           python satcom_dashboard.py --sin-animacion   (equipos lentos o por AnyDesk)
"""
import glob
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta

VERSION = "3.10"                                           # (queda 3.10: una prueba existente lo fija) cambio 3.11 02/12/2026 (Julian): inicio por sistema («¿De qué quieres trabajar hoy?»: Opera, Simphony, Micros, Servidor) sin «Más». 3.10 (noche): la tarjeta Pendientes dice cómo quedó la última revisión, aviso urgente 1 vez al día, «Informe del día» en Seguir, trama ofuscada pegada en el buscador, Desofuscador en Más, «¿Qué hago con este rechazo?» en Más. Antes 3.9: rediseño, inicio con Pendientes, Buscar folio, Salud del servidor y Más. Antes 3.8 (01/12/2026): tarjeta Cheques de Micros a mySatcom. Antes 3.7 (30/11/2026): tarjeta Reemisión Costa Rica. Antes 3.6.1: módulo Reenvío Simphony. Antes 3.6: inicio nuevo (bandeja arriba, módulos por grupo, chips de caso y candado, menú Ajustes)
# programa, botón Ctrl+K y Esc de la paleta, carpetas con FLIP-*.xml en la bandeja y el lote, "Auditar el último log",
# config/checklists/bitácora/radar_bd dañados ya no revientan las vistas, el buscador baja un nivel de subcarpetas
# nuevo 07/12/2026 (Julian, caso HRI): tarjeta «Buscar en EnvioTrama» (envio_trama.py 1.0) en Opera y Servidor
# cambio v3.4: tramas cp1252/UTF-16, .xml sueltos en el buscador, --buscar vacío, RX inválido ya no sale "correcta",
# RX suelto en el lote, log sin respuestas queda por revisar
# cambio v3.3: paquete con Reproceso web 2.1, Doctor 1.13 y Diagnóstico 1.6
ORG, APP = "SatcomLa", "Dashboard"

# --------------------------------------------------------------------------
# Modulos de fabrica
# --------------------------------------------------------------------------
MODULOS = [
    dict(clave="pendientes", grupo="reprocesar", corta="Busca lo que quedó mal y lo deja al día",   # nuevo v3.9
         nombre="Pendientes", icono="reproceso", tecla="1",
         script="pendientes.py", args=[],
         descripcion="Detecta solo los comprobantes con error o huecos (BD, API y web), los agrupa por causa, propone "
                     "la corrección de cada país (EC, CR, CO, BO) y aplica todo con un solo OK."),
    dict(clave="brujula", grupo="reprocesar", corta="Pegas el error y te dice qué hacer",   # nuevo 02/12/2026 (Brújula 1.0)
         nombre="¿Qué hago con este rechazo?", icono="doctor", tecla="",
         script="brujula.py", args=[],
         descripcion="Pegas uno o varios mensajes de error y, por cada uno, un semáforo (reenviar ya, corregir primero "
                     "o NO reenviar), si gasta número, los pasos, la herramienta exacta con un botón para abrirla y el "
                     "texto para el cliente. No se conecta a nada."),
    dict(clave="reprocesos", grupo="reprocesar", corta="Tú traes los XML (archivos o carpeta) y salen listos para reenviar",   # n24: nombre y texto (antes «Reprocesos»)
         nombre="Reenviar XML sueltos", icono="reproceso", tecla="1",
         script="reproceso_comprobantes.py", args=[],
         descripcion="Prepara lotes de comprobantes XML para reenviarlos: cambia la fecha de emisión y el "
                     "Timestamp, borra los campos de reproceso, respalda y verifica."),
    dict(clave="rx", grupo="diagnosticar", corta="RX, TX y respuesta de un folio; audita el log",   # cambio v3.6: grupo y texto corto
         nombre="Extractor RX", icono="rx", tecla="2",
         script="flip_rx.py", args=[],
         descripcion="Saca el RX (JSON) y el TX (XML) de los logs del OFIS Adapter por BillNo, FolioNo o "
                     "FiscalFolioId, valida buckets y totales, y audita el log completo al abrirlo (pestaña Auditoría)."),   # cambio v3.1
    dict(clave="tramas", grupo="reprocesar", corta="Arma la trama Satcom desde el RX",   # cambio v3.6: grupo y texto corto
         nombre="Tramas", icono="tramas", tecla="3",
         script="flip_rx.py", args=["--modo", "tramas"],
         descripcion="Arma la trama Satcom (Requerimiento) desde el RX de un folio, crea la config del hotel "
                     "desde tramas autorizadas de mySatcom y las valida en lote."),
    dict(clave="auditoria", grupo="diagnosticar", corta="Valida todos los folios de un log",   # cambio v3.6: grupo y texto corto
         nombre="Auditoría de logs", icono="auditoria", tecla="4", oculto=True,   # cambio v3.1: oculta (redundante)
         script="flip_rx.py", args=["--modo", "auditoria"],
         descripcion="Abre un log y valida todos sus folios de una vez: buckets con mezcla de impuestos, "
                     "totales contra pagos y rechazos del facturador."),
    dict(clave="doctor", grupo="diagnosticar", corta="Por qué la rechazaron y cómo corregirla",   # cambio v3.6: grupo y texto corto
         nombre="Doctor de tramas", icono="doctor", tecla="5",
         script="doctor_tramas.py", args=[],
         descripcion="Diagnostica por qué rechazan una trama (SRI, DIAN, Hacienda, DGI, SIN), revisa que cuadren "
                     "líneas, impuestos, total y pagos, corrige los casos conocidos y arma el informe del ticket."),
    dict(clave="reprocesador", grupo="reprocesar", corta="La trama sale sola de la BD o del log de OPERA; no gasta secuenciales",   # n24: nombre y texto (antes «Reprocesador de tramas»)
         nombre="Reenviar desde la BD o el log", icono="envio", tecla="6",      # v2.7: nuevo módulo
         script="reprocesador_tramas.py", args=[],
         descripcion="Reprocesa tramas FLIP/OPERA Cloud contra el API de mySatcom, desde la base de datos o desde "
                     "el log de OPERA, y deja los secuenciales como estaban."),
    dict(clave="rescate", grupo="servidor", corta="Script para juntar archivos del FTP",   # cambio v3.6: grupo y texto corto
         nombre="Rescate FTP", icono="rescate", tecla="7",                  # v2.8: nuevo módulo
         script="rescate_ftp.py", args=[],
         descripcion="Arma el script PowerShell que ubica archivos en el FTP de mySatcom por fechas o documentos "
                     "y los junta en una carpeta de Descargas."),
    dict(clave="diagnostico", grupo="servidor", corta="Config, puertos, IIS, BD y consecutivos",   # cambio v3.6: grupo y texto corto
         nombre="Diagnóstico y chequeo", icono="diagnostico", tecla="8",      # cambio v3.1: todo junto
         script="diagnostico_mysatcom.py", args=[],
         descripcion="Una conexión (mySatcom.config + BD) y todo junto: config, puertos, servicios / IIS / eventos, "
                     "consecutivos, rechazos y buckets. También consulta el API, descarga XML/PDF y arma scripts SQL."),
    dict(clave="pulso", grupo="servidor", corta="Chequeo integral del servidor",   # cambio v3.6: grupo y texto corto
         nombre="Chequeo del servidor", icono="diagnostico", tecla="9", oculto=True, # v3.1: va en Diagnóstico
         script="diagnostico_mysatcom.py", args=["--pulso"],
         descripcion="Una conexión (mySatcom.config + BD) y todo junto: config, puertos, servicios / IIS / eventos / "
                     "LogError_, bases, consecutivos, rechazos y buckets. Sin el .exe, arma el PowerShell y el T-SQL."),
    dict(clave="buckets", grupo="diagnosticar", corta="TrxCode sin grupo e impuestos mezclados",   # cambio v3.6: grupo y texto corto
         nombre="Mapa de buckets", icono="tramas", tecla="9",                      # v3.1: nuevo
         script="mapa_buckets.py", args=[],
         descripcion="Por hotel, los TrxCode sin grupo FLIP_TRX_BY_GRP, los que cambian de grupo y los buckets de "
                     "impuestos mezclados. Entrega GruposExtra, el mensaje al hotel y el T-SQL equivalente."),
    dict(clave="conciliador", grupo="servidor", corta="Consecutivos y rechazos desde la BD",   # cambio v3.6: grupo y texto corto
         nombre="Conciliador de consecutivos", icono="auditoria", tecla="", oculto=True,   # v3.1: va en Diagnóstico
         script="conciliador.py", args=[],
         descripcion="Cruza log_tramas_flip con sc_emision_documento: números repetidos, folios dobles, huecos, "
                     "números sobre el siguiente y la lista para el reproceso en lote. Incluye rechazos desde la BD."),
    dict(clave="reproceso_web", grupo="reprocesar", corta="Las facturas del ticket desde la web",   # cambio v3.6: grupo y texto corto
         nombre="Reproceso web mySatcom", icono="envio", tecla="0",           # nuevo v3.2
         script="reproceso_web.py", args=[],
         descripcion="Entra a la web de mySatcom, busca las facturas del ticket, lee el error, baja el DTO, lo corrige "
                     "con el Doctor (Bolivia: 1013, CUF/CUFD, hora) y lo carga y reprocesa. Por defecto es ensayo."),
    dict(clave="simphony", grupo="diagnosticar", corta="El cheque de Simphony que no facturó",   # cambio v3.6: grupo y texto corto
         nombre="Revisor de Simphony", icono="diagnostico", tecla="",           # nuevo v3.3
         script="revisor_simphony.py", args=[],
         descripcion="Por qué un cheque de Simphony no facturó: payloads de Harmony (Requests / Responses), mapeos "
                     "de formas de pago, impuestos y cargos de Satcom.POS.API, y el T-SQL de fiscalDB."),
    dict(clave="reenvio_simphony", grupo="reprocesar", corta="Reenviar cheques de Simphony sin número nuevo",   # nuevo v3.6.1
         nombre="Reenvío Simphony", icono="envio", tecla="", oculto=True,   # cambio: va dentro de "Simphony: reenviar o reprocesar" (modulos.json lo muestra)
         script="reenvio_simphony.py", args=[],
         descripcion="Arma el SQL y el PowerShell para reenviar desde el CAPS los comprobantes de fiscalDB.TRANSACCION_FE "
                     "en error o pendientes: por Api Integraciones (ProcesarComprobantesPendientes, por TF_NUM) o por "
                     "ApiClientV5 (TF_TRAMA_SAT). Conserva el número y no gasta secuencial."),
    dict(clave="reprocesador_simphony", grupo="reprocesar", corta="Detecta si cada cheque se reenvía o se reprocesa, y lo hace",   # cambio: junta Reenvío y Reprocesador
         nombre="Simphony: reenviar o reprocesar", icono="envio", tecla="",
         script="reprocesador_simphony.py", args=[],
         descripcion="Pegas cheques, TF_NUM o documentos y mira TRANSACCION_FE: si ya tiene requerimiento completo lo "
                     "reenvía con el mismo número y clave (ProcesarComprobantesPendientes); si no, reprocesa el payload "
                     "(de la BD o de las carpetas del Api Integraciones / POS.API) por /api/Harmony/PruebaV2, manteniendo "
                     "el número o con consecutivo reservado. Desencripta, prueba BD y Swagger. Ensayo y modo prueba por defecto. "
                     "«Reenvío avanzado…» abre Reenvío Simphony con esos cheques (kit SQL + PowerShell para el CAPS o ApiClientV5)."),
    dict(clave="reemision_cr", grupo="reprocesar", corta="Costa Rica: rechazados con consecutivo nuevo",   # nuevo v3.7
         nombre="Reemisión Costa Rica", icono="envio", tecla="",
         script="reemision_cr.py", args=[],
         descripcion="Hacienda no deja reprocesar: lee el Excel del cliente (IdReq, NumeroComprobante, ClaveNumerica), "
                     "revisa que se puedan reemitir, asigna el siguiente consecutivo libre de cada serie con su clave "
                     "nueva y arma los DTO (fecha de hoy, sin campos de autorización) en lotes de 10, uno de testing y uno de "
                     "producción. Lee y avanza el secuencial (fiscalDB en SQL Server o el Sybase del sender por DSN) con "
                     "ensayo y confirmación escrita."),
    dict(clave="micros_carga", grupo="reprocesar", corta="Cheques de Micros que no llegaron: los busca y los relanza",   # nuevo v3.8; n25: sin «Bolivia»
         nombre="Cheques de Micros a mySatcom", icono="envio", tecla="",
         script="micros_carga.py", args=[],
         descripcion="Lee la hoja CHK A CARGAR A MYSATCOM, arma la consulta a DBA.DOCUMENTO de Micros (Interactive SQL o "
                     "ODBC), elige la fila de cada cheque por fecha, empleado e importe, saca factura y CUF, revisa si ya "
                     "está en mySatcom y arma el respaldo y el script para relanzar (DOC_PROCESO_FE 1 a 0)."),
    dict(clave="desofuscador", grupo="diagnosticar", corta="Tramas de log_tramas_flip en JSON legible",   # nuevo v3.10
         nombre="Desofuscador", icono="rx", tecla="", especial="html",
         script="desofuscador.html", args=[],
         descripcion="Pega la columna trama de log_tramas_flip (Base64 + GZip) y la ve como JSON; marca dos y muestra solo "
                     "lo que cambia. Se abre en el navegador y no se conecta a nada. (También: pegar la trama en el buscador.)"),
    dict(clave="diagnostico_sp", grupo="servidor",   # n33 03/12/2026: Diagnóstico de SP (caso HRSJ)
         corta="¿Factura en Consumidor Final o sin detalles? Ejecuta los SP del emisor con el caso, sin guardar nada",
         nombre="Diagnóstico de SP", icono="diagnostico", tecla="",
         script="diagnostico_sp.py", args=[],
         descripcion="Con el comprobante o folio busca el caso en log_tramas_flip, lee qué SP arma cada parte en "
                     "sc_flip_emisor y los ejecuta con ese id_apiclient dentro de una transacción que se deshace "
                     "(ROLLBACK). Marca el que devuelve vacío o falla, avisa del peso de las bases (tope de Express), "
                     "muestra el JSON del caso a pantalla completa y arma los scripts del arreglo para SSMS."),
    dict(clave="envio_trama", grupo="diagnosticar",   # nuevo 07/12/2026 (Julian, caso HRI): Buscar en EnvioTrama 1.0
         corta="El IdComprobante de una factura de EnvioTrama por número, huésped o folio",
         nombre="Buscar en EnvioTrama", icono="rx", tecla="",
         script="envio_trama.py", args=[],
         descripcion="En los hoteles con el servicio Satcom.EnvioTrama (FLIP a mySatcom en la nube): escribes la factura, "
                     "el huésped o el folio y busca en FTP\\Entrada, Procesados y los logs logRoot del servicio. Dice dónde "
                     "está, el ESTADO que respondió mySatcom y el IdComprobante. Solo lee; del config no toma claves."),
]

# nuevo v3.9 (rediseño 02/12/2026): el inicio muestra solo estas tarjetas; las demás van en «Más» (tarjeta y Ctrl+K).
# modulos.json puede sumar otra con "principal": true.
PRINCIPALES = OrderedDict([("pendientes", dict(nombre="Pendientes", tecla="1", grupo="reprocesar")),
                           ("rx", dict(nombre="Buscar folio", tecla="2", grupo="diagnosticar")),
                           ("diagnostico", dict(nombre="Salud del servidor", tecla="3", grupo="servidor"))])
MAS = dict(clave="mas", grupo="servidor", nombre="Más", icono="generico", tecla="4", script="", args=[], especial="mas",
           corta="Las demás herramientas", descripcion="Reenviar XML sueltos, Tramas, Doctor, Reenviar desde la BD o el log, Reproceso web, "
           "Reemisión CR, Cheques de Micros, Simphony, Rescate FTP, Mapa de buckets, Desofuscador, ¿Qué hago con este rechazo?…: un clic y eliges.")
# cambio v3.11: «Más» ya no se muestra en el inicio (queda como clave interna: abrirlo lleva al inicio).

# nuevo v3.11 (Julian, 02/12/2026): el inicio pregunta «¿De qué quieres trabajar hoy?» y agrupa por sistema.
SISTEMAS = OrderedDict([
    ("opera", dict(nombre="Opera (OFIS / FLIP)", tecla="1", icono="rx",
                   corta="Folios de Opera: buscar, ver por qué fallaron y reenviarlos")),
    ("simphony", dict(nombre="Simphony", tecla="2", icono="envio",
                      corta="Cheques del POS Simphony que no facturaron")),
    ("micros", dict(nombre="Micros", tecla="3", icono="reproceso",          # n25 (Julian): no es solo Bolivia
                    corta="Cheques de Micros que no llegaron a mySatcom, de cualquier país")),
    ("servidor", dict(nombre="Servidor y mySatcom", tecla="4", icono="diagnostico",
                      corta="Salud del servidor, consecutivos, FTP y la web")),
])
PARA_TODOS = ("pendientes", "brujula")                  # salen primero en todos los sistemas
_TODOS = tuple(SISTEMAS)
# en qué sistema(s) va cada herramienta (una puede estar en varios); se copia a cada entrada como m["sistemas"]
SISTEMAS_DE = {
    "pendientes": _TODOS, "brujula": _TODOS,
    "rx": ("opera",), "auditoria": ("opera",), "doctor": ("opera", "simphony"), "tramas": ("opera",),
    "reprocesos": ("opera",), "reprocesador": ("opera",), "buckets": ("opera",), "desofuscador": ("opera",),
    "reemision_cr": ("opera",),
    "reproceso_web": ("opera", "micros", "servidor"),
    "simphony": ("simphony",), "reenvio_simphony": ("simphony",), "reprocesador_simphony": ("simphony",),
    "micros_carga": ("micros",),
    "diagnostico": ("servidor",), "pulso": ("servidor",), "conciliador": ("servidor",), "rescate": ("servidor",),
    "diagnostico_sp": ("servidor",),
    "envio_trama": ("opera", "servidor"),                # nuevo 07/12: Buscar en EnvioTrama
}
for _m in MODULOS:
    _m["sistemas"] = SISTEMAS_DE.get(_m["clave"], ("servidor",))
# n23 (Julian): «Reenvío Simphony» se abre desde «Simphony: reenviar o reprocesar» (Reenvío avanzado…) y por Ctrl+K;
# ya no sale como tarjeta aparte en el sistema Simphony
SOLO_PALETA = {"reenvio_simphony": "Reenvío Simphony (avanzado)",
               # n24 (Julian): redundantes, como antes de la v3.11; siguen en Ctrl+K
               "pulso": "Chequeo del servidor · va en Salud del servidor",
               "conciliador": "Conciliador de consecutivos · va en Salud del servidor",
               "auditoria": "Auditoría de logs · va en Buscar folio"}
for _m in MODULOS:
    if _m["clave"] in SOLO_PALETA:
        _m["solo_paleta"] = True
# n24 (Julian): nombres de antes → clave, para que «Seguir donde quedaste» reconozca la bitácora vieja
NOMBRES_ANTES = {"Reprocesos": "reprocesos", "Reprocesador de tramas": "reprocesador"}
BLOQUES = (("diagnosticar", "Ver qué pasó"), ("reprocesar", "Reenviar / reprocesar"), ("servidor", "Servidor"),
           ("otros", "Otras"))


def de_sistema(modulos, sistema):
    """Las herramientas de un sistema: primero Pendientes y «¿Qué hago…?», luego en el orden de MODULOS."""
    lista = [m for m in modulos if sistema in (m.get("sistemas") or ("servidor",)) and m.get("especial") != "mas"
             and not m.get("solo_paleta")]                 # n23: las «avanzadas» solo por Ctrl+K
    return sorted(lista, key=lambda m: (PARA_TODOS.index(m["clave"]) if m["clave"] in PARA_TODOS else len(PARA_TODOS)))

try:                                                     # nuevo v3.1: sesión compartida (portable, candado, incidente)
    import satcom_sesion as SS
except ImportError:
    SS = None

try:                                                     # nuevo 15/12/2026: un solo «Reprocesar» por sistema
    import reprocesar_opciones as RO
except ImportError:
    RO = None
try:                                                     # nuevo 15/12/2026: recomendador (solo Escritorio; en Servidor no existe)
    import recomendador as RC
except ImportError:
    RC = None
try:                                                     # nuevo 15/12/2026: ticket de Zoho Desk por número (solo lectura)
    import zoho_desk as ZD
except ImportError:
    ZD = None
try:                                                     # nuevo v3.10: estado de la última revisión y tramas pegadas
    import resumen_hoy as RH
except ImportError:
    RH = None
try:                                                     # nuevo v3.11 (03/12): estado del documento en la plataforma
    import estado_documento as ED
except ImportError:
    ED = None
try:                                                     # nuevo (04/12): Índice de salud, alerta temprana, qué pasa si, qué hacer hoy
    import pulso_centro as PC
except ImportError:
    PC = None


def _ajustes():                                          # nuevo v3.1: QSettings en la sesión si es portable
    if SS:
        return SS.ajustes(ORG, APP)
    from PySide6.QtCore import QSettings
    return QSettings(ORG, APP)

# --------------------------------------------------------------------------
# Temas
# --------------------------------------------------------------------------
TEMAS = OrderedDict([
    ("oro", dict(nombre="Negro y dorado",
                 canvas="#000000", canvas2="#070604", surface="#0D0C09", surface2="#17150F", line="#2F2A1A",
                 ink="#F3ECD8", muted="#A39A82", accent="#D4AF37", accent_hover="#EBCB62",
                 accent_soft="#2A220B", on_accent="#000000", dato="#E6D7A8",
                 ok="#86C79A", ok_soft="#12241A", warn="#E8924A", warn_soft="#2E1B0C",
                 bad="#EC6A61", bad_soft="#321412", oscuro=True)),
    ("plata", dict(nombre="Negro y plata",
                   canvas="#000000", canvas2="#060708", surface="#0C0D10", surface2="#15171B", line="#2A2E35",
                   ink="#EEF1F5", muted="#9AA3AF", accent="#C9D1DB", accent_hover="#EDF2F7",
                   accent_soft="#232830", on_accent="#000000", dato="#D6DCE4",
                   ok="#86C79A", ok_soft="#12241A", warn="#E8A94A", warn_soft="#2E200C",
                   bad="#EC6A61", bad_soft="#321412", oscuro=True)),
    ("crema", dict(nombre="Crema y dorado",
                   canvas="#F4EFE2", canvas2="#EFE8D6", surface="#FFFDF7", surface2="#F7F1E1", line="#DED4B8",
                   ink="#1E1A10", muted="#6E6652", accent="#9A7A12", accent_hover="#7D6209",
                   accent_soft="#F1E6C2", on_accent="#FFFFFF", dato="#4A3F1C",
                   ok="#1F7A4F", ok_soft="#DCF1E4", warn="#9A5A0A", warn_soft="#FAE8CC",
                   bad="#B5352C", bad_soft="#F8DDDA", oscuro=False)),
])
TEMA = dict(TEMAS["oro"])          # el tema activo se muta en sitio: todo lo pintado lo lee de aqui
ESCALA = [1.0]                     # escala de letra (modo escritorio remoto)

F_DISPLAY = ["Bahnschrift", "DIN Alternate", "Inter Display", "Inter", "Segoe UI"]
F_TEXTO = ["Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", "Arial"]
F_MONO = ["Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Menlo"]

# nuevo v3.13: todos los títulos de sección con el mismo estilo (antes había tres: MAYÚSCULAS espaciadas,
# minúscula espaciada y negrita grande). Va al final de la hoja para ganarle al tema compartido.
QSS_TITULOS = """
#seccion, #grupo { font-family: @f_display; font-size: 16px; font-weight: 600; color: @ink; letter-spacing: 0px; }
QPushButton#vista:checked { font-weight: 500; }
"""
# (la pestaña activa en negrita se cortaba: «Centro de contro»; la marca la da el color y la raya)

QSS = """
QWidget { color: @ink; font-family: @f_texto; font-size: 13px; }
QMainWindow { background: @canvas; }
#suave { color: @muted; }
#titulo { font-family: @f_display; font-size: 30px; font-weight: 600; color: @accent; }
#hora { font-family: @f_display; font-size: 34px; font-weight: 300; color: @ink; }
#horaGrande { font-family: @f_display; font-size: 64px; font-weight: 300; color: @ink; }
#firma { color: @muted; font-size: 11px; }
#ruta { font-family: @f_mono; font-size: 11px; color: @muted; }
QPushButton#plano { background: transparent; border: 1px solid transparent; border-radius: 7px;
                    color: @accent; padding: 4px 8px; font-weight: 600; }
QPushButton#plano:hover { background: @accent_soft; }
QPushButton#plano:focus { border-color: @accent; }
QPushButton#vista { background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
                    color: @muted; padding: 6px 2px; margin-right: 16px; font-weight: 500; font-size: 14px; }
QPushButton#vista:hover, QPushButton#vista:focus { color: @ink; }
QPushButton#vista:checked { color: @accent; border-bottom: 2px solid @accent; font-weight: 600; }
QToolTip { background: @accent; color: @on_accent; border: none; padding: 5px 8px; }
QMenu { background: @surface2; border: 1px solid @line; padding: 5px; }
QMenu::item { padding: 6px 22px 6px 12px; border-radius: 5px; }
QMenu::item:selected { background: @accent_soft; color: @accent; }
QMenu::separator { height: 1px; background: @line; margin: 4px 6px; }
QMessageBox { background: @surface; }
QScrollArea { border: none; background: transparent; }
#bandeja, #panel { background: @surface; border: 1px solid @line; border-radius: 16px; }
#bandeja[activa="true"] { border: 1px solid @accent; background: @surface2; }
#seccion { font-family: @f_display; font-size: 15px; font-weight: 600; }
#inspTitulo { font-family: @f_display; font-size: 19px; font-weight: 600; }
#clave { color: @muted; }
#valor { font-family: @f_mono; font-size: 12px; color: @dato; }
#valorMal { font-family: @f_mono; font-size: 12px; color: @bad; }
#valorBien { font-family: @f_mono; font-size: 12px; color: @ok; }
#pista { color: @muted; font-size: 12px; }
QPushButton#primario { background: @accent; color: @on_accent; border: 2px solid @accent; border-radius: 8px;
                       padding: 8px 14px; font-weight: 600; }
QPushButton#primario:hover { background: @accent_hover; border-color: @accent_hover; }
QPushButton#primario:disabled { background: @surface2; border-color: @surface2; color: @muted; }
QPushButton#secundario { background: transparent; border: 1px solid @line; border-radius: 8px;
                         padding: 8px 14px; font-weight: 600; }
QPushButton#secundario:hover, QPushButton#secundario:focus { border-color: @accent; color: @accent; }
QPushButton#secundario:disabled { color: @muted; }
QPushButton#reciente { background: transparent; border: 1px solid @line; border-radius: 12px; color: @muted;
                       padding: 4px 10px; font-size: 12px; }
QPushButton#reciente:hover { border-color: @accent; color: @accent; }
QPushButton#opcion { background: transparent; border: 1px solid @line; border-radius: 8px; color: @muted;
                     padding: 7px 12px; font-weight: 500; }
QPushButton#opcion:hover, QPushButton#opcion:focus { border-color: @accent; }
QPushButton#opcion:checked { background: @accent_soft; border-color: @accent; color: @accent; font-weight: 600; }
QLineEdit { background: @surface2; border: 1px solid @line; border-radius: 8px; padding: 7px 10px;
            selection-background-color: @accent; selection-color: @on_accent; }
QLineEdit:focus { border: 1px solid @accent; }
QLineEdit#buscar { font-family: @f_mono; font-size: 13px; padding: 8px 12px; min-width: 240px; }
QLineEdit#paleta { background: transparent; border: none; font-family: @f_display; font-size: 20px; padding: 10px 6px; }
QTableWidget { background: @surface; border: 1px solid @line; border-radius: 10px; gridline-color: transparent; outline: none; }
QTableWidget::item { padding: 0 10px; border-bottom: 1px solid @line; }
QTableWidget::item:selected { background: @accent_soft; color: @ink; }
QHeaderView { background: transparent; }
QHeaderView::section { background: @surface; color: @muted; border: none; border-bottom: 1px solid @line;
                       padding: 9px 10px; font-weight: 600; }
QTableCornerButton::section { background: @surface; border: none; }
QListWidget { background: transparent; border: none; outline: none; }
QListWidget::item { padding: 9px 12px; border-radius: 8px; }
QListWidget::item:selected { background: @accent_soft; color: @accent; }
QListWidget::item:hover { background: @surface2; }
QCheckBox { spacing: 10px; padding: 5px 2px; }
QCheckBox::indicator { width: 18px; height: 18px; border: 1.5px solid @muted; border-radius: 5px; background: @surface; }
QCheckBox::indicator:checked { background: @accent; border-color: @accent; }
QCheckBox::indicator:hover { border-color: @accent; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 3px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 3px; }
QScrollBar::handle { background: @line; border-radius: 3px; min-height: 30px; min-width: 30px; }
QScrollBar::handle:hover { background: @accent; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { height: 0; width: 0; background: transparent; }
QAbstractScrollArea::corner { background: transparent; }
QPushButton#chip { background: @surface; border: 1px solid @line; border-radius: 16px; color: @muted;
                   padding: 6px 14px; font-weight: 500; }
QPushButton#chip:hover { border-color: @accent; color: @ink; }
QPushButton#chip:focus { color: @ink; border-style: dashed; }
QPushButton#chip[tono="accent"] { background: @accent_soft; border-color: @accent; color: @ink; }
QPushButton#chip[tono="warn"] { background: @warn_soft; border-color: @warn; color: @warn; }
#bandejaTitulo { font-family: @f_display; font-size: 21px; font-weight: 600; }
#grupo { font-family: @f_display; font-size: 17px; font-weight: 600; }
#grupoLinea { background: @line; }
#sugerencia { background: @surface2; border-radius: 6px; color: @muted; padding: 4px 10px; font-size: 12px; }
#barraCaso { background: @accent_soft; border: 1px solid @accent; border-radius: 12px; }
#casoTitulo { font-weight: 600; font-size: 14px; }
QPushButton#seguir { background: transparent; border: 1px solid transparent; border-radius: 10px; text-align: left;
                     padding: 7px 10px; color: @ink; }
QPushButton#seguir:hover, QPushButton#seguir:focus { background: @surface2; border-color: @line; }
QPushButton#herramienta { background: @surface; border: 1px solid @line; border-radius: 12px; text-align: left;
                          padding: 10px 14px; color: @ink; min-height: 40px; }
QPushButton#herramienta:hover, QPushButton#herramienta:focus { background: @surface2; border-color: @accent; }
QFrame#vistaSistema { background: transparent; }
"""

# Tema compartido Midnight Gold (satcom_theme.py junto a este archivo): se suma como un tema mas,
# queda de primero y trae sus fuentes. Sin el archivo, todo sigue igual que antes.
try:                                                     # nuevo: tema compartido
    import satcom_theme as ST
    TEMAS["midnight"] = dict(ST.OSCURO, nombre=getattr(ST, "NOMBRE", "Midnight Gold"),   # cambio: nombre desde el tema
                             canvas2=ST.OSCURO["surface"], oscuro=True)
    TEMAS.move_to_end("midnight", last=False)
    F_DISPLAY, F_TEXTO, F_MONO = ST.F_DISPLAY, ST.F_TEXTO, ST.F_MONO
except ImportError:
    ST = None


def es_midnight(t):                                      # nuevo: el tema activo es el compartido
    return bool(ST) and "ink_alto" in t


# --------------------------------------------------------------------------
# Logica sin interfaz: donde esta cada script, su version, como se lanza
# --------------------------------------------------------------------------
def carpeta_propia():
    return os.path.dirname(os.path.abspath(sys.argv[0] or __file__))


def _llave(nombre):                                      # nuevo v3.1: carpeta y rutas fijas por ubicación del dashboard
    """Dos dashboards en carpetas distintas (try y DashboardSatcom) comparten el registro: la carpeta de scripts y las
    rutas fijadas se guardan por ubicación, para que uno no abra los módulos del otro."""
    import hashlib
    return "%s@%s" % (nombre, hashlib.sha1(os.path.normcase(carpeta_propia()).encode("utf-8")).hexdigest()[:8])


def version_de(ruta):
    """VERSION = "x.y" o __version__ dentro del script; si no, la fecha del archivo."""
    try:
        with open(ruta, encoding="utf-8", errors="replace") as f:
            cabeza = f.read(20000)
        m = re.search(r'^(?:VERSION|__version__)\s*=\s*["\']([^"\']+)["\']', cabeza, re.M)
        if m:
            return "v" + m.group(1)
        return datetime.fromtimestamp(os.path.getmtime(ruta)).strftime("%d/%m/%Y")
    except OSError:
        return ""


def _clave_version(ruta):
    v = version_de(ruta)
    try:
        return (1, [int(x) for x in v.lstrip("v").split(".")], os.path.getmtime(ruta))
    except (ValueError, OSError):
        return (0, [], os.path.getmtime(ruta) if os.path.exists(ruta) else 0)


def buscar_script(nombre, carpetas, fijo=None):
    """Ruta del script: la fijada por el usuario, el nombre exacto en alguna carpeta, o la copia
    mas nueva que empiece igual (flip_rx_v19.py). Devuelve "" si no aparece."""
    if fijo and os.path.isfile(fijo):
        return fijo
    exactos = [os.path.join(c, nombre) for c in carpetas if c and os.path.isfile(os.path.join(c, nombre))]
    if exactos:                                          # cambio v3.1: si hay varias copias, la de VERSION mas nueva
        return max(exactos, key=_clave_version)          # (empate: la primera carpeta de la lista)
    raiz = os.path.splitext(nombre)[0]
    parecidos = [f for c in carpetas for f in glob.glob(os.path.join(c, raiz + "*.py"))
                 if not os.path.basename(f).startswith("test_")]
    return max(parecidos, key=_clave_version) if parecidos else ""


def _edicion_activa():
    """La edicion fijada (SATCOM_EDICION o edicion.txt, que escribe el armado del .exe); None = carpeta de
    desarrollo sin edicion: se ven todas las herramientas."""
    try:
        import ediciones as _ED
        return (_ED.edicion_explicita() or None) if _ED.cargar_manifiesto()["herramientas"] else None
    except ImportError:
        return None


def cargar_modulos(carpeta, edicion=None):
    """Modulos de fabrica + modulos.json (si existe). Devuelve (lista, aviso).
    edicion ('escritorio'/'servidor'): deja solo las herramientas de esa edicion; None = todas."""
    de_fabrica = list(MODULOS)
    excluidas = set()
    if edicion:
        import ediciones as _ED
        m_ed = _ED.cargar_manifiesto()
        propias = set(_ED.claves_de(edicion, m_ed))
        conocidas = set(m_ed["herramientas"])
        de_fabrica = [m for m in MODULOS if m["clave"] in propias or m["clave"] not in conocidas]
        excluidas = {m["clave"] for m in MODULOS} - {m["clave"] for m in de_fabrica}
    por_clave = {m["clave"]: dict(m) for m in de_fabrica}
    orden = [m["clave"] for m in de_fabrica]
    aviso = ""
    ruta = os.path.join(carpeta, "modulos.json")
    if os.path.isfile(ruta):
        try:
            extra = json.load(open(ruta, encoding="utf-8-sig"))
            if not isinstance(extra, list):
                raise ValueError("debe ser una lista [ {...}, {...} ]")
            nuevos = []                                   # se revisa todo antes de aplicar nada
            for i, e in enumerate(extra):
                if not isinstance(e, dict):
                    raise ValueError("la entrada %d no es un objeto {...}" % (i + 1))
                clave = str(e.get("clave") or re.sub(r"\W+", "_", os.path.splitext(str(e.get("script", "")))[0]).lower())
                if clave in excluidas:                        # herramienta de la otra edicion: se ignora en silencio
                    continue
                if not clave or (clave not in por_clave and not e.get("script")):
                    raise ValueError("la entrada %d necesita \"script\" (y \"clave\" si es un modulo nuevo)" % (i + 1))
                if "args" in e and not isinstance(e["args"], list):
                    raise ValueError("en la entrada %d, \"args\" debe ser una lista" % (i + 1))
                nuevos.append((clave, e))
            for clave, e in nuevos:
                base = por_clave.get(clave, dict(clave=clave, nombre=clave.title(), icono="generico",
                                                 tecla="", args=[], descripcion=""))
                base.update({k: e[k] for k in ("nombre", "script", "descripcion", "icono", "tecla", "args", "oculto", "grupo", "corta", "principal",   # cambio v3.6; v3.9: "principal"
                                               "sistemas")                                            # v3.11: "sistemas"
                             if k in e})
                base["args"] = [str(a) for a in (base.get("args") or [])]
                sis = base.get("sistemas")                   # v3.11: lista de sistemas conocidos; si no trae, Servidor
                sis = [sis] if isinstance(sis, str) else list(sis or [])
                base["sistemas"] = tuple(s for s in sis if s in SISTEMAS) or ("servidor",)
                por_clave[clave] = base
                if clave not in orden:
                    orden.append(clave)
        except (ValueError, OSError) as ex:
            aviso = "modulos.json no se pudo leer: %s" % ex
    # cambio v3.9: solo las principales en el inicio; el resto (no ocultas) va a «Más»
    visibles = [por_clave[c] for c in orden if not por_clave[c].get("oculto")]
    for m in visibles:
        if m["clave"] in PRINCIPALES:
            m.update(PRINCIPALES[m["clave"]])
    prin = [m for m in visibles if m["clave"] in PRINCIPALES or m.get("principal")]
    prin.sort(key=lambda m: list(PRINCIPALES).index(m["clave"]) if m["clave"] in PRINCIPALES else 99)
    mas = [m for m in visibles if m not in prin]
    for m in mas:
        m["tecla"] = ""
    cargar_modulos.mas = mas
    todos = [por_clave[c] for c in orden]              # nuevo v3.11: también las ocultas (van en su sistema)
    for m in todos:
        if m.get("oculto"):
            m["tecla"] = ""
    cargar_modulos.todos = todos
    return (prin + [dict(MAS)] if mas else prin), aviso


cargar_modulos.mas = []
cargar_modulos.todos = []


# nuevo v3.6: el inicio agrupa los módulos por lo que se está haciendo (modulos.json acepta "grupo")
GRUPOS = (("diagnosticar", "Diagnosticar", "¿Por qué falló?"),
          ("reprocesar", "Reprocesar", "Dejarlo autorizado"),
          ("servidor", "Servidor", "En casa del cliente"),
          ("otros", "Otros", "Agregados con modulos.json"))


def ruta_registro(clave):
    carpeta = tempfile.gettempdir()
    if SS and SS.es_portable():                          # cambio v3.1: en modo portable, dentro de la sesión
        carpeta = os.path.join(SS.carpeta_datos(), "logs_modulos")
        os.makedirs(carpeta, exist_ok=True)
    return os.path.join(carpeta, "satcom_dashboard_%s.log" % re.sub(r"\W+", "_", clave))


def lanzar_proceso(script, args, clave, con_consola=False):
    """Abre el modulo en un proceso aparte. Devuelve el Popen."""
    if getattr(sys, "frozen", False):                    # dentro del .exe: el mismo .exe corre el modulo
        orden = [sys.executable, "--ejecutar", script] + list(args)
    else:
        orden = [sys.executable, script] + list(args)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    kw = dict(cwd=os.path.dirname(script) or None, env=env, stdin=subprocess.DEVNULL)
    if os.name == "nt":
        if con_consola:                                  # ventana de consola para ver errores en vivo
            kw["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        else:                                            # sin consola negra; la salida va al registro
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    if not (os.name == "nt" and con_consola):
        kw["stdout"] = open(ruta_registro(clave), "w", encoding="utf-8")
        kw["stderr"] = subprocess.STDOUT
    p = subprocess.Popen(orden, **kw)
    if "stdout" in kw:
        kw["stdout"].close()                             # el hijo ya tiene su propia copia del archivo
    return p


def cola_registro(clave, lineas=12):
    try:
        with open(ruta_registro(clave), encoding="utf-8", errors="replace") as f:
            texto = f.read().strip()
    except OSError:
        return ""
    return "\n".join(texto.splitlines()[-lineas:])


# --------------------------------------------------------------------------
# Lectura de logs y tramas (con cache por archivo) - usa flip_rx.py de la carpeta
# --------------------------------------------------------------------------
_FLIP = {}
_CACHE = {}


def cargar_flip(ruta_flip):
    """Importa flip_rx.py (el de la carpeta) para leer logs y RX sin abrir la ventana."""
    if not ruta_flip or not os.path.isfile(ruta_flip):
        return None
    if _FLIP.get("ruta") == ruta_flip:
        return _FLIP["mod"]
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location("flip_rx_bandeja", ruta_flip)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception:
        return None
    _FLIP.update(ruta=ruta_flip, mod=mod)
    return mod


def leer_log_cache(F, ruta):
    """Folios de un log (o RX) ya evaluados; se vuelve a leer solo si el archivo cambio."""
    try:
        mt = os.path.getmtime(ruta)
    except OSError:
        return []
    c = _CACHE.get(ruta)
    if c and c[0] == mt:
        return c[1]
    txs = F.leer_logs([ruta])
    for t in txs:
        F.evaluar(t)
    _CACHE[ruta] = (mt, txs)
    return txs


def es_log(nombre):
    n = nombre.lower()
    return n.endswith((".log", ".log.txt")) or "ofis" in n or "adapter" in n


def es_trama(nombre):
    return re.match(r"(in)?comprobante_.*\.(xml|txt)$", nombre, re.I) is not None


def _texto(tag, raiz, defecto="—"):
    v = raiz.findtext(tag)
    return (v or "").strip() or defecto


def _plata(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return str(v)
    s = "{:,.2f}".format(v)
    return s[:-3] if s.endswith(".00") else s


TIPOS_DOC = {"01": "Factura", "03": "Liquidación", "04": "Nota de crédito", "05": "Nota de débito",
             "07": "Retención", "91": "Nota crédito", "92": "Nota débito"}


def leer_trama_xml(ruta):
    """Datos de una trama Satcom. Devuelve dict o None si no es una trama."""
    import xml.etree.ElementTree as ET
    try:
        raiz = ET.parse(ruta).getroot()
    except OSError:
        return None
    except ET.ParseError:                                # cambio v3.4: tramas de FLIP que dicen utf-8 y vienen en
        try:                                             # Windows-1252 (o InComprobante en UTF-16): el Doctor las lee
            with open(ruta, "rb") as f:                  # y el dashboard decía "no es una trama de Satcom"
                crudo = f.read()
            if crudo[:2] in (b"\xff\xfe", b"\xfe\xff"):
                texto = crudo.decode("utf-16")
            else:
                try:
                    texto = crudo.decode("utf-8-sig")
                except UnicodeDecodeError:
                    texto = crudo.decode("cp1252", "replace")
            raiz = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", texto.lstrip("﻿")))
        except (ET.ParseError, ValueError, UnicodeError, OSError):
            return None
    if raiz.tag.split("}")[-1] != "Requerimiento":
        return None
    g = lambda t: _texto(t, raiz)
    campos = {(c.findtext("Descripcion") or "").strip().upper(): (c.findtext("Valor") or "").strip()
              for c in raiz.findall("InformacionAdicional/Campo")}
    canal = g("Canal")
    estado = g("EstadoComprobante")
    return dict(raiz=raiz, archivo=ruta, tipo=TIPOS_DOC.get(g("Codigo"), g("Descripcion")), numero=g("NumeroDocumento"),
                estado=estado, fecha=g("FechaEmision"), total=g("TotalConImpuestos"), subtotal=g("TotalSinImpuestos"),
                ruc=g("RucEmisor"), emisor=g("RazonSocialEmisor"), pais=g("Pais"),
                cliente="%s %s" % (g("Cliente/TipoIdentificacion"), g("Cliente/NumeroIdentificacion")),
                idreq=g("IdRequerimiento"), idext=g("IdExterno"), control=g("CodigoControl"),
                folio=campos.get("FOLIO", "—"), bill=campos.get("BILL NO", campos.get("BILLNO", "—")),
                origen="Simphony (POS)" if canal == "Servicios" or {"CHECKNUMBER", "RVC"} & set(campos) else "Opera / FLIP",
                clave=g("ClaveAcceso") != "—" or g("Cufe") != "—", procesar=g("Procesar"),
                reproceso=[t for t in ("EstadoComprobante", "ClaveAcceso", "FechaIN", "FechaAutorizacion") if raiz.find(t) is not None],
                tono=("ok" if estado.lower().startswith("autoriz") else
                      "bad" if estado.lower().startswith(("noautoriz", "no autoriz", "rechaz", "error")) else
                      "warn" if estado != "—" else None))


# --------------------------------------------------------------------------
# Bandeja inteligente: que es el archivo y que se puede hacer con el
# --------------------------------------------------------------------------
def inspeccionar(ruta, ruta_flip=None):
    """Resumen de un archivo o carpeta. Devuelve dict(tipo, titulo, sub, filas, acciones, color).
    filas: [(clave, valor, tono)]; acciones: [(texto, clave_modulo, args_extra, primario)]."""
    ruta = ruta.strip().strip('"')
    r = dict(tipo="otro", titulo=os.path.basename(ruta.rstrip("\\/")) or ruta, sub=ruta, filas=[], acciones=[], color="muted")
    if os.path.isdir(ruta):
        try:
            nombres = [n for n in os.listdir(ruta) if os.path.isfile(os.path.join(ruta, n))]
        except OSError as ex:                            # cambio v3.5: carpeta sin permiso
            r.update(tipo="carpeta", sub="No se pudo leer la carpeta: %s" % ex, color="bad")
            return r
        comps = [n for n in nombres if es_trama(n)]
        logs = [n for n in nombres if es_log(n)]
        xmls = [n for n in nombres if n.lower().endswith(".xml")]
        r.update(tipo="carpeta", color="accent")
        r["filas"] = [("Comprobantes", str(len(comps)), None), ("Otros XML", str(len(xmls) - len([c for c in comps if c.lower().endswith(".xml")])), None),
                      ("Logs del OFIS", str(len(logs)), None), ("Archivos en total", str(len(nombres)), None)]
        if comps or xmls:
            r["acciones"].append(("Reprocesar esta carpeta", "reprocesos", [ruta], True))
            r["acciones"].append(("Diagnosticar en el Doctor", "doctor", [ruta], False))
            r["acciones"].append(("Validar tramas de la carpeta", "tramas", [], False))
        if logs:
            r["acciones"].append(("Abrir logs en el Extractor RX", "rx", [ruta], not (comps or xmls)))
            r["acciones"].append(("Mapa de buckets de los logs", "buckets", ["--gui", ruta], False))   # cambio v3.1
        if not r["acciones"]:
            r["sub"] = "No encuentro comprobantes ni logs en esta carpeta."
        # cambio v3.5: la tabla incluye las tramas .xml que no se llaman Comprobante_* (FLIP-*.xml de FTP\Entrada, DTO_*.xml)
        r["lote"] = [os.path.join(ruta, n) for n in sorted(set(comps) | set(xmls))]
        return r
    if not os.path.isfile(ruta):
        r["sub"] = "No encuentro ese archivo."
        r["color"] = "bad"
        return r
    ext = os.path.splitext(ruta)[1].lower()
    try:
        with open(ruta, "rb") as f:
            cabeza = f.read(4000)
    except OSError as ex:
        r.update(sub="No se pudo leer: %s" % ex, color="bad")
        return r
    texto = cabeza.decode("utf-16", "replace") if cabeza[:2] in (b"\xff\xfe", b"\xfe\xff") else cabeza.decode("utf-8", "replace")
    es_xml = texto.lstrip("﻿ \r\n").startswith("<")
    es_rx = texto.lstrip().startswith("{") and ('"FolioInfo"' in texto or '"DocumentInfo"' in texto)

    # ---- trama Satcom / comprobante XML ----
    if es_xml:
        d = leer_trama_xml(ruta)
        if d is None:
            m = re.search(r"<([\w:.\-]+)", texto)
            r.update(tipo="xml", sub="XML con raíz <%s>: no es una trama de Satcom (o está dañado)." % (m.group(1) if m else "?"), color="warn")
            return r
        r.update(tipo="trama", titulo="%s %s" % (d["tipo"], d["numero"]), sub="Trama Satcom · %s · %s" % (d["pais"], d["origen"]),
                 color=d["tono"] or "accent", trama=d)
        r["filas"] = [("Estado", d["estado"], d["tono"]), ("Fecha de emisión", d["fecha"], None),
                      ("Total con impuestos", _plata(d["total"]), None), ("Total sin impuestos", _plata(d["subtotal"]), None),
                      ("Emisor", ("%s · %s" % (d["ruc"], d["emisor"]))[:70], None), ("Cliente", d["cliente"], None),
                      ("IdRequerimiento", d["idreq"], None), ("IdExterno", d["idext"], None),
                      ("Folio / Bill", "%s / %s" % (d["folio"], d["bill"]), None),
                      ("Clave / CUFE", "sí" if d["clave"] else "no", None)]
        if d["procesar"] == "false":
            r["filas"].append(("Procesar", "false: no se transmite al ente fiscal", "bad"))
        if d["reproceso"]:
            r["filas"].append(("Campos de reproceso", ", ".join(d["reproceso"]), "warn"))
        carpeta = os.path.dirname(ruta)
        r["acciones"] = [("Diagnosticar en el Doctor", "doctor", [ruta], d["tono"] != "ok"),
                         ("Reprocesar su carpeta", "reprocesos", [carpeta], d["tono"] == "ok"), ("Validar en Tramas", "tramas", [], False)]
        if d.get("bill") or d.get("idext"):              # nuevo v3.10
            r["acciones"].append(("¿Sigue pendiente? Reenviarlo", "pendientes", [str(d.get("bill") or d.get("idext"))], False))
        return r

    # ---- RX suelto o log del OFIS Adapter ----
    F = cargar_flip(ruta_flip)
    if es_rx or ext in (".log", ".txt", ".json") or es_log(os.path.basename(ruta)):
        if F is None:
            r.update(tipo="log", sub="Para leerlo necesito flip_rx.py en la carpeta de herramientas.", color="warn")
            r["acciones"] = [("Abrir en el Extractor RX", "rx", [ruta], True)]
            return r
        try:
            txs = leer_log_cache(F, ruta)
        except Exception as ex:
            r.update(tipo="log", sub="No se pudo leer: %s" % ex, color="bad")
            return r
        if not txs:
            r.update(tipo="otro", sub="No es un log del OFIS Adapter ni un RX: no trae folios.", color="warn")
            return r
        if len(txs) == 1 and txs[0].get("origen") == "rx":
            t = txs[0]
            e, a = F.conteo(t["_res"]) if t["json"] is not None else (0, 0)
            invalido = t["json"] is None                 # cambio v3.4: un RX cortado o dañado ya no sale como "correcta"
            r.update(tipo="rx", titulo="RX %s %s" % (t["tipo"] or "", t["bill"] or ""),
                     color="bad" if e or invalido else "warn" if a else "ok",
                     sub="RX de FLIP · hotel %s · FolioNo %s · FiscalFolioId %s" % (t["hotel"], t["folio"], t["fiscalid"]))
            js = t["json"] or {}
            ti = (js.get("FolioInfo") or {}).get("TotalInfo") or {}
            ti = ti if isinstance(ti, dict) else {}
            r["filas"] = [("Validación", "RX inválido: JSON cortado o con otra forma" if invalido else
                           "correcta" if not (e or a) else "%d error(es), %d aviso(s)" % (e, a),
                           "bad" if invalido else "ok" if not (e or a) else "bad" if e else "warn"),
                          ("Gross / Net", "%s / %s" % (_plata(ti.get("GrossAmount")), _plata(ti.get("NetAmount"))), None),
                          ("País", str((js.get("DocumentInfo") or {}).get("CountryName") or "—"), None),
                          ("Fecha", t["ts"][:19] or "—", None)]
            r["filas"] += [("  " + s[:14], x[:90], "bad" if n == "ERROR" else "warn") for s, n, x in t["_res"] if n in ("ERROR", "AVISO")][:6]
            r["acciones"] = [("Abrir en el Extractor RX", "rx", [ruta], True), ("Generar trama", "tramas", [ruta], False)]
            if t.get("bill"):                                # nuevo v3.10: de aquí al reenvío sin copiar nada
                r["acciones"].append(("¿Sigue pendiente? Reenviarlo", "pendientes", [str(t["bill"])], False))
            return r
        res = resumen_log(txs)
        r.update(tipo="log", titulo="Log del OFIS Adapter · %d folios" % len(txs), color="bad" if res["rech"] else "ok",
                 sub="Hotel %s · %s" % (", ".join(res["hoteles"]) or "?", res["rango"]), txs=txs)
        r["filas"] = [("Aceptados", str(res["ok"]), "ok"), ("Rechazados", str(res["rech"]), "bad" if res["rech"] else None),
                      ("Sin respuesta", str(res["sin"]), "warn" if res["sin"] else None),
                      ("Con alertas de validación", str(res["alertas"]), "warn" if res["alertas"] else None)]
        for m, n in res["motivos"][:4]:
            r["filas"].append(("  rechazo ×%d" % n, m, "bad"))
        r["acciones"] = [("Abrir en el Extractor RX", "rx", [ruta], True), ("Mapa de buckets del log", "buckets", ["--gui", ruta], False),   # cambio v3.1
                         ("Tramas con este log", "tramas", [ruta], False)]
        return r
    r.update(sub="No reconozco este archivo (%s). Sirven logs del OFIS, RX .json, tramas .xml y carpetas." % (ext or "sin extensión"), color="warn")
    return r


def resumen_log(txs):
    ok = sum(1 for t in txs if t["estado"] == "SUCCESS")
    rech = [t for t in txs if t["estado"] not in (None, "SUCCESS")]
    sin = sum(1 for t in txs if t["estado"] is None)
    alertas = sum(1 for t in txs if t.get("_val") not in ("OK", None))
    hoteles = sorted({t["hotel"] for t in txs if t["hotel"]})
    fechas = sorted(t["ts"][:10] for t in txs if t["ts"])
    motivos = {}
    for t in rech:
        m = (t["mensaje"] or t["estado"] or "?")[:70]
        motivos[m] = motivos.get(m, 0) + 1
    rango = (fechas[0] + (" a " + fechas[-1] if fechas[-1] != fechas[0] else "")) if fechas else ""
    return dict(ok=ok, rech=len(rech), sin=sin, alertas=alertas, hoteles=hoteles, rango=rango,
                motivos=sorted(motivos.items(), key=lambda x: -x[1]))


def texto_resumen(r):
    lineas = [r["titulo"], r["sub"], ""]
    lineas += ["%-26s %s" % (k.strip() + ":", v) for k, v, _ in r["filas"]]
    return "\n".join(lineas)


# ---- lote: varias tramas / logs a la vez ----
LOTE_COLUMNAS = ["Archivo", "Tipo", "Número", "Estado", "Total", "IdRequerimiento", "Nota"]


def inspeccionar_lote(rutas, ruta_flip=None):
    """Una fila por archivo. Devuelve (filas, resumen); fila = [celdas..., tono]."""
    F = cargar_flip(ruta_flip)
    filas, cont = [], {"ok": 0, "bad": 0, "warn": 0}
    for ruta in rutas:
        nombre = os.path.basename(ruta)
        if os.path.isdir(ruta):
            continue
        d = leer_trama_xml(ruta) if nombre.lower().endswith((".xml", ".txt")) and not es_log(nombre) else None
        if d:
            nota = []
            if d["procesar"] == "false":
                nota.append("Procesar=false")
            if d["reproceso"]:
                nota.append("trae " + ", ".join(d["reproceso"]))
            if d["origen"].startswith("Simphony"):
                nota.append("Simphony")
            tono = d["tono"] or "warn"
            filas.append([nombre, d["tipo"], d["numero"], d["estado"], _plata(d["total"]), d["idreq"], " · ".join(nota), tono])
        elif F is not None and (es_log(nombre) or nombre.lower().endswith((".log", ".txt", ".json"))):
            try:
                txs = leer_log_cache(F, ruta)
            except Exception as ex:
                filas.append([nombre, "?", "", "no se pudo leer", "", "", str(ex)[:60], "bad"])
                cont["bad"] += 1
                continue
            if not txs:
                filas.append([nombre, "—", "", "sin folios", "", "", "no es log ni RX", "warn"])
                cont["warn"] += 1
                continue
            if len(txs) == 1 and txs[0].get("origen") == "rx":   # cambio v3.4: un RX suelto se muestra como RX, no como log
                t = txs[0]
                e, a = F.conteo(t["_res"]) if t["json"] is not None else (0, 0)
                estado = ("RX inválido" if t["json"] is None else "correcto" if not (e or a) else "%dE %dA" % (e, a))
                tono = "bad" if t["json"] is None or e else "warn" if a else "ok"
                filas.append([nombre, "RX", t["bill"] or t["folio"] or "", estado, "", t["hotel"] or "", "", tono])
                cont[tono] += 1
                continue
            res = resumen_log(txs)
            # cambio v3.4: un log sin ninguna respuesta del facturador no es "ok": queda por revisar
            tono = "bad" if res["rech"] else "warn" if not res["ok"] else "ok"
            filas.append([nombre, "Log", "%d folios" % len(txs), "%d acept. · %d rech." % (res["ok"], res["rech"]), "",
                          ", ".join(res["hoteles"])[:20], (res["motivos"][0][0] if res["motivos"] else
                                                           "%d sin respuesta" % res["sin"] if res["sin"] else ""), tono])
        else:
            filas.append([nombre, "—", "", "no reconocido", "", "", "", "warn"])
            tono = "warn"
        cont[tono if tono in cont else "warn"] += 1
    resumen = "%d archivos · %d autorizados/ok · %d con rechazo · %d por revisar" % (len(filas), cont["ok"], cont["bad"], cont["warn"])
    return filas, resumen


def texto_lote(filas):
    out = ["\t".join(LOTE_COLUMNAS)]
    out += ["\t".join(str(c) for c in f[:-1]) for f in filas]
    return "\n".join(out)


# ---- buscador global ----
CAMPOS_BUSQUEDA = ("bill", "folio", "fiscalid", "fiscal", "idext")
# nuevo 3.10.1 (Julian): en servidores Simphony los no autorizados quedan en estas carpetas; se buscan solas si existen
CARPETAS_SIMPHONY = (r"C:\MySatcom\Satcom.Api.Integracion\NoAuthorizedRequerimientosSAT",
                     r"C:\MySatcom\Satcom.Api.Integracion\NoAuthorizedPayloads",
                     r"C:\MySatcom\Satcom.Api.Integracion\Api\NoAuthorizedPayloads")


def _es_simphony(ruta, carpetas=CARPETAS_SIMPHONY):
    r = os.path.normcase(os.path.abspath(ruta))
    return any(r.startswith(os.path.normcase(os.path.abspath(c)) + os.sep) for c in carpetas)


def archivos_simphony(carpetas=CARPETAS_SIMPHONY, limite=600):
    """Los archivos más nuevos (por fecha) de cada carpeta de no autorizados de Simphony que exista, con 2 niveles de
    subcarpetas. [] en equipos que no son Simphony."""
    out = []
    for c in carpetas:
        if not os.path.isdir(c):
            continue
        fs = []
        base = c.rstrip("\\/").count(os.sep)
        for raiz, dirs, nombres in os.walk(c):
            if raiz.count(os.sep) - base >= 2:
                dirs[:] = []
            for n in nombres:
                ruta = os.path.join(raiz, n)
                try:
                    if os.path.getsize(ruta) < 20 * 1024 * 1024:
                        fs.append((os.path.getmtime(ruta), ruta))
                except OSError:
                    pass
        fs.sort(reverse=True)
        out += [r for _m, r in fs[:limite]]
    return out


def _como_simphony(aguja, texto, ruta):
    """nuevo (MARINA 04/12): cómo coincide la aguja con un payload/requerimiento de Simphony usando las reglas del
    Reprocesador Simphony (número con o sin ceros, 001-00002-01-0000005217, clave, cheque, número suelto dentro del XML).
    Antes «5217» salía en «19.8685217» de una hora. Devuelve el texto de cómo coincidió, "" si no, o None si el módulo
    no está (se busca como antes)."""
    try:
        import reprocesador_simphony as RS
    except Exception:
        return None
    try:
        t, _ = RS.decodificar(texto)
        info = RS.analizar(t)
    except Exception:
        t, info = texto, None
    como = RS.como_coincide(aguja, info, ruta) if info else ""
    if not como and RS.en_el_texto(aguja, t):
        como = "dentro del XML"
    return como


def _hallado_simphony(ruta, aguja):
    """dict de resultado si el archivo de no autorizados contiene la aguja, o None."""
    with open(ruta, "rb") as f:
        crudo = f.read()
    texto = crudo.decode("utf-16", "replace") if crudo[:2] in (b"\xff\xfe", b"\xfe\xff") else crudo.decode("utf-8", "replace")
    como = _como_simphony(aguja, texto, ruta)            # cambio (MARINA 04/12): mismas reglas que el Reprocesador Simphony
    if como is None:                                    # sin el módulo: como antes, texto tal cual
        i = texto.find(aguja)
        if i < 0:
            return None
    elif not como:
        return None
    else:
        m = re.search(r"(?<!\d)0*%s(?!\d)" % re.escape(re.sub(r"\D", "", aguja)[-10:].lstrip("0") or aguja), texto) \
            if re.sub(r"\D", "", aguja) else None
        i = m.start() if m else max(0, texto.find(aguja))
    que = "Requerimiento SAT" if "requerimiento" in ruta.lower() else "Payload de Oracle"
    if como:
        que += " · " + como
    trozo = re.sub(r"\s+", " ", texto[max(0, i - 40):i + len(aguja) + 40]).strip()
    try:
        cuando = datetime.fromtimestamp(os.path.getmtime(ruta)).strftime("%d/%m %H:%M")
    except (OSError, ValueError):
        cuando = ""
    return dict(archivo=os.path.basename(ruta), ruta=ruta, donde="Simphony no autorizado · " + que,
                detalle=("%s · …%s…" % (cuando, trozo)).strip(" ·"), tono="bad")


def buscar_numero(aguja, archivos, ruta_flip=None, avisar=None):
    """Busca un numero en logs y tramas. Devuelve lista de dict(archivo, donde, detalle, tono, ruta)."""
    aguja = aguja.strip()
    if not aguja:
        return []
    F = cargar_flip(ruta_flip)
    hallados = []
    for i, ruta in enumerate(archivos):
        if avisar:
            avisar(i, len(archivos), os.path.basename(ruta))
        nombre = os.path.basename(ruta)
        try:
            if _es_simphony(ruta):                              # nuevo 3.10.1
                h = _hallado_simphony(ruta, aguja)
                if h:
                    hallados.append(h)
                continue
            if es_trama(nombre) or nombre.lower().endswith(".xml"):
                with open(ruta, "rb") as f:
                    crudo = f.read()
                texto = crudo.decode("utf-16", "replace") if crudo[:2] in (b"\xff\xfe", b"\xfe\xff") else crudo.decode("utf-8", "replace")
                if aguja not in texto:
                    continue
                d = leer_trama_xml(ruta)
                if d is None:
                    hallados.append(dict(archivo=nombre, ruta=ruta, donde="XML", detalle="contiene el texto", tono="warn"))
                    continue
                donde = [k for k, v in (("NumeroDocumento", d["numero"]), ("IdRequerimiento", d["idreq"]), ("IdExterno", d["idext"]),
                                        ("CodigoControl", d["control"]), ("FOLIO", d["folio"]), ("BILL NO", d["bill"])) if aguja == v]
                hallados.append(dict(archivo=nombre, ruta=ruta, donde=", ".join(donde) or "en el texto",
                                     detalle="%s %s · %s · %s" % (d["tipo"], d["numero"], d["estado"], d["fecha"]), tono=d["tono"] or "warn"))
            elif F is not None and (es_log(nombre) or nombre.lower().endswith((".log", ".txt", ".json"))):
                for t in leer_log_cache(F, ruta):
                    donde = [k for k in CAMPOS_BUSQUEDA if str(t.get(k) or "") == aguja]
                    if donde:
                        est = "aceptado" if t["estado"] == "SUCCESS" else ("rechazado: " + (t["mensaje"] or "")[:50] if t["estado"] else "sin respuesta")
                        hallados.append(dict(archivo=nombre, ruta=ruta, donde=", ".join(donde),
                                             detalle="%s %s · FolioNo %s · %s · %s" % (t["tipo"], t["bill"], t["folio"], t["ts"][:16], est),
                                             tono="ok" if t["estado"] == "SUCCESS" else "bad" if t["estado"] else "warn"))
        except Exception as ex:
            hallados.append(dict(archivo=nombre, ruta=ruta, donde="error", detalle=str(ex)[:80], tono="bad"))
    return hallados


def archivos_para_buscar(carpetas, recientes, limite=400):
    """Logs y tramas candidatos: los recientes, los de sus carpetas y (cambio v3.4.1) un nivel de subcarpetas
    (datos\\logs, datos\\in...). Antes --buscar sobre "datos" daba 0 aunque el folio estuviera en datos\\logs."""
    vistos, out = set(), []

    def agregar(ruta):
        if ruta not in vistos and os.path.isfile(ruta) and os.path.getsize(ruta) < 40 * 1024 * 1024:
            vistos.add(ruta)
            out.append(ruta)

    for r in recientes:
        if os.path.isfile(r):
            agregar(r)
    for c in list(carpetas) + [os.path.dirname(r) if os.path.isfile(r) else r for r in recientes]:
        if not c or not os.path.isdir(c):
            continue
        try:
            nombres = sorted(os.listdir(c))
        except OSError:
            continue
        subs = []
        for n in nombres:
            ruta = os.path.join(c, n)
            if os.path.isdir(ruta):
                if not n.startswith((".", "__", "respaldo")):
                    subs.append(ruta)
                continue
            if es_log(n) or es_trama(n) or n.lower().endswith((".json", ".xml")):   # cambio v3.4: FLIP-*.xml, DTO_*.xml
                agregar(ruta)
            if len(out) >= limite:
                return out
        for s in subs:                                   # cambio v3.4.1: un nivel de subcarpetas
            try:
                for n in sorted(os.listdir(s)):
                    if es_log(n) or es_trama(n) or n.lower().endswith((".json", ".xml")):
                        agregar(os.path.join(s, n))
                    if len(out) >= limite:
                        return out
            except OSError:
                pass
    return out


# ---- radar de rechazos ----
RE_RUTA = re.compile(r"(?:[A-Za-z]:\\|\\\\)[^\s\"'«»|,;]*(?:\\[^\s\"'«»|,;\\]*)*")


def sin_rutas(texto):
    """Nuevo v3.13: en pantalla, solo el nombre del archivo (C:\\Users\\…\\x.log -> x.log): en el servidor del
    cliente no se muestra la ruta de la carpeta del usuario. El archivo de la bitácora no cambia."""
    return RE_RUTA.sub(lambda m: os.path.basename(m.group(0).rstrip("\\/")) or m.group(0), str(texto or ""))


def etiqueta_reciente(ruta, cuando=None, ahora=None):
    """Nuevo v3.13: «Comprobante …476765 · hoy 14:02» en vez de «Comprobante_262155286419476765.xml».
    cuando = 'AAAA-MM-DD HH:MM' de la revisión; si no hay, la fecha del archivo."""
    base = os.path.basename(str(ruta).rstrip("\\/")) or str(ruta)
    nombre = os.path.splitext(base)[0] if os.path.splitext(base)[1] else base
    nums = re.findall(r"\d{5,}", nombre)                 # «2026-08-28» no es un folio: se deja el nombre
    if nums:
        n = max(nums, key=len)
        pre = re.match(r"[A-Za-zÁÉÍÓÚáéíóúñÑ]+", nombre)
        txt = ((pre.group(0)[:14] + " ") if pre and not nombre.startswith(n) else "") + (n if len(n) <= 9 else "…" + n[-6:])
    else:
        txt = nombre if len(nombre) <= 22 else nombre[:21] + "…"
    ahora = ahora or datetime.now()
    f = None
    try:
        f = datetime.strptime(str(cuando)[:16], "%Y-%m-%d %H:%M") if cuando else datetime.fromtimestamp(os.path.getmtime(ruta))
    except (ValueError, OSError, TypeError):
        f = None
    if not f:
        return txt
    dias = (ahora.date() - f.date()).days
    return "%s · %s" % (txt, ("hoy " if dias == 0 else "ayer " if dias == 1 else f.strftime("%d/%m ")) + f.strftime("%H:%M"))


def grupo_paleta(nombre):
    """Nuevo v3.13: grupo de un comando de Ctrl+K (Sistemas / Herramientas / Acciones)."""
    if nombre.startswith("Sistema "):
        return "Sistemas"
    if nombre.startswith("Abrir ") and not nombre.startswith(("Abrir la carpeta", "Abrir el ")):
        return "Herramientas"
    return "Acciones"


def _entero(v):                                          # nuevo v3.13
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def radar(F, logs):
    """Por hotel y dia: folios, aceptados, rechazados, motivo principal, tendencia vs el dia anterior."""
    por = {}
    for ruta in logs:
        try:
            txs = leer_log_cache(F, ruta)
        except Exception:
            continue
        for t in txs:
            if t.get("origen") == "rx":
                continue
            k = (t["hotel"] or "?", t["ts"][:10])
            d = por.setdefault(k, dict(folios=0, ok=0, rech=0, sin=0, motivos={}, logs=set()))
            d["folios"] += 1
            d["logs"].add(os.path.basename(ruta))
            if t["estado"] == "SUCCESS":
                d["ok"] += 1
            elif t["estado"]:
                d["rech"] += 1
                m = (t["mensaje"] or t["estado"])[:60]
                d["motivos"][m] = d["motivos"].get(m, 0) + 1
            else:
                d["sin"] += 1
    filas = []
    for (hotel, dia), d in sorted(por.items(), key=lambda x: (x[0][0], x[0][1]), reverse=False):
        ant = por.get((hotel, (datetime.strptime(dia, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d"))) if re.match(r"\d{4}-\d\d-\d\d", dia) else None
        tend = "" if ant is None else ("▲ +%d" % (d["rech"] - ant["rech"]) if d["rech"] > ant["rech"] else
                                       "▼ %d" % (d["rech"] - ant["rech"]) if d["rech"] < ant["rech"] else "= igual")
        motivo = max(d["motivos"].items(), key=lambda x: x[1])[0] if d["motivos"] else ""
        filas.append(dict(hotel=hotel, dia=dia, folios=d["folios"], ok=d["ok"], rech=d["rech"], sin=d["sin"],
                          motivo=motivo, tendencia=tend, logs=", ".join(sorted(d["logs"]))))
    filas.sort(key=lambda f: (f["dia"], f["hotel"]), reverse=True)
    return filas


# ---- hoteles y resoluciones ----
def hoteles_config(F, ruta_flip):
    """Propiedades configuradas (TRAMA_CONFIG + trama_config.json). Devuelve lista de filas."""
    cfg = OrderedDict()
    if F is not None:
        for h, v in getattr(F, "TRAMA_CONFIG", {}).items():
            cfg[h] = json.loads(json.dumps(v))
    ruta = os.path.join(os.path.dirname(os.path.abspath(ruta_flip)), "trama_config.json") if ruta_flip else ""
    if ruta and os.path.isfile(ruta):
        try:
            with open(ruta, encoding="utf-8-sig") as f:
                extra = json.load(f)
            for h, v in (extra.items() if isinstance(extra, dict) else ()):   # cambio v3.5: lista, null, hotel no {...}
                if not isinstance(v, dict):
                    continue
                base = cfg.setdefault(h, {})
                for k, x in v.items():
                    if k == "Resoluciones":
                        if isinstance(x, dict):
                            base.setdefault("Resoluciones", {}).update(x)
                    else:
                        base[k] = x
        except (ValueError, OSError):
            pass
    filas = []
    hoy = date.today()
    for h, v in cfg.items():
        v = v if isinstance(v, dict) else {}
        res = v.get("Resoluciones") if isinstance(v.get("Resoluciones"), dict) else {}
        if not res:
            filas.append(dict(hotel=h, emisor=v.get("CodigoEmisor", ""), razon=v.get("RazonSocialEmisor", ""), estab=v.get("Establecimiento", ""),
                              tipo="—", prefijo="", resolucion="", fin="", dias=None, secuencia="", tono="warn", nota="sin resolución"))
        for tipo, rr in res.items():
            rr = rr if isinstance(rr, dict) else {}      # cambio v3.5: resolución que no es {...}
            fin, dias, tono, nota = rr.get("FechaFin", ""), None, "ok", "vigente"
            m = re.match(r"(\d{4})-(\d\d)-(\d\d)", str(fin))
            try:
                dias = (date(int(m.group(1)), int(m.group(2)), int(m.group(3))) - hoy).days if m else None
            except ValueError:                           # cambio v3.5: fecha imposible (2026-02-30)
                m, dias = None, None
            if m:
                if dias < 0:
                    tono, nota = "bad", "vencida hace %d días" % -dias
                elif dias <= 60:
                    tono, nota = "warn", "vence en %d días" % dias
                else:
                    nota = "vence en %d días" % dias
            else:
                tono, nota = "warn", "sin fecha fin"
            sec = "%s – %s" % (str(rr.get("SecuenciaInicio", "")).split(".")[0], str(rr.get("SecuenciaFin", "")).split(".")[0])
            filas.append(dict(hotel=h, emisor=v.get("CodigoEmisor", ""), razon=v.get("RazonSocialEmisor", ""), estab=v.get("Establecimiento", ""),
                              tipo=tipo, prefijo=rr.get("Prefijo", ""), resolucion=rr.get("Resolucion", ""), fin=str(fin)[:10],
                              dias=dias, secuencia=sec, tono=tono, nota=nota))
    filas.sort(key=lambda f: (f["dias"] if f["dias"] is not None else -10 ** 6, f["hotel"]))
    return filas, ruta


# ---- checklists por pais ----
CHECKLISTS = OrderedDict([
    ("General", ["Respaldar los XML originales antes de tocar nada",
                 "Pasar el lote por Reenviar XML sueltos y revisar la columna Avisos",
                 "Quitar EstadoComprobante, ClaveAcceso, FechaIN y FechaAutorizacion",
                 "Fecha de emisión actualizada (FechaEmision, FechaEmisionPais, FechaEmisionFormatoPais y Timestamp)",
                 "Revisar en la bandeja que la trama venga de Opera/FLIP y no de Simphony",
                 "Anotar en el ticket los IdRequerimiento reprocesados y los que siguen rechazados"]),
    ("Ecuador (SRI)", ["Procesar = true (si está en false la clave se genera pero no se transmite)",
                       "Cada <Detalle> con su bloque <Impuestos>, incluso al 0%",
                       "Sin <Identidad> suelto ni <Impuesto> vacío dentro de Impuestos",
                       "MontoTotalSujetoIva con la base real cuando hay impuestos (no xsi:nil)",
                       "Tasa turística en Detalles O en RubrosTerceros, nunca en los dos",
                       "Propina incluida en la conciliación Detalles + Impuestos + Propina = TotalConImpuestos",
                       "NC: DocumentosAsociados con <Codigo>01</Codigo> y el NumeroDocumento de la factura original",
                       "Punto de emisión (Establecimiento/Punto) autorizado en el SRI",
                       "TipoIdentificacion válido: 04 RUC, 05 Cédula, 06 Pasaporte, 07 Consumidor final, 08 Exterior"]),
    ("Costa Rica (Hacienda)", ["Validar primero en testing con el emisor de pruebas y luego pasar a producción",
                               "Cada XML de testing con el siguiente consecutivo: no se puede reutilizar ni reintentar",
                               "Quitar también NumeroAutorizacion",
                               "Cada línea con su CodigoAuxiliar (CABYS)",
                               "Exoneración: TipoDocumento y Articulo con los ceros a la izquierda",
                               "Service charge / fees en RubrosTerceros según la propiedad",
                               "ResumenComprobante desglosado: gravados, exentos, mercancías y servicios",
                               "Reconstruir <Pagos> y <Detalles> si vienen vacíos"]),
    ("Colombia (DIAN)", ["Cufe vacío para que mySatcom lo recalcule",
                         "Prefijo y resolución vigentes (ver vista Hoteles)",
                         "TipoIdentificacion correcto: 13 CC, 22 CE, 31 NIT, 41 Pasaporte",
                         "NC: revisar redondeos (CAX07) y referencia a la factura",
                         "Documento soporte: RUT/NIT del proveedor"]),
    ("Bolivia (SIN)", ["Vaciar Cuf, Cufd y ClaveAcceso para que se recalculen",
                       "1013 «monto total erróneo»: el descuento del POS no viajó. Doctor → DescuentoAdicional + TotalDescuentos "
                       "e IVA de cabecera sobre el total cobrado (confirmado 17/11/2026)",
                       "1013 con líneas MENORES al total (BK/Simphony): el plato del combo viajó en InformacionAdicional "
                       "(«item» = «cant | monto»). Doctor → pasarlo a Detalle, quitar línea basura y ValorUnitario = SubTotal/Cantidad (1018)",
                       "FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais con la hora actual de Bolivia (UTC-4) (cambio 30/11/2026)",
                       "Sellar FechaEmision justo antes de enviar: el SIN da 3 minutos (Doctor → «sellar hora y enviar ya»)",
                       "EstadoComprobante = ConexionOffline no es error: va por contingencia, no se reprocesa",
                       "\"Comprobante duplicado\": la venta ya está facturada, se descarta",
                       "precioUnitario con los decimales que exige el esquema",
                       "Cliente S/N: NumeroIdentificacion 77777, no 0"]),
    ("Panamá (DGI)", ["dDV con ceros a la izquierda",
                      "TipoIdentificacion según el catálogo de la DGI",
                      "Validar contra el esquema antes de reenviar"]),
])


def cargar_checklists(carpeta):
    """CHECKLISTS de fabrica + checklists.json (mismo formato: {"Pais": ["paso", ...]})."""
    out = OrderedDict((k, list(v)) for k, v in CHECKLISTS.items())
    ruta = os.path.join(carpeta, "checklists.json")
    if os.path.isfile(ruta):
        try:
            with open(ruta, encoding="utf-8-sig") as f:
                extra = json.load(f, object_pairs_hook=OrderedDict)
            for k, v in (extra.items() if isinstance(extra, dict) else ()):   # cambio v3.5: una lista no revienta
                if isinstance(v, list):
                    out[k] = [str(x) for x in v]
        except (ValueError, OSError):
            pass
    return out, ruta


# ---- bitacora ----
def ruta_bitacora(carpeta):
    if SS and SS.es_portable():                          # cambio v3.1: en modo portable, dentro de la sesión
        return SS.ruta("bitacora.jsonl")
    return os.path.join(carpeta, "bitacora.jsonl")


def radar_bd_filas(maximo_horas=24):                    # nuevo v3.1: rechazos de la BD que dejó el Conciliador
    """Filas extra para el radar desde radar_bd.json (solo si es de las últimas 'maximo_horas')."""
    if not SS:
        return []
    try:
        with open(SS.ruta("radar_bd.json"), encoding="utf-8") as f:
            datos = json.load(f)
        if datetime.now() - datetime.strptime(datos["creado"], "%Y-%m-%d %H:%M:%S") > timedelta(hours=maximo_horas):
            return []
        grupos = [g for g in (datos.get("grupos") or [])[:30] if isinstance(g, dict)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):   # cambio v3.5: JSON con otra forma
        return []

    def _n(x):
        try:
            return int(x or 0)
        except (TypeError, ValueError):
            return 0
    return [dict(hotel=str(g.get("emisor") or "?"), dia=str(g.get("ultimo", ""))[:10], folios=_n(g.get("cantidad")), ok="",
                 rech=_n(g.get("cantidad")), tendencia="", motivo=("%s %s" % (g.get("codigo", ""), g.get("ejemplo", "")))[:90],
                 logs="BD") for g in grupos]


def anotar(carpeta, accion, detalle):
    try:
        with open(ruta_bitacora(carpeta), "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(t=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), accion=accion, detalle=detalle),
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


def leer_bitacora(carpeta, maximo=400):
    try:
        with open(ruta_bitacora(carpeta), encoding="utf-8") as f:
            lineas = f.read().splitlines()
    except OSError:
        return []
    out = []
    for l in lineas[-maximo:]:
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if isinstance(e, dict):                          # cambio v3.5: una línea rara no revienta las vistas
            out.append({k: (v if k == "nota" or isinstance(v, str) else str(v)) for k, v in e.items()})
    return out[::-1]


def nota_de_cierre(entradas):
    """Nota de cierre del último reproceso (Reprocesos la deja en la bitácora). Devuelve (nota, entrada)."""
    for e in entradas:                                   # vienen de la más nueva a la más vieja
        if e.get("nota"):
            return e["nota"], e
    return "", None


def resumen_bitacora(entradas, dia=None):
    dia = dia or date.today().strftime("%Y-%m-%d")
    hoy = [e for e in entradas if e.get("t", "").startswith(dia)]
    return "\n".join("%s  %-10s %s" % (e["t"][11:16], e.get("accion", ""), e.get("detalle", "")) for e in reversed(hoy))


# --------------------------------------------------------------------------
# Interfaz
# --------------------------------------------------------------------------
def gui(carpeta=None, animar=True, ejecutar=True, portable=None):             # cambio v3.1: portable
    """Abre el dashboard. Con ejecutar=False devuelve (app, ventana) sin entrar al bucle."""
    if SS:                                               # nuevo v3.1: carpeta de sesión (antes de leer ajustes)
        SS.iniciar(portable=portable)
    from PySide6.QtCore import (QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSettings, QSize,
                                Qt, QThread, QTimer, QUrl, Property, Signal,   # cambio v3.1: QRect, QSize (Flujo)
                                QAbstractAnimation, QVariantAnimation)         # n30: pulso del aviso
    from PySide6.QtGui import (QAction, QBrush, QColor, QDesktopServices, QFont, QFontMetrics, QIcon, QKeySequence,
                               QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient, QShortcut, QCursor)
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QFileDialog, QFrame,
                                   QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit, QListWidget,
                                   QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea,
                                   QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                                   QSystemTrayIcon, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

    T = TEMA
    C = lambda k, a=None: (lambda q: (q.setAlphaF(a), q)[1] if a is not None else q)(QColor(T[k]))
    IZQ = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    DER = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    CENTRO = Qt.AlignmentFlag.AlignCenter
    ROL_TONO = Qt.ItemDataRole.UserRole + 1

    def fuente(familias, px, peso=QFont.Weight.Normal, espaciado=0.0):
        f = QFont()
        f.setFamilies(familias)
        f.setPixelSize(max(8, int(round(px * ESCALA[0]))))
        f.setWeight(peso)
        if espaciado:
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, espaciado)
        return f

    def suave(t):          # ease in-out
        return t * t * (3 - 2 * t)

    def hoja_estilo():
        hoja = QSS + (ST.QSS_TEMA if es_midnight(T) else "") + QSS_TITULOS   # cambio v3.13: un solo estilo de título
        valores = dict(T, f_display=", ".join('"%s"' % f for f in F_DISPLAY),
                       f_texto=", ".join('"%s"' % f for f in F_TEXTO), f_mono=", ".join('"%s"' % f for f in F_MONO))
        for clave in sorted(valores, key=len, reverse=True):
            hoja = hoja.replace("@" + clave, str(valores[clave]))
        if ESCALA[0] != 1.0:
            hoja = re.sub(r"font-size: (\d+)px", lambda m: "font-size: %dpx" % round(int(m.group(1)) * ESCALA[0]), hoja)
        return hoja

    def icono_app():
        pm = QPixmap(64, 64)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        hexa = QPainterPath()
        for i in range(6):
            ang = math.radians(60 * i - 30)
            pt = QPointF(32 + 28 * math.cos(ang), 32 + 28 * math.sin(ang))
            hexa.moveTo(pt) if i == 0 else hexa.lineTo(pt)
        hexa.closeSubpath()
        p.setPen(QPen(C("accent"), 3))
        p.setBrush(QColor("#000000"))
        p.drawPath(hexa)
        p.setPen(C("accent"))
        p.setFont(fuente(F_DISPLAY, 30, QFont.Weight.Bold))
        p.drawText(QRectF(0, 0, 64, 64), CENTRO, "S")
        p.end()
        return QIcon(pm)

    # ── fondo animado: polvo dorado, dos halos y el brillo que sigue al mouse ──
    class Fondo(QWidget):
        def __init__(self, animar):
            super().__init__()
            self.animar = animar
            self.t0 = time.time()
            self.mouse = None
            self.setMouseTracking(True)
            random.seed(7)
            self.motas = [dict(x=random.random(), y=random.random(), r=random.uniform(0.7, 2.3),
                               v=random.uniform(0.004, 0.016), a=random.uniform(0.12, 0.55),
                               f=random.uniform(0, 6.3), s=random.uniform(0.3, 1.2)) for _ in range(70)]
            self.reloj = QTimer(self)
            self.reloj.timeout.connect(self.update)
            self.ritmo(50)

        def ritmo(self, ms):
            if not self.animar:
                return
            if ms:
                self.reloj.start(ms)
            else:                                        # ventana sin foco o minimizada: no repintar nada
                self.reloj.stop()

        def mouse_en(self, pos):
            self.mouse = pos
            if not self.animar:
                self.update()

        def paintEvent(self, _):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            w, h = self.width(), self.height()
            t = (time.time() - self.t0) if self.animar else 0.0
            p.fillRect(self.rect(), C("canvas"))
            if es_midnight(T):                           # nuevo: rejilla y foco de luz (una vez por tamaño)
                p.drawPixmap(0, 0, ST.atmosfera(w, h, T))
                if self.animar and hasattr(ST, "barrido"):           # v2.6: línea de escáner sobre la rejilla
                    ST.barrido(p, w, h, t, T)
            alfa = 0.075 if T["oscuro"] else 0.16
            for i, (cx, cy, rad, vel) in enumerate(((0.18, 0.12, 520, 0.05), (0.86, 0.9, 460, 0.035))):
                x = (cx + 0.05 * math.sin(t * vel + i)) * w
                y = (cy + 0.04 * math.cos(t * vel * 1.3 + i)) * h
                g = QRadialGradient(x, y, rad)
                g.setColorAt(0, C("accent", alfa))
                g.setColorAt(1, C("accent", 0.0))
                p.fillRect(self.rect(), QBrush(g))
            if self.mouse is not None:
                g = QRadialGradient(QPointF(self.mouse), 300)
                g.setColorAt(0, C("accent", 0.07))
                g.setColorAt(1, C("accent", 0.0))
                p.fillRect(self.rect(), QBrush(g))
            p.setPen(Qt.PenStyle.NoPen)
            chispa = "cta" if "cta" in T else "accent"
            for i, m in enumerate(self.motas):
                y = (m["y"] - t * m["v"]) % 1.0
                x = (m["x"] + 0.012 * math.sin(t * m["s"] + m["f"])) % 1.0
                a = m["a"] * (0.65 + 0.35 * math.sin(t * 1.7 + m["f"]))
                p.setBrush(C(chispa if i % 9 == 0 else "accent", a))      # v2.6: algunas chispas rojas (El Diablo)
                p.drawEllipse(QPointF(x * w, y * h), m["r"], m["r"])

    # ── linea divisoria con un destello que la recorre ──
    class Raya(QWidget):
        def __init__(self, fondo):
            super().__init__()
            self.fondo = fondo
            self.setFixedHeight(2)

        def paintEvent(self, _):
            p = QPainter(self)
            w = self.width()
            p.fillRect(0, 0, w, 1, C("line"))
            if not self.fondo.animar:
                return
            t = (time.time() - self.fondo.t0) % 7.0
            if t < 2.6:
                x = suave(t / 2.6) * (w + 240) - 120
                g = QLinearGradient(x - 120, 0, x + 120, 0)
                g.setColorAt(0, C("accent", 0))
                g.setColorAt(0.5, C("accent_hover", 0.9))
                g.setColorAt(1, C("accent", 0))
                p.fillRect(QRectF(x - 120, 0, 240, 2), QBrush(g))

    # ── emblema del encabezado ──
    class Emblema(QWidget):
        def __init__(self, fondo):
            super().__init__()
            self.fondo = fondo
            self.setFixedSize(56, 56)

        def paintEvent(self, _):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            t = (time.time() - self.fondo.t0) if self.fondo.animar else 0
            p.setPen(QPen(C("accent"), 1.6))
            p.setBrush(C("accent_soft"))
            hexa = QPainterPath()
            for i in range(6):
                ang = math.radians(60 * i - 30)
                pt = QPointF(28 + 24 * math.cos(ang), 28 + 24 * math.sin(ang))
                hexa.moveTo(pt) if i == 0 else hexa.lineTo(pt)
            hexa.closeSubpath()
            p.drawPath(hexa)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(C("accent", 0.55), 1.2, Qt.PenStyle.DashLine))
            p.save()
            p.translate(QPointF(28, 28))
            p.rotate((t * 12) % 360)
            p.drawEllipse(QPointF(0, 0), 15.5, 15.5)
            p.restore()
            p.setPen(C("accent"))
            p.setFont(fuente(F_DISPLAY, 19, QFont.Weight.Bold))
            p.drawText(QRectF(0, 0, 56, 56), CENTRO, "S")

    # ── tarjeta de un modulo ──
    class Flujo(QLayout):                                # nuevo v3.1: fila que baja de línea cuando no cabe
        def __init__(self, padre=None, h=8, v=6):
            super().__init__(padre)
            self._it, self.h, self.v = [], h, v
            self.setContentsMargins(0, 0, 0, 0)

        def addItem(self, it):
            self._it.append(it)

        def count(self):
            return len(self._it)

        def itemAt(self, i):
            return self._it[i] if 0 <= i < len(self._it) else None

        def takeAt(self, i):
            return self._it.pop(i) if 0 <= i < len(self._it) else None

        def expandingDirections(self):
            return Qt.Orientation(0)

        def hasHeightForWidth(self):
            return True

        def heightForWidth(self, w):
            return self._hacer(QRect(0, 0, w, 0), True)

        def setGeometry(self, r):
            super().setGeometry(r)
            self._hacer(r, False)

        def sizeHint(self):
            return self.minimumSize()

        def minimumSize(self):
            s = QSize()
            for i in self._it:
                if not i.isEmpty():
                    s = s.expandedTo(i.minimumSize())
            return s

        def _hacer(self, r, prueba):
            x0, der = r.x(), r.right()
            y, lineas, linea, ancho = r.y(), [], [], 0
            for it in self._it:
                if it.isEmpty():
                    continue
                w = min(it.sizeHint().width(), max(der - x0 + 1, 1))
                if linea and ancho + self.h + w > der - x0 + 1:
                    lineas.append(linea)
                    linea, ancho = [], 0
                ancho += (self.h if linea else 0) + w
                linea.append((it, w))
            if linea:
                lineas.append(linea)
            for n, ln in enumerate(lineas):
                alto, x = max(it.sizeHint().height() for it, _ in ln), x0
                for it, w in ln:
                    if not prueba:
                        it.setGeometry(QRect(x, y + (alto - it.sizeHint().height()) // 2, w, it.sizeHint().height()))
                    x += w + self.h
                y += alto + (self.v if n < len(lineas) - 1 else 0)
            return y - r.y()

    def caja_flujo(h=8, v=6):                            # nuevo v3.1: (widget, layout Flujo) que se apila en angosto
        w = QWidget()
        lay = Flujo(w, h, v)
        pol = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        pol.setHeightForWidth(True)
        w.setSizePolicy(pol)
        return w, lay

    class Tarjeta(QWidget):
        pedir_abrir = Signal(object, bool)        # (modulo, con_consola)
        pedir_menu = Signal(object, QPoint)
        M, W, H = 8, 320, 70                      # cambio v3.6: tarjeta compacta (el ancho lo pone ubicar())

        def __init__(self, mod, fondo):
            super().__init__()
            self.mod, self.fondo = mod, fondo
            self.estado, self.detalle, self.abiertos = "lista", "", 0
            self.uso = []                              # 14 dias de uso, para la mini grafica
            self._aparicion = 0.0 if fondo.animar else 1.0
            self._realce = 0.0
            self._presion = 0.0
            self.setFixedSize(self.W + 2 * self.M, self.H + 2 * self.M)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.setMouseTracking(True)
            self.setAccessibleName("Módulo %s" % mod["nombre"])
            self.an_realce = QPropertyAnimation(self, b"realce", self)
            self.an_presion = QPropertyAnimation(self, b"presion", self)
            self.an_aparicion = QPropertyAnimation(self, b"aparicion", self)
            self.an_aparicion.setDuration(560)
            self.an_aparicion.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _g_ap(self):
            return self._aparicion

        def _s_ap(self, v):
            self._aparicion = v
            self.update()

        def _g_re(self):
            return self._realce

        def _s_re(self, v):
            self._realce = v
            self.update()

        def _g_pr(self):
            return self._presion

        def _s_pr(self, v):
            self._presion = v
            self.update()

        aparicion = Property(float, _g_ap, _s_ap)
        realce = Property(float, _g_re, _s_re)
        presion = Property(float, _g_pr, _s_pr)

        def aparecer(self, retardo):
            if not self.fondo.animar:
                self._aparicion = 1.0
                return
            self.an_aparicion.setStartValue(0.0)
            self.an_aparicion.setEndValue(1.0)
            QTimer.singleShot(retardo, self.an_aparicion.start)

        def _ir(self, an, hasta, ms):
            an.stop()
            an.setDuration(ms if self.fondo.animar else 0)
            an.setEasingCurve(QEasingCurve.Type.OutCubic)
            an.setStartValue(getattr(self, an.propertyName().data().decode()))
            an.setEndValue(hasta)
            an.start()

        def poner_estado(self, estado, detalle="", abiertos=0):
            self.estado, self.detalle, self.abiertos = estado, detalle, abiertos
            desc = self.mod.get("descripcion", "")                     # cambio v3.6: la descripción larga va al tooltip
            self.setToolTip((desc + "\n\n" if desc else "") + detalle)
            self.update()

        def ancho(self, w):                                            # nuevo v3.6: el ancho sigue a la columna
            w = max(200, int(w) - 2 * self.M)
            if w != self.W:
                self.W = w
                self.setFixedSize(self.W + 2 * self.M, self.H + 2 * self.M)

        def enterEvent(self, e):
            self._ir(self.an_realce, 1.0, 190)

        def leaveEvent(self, e):
            self._ir(self.an_realce, 0.0, 280)

        def focusInEvent(self, e):
            self.update()

        def focusOutEvent(self, e):
            self.update()

        def mouseMoveEvent(self, e):
            self.fondo.mouse_en(self.mapTo(self.fondo, e.position().toPoint()))

        def mousePressEvent(self, e):
            if e.button() == Qt.MouseButton.LeftButton:
                self.setFocus()
                self._ir(self.an_presion, 1.0, 90)

        def mouseReleaseEvent(self, e):
            if e.button() == Qt.MouseButton.LeftButton:
                self._ir(self.an_presion, 0.0, 260)
                if self.rect().contains(e.position().toPoint()):
                    self.pedir_abrir.emit(self.mod, False)

        def contextMenuEvent(self, e):
            self.pedir_menu.emit(self.mod, e.globalPos())

        def keyPressEvent(self, e):
            if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                self._ir(self.an_presion, 1.0, 90)
                QTimer.singleShot(120, lambda: self._ir(self.an_presion, 0.0, 260))
                self.pedir_abrir.emit(self.mod, False)
            else:
                super().keyPressEvent(e)

        def _icono(self, p, caja):
            tipo = self.mod.get("icono", "generico")
            p.save()
            p.translate(caja.center())
            s = caja.width() / 44.0
            p.scale(s, s)
            pluma = QPen(C("accent"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pluma)
            p.setBrush(Qt.BrushStyle.NoBrush)
            if tipo == "reproceso":
                r = 11
                p.drawArc(QRectF(-r, -r, 2 * r, 2 * r), 30 * 16, 150 * 16)
                p.drawArc(QRectF(-r, -r, 2 * r, 2 * r), 210 * 16, 150 * 16)
                for ang in (30, 210):
                    a = math.radians(ang)
                    x, y = r * math.cos(a), -r * math.sin(a)
                    p.drawLine(QPointF(x, y), QPointF(x - 5, y - 3))
                    p.drawLine(QPointF(x, y), QPointF(x + 1, y - 6))
            elif tipo == "rx":
                doc = QPainterPath()
                doc.moveTo(-11, -14)
                doc.lineTo(3, -14)
                doc.lineTo(9, -8)
                doc.lineTo(9, 2)
                doc.moveTo(-11, -14)
                doc.lineTo(-11, 13)
                doc.lineTo(-1, 13)
                p.drawPath(doc)
                p.setPen(QPen(C("accent", 0.6), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(-6, -6), QPointF(2, -6))
                p.drawLine(QPointF(-6, -1), QPointF(4, -1))
                p.setPen(pluma)
                p.drawEllipse(QPointF(6, 7), 5.5, 5.5)
                p.drawLine(QPointF(10, 11), QPointF(14.5, 15.5))
            elif tipo == "tramas":
                p.drawLine(QPointF(-6, -10), QPointF(-15, 0))
                p.drawLine(QPointF(-15, 0), QPointF(-6, 10))
                p.drawLine(QPointF(6, -10), QPointF(15, 0))
                p.drawLine(QPointF(15, 0), QPointF(6, 10))
                p.setPen(QPen(C("accent_hover"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(3, -13), QPointF(-3, 13))
            elif tipo == "auditoria":
                esc = QPainterPath()
                esc.moveTo(0, -15)
                esc.lineTo(13, -10)
                esc.cubicTo(13, 4, 7, 11, 0, 15)
                esc.cubicTo(-7, 11, -13, 4, -13, -10)
                esc.closeSubpath()
                p.drawPath(esc)
                p.setPen(QPen(C("accent_hover"), 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawLine(QPointF(-6, 0), QPointF(-2, 4.5))
                p.drawLine(QPointF(-2, 4.5), QPointF(6, -5))
            elif tipo == "doctor":                       # cruz con pulso
                p.setPen(QPen(C("accent"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(-14, -10), QPointF(14, -10))
                p.drawLine(QPointF(0, -16), QPointF(0, -4))
                p.setPen(QPen(C("accent_hover"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                pulso = QPainterPath()
                pulso.moveTo(-15, 6)
                pulso.lineTo(-7, 6)
                pulso.lineTo(-4, -1)
                pulso.lineTo(1, 13)
                pulso.lineTo(5, 2)
                pulso.lineTo(8, 6)
                pulso.lineTo(15, 6)
                p.drawPath(pulso)
            elif tipo == "envio":                        # v2.7: servidor con flecha de envío
                for y in (-2, 7):
                    p.drawRoundedRect(QRectF(-14, y, 20, 7), 2, 2)
                    p.drawPoint(QPointF(-10, y + 3.5))
                p.setPen(QPen(C("accent_hover"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawLine(QPointF(-2, -6), QPointF(13, -15))
                p.drawLine(QPointF(13, -15), QPointF(6, -15))
                p.drawLine(QPointF(13, -15), QPointF(13, -8))
            elif tipo == "rescate":                      # v2.8: carpeta con lupa (Rescate FTP)
                car = QPainterPath()
                car.moveTo(-15, 12)
                car.lineTo(-15, -11)
                car.lineTo(-6, -11)
                car.lineTo(-3, -7)
                car.lineTo(15, -7)
                car.lineTo(15, 12)
                car.closeSubpath()
                p.drawPath(car)
                p.setPen(QPen(C("accent_hover"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawEllipse(QPointF(1, 2), 5.5, 5.5)
                p.drawLine(QPointF(5, 6), QPointF(9.5, 10.5))
            elif tipo == "diagnostico":                  # v3.0: portapapeles con visto (Diagnóstico mySatcom)
                p.drawRoundedRect(QRectF(-12, -12, 24, 27), 3, 3)
                p.drawRoundedRect(QRectF(-5, -16, 10, 6), 2, 2)
                p.setPen(QPen(C("accent_hover"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawLine(QPointF(-6, 2), QPointF(-1, 7))
                p.drawLine(QPointF(-1, 7), QPointF(7, -3))
            else:
                p.setBrush(C("accent"))
                p.setPen(Qt.PenStyle.NoPen)
                for x in (-9, 0, 9):
                    for y in (-9, 0, 9):
                        p.drawEllipse(QPointF(x, y), 2.6, 2.6)
            p.restore()

        def _pastilla(self):                                           # cambio v3.6: solo cuando hay algo que decir
            if self.estado == "falta":
                return "Falta el archivo", "bad"
            if self.estado == "error":
                return "Se cerró con error", "bad"
            if self.mod.get("_alerta"):                                 # n30: Pendientes con urgentes
                return self.mod["_alerta"]
            if self.abiertos:
                return ("Abierta" if self.abiertos == 1 else "Abierta ×%d" % self.abiertos), "accent"
            return None, None

        def paintEvent(self, _):                                       # cambio v3.6: fila compacta
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            ap, re_, pr = suave(min(max(self._aparicion, 0.0), 1.0)), self._realce, self._presion
            p.setOpacity(ap)
            M = self.M
            caja = QRectF(M, M, self.W, self.H)
            p.translate(0, (1 - ap) * 14 - re_ * 2)
            if pr:
                esc = 1 - 0.012 * pr
                p.translate(caja.center())
                p.scale(esc, esc)
                p.translate(-caja.center())
            foco = self.hasFocus()
            fuerza = max(re_, 0.45 if foco else 0.0)
            if fuerza > 0.01:
                for i in range(5, 0, -1):
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(C("accent", 0.035 * fuerza * (6 - i) / 5))
                    p.drawRoundedRect(caja.adjusted(-i * 1.4, -i * 1.4, i * 1.4, i * 1.4), 12 + i, 12 + i)
            g = QLinearGradient(caja.topLeft(), caja.bottomRight())
            g.setColorAt(0, QColor(T["surface2"]) if fuerza else QColor(T["surface"]))
            g.setColorAt(1, QColor(T["canvas2"]))
            p.setBrush(QBrush(g))
            borde = QColor(T["line"])
            borde = QColor.fromRgbF(*(borde.getRgbF()[i] + (C("accent").getRgbF()[i] - borde.getRgbF()[i]) * fuerza
                                      for i in range(3)))
            p.setPen(QPen(borde, 1.0 + 0.4 * fuerza))
            p.drawRoundedRect(caja, 12, 12)
            if fuerza > 0.01 and self.fondo.animar:
                t = (time.time() - self.fondo.t0) % 2.4 / 2.4
                x = caja.left() + 16 + (caja.width() - 32) * t
                gl = QLinearGradient(x - 60, 0, x + 60, 0)
                gl.setColorAt(0, C("accent_hover", 0))
                gl.setColorAt(0.5, C("accent_hover", 0.9 * fuerza))
                gl.setColorAt(1, C("accent_hover", 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(gl))
                p.drawRect(QRectF(x - 60, caja.top(), 120, 1.5))
            ic = QRectF(caja.left() + 14, caja.center().y() - 20, 40, 40)
            p.setPen(QPen(C("accent", 0.35 + 0.4 * fuerza), 1))
            p.setBrush(C("accent_soft"))
            p.drawRoundedRect(ic, 10, 10)
            self._icono(p, ic.adjusted(1, 1, -1, -1))
            der = caja.right() - 14                                    # de derecha a izquierda: tecla y pastilla
            if self.mod.get("tecla"):
                p.setFont(fuente(F_MONO, 10, QFont.Weight.DemiBold))
                tec = QRectF(der - 22, caja.center().y() - 11, 22, 22)
                p.setPen(QPen(C("muted", 0.6), 1))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(tec, 5, 5)
                p.setPen(C("muted"))
                p.drawText(tec, CENTRO, str(self.mod["tecla"])[:1])
                der = tec.left() - 10
            texto, color = self._pastilla()
            fr = None
            if texto and color in ("bad", "warn"):                     # n30: pastilla de alerta sólida, con icono
                try:
                    import avisos_ui as AV
                    fr = AV.NIVELES[AV.nivel_de(color)]
                except ImportError:
                    fr = None
            if fr:
                texto = "%s %s" % (fr["icono"], texto)
                p.setFont(AV.fuente(fuente(F_TEXTO, 12, QFont.Weight.ExtraBold)))
                fm = QFontMetrics(p.font())
                ancho = fm.horizontalAdvance(texto) + 24
                past = QRectF(der - ancho, caja.center().y() - 13, ancho, 26)
                p.setPen(QPen(QColor(fr["borde"]), 1.5))
                p.setBrush(QColor(fr["fondo"]))
                p.drawRoundedRect(past, 13, 13)
                p.setPen(QColor(fr["texto"]))
                p.drawText(past, CENTRO, texto)
                der = past.left() - 10
                texto = None
            if texto:
                p.setFont(fuente(F_TEXTO, 11, QFont.Weight.DemiBold))
                fm = QFontMetrics(p.font())
                ancho = fm.horizontalAdvance(texto) + 20 + (12 if color == "accent" else 0)
                past = QRectF(der - ancho, caja.center().y() - 11, ancho, 22)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(C(color + "_soft"))
                p.drawRoundedRect(past, 11, 11)
                if color == "accent":
                    t = (time.time() - self.fondo.t0) if self.fondo.animar else 0
                    lat = 0.55 + 0.45 * math.sin(t * 4.2)
                    p.setBrush(C("accent_hover", lat))
                    p.drawEllipse(QPointF(past.left() + 11, past.center().y()), 3.2, 3.2)
                    p.setPen(C(color))
                    p.drawText(past.adjusted(18, 0, -6, 0), IZQ, texto)
                else:
                    p.setPen(C(color))
                    p.drawText(past, CENTRO, texto)
                der = past.left() - 10
            x0 = ic.right() + 14
            ancho_txt = max(int(der - x0), 40)
            p.setPen(C("ink"))
            p.setFont(fuente(F_DISPLAY, 15, QFont.Weight.DemiBold))
            fm = QFontMetrics(p.font())
            p.drawText(QRectF(x0, caja.top() + 11, ancho_txt, 24), IZQ,
                       fm.elidedText(self.mod["nombre"], Qt.TextElideMode.ElideRight, ancho_txt))
            p.setPen(C("bad") if self.estado == "falta" else C("muted"))
            p.setFont(fuente(F_TEXTO, 12))
            fm = QFontMetrics(p.font())
            sub = ("Falta %s · clic para elegirlo" % self.mod.get("script", "")) if self.estado == "falta" else \
                (self.mod.get("corta") or self.mod.get("descripcion", ""))
            p.drawText(QRectF(x0, caja.top() + 36, ancho_txt, 22), IZQ,
                       fm.elidedText(sub, Qt.TextElideMode.ElideRight, ancho_txt))

    # ── ficha de un numero grande (KPI) ──
    def vaciar_layout(lay):                              # nuevo (04/12): quita y borra los widgets de un layout
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    class Curva(QWidget):                                # nuevo (04/12): «¿Qué pasa si…?», pendientes día a día
        def __init__(self):
            super().__init__()
            self.serie, self.inicio = [], 0
            self.setFixedHeight(90)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        def poner(self, serie, inicio):
            self.serie, self.inicio = list(serie or []), inicio
            self.update()

        def paintEvent(self, _):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            p.setBrush(C("surface"))
            p.setPen(QPen(C("line"), 1))
            p.drawRoundedRect(r, 10, 10)
            vals = [self.inicio] + self.serie
            if len(vals) < 2:
                return
            alto = max(max(vals), 1)
            area = r.adjusted(14, 12, -60, -18)
            puntos = [QPointF(area.left() + area.width() * i / (len(vals) - 1),
                              area.bottom() - area.height() * v / alto) for i, v in enumerate(vals)]
            fin = vals[-1]
            color = C("ok") if fin == 0 else C("bad") if fin > self.inicio else C("warn")
            p.setPen(QPen(color, 2.4))
            for a, b in zip(puntos, puntos[1:]):
                p.drawLine(a, b)
            p.setPen(C("muted"))
            p.setFont(fuente(F_TEXTO, 10))
            p.drawText(QRectF(area.left(), area.bottom() + 2, 80, 14), IZQ, "hoy %d" % self.inicio)
            p.drawText(QRectF(area.right() - 80, area.bottom() + 2, 80, 14),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "día %d" % (len(vals) - 1))
            p.setPen(color)
            p.setFont(fuente(F_TEXTO, 12, QFont.Weight.DemiBold))
            p.drawText(QRectF(area.right() + 6, puntos[-1].y() - 9, 54, 18), IZQ, str(fin))

    class Kpi(QWidget):
        def __init__(self, etiqueta, color=None):
            super().__init__()
            self.etiqueta, self.color, self.numero, self.nota = etiqueta, color, "–", ""
            self.setFixedHeight(84)
            self.setMinimumWidth(150)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        def sizeHint(self):                                  # v3.12: van en una fila que baja de línea (Flujo)
            return QSize(190, 84)

        def al_clic(self, fn, ayuda=""):                     # nuevo v3.13: el KPI abre su lista con un clic
            self._fn = fn
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip(ayuda)

        def mousePressEvent(self, e):
            fn = getattr(self, "_fn", None)
            if fn and e.button() == Qt.MouseButton.LeftButton:
                return fn()
            super().mousePressEvent(e)

        def poner(self, numero, nota="", color=None):
            self.numero, self.nota = str(numero), nota
            if color:
                self.color = color
            self.update()

        def paintEvent(self, _):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            p.setBrush(C("surface"))
            p.setPen(QPen(C("line"), 1))
            p.drawRoundedRect(r, 12, 12)
            p.setPen(C(self.color) if self.color else C("ink"))
            p.setFont(fuente(F_DISPLAY, 30, QFont.Weight.DemiBold))
            p.drawText(r.adjusted(16, 8, -12, -30), IZQ, self.numero)
            p.setPen(C("muted"))
            p.setFont(fuente(F_TEXTO, 12))
            p.drawText(r.adjusted(16, 48, -12, -6), IZQ, self.etiqueta + ("  ·  " + self.nota if self.nota else ""))

    # ── pastilla de color en una celda ──
    class Pastilla(QStyledItemDelegate):
        def paint(self, p, opcion, indice):
            o = QStyleOptionViewItem(opcion)
            self.initStyleOption(o, indice)
            tono = indice.data(ROL_TONO)
            if not tono:
                return super().paint(p, opcion, indice)
            o.text = ""
            o.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, o, p, o.widget)
            texto = indice.data()
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setFont(fuente(F_TEXTO, 12, QFont.Weight.DemiBold))
            fm = QFontMetrics(p.font())
            texto = fm.elidedText(str(texto), Qt.TextElideMode.ElideRight, opcion.rect.width() - 32)
            ancho = fm.horizontalAdvance(texto) + 22
            caja = QRectF(opcion.rect.left() + 10, opcion.rect.center().y() - 10.5, ancho, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(C(tono + "_soft") if tono + "_soft" in T else C("accent_soft"))
            p.drawRoundedRect(caja, 11, 11)
            p.setPen(C(tono))
            p.drawText(caja, CENTRO, texto)
            p.restore()

    def tabla_nueva(columnas, anchos=()):
        t = QTableWidget(0, len(columnas))
        t.setHorizontalHeaderLabels(columnas)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(36)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSortingEnabled(True)
        h = t.horizontalHeader()
        h.setDefaultAlignment(IZQ)
        h.setHighlightSections(False)
        for i, w in enumerate(anchos):
            t.setColumnWidth(i, w)
        h.setStretchLastSection(True)
        return t

    def poner_filas(t, filas, col_pastilla=None, tono_de=None, mono=(), tonos=None, datos=None):
        """filas: lista de listas de celdas; tono_de(fila) o tonos[i] -> tono de la pastilla;
        datos[i] queda en UserRole de la primera celda (se asigna antes de ordenar, asi no se cruza)."""
        t.setSortingEnabled(False)
        t.setRowCount(len(filas))
        if col_pastilla is not None:
            t.setItemDelegateForColumn(col_pastilla, Pastilla(t))
        f_mono = fuente(F_MONO, 12)
        for r, fila in enumerate(filas):
            tono = tonos[r] if tonos else (tono_de(fila) if tono_de else None)
            for c, v in enumerate(fila):
                it = QTableWidgetItem(str(v))
                it.setToolTip(str(v))
                if c == col_pastilla and tono:
                    it.setData(ROL_TONO, tono)
                if c == 0 and datos:
                    it.setData(Qt.ItemDataRole.UserRole, datos[r])
                if c in mono:
                    it.setFont(f_mono)
                t.setItem(r, c, it)
        t.setSortingEnabled(True)

    # ── aviso flotante abajo ──
    class Aviso(QWidget):
        def __init__(self, padre, fondo):
            super().__init__(padre)
            self.fondo = fondo
            self.texto, self.color, self._vida = "", "accent", 0.0
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.an = QPropertyAnimation(self, b"vida", self)
            self.apagar = QTimer(self)
            self.apagar.setSingleShot(True)
            self.apagar.timeout.connect(lambda: self._ir(0.0, 420))
            self.hide()

        def _g(self):
            return self._vida

        def _s(self, v):
            self._vida = v
            self.setVisible(v > 0.01)
            self.update()

        vida = Property(float, _g, _s)

        def _ir(self, hasta, ms):
            self.an.stop()
            self.an.setDuration(ms if self.fondo.animar else 0)
            self.an.setEasingCurve(QEasingCurve.Type.OutCubic)
            self.an.setStartValue(self._vida)
            self.an.setEndValue(hasta)
            self.an.start()

        def mostrar(self, texto, color="accent", ms=5000):
            self.texto, self.color = texto, color if color in ("ok", "bad", "warn", "accent") else "accent"
            self.raise_()
            self._ir(1.0, 320)
            self.apagar.start(ms)
            if self.color in ("bad", "warn") and self.fondo.animar:   # n30: los avisos de alerta pulsan 2 veces
                if getattr(self, "_pulso", None) is None:
                    self._pulso = QVariantAnimation(self)
                    self._pulso.valueChanged.connect(lambda _v: self.update())
                    self._pulso.setDuration(1100)
                    self._pulso.setStartValue(0.0)
                    self._pulso.setEndValue(1.0)
                self._pulso.stop()
                self._pulso.start()

        def _franja(self):
            """n30: bad/warn como franja deslumbrante (avisos_ui): fondo, texto, borde, icono; None si no aplica."""
            if self.color not in ("bad", "warn"):
                return None
            try:
                import avisos_ui as AV
            except ImportError:
                return None
            return AV.NIVELES[AV.nivel_de(self.color)]

        def paintEvent(self, _):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setOpacity(self._vida)
            p.translate(0, (1 - self._vida) * 16)
            fr = self._franja()
            if fr:                                                     # n30: rojo/ámbar sólido, icono, negrita
                pul = getattr(self, "_pulso", None)
                if pul is not None and pul.state() == QAbstractAnimation.State.Running:
                    p.setOpacity(self._vida * (1 - 0.6 * abs(math.sin(2 * math.pi * float(pul.currentValue() or 0)))))
                import avisos_ui as AV
                p.setFont(AV.fuente(fuente(F_TEXTO, 15, QFont.Weight.ExtraBold)))
                fm = QFontMetrics(p.font())
                texto = "%s  %s" % (fr["icono"], self.texto)
                texto = fm.elidedText(texto, Qt.TextElideMode.ElideRight, self.width() - 70)
                ancho = fm.horizontalAdvance(texto) + 48
                caja = QRectF((self.width() - ancho) / 2, 3, ancho, 42)
                p.setPen(QPen(QColor(fr["borde"]), 1))
                p.setBrush(QColor(fr["fondo"]))
                p.drawRoundedRect(caja, 10, 10)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(fr["borde"]))
                p.drawRoundedRect(QRectF(caja.left(), caja.top(), 8, caja.height()), 4, 4)
                p.setPen(QColor(fr["texto"]))
                p.drawText(caja.adjusted(22, 0, -12, 0), IZQ, texto)
                return
            p.setFont(fuente(F_TEXTO, 13, QFont.Weight.DemiBold))
            fm = QFontMetrics(p.font())
            texto = fm.elidedText(self.texto, Qt.TextElideMode.ElideRight, self.width() - 60)
            ancho = fm.horizontalAdvance(texto) + 44
            caja = QRectF((self.width() - ancho) / 2, 4, ancho, 40)
            p.setPen(QPen(C(self.color), 1))
            p.setBrush(QColor(T["surface2"]))
            p.drawRoundedRect(caja, 12, 12)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(C(self.color))
            p.drawEllipse(QPointF(caja.left() + 18, caja.center().y()), 4, 4)
            p.setPen(C("ink"))
            p.drawText(caja.adjusted(32, 0, -12, 0), IZQ, texto)

    # ── paleta de comandos (Ctrl+K) ──
    class Atajo(QStyledItemDelegate):                            # nuevo v3.13: «1», «Ctrl+2», «F11» a la derecha
        def paint(self, p, opcion, indice):
            super().paint(p, opcion, indice)
            atajo = indice.data(Qt.ItemDataRole.UserRole + 1)
            if atajo:
                p.save()
                p.setPen(C("muted"))
                p.setFont(fuente(F_MONO, 11))
                p.drawText(QRectF(opcion.rect).adjusted(0, 0, -14, 0),
                           int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), str(atajo))
                p.restore()

    class Paleta(QWidget):
        def __init__(self, ventana):
            super().__init__(ventana.fondo)
            self.v = ventana
            self.comandos = []
            self.hide()
            col = QVBoxLayout(self)
            col.setContentsMargins(0, 0, 0, 0)
            self.caja = QFrame(objectName="panel")
            self.caja.setFixedWidth(600)
            c = QVBoxLayout(self.caja)
            c.setContentsMargins(14, 8, 14, 10)
            c.setSpacing(4)
            self.entrada = QLineEdit(objectName="paleta", placeholderText="Escribe un comando o un número…")
            self.entrada.textChanged.connect(self.filtrar)
            self.entrada.returnPressed.connect(self.ejecutar)
            c.addWidget(self.entrada)
            raya = QFrame()
            raya.setFixedHeight(1)
            raya.setStyleSheet("background: %s" % T["line"])
            c.addWidget(raya)
            self.lista = QListWidget()
            self.lista.setFixedHeight(300)
            self.lista.setItemDelegate(Atajo(self.lista))             # nuevo v3.13: tecla a la derecha
            self.atajos = {}
            self.lista.itemActivated.connect(lambda _: self.ejecutar())
            self.lista.itemClicked.connect(lambda _: self.ejecutar())
            c.addWidget(self.lista)
            self.ayuda = QLabel("↑↓ para moverte · Enter ejecuta · Esc cierra", objectName="pista")
            c.addWidget(self.ayuda)
            col.addWidget(self.caja, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            col.setContentsMargins(0, 90, 0, 0)

        def paintEvent(self, _):
            p = QPainter(self)
            p.fillRect(self.rect(), QColor(0, 0, 0, 150 if T["oscuro"] else 70))

        def mousePressEvent(self, e):
            if not self.caja.geometry().contains(e.position().toPoint()):
                self.cerrar()

        def keyPressEvent(self, e):
            if e.key() == Qt.Key.Key_Escape:
                return self.cerrar()
            if e.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                paso = 1 if e.key() == Qt.Key.Key_Down else -1
                f = self.lista.currentRow() + paso
                while 0 <= f < self.lista.count() and not self._elegible(f):   # v3.13: salta los títulos de grupo
                    f += paso
                if 0 <= f < self.lista.count():
                    self.lista.setCurrentRow(f)
                return
            super().keyPressEvent(e)

        def _elegible(self, fila):
            it = self.lista.item(fila)
            return bool(it and it.flags() & Qt.ItemFlag.ItemIsSelectable)

        def _titulo(self, texto):                                    # nuevo v3.13: «Sistemas», «Herramientas», …
            it = QListWidgetItem(texto.upper())
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            f = it.font()
            f.setPointSizeF(max(f.pointSizeF() - 2, 7))
            f.setBold(True)
            it.setFont(f)
            it.setForeground(C("muted"))
            self.lista.addItem(it)

        def _comando(self, nombre, fn):
            it = QListWidgetItem(nombre)
            it.setData(Qt.ItemDataRole.UserRole, ("cmd", fn))
            it.setData(Qt.ItemDataRole.UserRole + 2, nombre)
            atajo = self.atajos.get(nombre)
            if atajo:
                it.setData(Qt.ItemDataRole.UserRole + 1, atajo)
            self.lista.addItem(it)

        grupo_de = staticmethod(lambda nombre: grupo_paleta(nombre))

        def usados(self):
            v = self.v.cfg.value("paleta_usados", [])
            return [v] if isinstance(v, str) else list(v or [])

        def abrir(self):
            self.setGeometry(self.v.fondo.rect())
            self.comandos = self.v.comandos()
            self.atajos = {"Sistema %s: todas sus herramientas" % s["nombre"]: s["tecla"] for s in SISTEMAS.values()}   # v3.13
            self.atajos.update({"Ir a %s" % n: "Ctrl+%d" % (i + 1) for i, (_, n) in enumerate(self.v.VISTAS)})
            self.atajos["Pantalla completa"] = "F11"
            self.entrada.clear()
            self.filtrar("")
            self.show()
            self.raise_()
            self.entrada.setFocus()

        def cerrar(self):
            self.hide()

        def filtrar(self, texto):
            texto = texto.strip().lower()
            self.lista.clear()
            if texto and re.fullmatch(r"[\w\-]{3,}", texto) and any(ch.isdigit() for ch in texto):
                it = QListWidgetItem("Buscar «%s» en logs y tramas" % texto)
                it.setData(Qt.ItemDataRole.UserRole, ("buscar", texto))
                self.lista.addItem(it)
            # cambio v3.13: «Últimos usados» arriba (sin filtro) y luego por grupos, con la tecla a la derecha
            hay = [(n, fn) for n, fn in self.comandos if not texto or subsecuencia(texto, n.lower())]
            if not texto:
                por_nombre = dict(self.comandos)
                ult = [n for n in self.usados() if n in por_nombre][:5]
                if ult:
                    self._titulo("Últimos usados")
                    for n in ult:
                        self._comando(n, por_nombre[n])
            for g in ("Sistemas", "Herramientas", "Acciones"):
                del_grupo = [(n, fn) for n, fn in hay if self.grupo_de(n) == g]
                if del_grupo:
                    self._titulo(g)
                    for n, fn in del_grupo:
                        self._comando(n, fn)
            for f in range(self.lista.count()):
                if self._elegible(f):
                    self.lista.setCurrentRow(f)
                    break

        def ejecutar(self):
            it = self.lista.currentItem()
            if not it or not it.data(Qt.ItemDataRole.UserRole):
                return
            tipo, dato = it.data(Qt.ItemDataRole.UserRole)
            nombre = it.data(Qt.ItemDataRole.UserRole + 2)
            if nombre:                                               # nuevo v3.13: para «Últimos usados»
                self.v.cfg.setValue("paleta_usados", ([nombre] + [x for x in self.usados() if x != nombre])[:8])
            self.cerrar()
            if tipo == "buscar":
                self.v.buscar_global(dato)
            else:
                dato()

    def subsecuencia(aguja, pajar):
        """'aud log' coincide con 'Auditar el último log'."""
        for parte in aguja.split():
            i = 0
            for ch in pajar:
                if i < len(parte) and ch == parte[i]:
                    i += 1
            if i < len(parte):
                return False
        return True

    # ── hilo del buscador ──
    class Buscador(QThread):
        progreso = Signal(int, int, str)
        listo = Signal(list)

        def __init__(self, aguja, archivos, flip):
            super().__init__()
            self.aguja, self.archivos, self.flip = aguja, archivos, flip

        def run(self):
            try:
                res = buscar_numero(self.aguja, self.archivos, self.flip, lambda i, n, nom: self.progreso.emit(i, n, nom))
            except Exception as ex:
                res = [dict(archivo="", ruta="", donde="error", detalle=str(ex), tono="bad")]
            self.listo.emit(res)

    class HiloEstado(QThread):                                # nuevo v3.11 (03/12): estado del documento, solo lectura
        listo = Signal(object)

        def __init__(self, texto):
            super().__init__()
            self.texto = texto

        def run(self):
            try:
                r = ED.consultar_estado(ED.consultor_de_config(), self.texto)
            except Exception as ex:                       # sin config o sin BD: se dice, no se cae
                r = dict(veredicto="No pude ver el estado en la plataforma: %s" % str(ex)[:160], tono="", lineas=[])
            self.listo.emit(r)

    # ── ventana principal ──
    class Ventana(QMainWindow):
        VISTAS = (("modulos", "Inicio"), ("control", "Centro de control"), ("hoteles", "Hoteles"),
                  ("checklist", "Checklist"), ("bitacora", "Bitácora"))   # cambio v3.6: la primera vista se llama Inicio

        def __init__(self, carpeta, animar):
            super().__init__()
            self.cfg = _ajustes()                             # cambio v3.1: portable
            self.carpeta = carpeta or str(self.cfg.value(_llave("carpeta"), "") or "")   # cambio v3.1: por ubicación
            if not os.path.isdir(self.carpeta):
                self.carpeta = carpeta_propia()
            self.procesos = {}
            self.tarjetas = {}
            self.modulos = []
            self.mas = []                                                # nuevo v3.9
            self.ultimo_resumen = None
            self.lote_filas = []
            self.hilo = None
            self.setWindowTitle("Centro de herramientas SatcomLa  v%s%s" % (               # cambio v3.1: marca PORTABLE
                VERSION, "  ·  PORTABLE" if SS and SS.es_portable() else ""))
            self.setWindowIcon(icono_app())
            self.setMinimumSize(820, 600)
            pantalla = QApplication.primaryScreen()
            libre = pantalla.availableGeometry() if pantalla else None
            if libre:
                self.resize(min(1300, int(libre.width() * 0.92)), min(940, int(libre.height() * 0.92)))
                self.move(libre.center() - self.rect().center())
            else:
                self.resize(1240, 860)

            self.fondo = Fondo(animar)
            self.setCentralWidget(self.fondo)
            col = QVBoxLayout(self.fondo)
            col.setContentsMargins(34, 22, 34, 14)
            col.setSpacing(0)
            col.addLayout(self._encabezado())
            col.addSpacing(10)
            col.addLayout(self._navegacion())
            self.raya = Raya(self.fondo)
            col.addWidget(self.raya)
            col.addSpacing(8)
            self.franja_envios = QPushButton("")                       # nuevo v3.12 (03/12): el candado, a la vista
            self.franja_envios.setCursor(Qt.CursorShape.PointingHandCursor)
            self.franja_envios.setToolTip("Clic para cambiarlo. Con el candado puesto ningún módulo envía al API ni cambia secuenciales")
            self.franja_envios.clicked.connect(lambda _=False: self.alternar_candado())
            self.franja_envios.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            self.franja_envios.hide()
            col.addWidget(self.franja_envios)
            col.addSpacing(6)
            self.pila = QStackedWidget()
            self.pila.addWidget(self._vista_modulos())
            self.pila.addWidget(self._vista_control())
            self.pila.addWidget(self._vista_hoteles())
            self.pila.addWidget(self._vista_checklist())
            self.pila.addWidget(self._vista_bitacora())
            col.addWidget(self.pila, 1)
            col.addLayout(self._pie())

            self.aviso = Aviso(self.fondo, self.fondo)
            self.paleta = Paleta(self)
            self.vigia = QTimer(self)
            self.vigia.timeout.connect(self.vigilar)
            self.vigia.start(700)
            self.reloj = QTimer(self)
            self.reloj.timeout.connect(self.hora)
            self.reloj.start(1000)
            self.hora()
            self.radar_reloj = QTimer(self)                       # el centro de control se refresca solo
            self.radar_reloj.timeout.connect(lambda: self.pila.currentIndex() == 1 and self.refrescar_control())
            self.radar_reloj.start(60000)
            QShortcut(QKeySequence("F5"), self, self.recargar)
            QShortcut(QKeySequence("F11"), self, self.pantalla_completa)
            QShortcut(QKeySequence("Ctrl+O"), self, self.elegir_para_bandeja)
            QShortcut(QKeySequence("Ctrl+F"), self, lambda: (self.buscar.setFocus(), self.buscar.selectAll()))
            QShortcut(QKeySequence("Ctrl+K"), self, self.paleta.abrir)
            QShortcut(QKeySequence("Ctrl+Q"), self, self.salir)
            QShortcut(QKeySequence("Escape"), self, self._escape)   # cambio v3.5: primero cierra la paleta
            for n in range(0, 10):                       # cambio v3.2: el 0 abre Reproceso web
                QShortcut(QKeySequence(str(n)), self, lambda n=n: self.por_tecla(str(n)))
            for i in range(len(self.VISTAS)):
                QShortcut(QKeySequence("Ctrl+%d" % (i + 1)), self, lambda i=i: self.ver(i))
            QApplication.instance().installEventFilter(self)
            self.setAcceptDrops(True)
            self._bandeja_sistema()
            self.recargar(primera=True)
            self.ver(int(self.cfg.value("vista", 0) or 0))

        # ── construccion ─────────────────────────────────────────────────
        def _encabezado(self):                                         # cambio v3.6: chips de caso y candado + Ajustes
            fila = QHBoxLayout()
            fila.setSpacing(16)
            self.emblema = Emblema(self.fondo)
            fila.addWidget(self.emblema, 0, Qt.AlignmentFlag.AlignTop)
            tit = QVBoxLayout()
            tit.setSpacing(3)
            self.titulo = QLabel("Centro de herramientas", objectName="titulo")
            tit.addWidget(self.titulo)
            self.subtitulo = QLabel("SatcomLa  ·  Facturación electrónica", objectName="suave")   # v3.12: se cortaba
            self.subtitulo.setToolTip("Opera · Simphony · Micros · Servidor y mySatcom")
            tit.addWidget(self.subtitulo)
            self.resumen = QLabel("", objectName="suave")
            tit.addWidget(self.resumen)
            fila.addLayout(tit, 1)
            chips = QHBoxLayout()
            chips.setSpacing(8)
            if SS:
                self.b_incidente = QPushButton("", objectName="chip")
                self.b_incidente.setCursor(Qt.CursorShape.PointingHandCursor)
                self.b_incidente.clicked.connect(self.menu_incidente)
                chips.addWidget(self.b_incidente)
                self.b_candado = QPushButton("", objectName="chip")
                self.b_candado.setCursor(Qt.CursorShape.PointingHandCursor)
                self.b_candado.setToolTip("Clic para cambiarlo. Con el candado puesto ningún módulo envía al API ni cambia secuenciales")
                self.b_candado.clicked.connect(self.alternar_candado)
                chips.addWidget(self.b_candado)
                self.b_tipo = QPushButton("", objectName="chip")             # nuevo 15/12/2026: hosting / in-house
                self.b_tipo.setCursor(Qt.CursorShape.PointingHandCursor)
                self.b_tipo.setToolTip("Tipo de cliente: Hosting (ves sus comprobantes desde tu PC) o In-house "
                                       "(se trabaja en su servidor). Ordena las opciones de «Reprocesar»")
                self.b_tipo.clicked.connect(self.menu_tipo_cliente)
                chips.addWidget(self.b_tipo)
                self._pintar_tipo_cliente()
            self.b_ajustes = QPushButton("Ajustes", objectName="chip")
            self.b_ajustes.setCursor(Qt.CursorShape.PointingHandCursor)
            self.b_ajustes.setToolTip("Carpeta, recargar, tema, animación, perfil")
            self.b_ajustes.clicked.connect(self.menu_ajustes)
            chips.addWidget(self.b_ajustes)
            for b in ([self.b_incidente, self.b_candado, self.b_tipo] if SS else []) + [self.b_ajustes]:
                b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self.titulo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.subtitulo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self._angosto = False
            fila.addLayout(chips)
            fila.addSpacing(10)
            der = QVBoxLayout()
            der.setSpacing(0)
            self.l_hora = QLabel("", objectName="hora")
            self.l_hora.setAlignment(DER)
            self.l_fecha = QLabel("", objectName="suave", alignment=DER)
            der.addWidget(self.l_hora)
            der.addWidget(self.l_fecha)
            fila.addLayout(der)
            return fila

        def menu_ajustes(self):                                        # nuevo v3.6: lo que antes estaba en el pie
            m = QMenu(self)
            a = QAction("Carpeta: " + QFontMetrics(m.font()).elidedText(self.carpeta, Qt.TextElideMode.ElideMiddle, 320), m)
            a.setEnabled(False)
            a.setToolTip(self.carpeta)
            m.addAction(a)
            for txt, fn in (("Cambiar carpeta…", self.elegir_carpeta),
                            ("Abrir la carpeta", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.carpeta))),
                            ("Recargar módulos  (F5)", self.recargar)):
                a = QAction(txt, m)
                a.triggered.connect(lambda _=False, fn=fn: fn())
                m.addAction(a)
            m.addSeparator()
            a = QAction("Tema: %s…" % T["nombre"], m)
            a.triggered.connect(lambda: QTimer.singleShot(0, self.menu_tema))
            m.addAction(a)
            a = QAction("Animación", m)
            a.setCheckable(True)
            a.setChecked(self.fondo.animar)
            a.triggered.connect(lambda _=False: self.alternar_animacion())
            m.addAction(a)
            a = QAction("Modo escritorio remoto (letra grande, sin animación)", m)
            a.triggered.connect(self.modo_remoto)
            m.addAction(a)
            if SS:
                m.addSeparator()
                a = QAction("Perfil del servidor…", m)
                a.triggered.connect(lambda: self.ver_perfil(True))
                m.addAction(a)
                if SS.es_portable():
                    a = QAction("Sanitizar y salir…", m)
                    a.triggered.connect(self.sanitizar_y_salir)
                    m.addAction(a)
            m.exec(self.b_ajustes.mapToGlobal(QPoint(0, self.b_ajustes.height() + 4)))

        def _navegacion(self):
            fila = QHBoxLayout()
            fila.setSpacing(0)
            self.g_vista = QButtonGroup(self)
            self.b_vista = []
            for i, (clave, nombre) in enumerate(self.VISTAS):
                b = QPushButton(nombre, objectName="vista")
                b.setCheckable(True)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.setToolTip("Ctrl+%d" % (i + 1))
                b.clicked.connect(lambda _=False, i=i: self.ver(i))
                self.g_vista.addButton(b)
                self.b_vista.append(b)
                fila.addWidget(b)
            fila.addStretch(1)
            b = QPushButton("Ctrl+K", objectName="plano")
            b.setToolTip("Paleta de comandos")
            b.clicked.connect(lambda: self.paleta.abrir())   # cambio v3.5: la paleta se crea después; antes no hacía nada
            self.b_paleta = b
            fila.addWidget(b)
            return fila

        def _area_scroll(self):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
            area.viewport().setAutoFillBackground(False)
            w = QWidget()
            w.setAutoFillBackground(False)
            w.setMouseTracking(True)
            area.setWidget(w)
            area.viewport().setMouseTracking(True)
            return area, w

        def _vista_modulos(self):                                      # cambio v3.6: bandeja arriba, grupos en columnas
            self.area, self.rejilla_w = self._area_scroll()
            centro = QHBoxLayout(self.rejilla_w)
            centro.setContentsMargins(0, 14, 0, 14)
            self.contenido = QWidget()
            self.contenido.setMaximumWidth(self.ANCHO_MAX)
            cuerpo = QVBoxLayout(self.contenido)
            cuerpo.setContentsMargins(0, 0, 0, 0)
            cuerpo.setSpacing(22)
            cuerpo.addWidget(self._barra_caso())
            arriba = QHBoxLayout()
            arriba.setSpacing(self.HUECO)
            arriba.addWidget(self._bandeja(), 3)
            arriba.addWidget(self._panel_seguir(), 1)
            cuerpo.addLayout(arriba)
            self.fila_grupos = QWidget()                                # v3.11: se esconde mientras se ve un sistema
            fila = QHBoxLayout(self.fila_grupos)
            fila.setContentsMargins(0, 0, 0, 0)
            fila.setSpacing(self.HUECO)
            self.columnas = []
            for _ in range(3):
                w = QWidget()
                lay = QVBoxLayout(w)
                lay.setContentsMargins(0, 0, 0, 0)
                lay.setSpacing(16)
                fila.addWidget(w, 1, Qt.AlignmentFlag.AlignTop)
                self.columnas.append((w, lay))
            cuerpo.addWidget(self.fila_grupos)
            self.vista_sis = QFrame(objectName="vistaSistema")         # v3.11: las herramientas de un sistema
            self.vista_sis_lay = QVBoxLayout(self.vista_sis)
            self.vista_sis_lay.setContentsMargins(0, 0, 0, 0)
            self.vista_sis_lay.setSpacing(10)
            self.vista_sis.hide()
            self.sistema_abierto = None
            cuerpo.addWidget(self.vista_sis)
            cuerpo.addStretch(1)
            self.grupos_w = {}
            self._reparto = None
            centro.addStretch(1)
            centro.addWidget(self.contenido, 100)
            centro.addStretch(1)
            return self.area

        ANCHO_MAX, HUECO, COL_MIN = 1440, 18, 300                     # nuevo v3.6

        def _barra_caso(self):                                         # nuevo v3.6: el caso abierto, con acciones
            self.barra_caso = QFrame(objectName="barraCaso")
            caja, fila = caja_flujo(12, 8)
            col = QVBoxLayout(self.barra_caso)
            col.setContentsMargins(16, 10, 16, 10)
            col.addWidget(caja)
            self.l_caso = QLabel("", objectName="casoTitulo")
            fila.addWidget(self.l_caso)
            self.l_caso_sub = QLabel("", objectName="suave")
            fila.addWidget(self.l_caso_sub)
            for txt, fn in (("Abrir el Doctor con el caso", lambda: self.por_clave("doctor")),
                            ("Copiar nota de cierre", lambda: self.nota_incidente()),
                            ("Expediente", lambda: SS.incidente_actual() and QDesktopServices.openUrl(
                                QUrl.fromLocalFile(SS.incidente_actual().get("carpeta", "")))),
                            ("Editar", lambda: self.editar_incidente())):
                b = QPushButton(txt, objectName="secundario")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, fn=fn: fn())
                fila.addWidget(b)
            self.barra_caso.hide()
            return self.barra_caso

        def _pintar_caso(self):                                        # nuevo v3.6
            inc = SS.incidente_actual() if SS else None
            if not inc or not hasattr(self, "barra_caso"):
                if hasattr(self, "barra_caso"):
                    self.barra_caso.hide()
                return
            partes = [x for x in (inc.get("ticket") and "ticket " + inc["ticket"], inc.get("cliente"),
                                  inc.get("pais") and "(%s)" % inc["pais"]) if x]
            self.l_caso.setText("Caso abierto: " + (" · ".join(partes) or "sin datos"))
            ev = len(inc.get("evidencias", []))
            self.l_caso_sub.setText("%d evidencia(s)%s" % (ev, (" · " + inc["descripcion"][:60]) if inc.get("descripcion") else ""))
            self.barra_caso.show()

        def por_clave(self, clave):                                    # nuevo v3.6
            m = next((x for x in self.modulos + self.mas if x["clave"] == clave), None)
            if m:
                self.abrir(m)
            else:
                self.decir("Ese módulo no está en esta carpeta.")

        def _panel_seguir(self):                                       # nuevo v3.6: «Seguir donde quedaste»
            self.panel_seguir = QFrame(objectName="panel")
            self.panel_seguir.setMinimumWidth(260)
            col = QVBoxLayout(self.panel_seguir)
            col.setContentsMargins(14, 16, 14, 14)
            col.setSpacing(2)
            t = QLabel("Seguir donde quedaste", objectName="seccion")
            col.addWidget(t)
            col.addSpacing(6)
            self.seguir_lay = QVBoxLayout()
            self.seguir_lay.setSpacing(2)
            col.addLayout(self.seguir_lay)
            col.addStretch(1)
            self._bit_mtime = None
            self.seguir_reloj = QTimer(self)
            self.seguir_reloj.timeout.connect(self._pintar_seguir)
            self.seguir_reloj.start(5000)
            self.hoy_reloj = QTimer(self)                               # nuevo v3.10: la revisión diaria puede correr sola
            self.hoy_reloj.timeout.connect(self.pintar_hoy)
            self.hoy_reloj.start(60000)
            return self.panel_seguir

        def _pintar_seguir(self, forzar=False):                        # nuevo v3.6: últimas acciones de la bitácora
            try:
                mt = os.path.getmtime(ruta_bitacora(self.carpeta))
            except OSError:
                mt = 0
            if mt == self._bit_mtime and not forzar:
                return
            self._bit_mtime = mt
            if SS:
                self._pintar_caso()
            self._limpiar(self.seguir_lay)
            vistos, n = set(), 0
            hoy = datetime.now().date()
            r = getattr(self, "hoy", None)                             # nuevo v3.10: el Informe del día, arriba
            if RH and r:
                if r.get("hoy"):
                    titulo, sub = "Informe del día", RH.linea_tarjeta(r)
                else:
                    titulo, sub = "Revisar hoy (solo lectura)", "La última fue " + RH.linea_tarjeta(r).split(" · ")[-1]
                b = QPushButton(titulo + "\n" + sub, objectName="seguir")
                b.setToolTip(r.get("informe", "") if r.get("hoy") else
                             "Corre Pendientes en modo ensayo (solo lectura) sobre los últimos 2 días y abre el informe")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False: self.abrir_informe_hoy())
                self.seguir_lay.addWidget(b)
                n += 1
            for e in leer_bitacora(self.carpeta, 120):
                acc, det = e.get("accion", ""), e.get("detalle", "")
                if acc not in ("abrir", "revisar", "buscar") or not det or (acc, det) in vistos:
                    continue
                vistos.add((acc, det))
                try:
                    f = datetime.strptime(e.get("t", ""), "%Y-%m-%d %H:%M:%S")
                    cuando = ("hoy " if f.date() == hoy else "ayer " if (hoy - f.date()).days == 1 else
                              f.strftime("%d/%m ")) + f.strftime("%H:%M")
                except ValueError:
                    cuando = ""
                if acc == "buscar":
                    aguja = det.split(" → ")[0].strip()
                    if len(aguja) < 3:
                        continue
                    titulo, sub, fn = "Buscar «%s»" % aguja, cuando, (lambda a=aguja: self.buscar_global(a))
                elif acc == "abrir":
                    nombre = det.split(" · ")[0]
                    m = next((x for x in self.modulos + self.mas if x["nombre"] == nombre
                              or x["clave"] == NOMBRES_ANTES.get(nombre)), None)   # n24: la bitácora vieja usa el nombre de antes
                    if not m:
                        continue
                    nombre = m["nombre"]                                 # n24: siempre con el nombre de hoy
                    titulo = det.split(" · ", 1)[1] if " · " in det else nombre
                    sub, fn = "%s · %s" % (nombre, cuando) if " · " in det else cuando, (lambda m=m: self.abrir(m))
                else:
                    base = det.split(" · ")[-1]
                    ruta = next((r for r in self.recientes() if os.path.basename(r.rstrip("\\/")) == base), None)
                    if not ruta:
                        continue
                    titulo, sub, fn = base, "Bandeja · " + cuando, (lambda r=ruta: self.revisar(r))
                fm = QFontMetrics(self.font())
                b = QPushButton(fm.elidedText(titulo, Qt.TextElideMode.ElideMiddle, 230) + "\n" + sub, objectName="seguir")
                b.setToolTip(det)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, fn=fn: fn())
                self.seguir_lay.addWidget(b)
                n += 1
                if n >= 5:
                    break
            if not n:
                l = QLabel("Aquí van a salir los últimos archivos, búsquedas y módulos que uses.", objectName="pista")
                l.setWordWrap(True)
                self.seguir_lay.addWidget(l)

        def _grupo(self, nombre, sub):                                 # nuevo v3.6: encabezado y lista de un grupo
            w = QWidget()
            col = QVBoxLayout(w)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(2)
            cab = QHBoxLayout()
            cab.setContentsMargins(4, 0, 4, 0)
            cab.addWidget(QLabel(nombre, objectName="grupo"))
            cab.addStretch(1)
            cab.addWidget(QLabel(sub, objectName="pista"))
            col.addLayout(cab)
            linea = QFrame(objectName="grupoLinea")
            linea.setFixedHeight(1)
            col.addWidget(linea)
            col.addSpacing(4)
            return w, col

        def _bandeja(self):                                            # cambio v3.6: «¿Qué te llegó?» con el buscador
            caja = QFrame(objectName="bandeja")
            caja.setProperty("activa", False)
            self.caja_bandeja = caja
            col = QVBoxLayout(caja)
            col.setContentsMargins(20, 14, 20, 14)                    # cambio v3.12: más compacta
            col.setSpacing(8)
            col.addWidget(QLabel("¿Qué te llegó?", objectName="bandejaTitulo"))
            self.l_pista = QLabel("Un número, folio o trama, o suelta aquí un log, un RX, archivos o una carpeta.",
                                  objectName="suave")                   # cambio v3.12: una línea
            self.l_pista.setWordWrap(True)
            col.addWidget(self.l_pista)
            fila = QHBoxLayout()
            fila.setSpacing(10)
            self.buscar = QLineEdit(objectName="buscar", placeholderText="Ej.: 4402, FE160001, IdRequerimiento…  (Ctrl+F)")
            self.buscar.setClearButtonEnabled(True)
            self.buscar.setMaxLength(50000000)                          # nuevo v3.10: una trama ofuscada pasa de 32767
            self.buscar.textChanged.connect(self._buscar_cambio)        # nuevo v3.10: pegarla basta (sin Enter)
            self.buscar.setMinimumWidth(200)
            self.buscar.setMaximumWidth(640)
            self.buscar.setToolTip("BillNo, IdRequerimiento, número fiscal, IdExterno o FiscalFolioId: dice su estado en la "
                                   "plataforma y lo busca en los logs y tramas recientes.\n"
                                   "También puedes pegar una trama (ofuscada o XML) o varios folios.\n"
                                   "Si sueltas: log del OFIS → Extractor RX · trama rechazada → Doctor · "
                                   "Excel de números → Reproceso web · carpeta de XML → Reenviar XML sueltos")
            self.buscar.returnPressed.connect(lambda: self.buscar_global(self.buscar.text()))
            fila.addWidget(self.buscar, 1)
            b = QPushButton("Buscar", objectName="primario")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda: self.buscar_global(self.buscar.text()))
            fila.addWidget(b)
            b = QPushButton("Elegir archivos…", objectName="secundario")
            b.setToolTip("Ctrl+O")
            b.clicked.connect(self.elegir_para_bandeja)
            fila.addWidget(b)
            self.l_busqueda = QLabel("", objectName="pista")
            self.l_busqueda.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            fila.addWidget(self.l_busqueda, 1)
            col.addLayout(fila)
            # cambio v3.12: las 4 sugerencias («Log del OFIS → Extractor RX»…) pasaron al tooltip del buscador
            caja_rec, self.recientes_fila = caja_flujo(6, 6)   # cambio v3.1: los recientes bajan de línea
            self.caja_recientes = caja_rec                      # v3.12: se esconde dentro de un sistema
            col.addWidget(caja_rec)
            self.insp_pila = QStackedWidget()
            self.insp_pila.hide()
            # 0: un archivo
            insp = QWidget()
            ic = QVBoxLayout(insp)
            ic.setContentsMargins(0, 6, 0, 0)
            ic.setSpacing(6)
            self.insp_titulo = QLabel("", objectName="inspTitulo")
            self.insp_titulo.setWordWrap(True)                   # cambio v3.1: nombres largos no ensanchan la bandeja
            self.insp_titulo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.insp_sub = QLabel("", objectName="suave")
            self.insp_sub.setWordWrap(True)
            ic.addWidget(self.insp_titulo)
            ic.addWidget(self.insp_sub)
            self.insp_grid = QGridLayout()
            self.insp_grid.setHorizontalSpacing(18)
            self.insp_grid.setVerticalSpacing(3)
            ic.addLayout(self.insp_grid)
            caja_acc, self.insp_acciones = caja_flujo(8, 8)   # cambio v3.1: los botones bajan de línea
            ic.addWidget(caja_acc)
            self.insp_pila.addWidget(insp)
            # 1: lote
            lote = QWidget()
            lc = QVBoxLayout(lote)
            lc.setContentsMargins(0, 6, 0, 0)
            lc.setSpacing(6)
            self.lote_titulo = QLabel("", objectName="inspTitulo")
            lc.addWidget(self.lote_titulo)
            self.lote_tabla = tabla_nueva(LOTE_COLUMNAS, (230, 110, 150, 130, 100, 130))
            self.lote_tabla.setMinimumHeight(220)
            self.lote_tabla.setMaximumHeight(380)
            self.lote_tabla.itemDoubleClicked.connect(lambda it: self.revisar(self.lote_rutas[self.lote_tabla.item(it.row(), 0).data(Qt.ItemDataRole.UserRole)]))
            lc.addWidget(self.lote_tabla)
            caja_lacc, self.lote_acciones = caja_flujo(8, 8)  # cambio v3.1
            lc.addWidget(caja_lacc)
            self.insp_pila.addWidget(lote)
            # 2: resultados de busqueda
            res = QWidget()
            rc = QVBoxLayout(res)
            rc.setContentsMargins(0, 6, 0, 0)
            rc.setSpacing(6)
            self.res_titulo = QLabel("", objectName="inspTitulo")
            self.res_titulo.setWordWrap(True)
            self.res_estado = QLabel("")                              # nuevo v3.11 (03/12): estado en la plataforma
            self.res_estado.setWordWrap(True)
            self.res_estado.setVisible(False)
            rc.addWidget(self.res_estado)                             # cambio v3.12: el estado va primero
            self.res_estado_tabla = tabla_nueva(["Estado", "Dónde", "Fecha", "Número", "Detalle", "Id"], (210, 150, 130, 180, 300))
            self.res_estado_tabla.setSortingEnabled(False)            # v3.12: en el orden en que llega (portal primero)
            self.res_estado_tabla.setMaximumHeight(200)
            self.res_estado_tabla.setVisible(False)
            rc.addWidget(self.res_estado_tabla)
            rc.addWidget(self.res_titulo)                             # v3.12: lo de los archivos, después
            self.res_tabla = tabla_nueva(["Archivo", "Coincide en", "Detalle"], (260, 150))
            self.res_tabla.setMinimumHeight(160)
            self.res_tabla.setMaximumHeight(340)
            self.res_tabla.itemDoubleClicked.connect(lambda it: self.revisar(self.res_tabla.item(it.row(), 0).data(Qt.ItemDataRole.UserRole)))
            rc.addWidget(self.res_tabla)
            caja_racc, self.res_acciones = caja_flujo(8, 8)          # nuevo v3.10: revisarlo en la BD y reenviarlo
            rc.addWidget(caja_racc)
            rc.addWidget(QLabel("Doble clic en una fila para revisar ese archivo en la bandeja.", objectName="pista"))
            self.insp_pila.addWidget(res)
            self.insp_scroll = QScrollArea()                     # nuevo v3.1: el detalle tiene su propio scroll y alto
            self.insp_scroll.setWidgetResizable(True)            # máximo: la bandeja ya no empuja las tarjetas fuera
            self.insp_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.insp_scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.insp_scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
            self.insp_scroll.setWidget(self.insp_pila)
            self.insp_scroll.hide()
            col.addWidget(self.insp_scroll)
            self.pintar_recientes()
            return caja

        def _vista_control(self):
            area, w = self._area_scroll()
            col = QVBoxLayout(w)
            col.setContentsMargins(0, 14, 0, 14)
            col.setSpacing(14)
            cab = QHBoxLayout()
            izq = QVBoxLayout()
            izq.setSpacing(0)
            self.l_hora_grande = QLabel("", objectName="horaGrande")
            self.l_hora_grande.hide()                                # cambio v3.13: sin reloj gigante (la hora va arriba)
            izq.addWidget(QLabel("Hoy", objectName="grupo"))
            self.l_control_sub = QLabel("", objectName="suave")
            izq.addWidget(self.l_control_sub)
            cab.addLayout(izq, 1)
            col.addLayout(cab)
            caja_b, botones = caja_flujo(8, 8)                       # cambio v3.12: en angosto bajan de línea
            b = QPushButton("Agregar logs al radar…", objectName="secundario")
            b.clicked.connect(self.agregar_logs_radar)
            botones.addWidget(b)
            b = QPushButton("Actualizar", objectName="secundario")
            b.clicked.connect(self.refrescar_control)
            botones.addWidget(b)
            b = QPushButton("Pantalla completa", objectName="secundario")
            b.setToolTip("F11 · Esc para salir")
            b.clicked.connect(self.pantalla_completa)
            botones.addWidget(b)
            col.addWidget(caja_b)
            caja_k, kp = caja_flujo(10, 10)                          # cambio v3.12: los KPI también
            col.addWidget(caja_k)
            self.kpi = {}
            # cambio v3.13: primero lo que importa (pendientes, rechazos de hoy, por vencer), cada uno abre su lista;
            # «Módulos abiertos» se quitó
            for clave, etiqueta, color in (("salud", "Índice de salud", None),   # nuevo (04/12): KPI compuesto 0-100
                                           ("pend", "Pendientes", "warn"), ("rech_hoy", "Rechazos de hoy", "bad"),
                                           ("venc", "Por vencer", "warn"),
                                           ("folios", "Folios en el radar", None), ("logs", "Logs en el radar", None),
                                           ("hoteles", "Hoteles configurados", None)):
                k = Kpi(etiqueta, color)
                self.kpi[clave] = k
                kp.addWidget(k)
            self.kpi["pend"].al_clic(lambda: self.abrir_informe_hoy() if RH else None,
                                     "Abre el informe de la última revisión de Pendientes (o revisa hoy, solo lectura)")
            self.kpi["rech_hoy"].al_clic(lambda: self.radar_tabla.setFocus() or self.radar_tabla.scrollToTop(),
                                         "Los rechazos están en el radar de abajo, por hotel y día")
            self.kpi["venc"].al_clic(lambda: self.ver(2), "Firma .p12, rangos y resoluciones por vencer o vencidos.\n"
                                     "Clic: abre Hoteles (la firma sale en el informe de Pendientes)")
            self.kpi["salud"].al_clic(lambda: self.copiar_resumen_ejecutivo(),
                                      "Índice de salud 0-100: urgencias, atascados, volumen, tendencia y rechazos.\n"
                                      "Clic: copia el resumen ejecutivo para el ticket o el jefe")
            if PC:
                self._panel_pulso(col)                                # nuevo (04/12)
            col.addWidget(QLabel("Radar de rechazos por hotel y día", objectName="seccion"))
            self.radar_tabla = tabla_nueva(["Hotel", "Día", "Folios", "Aceptados", "Rechazados", "vs día anterior", "Motivo principal", "Logs"],
                                           (110, 100, 70, 90, 100, 120, 330))
            self.radar_tabla.setMinimumHeight(260)
            col.addWidget(self.radar_tabla, 1)
            fila2 = QHBoxLayout()
            fila2.setSpacing(14)
            c1 = QVBoxLayout()
            c1.addWidget(QLabel("Últimos archivos revisados", objectName="seccion"))
            self.ctl_recientes = QListWidget()
            self.ctl_recientes.setFixedHeight(190)
            self.ctl_recientes.itemActivated.connect(lambda it: (self.ver(0), self.revisar(it.data(Qt.ItemDataRole.UserRole))))
            c1.addWidget(self.ctl_recientes)
            fila2.addLayout(c1, 1)
            c2 = QVBoxLayout()
            c2.addWidget(QLabel("Hoy en la bitácora", objectName="seccion"))
            self.ctl_bitacora = QListWidget()
            self.ctl_bitacora.setFixedHeight(190)
            c2.addWidget(self.ctl_bitacora)
            fila2.addLayout(c2, 1)
            col.addLayout(fila2)
            return area

        # nuevo (04/12, pedido de Julian «que el dashboard decida»): qué hacer hoy, alerta temprana y qué pasa si
        def _panel_pulso(self, col):
            from PySide6.QtWidgets import QComboBox, QSpinBox
            cab, fila = caja_flujo(10, 6)
            fila.addWidget(QLabel("Qué hacer hoy, en este orden", objectName="seccion"))
            b = QPushButton("Copiar resumen ejecutivo", objectName="secundario")
            b.setToolTip("Párrafos para el ticket o el jefe: índice, pendientes por país, tendencia y acciones")
            b.clicked.connect(self.copiar_resumen_ejecutivo)
            fila.addWidget(b)
            col.addWidget(cab)
            self.pulso_acciones = QVBoxLayout()
            self.pulso_acciones.setSpacing(6)
            col.addLayout(self.pulso_acciones)
            col.addWidget(QLabel("Alerta temprana", objectName="seccion"))
            self.pulso_alertas = QVBoxLayout()
            self.pulso_alertas.setSpacing(4)
            col.addLayout(self.pulso_alertas)
            col.addWidget(QLabel("¿Qué pasa si…?", objectName="seccion"))
            caja, f = caja_flujo(10, 6)
            f.addWidget(QLabel("País"))
            self.sim_pais = QComboBox()
            self.sim_pais.setMinimumWidth(150)
            f.addWidget(self.sim_pais)
            f.addWidget(QLabel("Resuelvo por día"))
            self.sim_ritmo = QSpinBox()
            self.sim_ritmo.setRange(0, 500)
            self.sim_ritmo.setMinimumWidth(90)
            f.addWidget(self.sim_ritmo)
            caja.setStyleSheet("QLabel{color:%s;font-size:13px;} QComboBox,QSpinBox{background:%s;color:%s;border:1px solid %s;"
                               "border-radius:8px;padding:5px 10px;min-height:22px;font-size:13px;}"
                               "QComboBox QAbstractItemView{background:%s;color:%s;selection-background-color:%s;}"
                               % (TEMA["ink"], TEMA["surface"], TEMA["ink"], TEMA["line"], TEMA["surface"], TEMA["ink"],
                                  TEMA.get("accent", TEMA["line"])))
            col.addWidget(caja)
            self.sim_curva = Curva()
            col.addWidget(self.sim_curva)
            self.sim_texto = QLabel("", objectName="suave")
            self.sim_texto.setWordWrap(True)
            col.addWidget(self.sim_texto)
            self.sim_pais.currentIndexChanged.connect(lambda _: self.simular_pulso())
            self.sim_ritmo.valueChanged.connect(lambda _: self.simular_pulso())

        def _datos_pulso(self):
            r = getattr(self, "hoy", None) or {}
            seg = None
            if RH and r.get("informe"):
                try:
                    seg = RH._seguimiento_de(r["informe"])
                except Exception:
                    seg = None
            return r, seg or {}

        def pintar_pulso(self, filas, hot):
            if not PC or not hasattr(self, "pulso_acciones"):
                return
            import avisos_ui as AV
            r, seg = self._datos_pulso()
            self._pulso = (r, seg, filas, hot)
            i = PC.indice_salud(r, seg, filas, hot)
            self.kpi["salud"].poner("–" if i["sin_datos"] else i["puntaje"], i["titulo"], i["tono"])
            self.kpi["salud"].setToolTip("Índice de salud %s/100 · %s\n%s\nClic: copia el resumen ejecutivo" % (
                i["puntaje"], i["titulo"], "\n".join("−%d  %s: %s" % (p, n, d) for n, p, d in i["componentes"]) or "Nada resta."))
            vaciar_layout(self.pulso_acciones)
            for n, a in enumerate(PC.siguientes_acciones(r, seg, filas, hot), 1):
                w = QFrame(objectName="panel")
                h = QHBoxLayout(w)
                h.setContentsMargins(12, 8, 12, 8)
                l = QLabel("%d. %s" % (n, a["texto"]))
                l.setWordWrap(True)
                if a["tono"] in ("bad", "warn"):
                    l.setStyleSheet("color:%s;" % TEMA.get(a["tono"], TEMA["ink"]))
                h.addWidget(l, 1)
                if a.get("boton"):
                    b = QPushButton(a["boton"], objectName="primario" if n == 1 else "secundario")
                    b.setMinimumWidth(b.sizeHint().width())
                    b.clicked.connect(lambda _=False, c=a["clave"]: self.revisar_hoy() if c == "__revisar__" else self.por_clave(c))
                    h.addWidget(b)
                self.pulso_acciones.addWidget(w)
            vaciar_layout(self.pulso_alertas)
            alertas = PC.alertas_tempranas(r, seg, filas, hot)
            if not alertas:
                alertas = [("ok", "Nada a la vista: el ritmo no sube, ningún hotel se sale de lo normal y nada vence en 30 días.")]
            for tono, texto in alertas[:6]:
                l = QLabel()
                l.setWordWrap(True)
                AV.aplicar(l, texto, tono, tam=13, animar=False)
                self.pulso_alertas.addWidget(l)
            actual = self.sim_pais.currentData()
            self.sim_pais.blockSignals(True)
            self.sim_pais.clear()
            self.sim_pais.addItem("Todos", "")
            for p in PC.paises_presentes(seg):
                self.sim_pais.addItem(PC.PAISES.get(p, p), p)
            k = self.sim_pais.findData(actual)
            self.sim_pais.setCurrentIndex(k if k >= 0 else 0)
            self.sim_pais.blockSignals(False)
            if not getattr(self, "_sim_tocado", False):
                rt = PC.ritmo(seg)
                self.sim_ritmo.blockSignals(True)
                self.sim_ritmo.setValue(max(1, int(round(rt.get("salen", 0)))) if rt else 1)
                self.sim_ritmo.blockSignals(False)
            self.simular_pulso(inicial=True)

        def simular_pulso(self, inicial=False):
            if not PC or not getattr(self, "_pulso", None):
                return
            if not inicial:
                self._sim_tocado = True
            r, seg, filas, hot = self._pulso
            pais = self.sim_pais.currentData() or ""
            c = PC.desglose(seg, pais)
            total_c = sum(PC.desglose(seg).values()) or 1
            n = sum(c.values())
            rt = PC.ritmo(seg)
            entran = (rt.get("entran", 0.0) * n / float(total_c)) if rt else 0.0
            s = PC.simular(n, entran, self.sim_ritmo.value())
            self.sim_curva.poner(s["serie"], n)
            detalle = ", ".join("%s %d" % (PC.NOMBRE_ACCION.get(a, a), v) for (_, a), v in c.most_common(4))
            self.sim_texto.setText("%s%d pendiente(s)%s. Entran ~%s/día%s. %s" % (
                (self.sim_pais.currentText() + ": ") if pais else "", n, (" (" + detalle + ")") if detalle else "",
                PC._num(round(entran, 1)), "" if rt else " (hace falta más de una revisión para medirlo)", s["texto"]))

        def copiar_resumen_ejecutivo(self):
            if not PC:
                return
            r, seg, filas, hot = getattr(self, "_pulso", None) or (self._datos_pulso() + ([], []))
            texto = PC.resumen_ejecutivo(r, seg, filas, hot)
            QApplication.clipboard().setText(texto)
            anotar(self.carpeta, "resumen", "resumen ejecutivo copiado")
            self.aviso.mostrar("Resumen ejecutivo copiado: pégalo en el ticket o el correo.", "ok", 3500)

        def _vista_hoteles(self):
            area, w = self._area_scroll()
            col = QVBoxLayout(w)
            col.setContentsMargins(0, 14, 0, 14)
            col.setSpacing(12)
            caja_c, cab = caja_flujo(10, 8)                          # cambio v3.12: en angosto baja de línea
            self.hot_sub = QLabel("", objectName="suave")
            cab.addWidget(QLabel("Propiedades configuradas para tramas", objectName="seccion"))
            cab.addWidget(self.hot_sub)
            b = QPushButton("Abrir trama_config.json", objectName="secundario")
            b.clicked.connect(lambda: self.hot_ruta and os.path.isfile(self.hot_ruta) and QDesktopServices.openUrl(QUrl.fromLocalFile(self.hot_ruta)))
            cab.addWidget(b)
            b = QPushButton("Actualizar", objectName="secundario")
            b.clicked.connect(self.refrescar_hoteles)
            cab.addWidget(b)
            col.addWidget(caja_c)
            self.hot_tabla = tabla_nueva(["Hotel", "Vigencia", "Tipo", "Prefijo", "Resolución", "Vence", "Secuencia", "Emisor", "Estab.", "Razón social"],
                                         (90, 170, 100, 70, 140, 100, 150, 70, 60))
            self.hot_tabla.setMinimumHeight(300)
            col.addWidget(self.hot_tabla, 1)
            nota = QLabel("Las resoluciones salen de TRAMA_CONFIG en flip_rx.py y de trama_config.json (se llena con "
                          "\"Crear config desde trama\"). Amarillo: vence en 60 días o menos. Rojo: ya venció.", objectName="pista")
            nota.setWordWrap(True)                                     # v3.12: no se corta en angosto
            col.addWidget(nota)
            self.hot_ruta = ""
            return area

        def _vista_checklist(self):
            area, w = self._area_scroll()
            col = QVBoxLayout(w)
            col.setContentsMargins(0, 14, 0, 14)
            col.setSpacing(12)
            caja_c, cab = caja_flujo(10, 8)                          # cambio v3.12: en angosto baja de línea
            cab.addWidget(QLabel("Checklist de reproceso", objectName="seccion"))
            b = QPushButton("Reiniciar marcas", objectName="secundario")
            b.clicked.connect(self.reiniciar_checklist)
            cab.addWidget(b)
            b = QPushButton("Copiar pendientes", objectName="secundario")
            b.setToolTip("Copia los pasos que faltan, para el ticket o para ti")
            b.clicked.connect(self.copiar_checklist)
            cab.addWidget(b)
            col.addWidget(caja_c)
            self.chk_grupo = QButtonGroup(self)
            caja_p, self.chk_botones = caja_flujo(6, 6)              # v3.12: los países, en su propia fila que baja
            col.addWidget(caja_p)
            self.chk_panel = QFrame(objectName="panel")
            self.chk_col = QVBoxLayout(self.chk_panel)
            self.chk_col.setContentsMargins(22, 16, 22, 16)
            self.chk_col.setSpacing(2)
            col.addWidget(self.chk_panel)
            self.chk_avance = QLabel("", objectName="suave")
            col.addWidget(self.chk_avance)
            nota = QLabel("Edita o agrega países en checklists.json junto al dashboard: {\"País\": [\"paso\", ...]}.", objectName="pista")
            nota.setWordWrap(True)                                     # v3.12
            col.addWidget(nota)
            col.addStretch(1)
            self.chk_pais = ""
            self.chk_casillas = []
            return area

        def copiar_nota_cierre(self):
            nota, e = nota_de_cierre(leer_bitacora(self.carpeta))
            if not nota:
                return self.decir("Todavía no hay reprocesos con nota en la bitácora: prepara un lote en Reenviar XML sueltos.")
            QApplication.clipboard().setText(nota)
            self.decir("Nota de cierre copiada (%s · %s). Pégala tal cual en el ticket." % (e.get("t", "")[:16], e.get("detalle", "")))

        def _vista_bitacora(self):
            area, w = self._area_scroll()
            col = QVBoxLayout(w)
            col.setContentsMargins(0, 14, 0, 14)
            col.setSpacing(12)
            caja_c, cab = caja_flujo(10, 8)                          # cambio v3.12: en angosto baja de línea
            cab.addWidget(QLabel("Bitácora", objectName="seccion"))
            self.bit_sub = QLabel("", objectName="suave")
            cab.addWidget(self.bit_sub)
            self.bit_filtro = QLineEdit(placeholderText="Filtrar…")
            self.bit_filtro.setClearButtonEnabled(True)
            self.bit_filtro.setFixedWidth(220)
            self.bit_filtro.textChanged.connect(lambda _: self.refrescar_bitacora())
            cab.addWidget(self.bit_filtro)
            b = QPushButton("Copiar nota de cierre", objectName="primario")      # nuevo: cierre de ticket en 1 clic
            b.setToolTip("Copia la nota del último reproceso (párrafos listos para el ticket: lotes, consecutivos y excluidos)")
            b.clicked.connect(self.copiar_nota_cierre)
            cab.addWidget(b)
            b = QPushButton("Copiar lo de hoy", objectName="secundario")
            b.clicked.connect(lambda: (QApplication.clipboard().setText(resumen_bitacora(leer_bitacora(self.carpeta))),
                                       self.decir("Bitácora de hoy copiada.")))
            cab.addWidget(b)
            b = QPushButton("Abrir archivo", objectName="secundario")
            b.clicked.connect(lambda: os.path.isfile(ruta_bitacora(self.carpeta)) and QDesktopServices.openUrl(QUrl.fromLocalFile(ruta_bitacora(self.carpeta))))
            cab.addWidget(b)
            col.addWidget(caja_c)
            self.bit_tabla = tabla_nueva(["Fecha y hora", "Acción", "Detalle"], (150, 110))
            self.bit_tabla.setMinimumHeight(360)
            col.addWidget(self.bit_tabla, 1)
            return area

        def _pie(self):                                                # cambio v3.6: lo demás pasó a Ajustes y a los chips
            fila = QHBoxLayout()
            fila.setContentsMargins(0, 8, 0, 0)
            fila.setSpacing(6)
            self.l_ruta = QLabel("", objectName="ruta")                # se sigue usando para el tooltip de la carpeta
            self.b_tema = QPushButton("", self)                        # sin mostrar: _texto_anim sigue igual
            self.b_tema.hide()
            self.b_anim = QPushButton("", self)
            self.b_anim.hide()
            self._texto_anim()
            if SS:
                self._texto_sesion()
            self.PISTA = "1–4 sistema · Esc inicio · Ctrl+F buscar · Ctrl+K comandos · Ctrl+1..5 vistas · F11"   # v3.12: más corta (cabe a 800 px)
            self._mensaje = self.PISTA
            self.mensaje = QLabel(self.PISTA, objectName="suave")
            self.mensaje.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            fila.addWidget(self.mensaje, 1)
            fila.addSpacing(18)
            fila.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma"))
            return fila

        def _texto_anim(self):
            self.b_anim.setText("Animación: %s" % ("activa" if self.fondo.animar else "apagada"))
            self.b_anim.setToolTip("Apágala si el equipo va lento o entras por escritorio remoto")
            self.b_tema.setText("Tema: %s" % T["nombre"] + ("  ·  letra grande" if ESCALA[0] > 1 else ""))

        # ── bandeja del sistema ──────────────────────────────────────────
        def _bandeja_sistema(self):
            self.tray = None
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            self.tray = QSystemTrayIcon(icono_app(), self)
            self.tray.setToolTip("Centro de herramientas SatcomLa")
            self.tray_menu = QMenu()
            self.tray.setContextMenu(self.tray_menu)
            self.tray.activated.connect(lambda r: r in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick) and self.mostrar_ventana())
            self.tray.show()

        def _menu_tray(self):
            if not self.tray:
                return
            m = self.tray_menu
            m.clear()
            a = QAction("Mostrar el dashboard", m)
            a.triggered.connect(self.mostrar_ventana)
            m.addAction(a)
            m.addSeparator()
            for mod in self.modulos:
                if mod.get("especial") == "mas":                         # v3.11: «Más» ya no existe
                    continue
                a = QAction("Abrir %s" % mod["nombre"], m)
                a.triggered.connect(lambda _=False, mod=mod: self.abrir(mod, False))
                m.addAction(a)
            for k, s in SISTEMAS.items():                                # v3.11
                a = QAction("Sistema %s" % s["nombre"], m)
                a.triggered.connect(lambda _=False, k=k: (self.mostrar_ventana(), self.abrir_sistema(k)))
                m.addAction(a)
            m.addSeparator()
            self.a_quedarse = QAction("Al cerrar, quedarse en la bandeja del sistema", m)
            self.a_quedarse.setCheckable(True)
            self.a_quedarse.setChecked(str(self.cfg.value("quedarse", False)).lower() in ("true", "1"))
            self.a_quedarse.toggled.connect(lambda v: self.cfg.setValue("quedarse", v))
            m.addAction(self.a_quedarse)
            a = QAction("Salir", m)
            a.triggered.connect(self.salir)
            m.addAction(a)

        def mostrar_ventana(self):
            self.showNormal() if not self.isMaximized() else self.show()
            self.raise_()
            self.activateWindow()

        def notificar(self, titulo, texto, mal=False):
            if self.tray and self.tray.isVisible():
                icono = QSystemTrayIcon.MessageIcon.Critical if mal else QSystemTrayIcon.MessageIcon.Information
                self.tray.showMessage(titulo, texto, icono, 8000)

        # ── sesión (nuevo v3.1) ─────────────────────────────────────────
        def _texto_sesion(self):
            if not SS:
                return
            inc = SS.incidente_actual()
            self.b_incidente.setText("Caso: %s" % (inc.get("ticket") or "abierto") if inc else "Sin caso abierto")   # cambio v3.6
            self.b_incidente.setToolTip("Caso abierto: clic para editarlo, copiar la nota o cerrarlo" if inc else
                                        "Clic para abrir un caso (cliente y ticket) que los módulos llenan solos")
            lectura = SS.solo_lectura()
            self.b_candado.setText("Solo lectura" if lectura else "Envíos permitidos")
            if getattr(self, "_angosto", False):                       # ventana angosta: textos cortos
                self.b_incidente.setText(("Caso " + (inc.get("ticket") or "abierto")) if inc else "Sin caso")
                self.b_candado.setText("Lectura" if lectura else "Envíos sí")
            for b, tono in ((self.b_incidente, "accent" if inc else ""), (self.b_candado, "warn" if lectura else "")):
                b.setProperty("tono", tono)
                b.style().unpolish(b)
                b.style().polish(b)
            self.b_candado.hide()                                      # v3.12: lo dice la franja de abajo (clic igual)
            self._pintar_franja_envios(lectura)
            self._pintar_caso()

        def _pintar_tipo_cliente(self):                              # nuevo 15/12/2026
            t = SS.tipo_cliente() if SS else ""
            self.b_tipo.setText("Cliente: %s" % {"hosting": "Hosting", "inhouse": "In-house"}.get(t, "sin definir"))

        def menu_tipo_cliente(self):
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QMenu
            m = QMenu(self)
            actual = SS.tipo_cliente()
            for valor, texto in (("", "Sin definir"), ("hosting", "Hosting"), ("inhouse", "In-house")):
                a = m.addAction(("● " if valor == actual else "   ") + texto)
                a.triggered.connect(lambda _=False, v=valor: self._fijar_tipo_cliente(v))
            m.exec(QCursor.pos())

        def _fijar_tipo_cliente(self, valor):
            try:
                SS.fijar_tipo_cliente(valor)
            except (OSError, ValueError) as ex:
                return self.aviso.mostrar("No se pudo guardar el tipo de cliente: %s" % ex, "bad", 6000)
            self._pintar_tipo_cliente()
            self.decir("Tipo de cliente: %s." % ({"hosting": "Hosting", "inhouse": "In-house"}.get(valor, "sin definir")))

        def _pintar_franja_envios(self, lectura):                    # nuevo v3.12 (03/12): «Envíos sí» era un chip gris
            f = getattr(self, "franja_envios", None)
            if f is None:
                return
            import avisos_ui as AV
            angosto = getattr(self, "_angosto", False)
            if lectura:
                nivel, texto = AV.LISTO, ("Solo lectura" if angosto else
                                          "Solo lectura: candado puesto, nada se envía al API ni cambia secuenciales")
            else:
                nivel, texto = AV.BLOQUEA, ("ENVÍOS REALES PERMITIDOS" if angosto else
                                            "ENVÍOS REALES PERMITIDOS: las herramientas pueden enviar al API y cambiar "
                                            "secuenciales · clic para poner el candado")
            final = AV.con_icono(texto, nivel)
            antes = getattr(f, "_avisos_ui", None)
            f.setText(final)
            f.setFont(AV.fuente(f.font()))
            f.setStyleSheet(AV.estilo(nivel, 13, "QPushButton").replace("padding: 10px 14px", "padding: 6px 12px")
                            + " QPushButton { text-align: left; }")
            f._avisos_ui = (nivel, final)
            f.show()
            if antes is not None and antes[0] != nivel:              # pulsa al cambiar, no al abrir
                AV.pulsar(f)

        def menu_incidente(self):
            m = QMenu(self)
            inc = SS.incidente_actual()
            for txt, fn, activo in (("Nuevo incidente...", self.nuevo_incidente, True),
                                    ("Editar datos...", self.editar_incidente, bool(inc)),
                                    ("Copiar nota de cierre", self.nota_incidente, bool(inc)),
                                    ("Abrir la carpeta del expediente", lambda: QDesktopServices.openUrl(
                                        QUrl.fromLocalFile(SS.incidente_actual()["carpeta"])), bool(inc)),
                                    ("Cerrar el incidente", self.cerrar_incidente, bool(inc))):
                a = QAction(txt, m)
                a.setEnabled(activo)
                a.triggered.connect(lambda _=False, fn=fn: fn())
                m.addAction(a)
            m.exec(self.b_incidente.mapToGlobal(QPoint(0, self.b_incidente.height() + 4)))   # cambio v3.6: está arriba

        def _dialogo_incidente(self, datos):
            from PySide6.QtWidgets import QComboBox, QDialog, QPlainTextEdit
            d = QDialog(self)
            d.setWindowTitle("Incidente")
            d.setMinimumWidth(560)
            g = QGridLayout(d)
            campos = {}
            perfil = SS.perfil()
            sugeridos = dict(servidor=perfil.get("equipo", ""))
            for i, (k, nombre) in enumerate((("ticket", "Ticket"), ("cliente", "Cliente / hotel"), ("pais", "País"),
                                             ("servidor", "Servidor"), ("emisor", "Emisor"), ("folios", "Folios / números"))):
                g.addWidget(QLabel(nombre, objectName="suave"), i, 0)
                if k == "pais":
                    w = QComboBox()
                    w.addItems(["", "CO", "EC", "CR", "PA", "BO"])
                    w.setCurrentText(datos.get(k, ""))
                else:
                    w = QLineEdit(datos.get(k, "") or sugeridos.get(k, ""))
                campos[k] = w
                g.addWidget(w, i, 1)
            g.addWidget(QLabel("Qué reportan", objectName="suave"), 6, 0)
            desc = QPlainTextEdit(datos.get("descripcion", ""))
            desc.setFixedHeight(80)
            g.addWidget(desc, 6, 1)
            fila = QHBoxLayout()
            fila.addStretch(1)
            b_no = QPushButton("Cancelar", objectName="secundario")
            b_si = QPushButton("Guardar", objectName="primario")
            b_no.clicked.connect(d.reject)
            b_si.clicked.connect(d.accept)
            fila.addWidget(b_no)
            fila.addWidget(b_si)
            g.addLayout(fila, 7, 0, 1, 2)
            if d.exec() != QDialog.DialogCode.Accepted:
                return None
            out = {k: (w.currentText() if hasattr(w, "currentText") else w.text()) for k, w in campos.items()}
            out["descripcion"] = desc.toPlainText()
            return out

        def nuevo_incidente(self):
            if SS.incidente_actual() and QMessageBox.question(
                    self, "Incidente", "Ya hay un incidente abierto. ¿Cerrarlo y abrir uno nuevo?") != QMessageBox.StandardButton.Yes:
                return
            datos = self._dialogo_incidente({})
            if datos is None:
                return
            if SS.incidente_actual():
                SS.cerrar_incidente()
            SS.nuevo_incidente(**datos)
            anotar(self.carpeta, "incidente", "Abierto %s · %s" % (datos.get("ticket", ""), datos.get("cliente", "")))
            self._texto_sesion()
            self.decir("Incidente %s abierto: los módulos que abras lo verán." % (datos.get("ticket") or ""))

        def editar_incidente(self):
            inc = SS.incidente_actual()
            datos = inc and self._dialogo_incidente(inc)
            if datos:
                SS.actualizar_incidente(**datos)
                self._texto_sesion()

        def nota_incidente(self):
            inc = SS.incidente_actual()
            if not inc:
                self.decir("No hay un incidente abierto.")
                return
            QApplication.clipboard().setText(SS.nota_cierre(inc, leer_bitacora(self.carpeta)))
            self.decir("Nota de cierre del incidente copiada (%d evidencia(s))." % len(inc.get("evidencias", [])))

        def cerrar_incidente(self):
            inc = SS.incidente_actual()
            if not inc:
                return
            QApplication.clipboard().setText(SS.nota_cierre(inc, leer_bitacora(self.carpeta)))
            SS.cerrar_incidente()
            anotar(self.carpeta, "incidente", "Cerrado %s" % inc.get("ticket", ""))
            self._texto_sesion()
            self.decir("Incidente cerrado. La nota de cierre quedó en el portapapeles.")

        def alternar_candado(self):
            si = SS.poner_solo_lectura(not SS.solo_lectura())
            anotar(self.carpeta, "candado", "Solo lectura %s" % ("puesto" if si else "quitado"))
            self._texto_sesion()
            self.decir("Candado puesto: nadie envía al API ni toca secuenciales." if si else "Candado quitado.")

        def ver_perfil(self, mostrar=False, de_nuevo=False):
            """Descubre el servidor en un hilo (servicios, config, puertos) y, si 'mostrar', lo enseña."""
            import threading
            p = SS.perfil()
            if p and not de_nuevo:
                if mostrar:
                    self._mostrar_perfil(p)
                return
            self.decir("Descubriendo el servidor (servicios, mySatcom.config, puertos)...", 0)
            caja = {}

            def trabajo():
                try:
                    caja["p"] = SS.descubrir()
                    SS.guardar_perfil(caja["p"])
                except Exception as ex:
                    caja["e"] = ex

            hilo = threading.Thread(target=trabajo, daemon=True)
            hilo.start()

            def esperar():
                if hilo.is_alive():
                    return QTimer.singleShot(400, esperar)
                if "e" in caja:
                    return self.decir("No se pudo descubrir el servidor: %s" % caja["e"])
                r = SS.resumen_perfil(caja["p"])
                self.decir("Perfil: " + " · ".join(r[:3]))
                if mostrar:
                    self._mostrar_perfil(caja["p"])
            QTimer.singleShot(400, esperar)

        def _mostrar_perfil(self, p):
            texto = "\n".join(SS.resumen_perfil(p))
            QApplication.clipboard().setText(SS.para_captura("Perfil de sesion", SS.resumen_perfil(p)))
            QMessageBox.information(self, "Perfil del servidor", texto + "\n\n(Resumen copiado para la captura. "
                                    "\"Volver a descubrir\" está en Ctrl+K.)")

        def sanitizar_y_salir(self):
            from PySide6.QtWidgets import QDialog, QListWidget as _Lista
            lista = SS.rastros(self.carpeta)
            d = QDialog(self)
            d.setWindowTitle("Sanitizar y salir")
            d.setMinimumSize(720, 420)
            v = QVBoxLayout(d)
            l = QLabel("Se borra lo que las herramientas dejaron en este equipo. Las copias *_BK_* de secuenciales en la "
                       "base de datos del cliente NO se tocan. Desmarca lo que quieras conservar.", objectName="suave")
            l.setWordWrap(True)
            v.addWidget(l)
            w = _Lista()
            for r in lista:
                it = QListWidgetItem("%s   (%s)" % (r["ruta"], r["detalle"]))
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Unchecked if r.get("previo") else Qt.CheckState.Checked)
                w.addItem(it)
            v.addWidget(w, 1)
            if not lista:
                v.addWidget(QLabel("No hay rastros que borrar.", objectName="suave"))
            chk_zip = QCheckBox("Antes, guardar las evidencias (incidentes y bitácora) en un ZIP")
            chk_zip.setChecked(bool(lista))
            v.addWidget(chk_zip)
            fila = QHBoxLayout()
            fila.addStretch(1)
            b_no = QPushButton("Cancelar", objectName="secundario")
            b_si = QPushButton("Borrar y salir", objectName="primario")
            b_no.clicked.connect(d.reject)
            b_si.clicked.connect(d.accept)
            fila.addWidget(b_no)
            fila.addWidget(b_si)
            v.addLayout(fila)
            if d.exec() != QDialog.DialogCode.Accepted:
                return
            elegidos = [r for i, r in enumerate(lista) if w.item(i).checkState() == Qt.CheckState.Checked]
            if chk_zip.isChecked():
                destino, _ = QFileDialog.getSaveFileName(self, "Guardar evidencias", os.path.join(
                    os.path.expanduser("~"), "Desktop", "evidencias_%s.zip" % datetime.now().strftime("%Y%m%d_%H%M")),
                    "ZIP (*.zip)")
                if not destino:
                    return
                try:
                    SS.guardar_evidencias(destino)
                except OSError as ex:
                    QMessageBox.warning(self, "Evidencias", "No se pudo guardar el ZIP: %s\nNo se borró nada." % ex)
                    return
            for p in self.procesos.values():             # los módulos abiertos tienen archivos de la sesión en uso
                for x in p:
                    try:
                        if x.poll() is None:
                            x.terminate()
                    except Exception:
                        pass
            self.cfg.sync()

            class _SinAjustes:                           # despues de borrar la sesion no se vuelve a escribir nada
                def value(self, _k, defecto=None):
                    return defecto

                def setValue(self, *_):
                    pass

                def sync(self):
                    pass

                def remove(self, *_):
                    pass
            self.cfg = _SinAjustes()
            hechos, errores = SS.sanitizar(elegidos, self.carpeta)
            if errores:
                QMessageBox.warning(self, "Sanitizar", "Se borraron %d elemento(s). No se pudieron borrar:\n\n%s\n\n"
                                    "Bórralos a mano (algún archivo seguía abierto)." % (len(hechos), "\n".join(errores[:12])))
            self.salir()

        def salir(self):
            self._cerrando = True
            if self.tray:
                self.tray.hide()
            QApplication.instance().quit()

        def closeEvent(self, e):
            if self.tray and not getattr(self, "_cerrando", False) and str(self.cfg.value("quedarse", False)).lower() in ("true", "1"):
                e.ignore()
                self.hide()
                self.notificar("Sigo aquí", "El dashboard quedó en la bandeja del sistema. Clic derecho en el icono para salir.")
                return
            if self.tray:
                self.tray.hide()
            super().closeEvent(e)
            QApplication.instance().quit()               # cambio v3.5: antes el programa seguía corriendo sin ventana

        # ── vistas ───────────────────────────────────────────────────────
        def ver(self, i):
            i = max(0, min(len(self.VISTAS) - 1, i))
            if i != self.pila.currentIndex():                          # v3.12: el mensaje de otra vista no se queda abajo
                self.decir("")
            self.pila.setCurrentIndex(i)
            self.b_vista[i].setChecked(True)
            self.cfg.setValue("vista", i)
            self.hora()
            if i == 1:
                self.refrescar_control()
            elif i == 2:
                self.refrescar_hoteles()
            elif i == 3:
                self.refrescar_checklist()
            elif i == 4:
                self.refrescar_bitacora()

        def _escape(self):
            if self.paleta.isVisible():
                self.paleta.cerrar()
            elif getattr(self, "sistema_abierto", None):              # v3.11: del sistema al inicio
                self.ir_inicio()
            elif self.isFullScreen():
                self.pantalla_completa()

        def pantalla_completa(self):
            if self.isFullScreen():
                self.showNormal()
            else:
                self.showFullScreen()

        # ── carga de modulos ─────────────────────────────────────────────
        def recargar(self, primera=False):
            self.modulos, aviso = cargar_modulos(self.carpeta, _edicion_activa())
            # v3.11: «mas» = todas las que no son principales, también las ocultas (cada una va en su sistema)
            self._todos = list(cargar_modulos.todos)
            self.mas = [m for m in self._todos if m not in self.modulos]
            for t in list(self.tarjetas.values()):
                t.hide()
                t.setParent(None)
                t.deleteLater()
            self.tarjetas.clear()
            for w, _ in self.grupos_w.values():                        # cambio v3.6: las tarjetas van en su grupo
                w.hide()
                w.setParent(None)
                w.deleteLater()
            self.grupos_w = {}
            self._reparto = None
            # v3.11: el inicio pregunta por el sistema; Pendientes y «¿Qué hago…?» quedan a mano (sirven para todo)
            self.grupos_w["sistemas"] = self._grupo("¿De qué quieres trabajar hoy?", "teclas 1–4")
            self.grupos_w["todos"] = self._grupo("Para todos", "lo de cada día")
            todas = self.todas()
            self.sis_mods = []
            ultimo = str(self.cfg.value("sistema_ultimo", "") or "")
            for i, (k, s) in enumerate(SISTEMAS.items()):
                n = len(de_sistema(todas, k))
                m = dict(clave="sis_" + k, sistema=k, nombre=s["nombre"], icono=s["icono"], tecla=s["tecla"], script="",
                         args=[], especial="sistema", grupo="sistemas",
                         corta=("Último que usaste · " if k == ultimo else "") + s["corta"],
                         descripcion="%d herramientas: %s" % (n, ", ".join(x["nombre"] for x in de_sistema(todas, k))))
                self.sis_mods.append(m)
                t = Tarjeta(m, self.fondo)
                t.pedir_abrir.connect(self.abrir)
                t.pedir_menu.connect(self.menu)
                self.tarjetas[m["clave"]] = t
                self.grupos_w["sistemas"][1].addWidget(t)
                t.aparecer(120 + i * 60 if primera else i * 40)
            for i, m in enumerate(x for x in todas if x["clave"] in PARA_TODOS):
                m["tecla"] = ""                                    # 1..4 son de los sistemas
                t = Tarjeta(m, self.fondo)
                t.pedir_abrir.connect(self.abrir)
                t.pedir_menu.connect(self.menu)
                self.tarjetas[m["clave"]] = t
                self.grupos_w["todos"][1].addWidget(t)
                t.aparecer(360 + i * 60 if primera else 160 + i * 40)
            QTimer.singleShot(0, lambda: self._pintar_seguir(True))
            self.ubicar()
            self.l_ruta.setText(self.carpeta)                           # cambio v3.6: la ruta se ve en Ajustes
            self.l_ruta.setToolTip(self.carpeta)
            self.cfg.setValue(_llave("carpeta"), self.carpeta)   # cambio v3.1: por ubicación
            self.resolver()
            if self.sistema_abierto:                                   # v3.11: recargar con un sistema abierto lo repinta
                self.abrir_sistema(self.sistema_abierto, callado=True)
            self._menu_tray()
            if aviso:
                self.aviso.mostrar(aviso, "warn", 8000)
            elif not primera:
                self.decir("Módulos recargados.")

        def _vista_sistema(self, sistema):                              # nuevo 15/12/2026: Reprocesar agrupado
            lista = de_sistema(self.todas(), sistema)
            if RO is None:
                return lista
            tipo = SS.tipo_cliente() if SS else ""
            return RO.de_sistema_vista(lista, _edicion_activa() or "", tipo)

        def dialogo_reprocesar(self, tarjeta):
            """Pregunta mínima: de dónde vienen los comprobantes. Abre la herramienta elegida (nada se envía aquí)."""
            from PySide6.QtWidgets import QDialog
            por = {m["clave"]: m for m in self.todas()}
            d = QDialog(self)
            d.setWindowTitle("Reprocesar")
            v = QVBoxLayout(d)
            v.addWidget(QLabel("¿De dónde vienen los comprobantes?", objectName="seccion"))
            for o in tarjeta.get("opciones", []):
                m = por.get(o["clave"])
                if not m:
                    continue
                b = QPushButton("%s\n%s" % (o["titulo"], o["pregunta"]), objectName="herramienta")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.setMinimumWidth(460)
                b.clicked.connect(lambda _=False, m=m: (d.accept(), self.abrir(m, False)))
                v.addWidget(b)
            c = QPushButton("Cancelar", objectName="secundario")
            c.clicked.connect(d.reject)
            v.addWidget(c)
            d.exec()

        def todas(self):                                               # v3.11: todas las herramientas, en orden
            return list(getattr(self, "_todos", []))

        # ── v3.11: un sistema (Opera, Simphony, Micros, Servidor) con todas sus herramientas ──
        def abrir_sistema(self, sistema, callado=False):
            if sistema not in SISTEMAS:
                return
            s = SISTEMAS[sistema]
            self.sistema_abierto = sistema
            if not callado:
                self.cfg.setValue("sistema_ultimo", sistema)
            for m in getattr(self, "sis_mods", []):                   # marca sutil del último elegido
                m["corta"] = ("Último que usaste · " if m["sistema"] == sistema else "") + SISTEMAS[m["sistema"]]["corta"]
                t = self.tarjetas.get(m["clave"])
                if t:
                    t.update()
            if self.pila.currentIndex() != 0:
                self.ver(0)
            lay = self.vista_sis_lay
            self._limpiar(lay)
            lista = self._vista_sistema(sistema)
            cab = QHBoxLayout()
            volver = QPushButton("←  Inicio", objectName="secundario")
            volver.setCursor(Qt.CursorShape.PointingHandCursor)
            volver.setToolTip("Volver al inicio (Esc)")
            volver.clicked.connect(lambda _=False: self.ir_inicio())
            cab.addWidget(volver)
            cab.addSpacing(10)
            cab.addWidget(QLabel(s["nombre"], objectName="grupo"))
            cab.addStretch(1)
            otros = QHBoxLayout()
            for k, x in SISTEMAS.items():                              # saltar a otro sistema sin volver
                if k == sistema:
                    continue
                b = QPushButton("%s  %s" % (x["tecla"], x["nombre"]), objectName="plano")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, k=k: self.abrir_sistema(k))
                otros.addWidget(b)
            cab.addLayout(otros)
            w = QWidget()
            w.setLayout(cab)
            lay.addWidget(w)
            linea = QFrame(objectName="grupoLinea")
            linea.setFixedHeight(1)
            lay.addWidget(linea)
            sub = QLabel("%s · %d herramientas · Esc vuelve al inicio" % (s["corta"], len(lista)), objectName="suave")
            sub.setWordWrap(True)
            lay.addWidget(sub)
            self.sis_botones = []
            ancho = max(self.area.viewport().width() - 8, 300)
            columnas = 3 if ancho >= 960 else 2 if ancho >= 600 else 1
            self._sis_cols = columnas
            col_w = (ancho - (columnas - 1) * 10) // columnas
            fm = QFontMetrics(self.font())

            def bloque(titulo, mods):
                if not mods:
                    return
                lay.addSpacing(6)
                lay.addWidget(QLabel(titulo, objectName="seccion"))
                caja = QWidget()
                g = QGridLayout(caja)
                g.setContentsMargins(0, 0, 0, 0)
                g.setHorizontalSpacing(10)
                g.setVerticalSpacing(8)
                for i, m in enumerate(mods):
                    nombre = m["nombre"] + ("" if m.get("ruta") else "   (falta %s)" % m["script"])
                    corta = lambda t: fm.elidedText(t, Qt.TextElideMode.ElideRight, max(col_w - 40, 80))
                    b = QPushButton("%s\n%s" % (corta(nombre), corta(m.get("corta") or "")), objectName="herramienta")
                    b.setCursor(Qt.CursorShape.PointingHandCursor)
                    b.setToolTip(m.get("descripcion", ""))
                    b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                    b.clicked.connect(lambda _=False, m=m: self.abrir(m, False))
                    b.setProperty("clave", m["clave"])
                    self.sis_botones.append(b)
                    g.addWidget(b, i // columnas, i % columnas)
                for c in range(columnas):
                    g.setColumnStretch(c, 1)
                lay.addWidget(caja)

            bloque("Para empezar", [m for m in lista if m["clave"] in PARA_TODOS])
            resto = [m for m in lista if m["clave"] not in PARA_TODOS]
            claves = [b[0] for b in BLOQUES]
            for clave, titulo in BLOQUES:
                bloque(titulo, [m for m in resto if (m.get("grupo") if m.get("grupo") in claves else "otros") == clave])
            self.fila_grupos.hide()
            self.vista_sis.show()
            self.l_pista.hide()                                        # v3.12: dentro de un sistema el buscador es una
            self.caja_recientes.hide()                                 # línea y las herramientas quedan a la vista
            if not callado:
                self.area.verticalScrollBar().setValue(0)
                self.decir("%s: %d herramientas. Esc vuelve al inicio." % (s["nombre"], len(lista)))

        def _sis_al_cambiar_ancho(self):                               # v3.11: el sistema abierto sigue al ancho
            if not getattr(self, "sistema_abierto", None):
                return
            ancho = max(self.area.viewport().width() - 8, 300)
            if (3 if ancho >= 960 else 2 if ancho >= 600 else 1) != getattr(self, "_sis_cols", 0):
                self.abrir_sistema(self.sistema_abierto, callado=True)

        def ir_inicio(self):
            self.sistema_abierto = None
            self.vista_sis.hide()
            self.fila_grupos.show()
            self.l_pista.show()                                        # v3.12
            self.caja_recientes.show()
            if self.pila.currentIndex() != 0:
                self.ver(0)
            t = self.tarjetas.get("sis_" + str(self.cfg.value("sistema_ultimo", "") or ""))
            if t:
                t.setFocus()
            QTimer.singleShot(0, self.ubicar)

        def ruta_flip(self):
            return next((m.get("ruta") for m in self.modulos if m["script"] == "flip_rx.py" and m.get("ruta")), None)

        def uso_de(self, clave):
            try:
                d = json.loads(str(self.cfg.value("uso_" + clave, "{}") or "{}"))
            except ValueError:
                d = {}
            hoy = date.today()
            return [int(d.get((hoy - timedelta(days=13 - i)).strftime("%Y-%m-%d"), 0)) for i in range(14)]

        def contar_uso(self, clave):
            try:
                d = json.loads(str(self.cfg.value("uso_" + clave, "{}") or "{}"))
            except ValueError:
                d = {}
            k = date.today().strftime("%Y-%m-%d")
            d[k] = int(d.get(k, 0)) + 1
            corte = (date.today() - timedelta(days=30)).strftime("%Y-%m-%d")
            self.cfg.setValue("uso_" + clave, json.dumps({a: b for a, b in d.items() if a >= corte}))

        def resolver(self):
            carpetas = [self.carpeta, carpeta_propia()]
            listos = 0
            for m in self.modulos:
                if m.get("especial") == "mas":                        # v3.11: «Más» ya no tiene tarjeta: lleva al inicio
                    m["ruta"] = "mas"
            todas = self.todas()
            for m in todas:                                           # v3.11: todas se ubican; solo algunas tienen tarjeta
                fijo = str(self.cfg.value(_llave("ruta_" + m["clave"]), "") or "")
                ruta = buscar_script(m["script"], carpetas, fijo)
                m["ruta"] = ruta
                if ruta:
                    listos += 1
                    m["_pie"] = "%s · %s%s" % (os.path.basename(ruta), version_de(ruta),
                                               (" · " + " ".join(m["args"]).replace("--", "")) if m["args"] else "")
                else:
                    m["_pie"] = "Falta " + m["script"]
                t = self.tarjetas.get(m["clave"])
                if not t:
                    continue
                t.uso = self.uso_de(m["clave"])
                usos = int(self.cfg.value("usos_" + m["clave"], 0) or 0)
                ultimo = str(self.cfg.value("ultimo_" + m["clave"], "") or "")
                if ruta:
                    nota = ruta + ("\nAbierto %d veces, la última el %s" % (usos, ultimo) if usos else "")
                    t.poner_estado("lista", nota, len(self.procesos.get(m["clave"], [])))
                else:
                    t.poner_estado("falta", "No encuentro %s en %s.\nClic para elegir el archivo." % (m["script"], self.carpeta))
            for m in getattr(self, "sis_mods", []):                   # v3.11: tarjetas de sistema
                lista = de_sistema(todas, m["sistema"])
                faltan = [x for x in lista if not x.get("ruta")]
                m["ruta"] = "sistema"
                m["_pie"] = "%d herramientas%s" % (len(lista), (" · %d sin archivo" % len(faltan)) if faltan else "")
                t = self.tarjetas.get(m["clave"])
                if t:
                    t.poner_estado("lista", "\n".join(x["nombre"] for x in lista), 0)
            faltan = len(todas) - listos                              # cambio v3.12: solo si falta algo
            self.resumen.setText("" if not faltan else "%d herramienta%s sin su archivo .py (ver Ajustes > Carpeta)" % (
                faltan, "" if faltan == 1 else "s"))
            self.resumen.setVisible(bool(faltan))
            self.pintar_hoy(True)                                     # nuevo v3.10

        # ── nuevo v3.10: cómo quedó la última revisión de Pendientes (sin abrir nada) ──
        def _raices_datos(self):
            return [SS.carpeta_datos() if SS else "", self.carpeta, carpeta_propia()]

        def pintar_hoy(self, forzar=False):
            if not RH:
                return
            r = RH.resumen(self._raices_datos())
            firma = (r.get("informe"), r.get("total"), len(r.get("urgentes") or []), datetime.now().date()) if r else None
            if firma == getattr(self, "_hoy_firma", 0) and not forzar:
                return
            self._hoy_firma, self.hoy = firma, r
            m = next((x for x in self.modulos if x["clave"] == "pendientes"), None)
            if m is not None:
                m.setdefault("_corta_fabrica", m.get("corta", ""))
                linea = RH.linea_tarjeta(r)
                if linea and not (r or {}).get("hoy") and " · " in linea:   # v3.12: que se vea que es de otro día
                    resto, cuando = linea.rsplit(" · ", 1)
                    linea = "Revisión de %s: %s · revisar ahora" % (cuando, resto)
                m["corta"] = linea or m["_corta_fabrica"]
                u = len((r or {}).get("urgentes") or []) if RH.aviso_urgente(r) else 0
                m["_alerta"] = ("%d urgente%s" % (u, "" if u == 1 else "s"), "bad") if u else None   # n30: pastilla roja
                t = self.tarjetas.get("pendientes")
                if t:
                    if linea:
                        t.setToolTip("Última revisión: %s\n%s\nClic: abre Pendientes · el informe está en «Seguir donde quedaste»"
                                     % (linea, r["informe"]))
                    t.update()
            aviso = RH.aviso_urgente(r)
            hoy = datetime.now().strftime("%Y-%m-%d")
            if aviso and str(self.cfg.value("urgente_avisado", "") or "") != hoy:   # una vez al día, no más
                self.cfg.setValue("urgente_avisado", hoy)
                QTimer.singleShot(1800, lambda a=aviso: (self.aviso.mostrar(a, "bad", 15000),
                                                         self.notificar("Pendientes: algo no puede esperar", a, mal=True)))
            if hasattr(self, "seguir_lay"):
                self._pintar_seguir(True)

        def abrir_informe_hoy(self):
            r = getattr(self, "hoy", None) or {}
            if r.get("hoy") and os.path.isfile(r.get("informe", "")):
                anotar(self.carpeta, "informe", os.path.basename(os.path.dirname(r["informe"])))
                return QDesktopServices.openUrl(QUrl.fromLocalFile(r["informe"]))
            return self.revisar_hoy()

        def revisar_hoy(self):
            """La revisión diaria (solo lectura): Pendientes --ensayo --html; el informe se abre solo al terminar."""
            m = next((x for x in self.modulos if x["clave"] == "pendientes"), None)
            if not m or not m.get("ruta"):
                return self.aviso.mostrar("Pendientes no viene en esta edición o falta pendientes.py en la carpeta.", "warn", 6000)
            if any(p.poll() is None for p in self.procesos.get("pendientes", [])):
                return self.decir("Pendientes ya está abierto o revisando; espera a que termine.")
            try:
                p = lanzar_proceso(m["ruta"], ["--ensayo", "--html", "--dias", "2"], "pendientes")
            except OSError as ex:
                return self.aviso.mostrar("No se pudo correr la revisión: %s" % ex, "bad", 8000)
            self.procesos.setdefault("pendientes", []).append(p)
            anotar(self.carpeta, "revision", "Revisión del día (solo lectura)")
            self.aviso.mostrar("Revisando lo de los últimos 2 días (solo lectura). El informe se abre solo al terminar.", "accent", 6000)
            QTimer.singleShot(15000, self.pintar_hoy)

        # ── nuevo v3.10: una trama de log_tramas_flip pegada en el buscador o soltada en la bandeja ──
        def trama_pegada(self, texto, origen="pegada en el buscador"):
            try:
                carpeta, rutas = RH.desofuscar_pegado(texto, SS.carpeta_datos() if SS else self.carpeta)
            except Exception as ex:
                return self.aviso.mostrar("No se pudo desofuscar: %s" % ex, "bad", 8000)
            if not rutas:
                return self.aviso.mostrar("Parece una trama ofuscada, pero no se pudo leer (¿quedó cortada al copiarla?).", "warn", 9000)
            self.buscar.blockSignals(True)
            self.buscar.clear()
            self.buscar.blockSignals(False)
            anotar(self.carpeta, "desofuscar", "%d trama(s) · %s" % (len(rutas), origen))
            try:                                                       # nuevo v3.11 (03/12): estado del documento
                with open(rutas[0], encoding="utf-8") as f:
                    self.estado_documento(f.read(), aviso=True)
            except (OSError, UnicodeDecodeError):
                pass
            if len(rutas) == 1:
                self.revisar(rutas[0])
            else:
                self.revisar_lote(rutas)
                if len(rutas) == 2:
                    try:
                        import desofuscar as DS
                        a, b = (json.load(open(r, encoding="utf-8")) for r in rutas)
                        dif = os.path.join(carpeta, "diferencias.txt")
                        with open(dif, "w", encoding="utf-8") as f:
                            f.write(DS.texto_comparacion(DS.comparar(a, b), os.path.basename(rutas[0]), os.path.basename(rutas[1])))
                        b = QPushButton("Ver lo que cambia entre las 2", objectName="primario")
                        b.clicked.connect(lambda _=False, d=dif: QDesktopServices.openUrl(QUrl.fromLocalFile(d)))
                        self.lote_acciones.addWidget(b)
                    except Exception:
                        pass
            self.decir("Desofuscada%s en %s" % ("s" if len(rutas) > 1 else "", carpeta), 9000)

        def pegado_buscador(self, texto):
            """Ctrl+V en el buscador con varias líneas (la caja de una línea las perdería): trama o lista de folios."""
            if RH and RH.parece_trama(texto):
                return self.trama_pegada(texto)
            if ED and re.search(r"<(?:\w+:)?(NumeroDocumento|ClaveAcceso|IdRequerimiento)>", texto):   # nuevo v3.11: XML pegado
                return self.trama_xml_pegada(texto)
            if RC and len(re.findall(r"[^\W\d_]{3,}", texto)) >= 6:    # prosa de ticket: antes que «lista de folios»
                return self.ticket_pegado(texto)
            folios = RH.folios_de(texto) if RH else []
            if len(folios) >= 2:
                return self.folios_pegados(folios)
            if RC and (len(texto) > 80 or "\n" in texto.strip()):         # nuevo 15/12/2026: texto de ticket
                return self.ticket_pegado(texto)
            self.buscar.insert(" ".join(texto.split()))

        def ticket_zoho(self, numero, ed=None, dialogo=True):
            """«#12345» en el buscador: trae el ticket de Zoho Desk (solo lectura) y sugiere herramientas.
            Si no hay token guardado lo pide una vez (se cifra con DPAPI; nunca va a archivos ni a la bitácora)."""
            import satcom_core as SC
            from PySide6.QtWidgets import QInputDialog, QLineEdit
            try:
                if not SC.leer_secreto(ZD.SECRETO_TOKEN):
                    if not dialogo:
                        return False
                    tok, ok = QInputDialog.getText(self, "Zoho Desk", "Token de solo lectura (Self Client). Se guarda cifrado en este equipo:",
                                                   QLineEdit.EchoMode.Password)
                    if not ok or not tok.strip():
                        return True
                    org, ok = QInputDialog.getText(self, "Zoho Desk", "ID de la organización (orgId):")
                    if not ok or not org.strip():
                        return True
                    SC.guardar_secreto(ZD.SECRETO_TOKEN, tok.strip())
                    SC.guardar_secreto(ZD.SECRETO_ORG, org.strip())
                t = ZD.leer_ticket(numero)
            except NotImplementedError:
                self.aviso.mostrar("Zoho Desk solo funciona en Windows.", "warn", 6000)
                return True
            except ZD.ErrorZoho as ex:
                self.aviso.mostrar(str(ex), "bad", 8000)
                return True
            self.buscar.blockSignals(True)
            self.buscar.clear()
            self.buscar.blockSignals(False)
            anotar(self.carpeta, "zoho", "ticket %s leído (solo lectura)" % numero)
            self.ticket_pegado(t["asunto"] + "\n" + t["primer_mensaje"])
            return True

        def ticket_pegado(self, texto):
            """Texto de un ticket pegado: sugiere herramientas. No ejecuta nada; el texto no se guarda ni se anota."""
            ed = _edicion_activa() or "escritorio"
            try:
                tipo = SS.tipo_cliente() if SS else ""
            except Exception:
                tipo = ""
            rec = RC.recomendar(texto, tipo, ed)
            self.ver(0)
            self.res_tabla.setRowCount(0)
            self._limpiar(self.res_acciones)
            por = {m["clave"]: m for m in self.todas()}
            sugs = [s for s in rec.sugerencias if s.clave in por]
            otra = rec.datos.get("en_otra_edicion", [])
            if not sugs:
                self.res_titulo.setText("Sugerencia: no reconozco el caso con seguridad" + (
                    " (esto se resuelve en el servidor: " + ", ".join(otra[:2]) + ")" if otra else ""))
                self.res_titulo.setStyleSheet("color: %s" % T["warn"])
            else:
                self.res_titulo.setText("Sugerencia para este texto%s" % ("" if rec.seguro else " (con dudas, revísala)"))
                self.res_titulo.setStyleSheet("color: %s" % (T["accent"] if rec.seguro else T["warn"]))
            for sg in sugs:
                m = por[sg.clave]
                b = QPushButton("%s\n%s" % (m.get("nombre", sg.clave), sg.motivo), objectName="primario" if sg is sugs[0] else "secundario")
                b.setToolTip("Abre la herramienta; no envía nada.")
                b.clicked.connect(lambda _=False, m=m, sg=sg, d=dict(rec.datos): self._abrir_sugerida(m, sg, d))
                self.res_acciones.addWidget(b)
            if otra and sugs:
                self.res_acciones.addWidget(QLabel("También se resuelve en el servidor: " + ", ".join(otra[:3])))
            self._mostrar_insp(2)
            anotar(self.carpeta, "sugerencia", "texto de ticket: %s" % (", ".join(s.clave for s in sugs) or "ninguna"))

        def _abrir_sugerida(self, m, sg, datos):
            args = RC.abrir_con_datos(sg.clave, datos)
            copiar = RC.para_portapapeles(sg.clave, datos)
            if copiar:
                QApplication.clipboard().setText(copiar)
                self.decir("Copié «%s» para pegarlo en la herramienta." % copiar, 6000)
            anotar(self.carpeta, "sugerencia", "sugerencia %s, abrió %s" % (sg.clave, m["clave"]))
            self.abrir(m, False, args or None)

        def trama_xml_pegada(self, texto):                            # nuevo v3.11 (03/12)
            """Requerimiento / DTO pegado en el buscador: dice en qué estado está ese documento en la plataforma."""
            k = ED.claves_de_texto(texto)
            self.buscar.blockSignals(True)
            self.buscar.clear()
            self.buscar.blockSignals(False)
            self.ver(0)
            self.res_titulo.setText("Trama pegada: documento %s%s" % (k.get("numero") or "(sin número)",
                                                                       (" · emisor " + k["ruc"]) if k.get("ruc") else ""))
            self.res_titulo.setStyleSheet("color: %s" % T["accent"])
            self.res_tabla.setRowCount(0)
            self._limpiar(self.res_acciones)
            self._mostrar_insp(2)
            self.estado_documento(texto)

        def folios_pegados(self, folios):
            """nuevo v3.10: varios folios de un ticket o de Excel → Pendientes con todos ellos, en un clic."""
            self.buscar.blockSignals(True)
            self._folios, self._folios_txt = list(folios), ", ".join(folios[:6]) + (" …" if len(folios) > 6 else "")
            self.buscar.setText(self._folios_txt)
            self.buscar.blockSignals(False)
            self.ver(0)
            self.res_tabla.setRowCount(0)
            self.res_titulo.setText("%d folios pegados: %s%s" % (len(folios), ", ".join(folios[:8]), " …" if len(folios) > 8 else ""))
            self.res_titulo.setStyleSheet("color: %s" % T["accent"])
            self._limpiar(self.res_acciones)
            m = next((x for x in self.modulos if x["clave"] == "pendientes" and x.get("ruta")), None)
            if m:
                b = QPushButton("Revisar los %d en la BD y reenviar los que sigan pendientes" % len(folios), objectName="primario")
                b.setToolTip("Abre Pendientes solo con estos folios: los busca en la BD (solo lectura), dice la causa de cada uno "
                             "y propone la corrección. Nada se envía sin tu OK; después mira solo si quedaron autorizados.")
                b.clicked.connect(lambda _=False, m=m, f=list(folios): self.abrir(m, False, f))
                self.res_acciones.addWidget(b)
            b = QPushButton("Copiar la lista", objectName="secundario")
            b.clicked.connect(lambda _=False, f=list(folios): (QApplication.clipboard().setText("\n".join(f)),
                                                               self.decir("Lista copiada (%d folios)." % len(f))))
            self.res_acciones.addWidget(b)
            self._mostrar_insp(2)
            anotar(self.carpeta, "buscar", "%d folios pegados" % len(folios))

        def _buscar_cambio(self, texto):
            if RH and len(texto) > 60 and RH.parece_trama(texto):
                QTimer.singleShot(0, lambda t=texto: self.trama_pegada(t))

        def ubicar(self):                                              # cambio v3.6: grupos en 1, 2 o 3 columnas
            if not getattr(self, "grupos_w", None):
                return
            barra = self.area.verticalScrollBar().sizeHint().width()  # v3.1: se reserva la barra de scroll
            ancho = max(min(self.area.width() - barra - 4, self.ANCHO_MAX), 1)
            grupos = list(self.grupos_w)
            cols = 3 if ancho >= 3 * self.COL_MIN + 2 * self.HUECO else 2 if ancho >= 2 * self.COL_MIN + self.HUECO else 1
            cols = max(1, min(cols, len(grupos)))
            col_w = (ancho - (cols - 1) * self.HUECO) // cols
            carga = [0] * cols
            reparto = [[] for _ in range(cols)]
            for i, g in enumerate(grupos):
                c = i if i < cols else carga.index(min(carga))       # los primeros, uno por columna; el resto, a la más corta
                reparto[c].append(g)
                carga[c] += self.grupos_w[g][1].count() + 1
            if reparto != self._reparto:
                for w, lay in self.columnas:
                    while lay.count():
                        lay.takeAt(0)
                for c, gs in enumerate(reparto):
                    for g in gs:
                        self.columnas[c][1].addWidget(self.grupos_w[g][0])
                        self.grupos_w[g][0].show()
                for c, (w, lay) in enumerate(self.columnas):
                    lay.addStretch(1)
                    w.setVisible(c < cols)
                self._reparto = reparto
            for t in self.tarjetas.values():
                t.ancho(col_w)

        def resizeEvent(self, e):
            super().resizeEvent(e)
            angosto = self.width() < 1000                              # nuevo v3.6: en angosto se esconde el reloj
            if angosto != getattr(self, "_angosto", False):
                self._angosto = angosto
                self.l_hora.setVisible(not angosto)
                self.l_fecha.setVisible(not angosto)
                if hasattr(self, "panel_seguir"):
                    self.panel_seguir.setVisible(not angosto)
                if SS:
                    self._texto_sesion()
            QTimer.singleShot(0, self.ubicar)
            QTimer.singleShot(0, self._sis_al_cambiar_ancho)          # v3.11
            QTimer.singleShot(0, self._pintar_mensaje)
            QTimer.singleShot(0, self._ajustar_insp)             # nuevo v3.1
            self.aviso.setGeometry(0, self.fondo.height() - 92, self.fondo.width(), 48)
            if self.paleta.isVisible():
                self.paleta.setGeometry(self.fondo.rect())

        def showEvent(self, e):
            super().showEvent(e)
            for ms in (0, 200, 800):                             # cambio v3.5.1: también después de maximizar
                QTimer.singleShot(ms, self.ubicar)

        def eventFilter(self, obj, e):
            if e.type() == QEvent.Type.MouseMove and self.isVisible():
                try:
                    self.fondo.mouse_en(self.fondo.mapFromGlobal(e.globalPosition().toPoint()))
                except Exception:
                    pass
            elif e.type() == QEvent.Type.Resize and obj is getattr(self, "area", None):
                QTimer.singleShot(0, self.ubicar)                 # cambio v3.5.1: la rejilla sigue al ancho real del
            elif e.type() == QEvent.Type.WindowActivate and obj is self:  # área (en el .exe único quedaba en 1 columna)
                self.fondo.ritmo(50)
            elif e.type() == QEvent.Type.WindowDeactivate and obj is self:
                self.fondo.ritmo(0)                              # liviano: sin foco, el fondo se queda quieto
            elif (e.type() == QEvent.Type.KeyPress and obj is getattr(self, "buscar", None) and RH   # nuevo v3.10
                  and e.matches(QKeySequence.StandardKey.Paste)):
                t = QApplication.clipboard().text() or ""
                if "\n" in t.strip() or len(t) > 60:                 # varias líneas o una trama: lo maneja el dashboard
                    QTimer.singleShot(0, lambda t=t: self.pegado_buscador(t))
                    return True
            return False

        # ── bandeja inteligente ──────────────────────────────────────────
        def _limpiar(self, lay):
            while lay.count():
                it = lay.takeAt(0)
                w = it.widget()
                if w:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()

        def recientes(self):
            v = self.cfg.value("recientes", [])
            v = [v] if isinstance(v, str) else list(v or [])
            return [x for x in v if x and os.path.exists(x)]

        def _horas_recientes(self):                                    # nuevo v3.13: cuándo se revisó cada reciente
            try:
                return dict(json.loads(str(self.cfg.value("recientes_hora", "") or "{}")))
            except (ValueError, TypeError):
                return {}

        def pintar_recientes(self):
            # cambio v3.13: 3 recientes con el número o folio y la hora (no el nombre largo del archivo) + «ver más»
            self._limpiar(self.recientes_fila)
            rec = self.recientes()
            if not rec:
                return
            horas = self._horas_recientes()
            self.recientes_fila.addWidget(QLabel("Recientes", objectName="clave"))
            for ruta in rec[:3]:
                b = QPushButton(etiqueta_reciente(ruta, horas.get(ruta)), objectName="reciente")
                b.setToolTip(os.path.basename(ruta.rstrip("\\/")))
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, r=ruta: self.revisar(r))
                self.recientes_fila.addWidget(b)
            if len(rec) > 3:
                b = QPushButton("ver más (%d)" % (len(rec) - 3), objectName="plano")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, b=b: self._menu_recientes(b))
                self.recientes_fila.addWidget(b)

        def _menu_recientes(self, boton):
            m = QMenu(self)
            horas = self._horas_recientes()
            for ruta in self.recientes()[3:]:
                a = QAction("%s   ·   %s" % (etiqueta_reciente(ruta, horas.get(ruta)), os.path.basename(ruta.rstrip("\\/"))), m)
                a.triggered.connect(lambda _=False, r=ruta: self.revisar(r))
                m.addAction(a)
            m.exec(boton.mapToGlobal(QPoint(0, boton.height() + 4)))

        def recordar(self, ruta):
            rec = [ruta] + [x for x in self.recientes() if x != ruta]
            self.cfg.setValue("recientes", rec[:12])
            horas = self._horas_recientes()                            # nuevo v3.13
            horas[ruta] = datetime.now().strftime("%Y-%m-%d %H:%M")
            self.cfg.setValue("recientes_hora", json.dumps({k: v for k, v in horas.items() if k in rec[:12]}))
            self.pintar_recientes()

        def elegir_para_bandeja(self):
            inicio = (self.recientes() or [self.carpeta])[0]
            rutas, _ = QFileDialog.getOpenFileNames(self, "Logs, RX o tramas (puedes elegir varios)",
                                                    os.path.dirname(inicio) if os.path.isfile(inicio) else inicio,
                                                    "Logs, RX y tramas (*.log *.txt *.json *.xml);;Todos los archivos (*)")
            if rutas:
                self.recibir(rutas)

        def dragEnterEvent(self, e):
            if e.mimeData().hasUrls():
                e.acceptProposedAction()
                self.caja_bandeja.setProperty("activa", True)
                self.caja_bandeja.style().unpolish(self.caja_bandeja)
                self.caja_bandeja.style().polish(self.caja_bandeja)

        def dragLeaveEvent(self, e):
            self.caja_bandeja.setProperty("activa", False)
            self.caja_bandeja.style().unpolish(self.caja_bandeja)
            self.caja_bandeja.style().polish(self.caja_bandeja)

        def dropEvent(self, e):
            self.dragLeaveEvent(e)
            rutas = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()]
            if rutas:
                self.recibir(rutas)

        def recibir(self, rutas):
            self.ver(0)
            if len(rutas) == 1:
                self.revisar(rutas[0])
            else:
                self.revisar_lote(rutas)

        def _mostrar_insp(self, indice):
            self.insp_pila.setCurrentIndex(indice)
            self.insp_pila.show()
            self.insp_scroll.show()                              # cambio v3.1
            QTimer.singleShot(0, self._ajustar_insp)
            QTimer.singleShot(80, lambda: self.area.ensureWidgetVisible(self.caja_bandeja, 0, 20))

        def _ajustar_insp(self):                             # nuevo v3.1: alto del detalle = contenido, con tope
            if not self.insp_scroll.isVisible():
                return
            pg = self.insp_pila.currentWidget()
            ancho = max(self.insp_scroll.viewport().width(), 200)
            alto = pg.heightForWidth(ancho) if pg.hasHeightForWidth() else -1
            if alto <= 0:
                alto = pg.sizeHint().height()
            tope = max(240, int(self.area.viewport().height() * 0.55))
            self.insp_scroll.setFixedHeight(min(alto + 8, tope))

        def revisar(self, ruta):
            if RH and os.path.isfile(ruta) and ruta.lower().endswith((".txt", ".csv")) and not es_log(os.path.basename(ruta)):
                try:                                                 # nuevo v3.10: exporte de SSMS con la columna trama
                    with open(ruta, "rb") as f:
                        crudo = f.read(64 * 1024 * 1024)
                    texto = crudo.decode("utf-16", "replace") if crudo[:2] in (b"\xff\xfe", b"\xfe\xff") else crudo.decode("utf-8-sig", "replace")
                except OSError:
                    texto = ""
                if RH.parece_trama(texto):
                    self.recordar(ruta)
                    return self.trama_pegada(texto, os.path.basename(ruta))
            self.decir("Leyendo %s…" % os.path.basename(ruta), 0)
            QApplication.processEvents()
            try:
                r = inspeccionar(ruta, self.ruta_flip())
            except Exception as ex:
                r = dict(tipo="otro", titulo=os.path.basename(ruta), sub="No se pudo revisar: %s" % ex, filas=[], acciones=[], color="bad")
            self.decir("")
            self.recordar(ruta)
            anotar(self.carpeta, "revisar", "%s · %s" % (r["titulo"], os.path.basename(ruta)))
            self.ultimo_resumen = r
            self.insp_titulo.setText(r["titulo"])
            self.insp_titulo.setStyleSheet("color: %s" % T.get(r["color"], T["ink"]))
            self.insp_sub.setText(r["sub"])
            self._limpiar(self.insp_grid)
            mitad = (len(r["filas"]) + 1) // 2
            for i, (k, v, tono) in enumerate(r["filas"]):
                fila, colu = (i, 0) if i < mitad else (i - mitad, 2)
                self.insp_grid.addWidget(QLabel(k, objectName="clave"), fila, colu)
                lv = QLabel(v, objectName={"bad": "valorMal", "ok": "valorBien"}.get(tono, "valor"))
                lv.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                lv.setWordWrap(True)                             # cambio v3.1: valores largos bajan de línea
                lv.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                lv.setToolTip(str(v))
                self.insp_grid.addWidget(lv, fila, colu + 1)
            self.insp_grid.setColumnStretch(1, 1)
            self.insp_grid.setColumnStretch(3, 1)
            self._limpiar(self.insp_acciones)
            for texto, clave, extra, primario in r["acciones"]:
                m = next((x for x in self.modulos + self.mas if x["clave"] == clave), None)
                if m is None:
                    continue
                b = QPushButton(texto, objectName="primario" if primario else "secundario")
                if not m.get("ruta"):
                    b.setEnabled(False)
                    b.setToolTip("Falta el script de %s" % m["nombre"])
                b.clicked.connect(lambda _=False, m=m, ex=extra: self.abrir(m, False, ex))
                self.insp_acciones.addWidget(b)
            if r.get("lote"):
                b = QPushButton("Ver las %d tramas como tabla" % len(r["lote"]), objectName="secundario")
                b.clicked.connect(lambda _=False, l=r["lote"]: self.revisar_lote(l))
                self.insp_acciones.addWidget(b)
            b = QPushButton("Copiar resumen", objectName="secundario")
            b.setToolTip("Deja el resumen en el portapapeles, listo para un ticket")
            b.clicked.connect(lambda: (QApplication.clipboard().setText(texto_resumen(self.ultimo_resumen)),
                                       self.decir("Resumen copiado al portapapeles.")))
            self.insp_acciones.addWidget(b)
            b = QPushButton("Abrir carpeta", objectName="plano")
            b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(ruta if os.path.isdir(ruta) else os.path.dirname(ruta))))
            self.insp_acciones.addWidget(b)
            self._mostrar_insp(0)
            self.aviso.mostrar("%s: %s" % ({"log": "Log", "rx": "RX", "trama": "Trama", "carpeta": "Carpeta"}.get(r["tipo"], "Archivo"), r["titulo"]),
                               r["color"], 3500)

        def revisar_lote(self, rutas):
            sueltos, de_carpetas = [r for r in rutas if os.path.isfile(r)], []
            for c in (r for r in rutas if os.path.isdir(r)):    # cambio v3.5: también FLIP-*.xml, DTO_*.xml y RX .json
                try:
                    de_carpetas += [os.path.join(c, n) for n in sorted(os.listdir(c)) if os.path.isfile(os.path.join(c, n))
                                    and (es_trama(n) or es_log(n) or n.lower().endswith((".xml", ".json")))]
                except OSError:
                    pass
            rutas = list(OrderedDict.fromkeys(sueltos + de_carpetas))
            self.decir("Leyendo %d archivos…" % len(rutas), 0)
            QApplication.processEvents()
            filas, resumen = inspeccionar_lote(rutas, self.ruta_flip())
            self.decir("")
            self.lote_filas, self.lote_rutas = filas, rutas
            self.lote_titulo.setText("Lote · " + resumen)
            poner_filas(self.lote_tabla, [f[:-1] for f in filas], col_pastilla=3, mono=(2, 4, 5),
                        tonos=[f[-1] for f in filas], datos=list(range(len(filas))))
            self._limpiar(self.lote_acciones)
            carpetas = sorted({os.path.dirname(r) for r in rutas})
            if len(carpetas) == 1:
                m = next((x for x in self.modulos + self.mas if x["clave"] == "reprocesos"), None)
                if m and m.get("ruta"):
                    b = QPushButton("Reprocesar esta carpeta", objectName="primario")
                    b.clicked.connect(lambda _=False, c=carpetas[0]: self.abrir(m, False, [c]))
                    self.lote_acciones.addWidget(b)
            m = next((x for x in self.modulos + self.mas if x["clave"] == "doctor"), None)
            tramas = [r for r, f in zip(rutas, filas) if f[1] not in ("Log", "RX", "—", "?")]   # cambio v3.5: toda trama leída
            if m and m.get("ruta") and tramas:
                b = QPushButton("Diagnosticar %d tramas en el Doctor" % len(tramas), objectName="primario" if len(carpetas) != 1 else "secundario")
                b.clicked.connect(lambda _=False, t=tramas: self.abrir(m, False, t))
                self.lote_acciones.addWidget(b)
            b = QPushButton("Copiar tabla", objectName="secundario")
            b.setToolTip("Se pega directo en Excel o en el ticket")
            b.clicked.connect(lambda: (QApplication.clipboard().setText(texto_lote(self.lote_filas)), self.decir("Tabla copiada (%d filas)." % len(self.lote_filas))))
            self.lote_acciones.addWidget(b)
            b = QPushButton("Exportar CSV", objectName="secundario")
            b.clicked.connect(self.exportar_lote)
            self.lote_acciones.addWidget(b)
            for r in rutas[:3]:
                self.recordar(r)
            anotar(self.carpeta, "lote", resumen)
            self._mostrar_insp(1)
            self.aviso.mostrar(resumen, "accent", 4000)

        def exportar_lote(self):
            if not self.lote_filas:
                return
            sugerido = os.path.join(os.path.dirname(self.lote_rutas[0]) if self.lote_rutas else self.carpeta,
                                    "lote_%s.csv" % datetime.now().strftime("%Y%m%d_%H%M"))
            ruta, _ = QFileDialog.getSaveFileName(self, "Exportar lote", sugerido, "CSV (*.csv)")
            if not ruta:
                return
            try:
                with open(ruta, "w", encoding="utf-8-sig", newline="") as f:
                    f.write(";".join(LOTE_COLUMNAS) + "\r\n")
                    for fila in self.lote_filas:
                        f.write(";".join(str(c).replace(";", ",") for c in fila[:-1]) + "\r\n")
            except OSError as ex:
                return QMessageBox.warning(self, "No se pudo guardar", str(ex))
            self.decir("CSV guardado en %s" % ruta, 0)

        # ── buscador global ──────────────────────────────────────────────
        def buscar_global(self, aguja):
            aguja = (aguja or "").strip()
            if ZD and RC and aguja.startswith("#") and ZD.numero_de_ticket(aguja):   # nuevo 15/12/2026: «#12345» = ticket de Zoho
                return self.ticket_zoho(ZD.numero_de_ticket(aguja))
            if RH and len(aguja) > 60 and RH.parece_trama(aguja):    # nuevo v3.10
                return self.trama_pegada(aguja)
            if aguja == getattr(self, "_folios_txt", None):             # la lista recortada que se ve en la caja
                return self.folios_pegados(self._folios)
            if RH and re.search(r"[\s,;|]", aguja) and len(RH.folios_de(aguja)) >= 2:   # nuevo v3.10: una lista
                return self.folios_pegados(RH.folios_de(aguja))
            if not aguja:
                return self.decir("Escribe un número para buscar.")
            if len(aguja) < 3:                                         # nuevo v3.6: «0» traía cientos de coincidencias
                self.l_busqueda.setText("Escribe al menos 3 caracteres para buscar.")
                return self.decir("Escribe al menos 3 caracteres para buscar.")
            if self.hilo and self.hilo.isRunning():
                return self.decir("Ya hay una búsqueda en curso…")
            self.buscar.setText(aguja)
            self._bit_pend = dict(aguja=aguja, faltan={"buscar", "estado"} if ED else {"buscar"}, partes={})   # nuevo v3.13
            self.estado_documento(aguja)                               # nuevo v3.11 (03/12): estado en la plataforma
            archivos = archivos_para_buscar([self.carpeta], self.recientes())
            archivos = list(OrderedDict.fromkeys(archivos + archivos_simphony()))   # nuevo 3.10.1: no autorizados Simphony
            if not archivos:
                self._bit_parte(aguja, "buscar", "%s → sin logs ni tramas locales" % aguja)
                if ED:                                                 # cambio v3.11: igual se ve el estado de la BD
                    self.ver(0)
                    self.res_titulo.setText("«%s»: no hay logs ni tramas locales; abajo, el estado en la BD" % aguja)
                    self.res_tabla.setRowCount(0)
                    self._limpiar(self.res_acciones)
                    return self._mostrar_insp(2)
                return self.aviso.mostrar("No hay logs ni tramas donde buscar: revisa algún archivo en la bandeja primero.", "warn", 6000)
            self.ver(0)
            self.res_titulo.setText("Buscando «%s» en %d archivos…" % (aguja, len(archivos)))
            self.res_tabla.setRowCount(0)
            self._mostrar_insp(2)
            self.hilo = Buscador(aguja, archivos, self.ruta_flip())
            self.hilo.progreso.connect(lambda i, n, nom: self.l_busqueda.setText("%d/%d · %s" % (i + 1, n, nom[:28])))
            self.hilo.listo.connect(lambda res: self.mostrar_busqueda(aguja, res, len(archivos)))
            self.hilo.start()

        def estado_documento(self, texto, aviso=False):              # nuevo v3.11 (03/12)
            """Pedido de Julian: al buscar una factura o pegar una trama, el estado del comprobante en la plataforma
            (autorizado, rechazado, en proceso, error, o que no está). Solo lectura, en un hilo aparte."""
            if not ED:
                return
            import avisos_ui as AV
            AV.aplicar(self.res_estado, "", "")
            self.res_estado_tabla.setVisible(False)
            self.res_estado.setText("Mirando el estado en la plataforma…")
            self.res_estado.setStyleSheet("")
            self.res_estado.setVisible(True)
            h = HiloEstado(texto)
            h.listo.connect(lambda r, a=aviso, t=texto: self._estado_listo(r, a, t))
            vivos = getattr(self, "_hilos_estado", [])            # se guardan hasta que terminan (sin deleteLater:
            self._hilos_estado = [x for x in vivos if x.isRunning()] + [h]   # el objeto Qt borrado tumbaba la 2.ª búsqueda)
            h.start()

        def _bit_parte(self, aguja, clave, texto):
            """Nuevo v3.13: una búsqueda deja UNA línea en la bitácora (archivos + estado), no dos."""
            p = getattr(self, "_bit_pend", None)
            if not p or p["aguja"] != aguja or clave not in p["faltan"]:
                return anotar(self.carpeta, clave, texto)             # estado de una trama pegada, u otra búsqueda
            p["faltan"].discard(clave)
            p["partes"][clave] = texto
            if not p["faltan"]:
                self._bit_pend = None
                partes = [p["partes"].get("buscar"), p["partes"].get("estado") and "Estado: " + p["partes"]["estado"]]
                anotar(self.carpeta, "buscar", " · ".join(x for x in partes if x)[:300])

        def _estado_listo(self, r, aviso=False, texto=""):
            import avisos_ui as AV
            AV.aplicar(self.res_estado, r.get("veredicto", ""), r.get("tono") or "")
            lineas = r.get("lineas") or []
            self.res_estado_tabla.setRowCount(0)
            self.res_estado_tabla.setVisible(bool(lineas))
            if lineas:
                t = self.res_estado_tabla
                t.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)   # v3.12: sin reordenar
                poner_filas(t, [[l["estado"], l["donde"], l["cuando"], l["numero"], l["detalle"], l["id"]]
                                for l in lineas], col_pastilla=0, mono=(2, 3, 5), tonos=[l["tono"] for l in lineas])
                t.setSortingEnabled(False)
            if aviso and r.get("veredicto"):                           # trama pegada: también abajo, que se vea
                self.aviso.mostrar(r["veredicto"], r.get("tono") or "warn", 12000)
            self._bit_parte(texto, "estado", r.get("veredicto", "")[:200])   # cambio v3.13: se junta con la búsqueda

        def mostrar_busqueda(self, aguja, res, n):
            self.l_busqueda.setText("")
            self.res_titulo.setText("En los archivos: «%s» %s (%d revisados)" % (   # cambio v3.12: va bajo el estado
                aguja, ("en %d coincidencia%s" % (len(res), "" if len(res) == 1 else "s")) if res else "sin coincidencias", n))
            self.res_titulo.setStyleSheet("color: %s" % (T["ok"] if res else T["warn"]))
            poner_filas(self.res_tabla, [[r["archivo"], r["donde"], r["detalle"]] for r in res], col_pastilla=1,
                        mono=(0,), tonos=[r["tono"] for r in res], datos=[r["ruta"] for r in res])
            self._limpiar(self.res_acciones)                           # nuevo v3.10
            m = next((x for x in self.modulos if x["clave"] == "pendientes" and x.get("ruta")), None)
            if m and re.fullmatch(r"[\w\-]{3,40}", aguja):
                b = QPushButton("¿Sigue pendiente? Revisarlo en la BD y reenviarlo", objectName="primario" if not res else "secundario")
                b.setToolTip("Abre Pendientes solo con «%s»: lo busca en la BD (solo lectura), dice la causa y propone la "
                             "corrección. Nada se envía sin tu OK; después mira solo si quedó autorizado." % aguja)
                b.clicked.connect(lambda _=False, m=m, a=aguja: self.abrir(m, False, [a]))
                self.res_acciones.addWidget(b)
            self._bit_parte(aguja, "buscar", "%s → %d coincidencia%s" % (aguja, len(res), "" if len(res) == 1 else "s"))
            # cambio v3.12: sin aviso flotante (repetía el título y tapaba la tabla)

        # ── centro de control ────────────────────────────────────────────
        def logs_radar(self):
            extra = self.cfg.value("logs_radar", [])
            extra = [extra] if isinstance(extra, str) else list(extra or [])
            todos = [r for r in self.recientes() + extra if os.path.isfile(r) and es_log(os.path.basename(r))]
            try:
                todos += [os.path.join(self.carpeta, n) for n in os.listdir(self.carpeta) if es_log(n)]
            except OSError:
                pass
            return list(OrderedDict.fromkeys(todos))[:30]

        def agregar_logs_radar(self):
            rutas, _ = QFileDialog.getOpenFileNames(self, "Logs del OFIS Adapter para el radar", self.carpeta,
                                                    "Logs (*.log *.txt);;Todos los archivos (*)")
            if rutas:
                extra = self.cfg.value("logs_radar", [])
                extra = [extra] if isinstance(extra, str) else list(extra or [])
                self.cfg.setValue("logs_radar", list(OrderedDict.fromkeys(rutas + extra))[:30])
                self.refrescar_control()

        def refrescar_control(self):
            F = cargar_flip(self.ruta_flip())
            logs = self.logs_radar()
            filas = radar(F, logs) if F else []
            filas = filas + radar_bd_filas()                    # nuevo v3.1: rechazos de la BD (Conciliador)
            folios = sum(f["folios"] for f in filas)
            rech = sum(f["rech"] for f in filas)
            self.kpi["logs"].poner(len(logs), "" if F else "falta flip_rx.py")
            self.kpi["folios"].poner(folios)
            hoy_txt = (date.today().strftime("%Y-%m-%d"), date.today().strftime("%d/%m/%Y"))   # cambio v3.13: KPI de hoy
            rech_hoy = sum(_entero(f["rech"]) for f in filas if str(f["dia"])[:10] in hoy_txt)
            self.kpi["rech_hoy"].poner(rech_hoy, "",
                                       "bad" if rech_hoy else "ok")
            r = getattr(self, "hoy", None) or {}
            if r.get("total") is None:
                self.kpi["pend"].poner("–", "sin revisión" if not r else "", "muted")
            else:
                self.kpi["pend"].poner(r["total"], "" if r.get("hoy") else "de otro día",
                                       "warn" if r["total"] else "ok")
            hot, _ = hoteles_config(F, self.ruta_flip())
            self.kpi["hoteles"].poner(len({h["hotel"] for h in hot}))
            venc = sum(1 for h in hot if h["tono"] in ("warn", "bad") and h["dias"] is not None)
            avisos = r.get("avisos") or 0                              # firma .p12 y rangos de la última revisión
            self.kpi["venc"].poner(venc + avisos, "%d urgente%s" % (len(r.get("urgentes") or []), "" if len(r.get("urgentes") or []) == 1 else "s")
                                   if r.get("urgentes") else "",
                                   "bad" if r.get("urgentes") or any(h["tono"] == "bad" for h in hot) else "warn" if venc + avisos else "ok")
            poner_filas(self.radar_tabla, [[f["hotel"], f["dia"], f["folios"], f["ok"], f["rech"], f["tendencia"], f["motivo"], f["logs"]] for f in filas],
                        col_pastilla=4, tono_de=lambda f: "bad" if f[4] else "ok", mono=(1, 2, 3))
            self.pintar_pulso(filas, hot)                            # nuevo (04/12)
            self.l_control_sub.setText("%s · %d logs en el radar%s" % (
                self.l_fecha.text(), len(logs), "" if filas else " · suelta logs en la bandeja o usa \"Agregar logs al radar\""))
            self.ctl_recientes.clear()
            for r in self.recientes()[:8]:
                it = QListWidgetItem(os.path.basename(r.rstrip("\\/")))
                it.setToolTip(r)
                it.setData(Qt.ItemDataRole.UserRole, r)
                self.ctl_recientes.addItem(it)
            self.ctl_bitacora.clear()
            for e in leer_bitacora(self.carpeta, 200):
                if e.get("t", "").startswith(date.today().strftime("%Y-%m-%d")):
                    self.ctl_bitacora.addItem("%s  %s · %s" % (e["t"][11:16], e.get("accion", ""), sin_rutas(e.get("detalle", ""))))
            if not self.ctl_bitacora.count():
                self.ctl_bitacora.addItem("Nada todavía hoy.")

        # ── hoteles ──────────────────────────────────────────────────────
        def refrescar_hoteles(self):
            F = cargar_flip(self.ruta_flip())
            filas, self.hot_ruta = hoteles_config(F, self.ruta_flip())
            poner_filas(self.hot_tabla, [[f["hotel"], f["nota"], f["tipo"], f["prefijo"], f["resolucion"], f["fin"], f["secuencia"],
                                          f["emisor"], f["estab"], f["razon"]] for f in filas],
                        col_pastilla=1, tonos=[f["tono"] for f in filas], mono=(4, 5, 6))
            n_h = len({f["hotel"] for f in filas})
            malas = [f for f in filas if f["tono"] == "bad" and f["dias"] is not None]
            prox = [f for f in filas if f["tono"] == "warn" and f["dias"] is not None]
            self.hot_sub.setText("%d hotel%s · %d resoluciones · %d vencidas · %d por vencer%s" % (
                n_h, "" if n_h == 1 else "es", len(filas), len(malas), len(prox),
                "" if F else " · falta flip_rx.py"))

        # ── checklist ────────────────────────────────────────────────────
        def refrescar_checklist(self):
            self.listas, _ = cargar_checklists(self.carpeta)
            self._limpiar(self.chk_botones)
            for b in self.chk_grupo.buttons():
                self.chk_grupo.removeButton(b)
            if not self.chk_pais or self.chk_pais not in self.listas:
                self.chk_pais = str(self.cfg.value("chk_pais", "") or "") or next(iter(self.listas))
                if self.chk_pais not in self.listas:
                    self.chk_pais = next(iter(self.listas))
            for pais in self.listas:
                b = QPushButton(pais, objectName="opcion")
                b.setCheckable(True)
                b.setChecked(pais == self.chk_pais)
                b.clicked.connect(lambda _=False, p=pais: self.poner_pais(p))
                self.chk_grupo.addButton(b)
                self.chk_botones.addWidget(b)
            self._limpiar(self.chk_col)
            self.chk_casillas = []
            hechos = self.cfg.value("chk_" + self.chk_pais, [])
            hechos = set([hechos] if isinstance(hechos, str) else list(hechos or []))
            for paso in self.listas[self.chk_pais]:
                c = QCheckBox(paso)
                c.setChecked(paso in hechos)
                c.toggled.connect(self.guardar_checklist)
                self.chk_col.addWidget(c)
                self.chk_casillas.append(c)
            self.avance_checklist()

        def poner_pais(self, pais):
            self.chk_pais = pais
            self.cfg.setValue("chk_pais", pais)
            self.refrescar_checklist()

        def guardar_checklist(self):
            self.cfg.setValue("chk_" + self.chk_pais, [c.text() for c in self.chk_casillas if c.isChecked()])
            self.avance_checklist()

        def avance_checklist(self):
            n, h = len(self.chk_casillas), sum(1 for c in self.chk_casillas if c.isChecked())
            self.chk_avance.setText("%s: %d de %d pasos listos%s" % (self.chk_pais, h, n, "  ·  todo listo para reenviar" if n and h == n else ""))
            self.chk_avance.setStyleSheet("color: %s" % (T["ok"] if n and h == n else T["muted"]))

        def reiniciar_checklist(self):
            for c in self.chk_casillas:
                c.blockSignals(True)
                c.setChecked(False)
                c.blockSignals(False)
            self.guardar_checklist()
            anotar(self.carpeta, "checklist", "%s reiniciado" % self.chk_pais)

        def copiar_checklist(self):
            pend = [c.text() for c in self.chk_casillas if not c.isChecked()]
            texto = "Checklist %s · pendientes:\n" % self.chk_pais + ("\n".join("[ ] " + p for p in pend) if pend else "(todo listo)")
            QApplication.clipboard().setText(texto)
            self.decir("Checklist copiado (%d pendientes)." % len(pend))

        # ── bitacora ─────────────────────────────────────────────────────
        def refrescar_bitacora(self):
            entradas = leer_bitacora(self.carpeta)
            aguja = self.bit_filtro.text().strip().lower()
            if aguja:
                entradas = [e for e in entradas if aguja in (e.get("accion", "") + " " + e.get("detalle", "")).lower()]
            poner_filas(self.bit_tabla, [[e.get("t", ""), e.get("accion", ""), sin_rutas(e.get("detalle", ""))] for e in entradas],
                        col_pastilla=1, tono_de=lambda f: {"error": "bad", "abrir": "accent", "lote": "ok", "buscar": "ok"}.get(f[1], "warn"), mono=(0,))
            hoy = sum(1 for e in entradas if e.get("t", "").startswith(date.today().strftime("%Y-%m-%d")))
            self.bit_sub.setText("%d entradas · %d hoy · %s" % (len(entradas), hoy,      # cambio v3.13: sin la ruta completa
                                                                 os.path.basename(ruta_bitacora(self.carpeta))))

        # ── paleta ───────────────────────────────────────────────────────
        def comandos(self):
            cmds = []
            for k, s in SISTEMAS.items():                            # v3.11: los sistemas del inicio
                cmds.append(("Sistema %s: todas sus herramientas" % s["nombre"], lambda k=k: self.abrir_sistema(k)))
            for m in self.todas():                                   # v3.11: todas, con su sistema
                nombres = ", ".join(SISTEMAS[s]["nombre"].split(" (")[0] for s in m.get("sistemas", ()) if s in SISTEMAS)
                cmds.append(("Abrir %s · %s" % (SOLO_PALETA.get(m["clave"], m["nombre"]), nombres if len(m.get("sistemas", ())) < len(SISTEMAS)
                                                 else "todos los sistemas"), lambda m=m: self.abrir(m, False)))
            if RH and any(m["clave"] == "pendientes" for m in self.modulos):   # nuevo v3.10
                cmds.append(("Informe del día (o revisar hoy, solo lectura)", self.abrir_informe_hoy))
                cmds.append(("Revisar hoy de nuevo (Pendientes, solo lectura)", self.revisar_hoy))
            if PC:                                                   # nuevo (04/12)
                cmds.append(("Copiar resumen ejecutivo (índice de salud, pendientes y qué hacer hoy)",
                             lambda: (self.refrescar_control(), self.copiar_resumen_ejecutivo())))
                cmds.append(("Qué hacer hoy · Centro de control", lambda: self.ver(1)))
            ult_log = next((r for r in self.recientes() if os.path.isfile(r) and es_log(os.path.basename(r))), None)
            if ult_log:
                mod = next((x for x in self.modulos + self.mas if x["clave"] == "auditoria"), None)
                rx = next((x for x in self.modulos + self.mas if x["clave"] == "rx"), None)
                if mod:
                    cmds.append(("Auditar el último log (%s)" % os.path.basename(ult_log), lambda: self.abrir(mod, False, [ult_log])))
                elif rx:                                 # cambio v3.5: la tarjeta Auditoría está oculta: el Extractor en modo auditoría
                    cmds.append(("Auditar el último log (%s)" % os.path.basename(ult_log),
                                 lambda: self.abrir(rx, False, ["--modo", "auditoria", ult_log])))
                mod = rx
                if mod:
                    cmds.append(("Extractor RX con el último log", lambda: self.abrir(mod, False, [ult_log])))
            for r in self.recientes()[:6]:
                cmds.append(("Revisar %s" % os.path.basename(r.rstrip("\\/")), lambda r=r: (self.ver(0), self.revisar(r))))
            for i, (_, nombre) in enumerate(self.VISTAS):
                cmds.append(("Ir a %s" % nombre, lambda i=i: self.ver(i)))
            for pais in cargar_checklists(self.carpeta)[0]:
                cmds.append(("Checklist %s" % pais, lambda p=pais: (self.poner_pais(p), self.ver(3))))
            cmds += [("Elegir archivos para la bandeja", self.elegir_para_bandeja),
                     ("Abrir la carpeta de herramientas", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.carpeta))),
                     ("Cambiar la carpeta de herramientas", self.elegir_carpeta),
                     ("Recargar módulos", self.recargar),
                     ("Pantalla completa", self.pantalla_completa),
                     ("Animación: encender / apagar", self.alternar_animacion),
                     ("Modo escritorio remoto: letra grande sin animación", self.modo_remoto),
                     ("Copiar bitácora de hoy", lambda: (QApplication.clipboard().setText(resumen_bitacora(leer_bitacora(self.carpeta))), self.decir("Bitácora de hoy copiada."))),
                     ("Copiar nota de cierre del último reproceso", self.copiar_nota_cierre)]
            if SS:                                       # nuevo v3.1
                cmds += [("Nuevo incidente (ticket)", self.nuevo_incidente),
                         ("Copiar nota de cierre del incidente", self.nota_incidente),
                         ("Cerrar el incidente", self.cerrar_incidente),
                         ("Candado de solo lectura: poner / quitar", self.alternar_candado),
                         ("Ver perfil del servidor", lambda: self.ver_perfil(True)),
                         ("Volver a descubrir el servidor", lambda: self.ver_perfil(True, de_nuevo=True))]
                if SS.es_portable():
                    cmds.append(("Sanitizar y salir", self.sanitizar_y_salir))
            for clave, t in TEMAS.items():
                cmds.append(("Tema %s" % t["nombre"], lambda c=clave: self.poner_tema(c)))
            cmds.append(("Salir", self.salir))
            return cmds

        # ── temas ────────────────────────────────────────────────────────
        def poner_tema(self, clave, escala=None):
            if clave in TEMAS:
                TEMA.clear()
                TEMA.update(TEMAS[clave])
                self.cfg.setValue("tema", clave)
            if escala is not None:
                ESCALA[0] = escala
                self.cfg.setValue("escala", escala)
            QApplication.instance().setStyleSheet(hoja_estilo())
            if ST:                                       # nuevo: mayusculas y halo solo con Midnight Gold
                ST.pulir(self, brillo=es_midnight(T) and self.fondo.animar, tema=T, mayus=False)   # cambio v3.13: títulos sin mayúsculas forzadas
            self._texto_anim()
            self.insp_titulo.setStyleSheet("color: %s" % T.get((self.ultimo_resumen or {}).get("color", "ink"), T["ink"]))
            self.fondo.update()
            for t in self.tarjetas.values():
                t.update()
            self.update()
            self.decir("Tema: %s" % T["nombre"])

        def menu_tema(self):
            m = QMenu(self)
            for clave, t in TEMAS.items():
                a = QAction(t["nombre"], m)
                a.setCheckable(True)
                a.setChecked(T["nombre"] == t["nombre"])
                a.triggered.connect(lambda _=False, c=clave: self.poner_tema(c))
                m.addAction(a)
            m.addSeparator()
            a = QAction("Letra grande (escritorio remoto)", m)
            a.setCheckable(True)
            a.setChecked(ESCALA[0] > 1)
            a.triggered.connect(lambda v: self.poner_tema(None, 1.15 if v else 1.0))
            m.addAction(a)
            a = QAction("Modo escritorio remoto: letra grande y sin animación", m)
            a.triggered.connect(self.modo_remoto)
            m.addAction(a)
            m.exec(self.b_ajustes.mapToGlobal(QPoint(0, self.b_ajustes.height() + 4)))       # cambio v3.6: desde Ajustes

        def modo_remoto(self):
            if self.fondo.animar:
                self.alternar_animacion()
            self.poner_tema(None, 1.15)
            self.decir("Modo escritorio remoto: sin animación y letra grande.")

        # ── acciones ─────────────────────────────────────────────────────
        def hora(self):
            if not self.isVisible() or self.isMinimized():      # liviano: oculta en la bandeja o minimizada, no pinta
                return
            ahora = datetime.now()
            self.l_hora.setText(ahora.strftime("%H:%M"))
            dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
            meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                     "septiembre", "octubre", "noviembre", "diciembre"]
            self.l_fecha.setText("%s, %d de %s de %d" % (dias[ahora.weekday()], ahora.day, meses[ahora.month - 1], ahora.year))
            self.l_hora_grande.setText(ahora.strftime("%H:%M:%S") if self.pila.currentIndex() == 1 else "")

        def decir(self, texto, ms=6000):
            self._mensaje = texto or self.PISTA
            self._pintar_mensaje()
            if texto and ms:
                QTimer.singleShot(ms, lambda t=texto: self._mensaje == t and self.decir(""))

        def _pintar_mensaje(self):
            fm = QFontMetrics(self.mensaje.font())
            self.mensaje.setText(fm.elidedText(self._mensaje, Qt.TextElideMode.ElideRight, max(self.mensaje.width() - 6, 30)))
            self.mensaje.setToolTip(self._mensaje if self.mensaje.text() != self._mensaje else "")

        def por_tecla(self, tecla):
            if self.buscar.hasFocus() or self.paleta.isVisible() or self.bit_filtro.hasFocus():
                return
            if self.pila.currentIndex() != 0:                         # v3.11: 1..4 son los sistemas del inicio
                return
            for m in getattr(self, "sis_mods", []):
                if str(m.get("tecla", "")) == tecla:
                    t = self.tarjetas.get(m["clave"])
                    if t:
                        t.setFocus()
                    return self.abrir_sistema(m["sistema"])

        def menu_mas(self, pos=None, lista=None):                      # nuevo v3.9; v3.11: también por sistema
            menu = QMenu(self)
            for x in (lista if lista is not None else self.mas):
                ac = QAction(x["nombre"] + ("" if x.get("ruta") else "  (falta %s)" % x["script"]), menu)
                ac.setToolTip(x.get("corta") or x.get("descripcion", ""))
                ac.triggered.connect(lambda _=False, x=x: self.abrir(x, False))
                menu.addAction(ac)
            t = self.tarjetas.get("mas")
            menu.exec(pos or (t.mapToGlobal(t.rect().center()) if t else QCursor.pos()))

        def abrir(self, m, con_consola=False, extra=None):
            if m.get("especial") == "mas":                           # v3.11: «Más» ya no existe: lleva al inicio
                return self.ir_inicio()
            if m.get("especial") == "sistema":                       # v3.11
                return self.abrir_sistema(m["sistema"])
            if m.get("especial") == "reprocesar":                    # nuevo 15/12/2026
                return self.dialogo_reprocesar(m)
            if not m.get("ruta"):
                return self.elegir_archivo(m)
            if m.get("especial") == "html":                          # nuevo v3.10: el Desofuscador va en el navegador
                QDesktopServices.openUrl(QUrl.fromLocalFile(m["ruta"]))
                self.contar_uso(m["clave"])
                anotar(self.carpeta, "abrir", m["nombre"])
                return self.aviso.mostrar("Abriendo %s en el navegador…" % m["nombre"], "accent", 2600)
            try:
                p = lanzar_proceso(m["ruta"], list(m["args"]) + list(extra or []), m["clave"], con_consola)
            except OSError as ex:
                if m["clave"] in self.tarjetas:                       # cambio v3.9: las de «Más» no tienen tarjeta
                    self.tarjetas[m["clave"]].poner_estado("error", str(ex))
                anotar(self.carpeta, "error", "%s no abrió: %s" % (m["nombre"], ex))
                return self.aviso.mostrar("No se pudo abrir %s: %s" % (m["nombre"], ex), "bad", 8000)
            self.procesos.setdefault(m["clave"], []).append(p)
            self.cfg.setValue("usos_" + m["clave"], int(self.cfg.value("usos_" + m["clave"], 0) or 0) + 1)
            self.cfg.setValue("ultimo_" + m["clave"], datetime.now().strftime("%d/%m/%Y %H:%M"))
            self.contar_uso(m["clave"])
            t = self.tarjetas.get(m["clave"])
            if t:
                t.uso = self.uso_de(m["clave"])
                t.poner_estado("lista", m["ruta"], len(self.procesos[m["clave"]]))
            anotar(self.carpeta, "abrir", "%s%s" % (m["nombre"], (" · " + os.path.basename(extra[0])) if extra else ""))
            self.aviso.mostrar("Abriendo %s…" % m["nombre"], "accent", 2600)

        def vigilar(self):
            for clave, lista in list(self.procesos.items()):
                if clave not in self.tarjetas:
                    if all(p.poll() is not None for p in lista):
                        self.procesos.pop(clave, None)
                    continue
                vivos = []
                for p in lista:
                    if p.poll() is None:
                        vivos.append(p)
                        continue
                    m = next((x for x in self.modulos + self.mas if x["clave"] == clave), None)
                    if m is None:
                        continue
                    if p.returncode and p.returncode > 0:
                        cola = cola_registro(clave)
                        self.tarjetas[clave].poner_estado("error", "Código %s\n%s" % (p.returncode, cola or "(sin salida)"))
                        self.aviso.mostrar("%s se cerró con error (código %s). Clic derecho › Ver registro." % (m["nombre"], p.returncode), "bad", 9000)
                        self.notificar("%s se cerró con error" % m["nombre"], (cola.splitlines() or ["código %s" % p.returncode])[-1][:120], mal=True)
                        anotar(self.carpeta, "error", "%s código %s: %s" % (m["nombre"], p.returncode, (cola.splitlines() or [""])[-1][:80]))
                    elif self.tarjetas[clave].estado != "error":
                        self.tarjetas[clave].poner_estado("lista", m.get("ruta", ""), len(vivos))
                if vivos:
                    self.procesos[clave] = vivos
                    self.tarjetas[clave].abiertos = len(vivos)
                else:
                    self.procesos.pop(clave, None)
                    if self.tarjetas[clave].estado != "error":
                        self.tarjetas[clave].abiertos = 0
                self.tarjetas[clave].update()

        def menu(self, m, pos):
            if m.get("especial") == "mas":                           # v3.11: lleva al inicio
                return self.ir_inicio()
            if m.get("especial") == "reprocesar":
                return self.dialogo_reprocesar(m)
            if m.get("especial") == "sistema":                       # v3.11: clic derecho = sus herramientas en un menú
                return self.menu_mas(pos, self._vista_sistema(m["sistema"]))
            menu = QMenu(self)
            acciones = [("Abrir", lambda: self.abrir(m, False)),
                        ("Abrir con consola (ver errores en vivo)", lambda: self.abrir(m, True)), None,
                        ("Elegir el archivo del módulo…", lambda: self.elegir_archivo(m)),
                        ("Abrir la carpeta del script", lambda: m.get("ruta") and QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(m["ruta"])))),
                        ("Ver registro de la última ejecución", lambda: self.ver_registro(m))]
            if str(self.cfg.value(_llave("ruta_" + m["clave"]), "") or ""):
                acciones.append(("Volver a buscar el script en la carpeta", lambda: (self.cfg.remove(_llave("ruta_" + m["clave"])), self.resolver())))
            for a in acciones:
                if a is None:
                    menu.addSeparator()
                    continue
                ac = QAction(a[0], menu)
                ac.triggered.connect(lambda _=False, f=a[1]: f())
                menu.addAction(ac)
            menu.exec(pos)

        def elegir_archivo(self, m):
            ruta, _ = QFileDialog.getOpenFileName(self, "Script de %s" % m["nombre"], self.carpeta, "Python (*.py *.pyw);;Todos los archivos (*)")
            if ruta:
                self.cfg.setValue(_llave("ruta_" + m["clave"]), ruta)
                self.resolver()
                self.decir("%s ahora usa %s" % (m["nombre"], ruta))

        def elegir_carpeta(self):
            ruta = QFileDialog.getExistingDirectory(self, "Carpeta de las herramientas", self.carpeta)
            if ruta:
                self.carpeta = ruta
                self.recargar()

        def ver_registro(self, m):
            texto = cola_registro(m["clave"], 60)
            caja = QMessageBox(self)
            caja.setWindowTitle("Registro de %s" % m["nombre"])
            caja.setText(texto or "Todavía no hay registro: el módulo no se ha abierto desde aquí o no escribió nada en la consola.")
            caja.setFont(fuente(F_MONO, 11))
            caja.exec()

        def alternar_animacion(self):
            self.fondo.animar = not self.fondo.animar
            self.cfg.setValue("animar", self.fondo.animar)
            if ST and hasattr(ST, "poner_animaciones"):      # nuevo: vale para todos los módulos
                ST.poner_animaciones(self.fondo.animar)
            if self.fondo.animar:
                self.fondo.t0 = time.time()
                self.fondo.ritmo(50)
            else:
                self.fondo.reloj.stop()
            for t in self.tarjetas.values():
                t._aparicion = 1.0
                t.update()
            self.fondo.update()
            self._texto_anim()

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setApplicationName("Centro de herramientas SatcomLa")
    app.setQuitOnLastWindowClosed(False)          # la ventana puede vivir en la bandeja del sistema
    cfg = _ajustes()                                     # cambio v3.1: portable
    if ST:                                               # nuevo: fuentes y Midnight Gold la primera vez
        ST.preparar(app)
        if not cfg.value("midnight_estrenado"):
            cfg.setValue("tema", "midnight")
            cfg.setValue("midnight_estrenado", True)
    tema = str(cfg.value("tema", "oro") or "oro")
    TEMA.clear()
    TEMA.update(TEMAS.get(tema, TEMAS["oro"]))
    try:
        ESCALA[0] = float(cfg.value("escala", 1.0) or 1.0)
    except (TypeError, ValueError):
        ESCALA[0] = 1.0
    app.setStyleSheet(hoja_estilo())
    if animar:                                           # cambio: preferencia común a todos los módulos (si hay tema)
        animar = (ST.animaciones_activas() if ST and hasattr(ST, "animaciones_activas")
                  else str(cfg.value("animar", False)).lower() in ("true", "1"))
    v = Ventana(carpeta, animar)
    if ST:                                               # nuevo: mayusculas y halo solo con Midnight Gold
        ST.pulir(v, brillo=es_midnight(T) and animar, tema=T, mayus=False)   # cambio v3.13: títulos sin mayúsculas forzadas
    app.setWindowIcon(icono_app())
    v.showMaximized()                                    # siempre lo mas grande posible (se ve la barra de tareas)
    v.destroyed.connect(lambda *_: app.quit())
    if SS and (SS.es_portable() or not SS.perfil()):     # nuevo v3.1: descubre el servidor al arrancar (en un hilo)
        QTimer.singleShot(1500, lambda: v.ver_perfil(False, de_nuevo=True))
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Centro de herramientas de SatcomLa: abre cada modulo desde un solo lugar.")
    ap.add_argument("carpeta", nargs="?", help="carpeta donde estan los scripts (por defecto, la de este archivo)")
    ap.add_argument("--sin-animacion", action="store_true", help="sin fondo animado (equipos lentos o escritorio remoto)")
    ap.add_argument("--listar", action="store_true", help="solo muestra los modulos y donde esta cada script")
    ap.add_argument("--buscar", metavar="NUMERO", help="busca un numero en los logs y tramas de la carpeta, sin ventana")
    ap.add_argument("--portable", action="store_true",                                      # nuevo v3.1
                    help="modo portable: todo va a una carpeta de sesión que 'Sanitizar y salir' borra (o PORTABLE.txt)")
    a = ap.parse_args(argv)
    carpeta = os.path.abspath(a.carpeta) if a.carpeta else None
    base = carpeta or carpeta_propia()
    if a.listar:
        mods, aviso = cargar_modulos(base, _edicion_activa())
        for m in mods:
            ruta = buscar_script(m["script"], [base, carpeta_propia()])
            print("%-20s %-28s %s" % (m["nombre"], " ".join([m["script"]] + m["args"]),
                                      ("%s (%s)" % (ruta, version_de(ruta))) if ruta else "FALTA"))
        if aviso:
            print(aviso)
        return 0
    if a.buscar is not None:                             # cambio v3.4: --buscar "" abría la ventana
        if not a.buscar.strip():
            print("Indica qué buscar: --buscar NUMERO")
            return 2
        flip = buscar_script("flip_rx.py", [base, carpeta_propia()])
        res = buscar_numero(a.buscar, archivos_para_buscar([base], []), flip)
        for r in res:
            print("%-40s %-18s %s" % (r["archivo"][:40], r["donde"], r["detalle"]))
        print("%d coincidencia(s)." % len(res))
        return 0
    try:                                                 # liviano: prioridad baja para no estorbar el resto del PC
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
    except Exception:
        pass
    try:
        gui(carpeta, animar=not a.sin_animacion, portable=True if a.portable else None)   # cambio v3.1
    except ImportError:
        print("Falta la libreria de la interfaz. Instalela una vez con:")
        print("    pip install PySide6-Essentials")
        return 1
    return 0


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("el Centro de herramientas")
    sys.exit(main())
