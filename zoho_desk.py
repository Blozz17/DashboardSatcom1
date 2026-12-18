# -*- coding: utf-8 -*-
"""Zoho Desk (solo lectura): trae el asunto y el primer mensaje de un ticket para que el Recomendador sugiera herramientas.

- Solo GET a Zoho Desk. No escribe archivos. El texto sale limpio (sin contrasenas, claves, usuarios de acceso remoto ni tokens).
- v1.1 (16/12/2026): se configura UNA vez con Client ID + Client Secret + codigo del Self Client (+ orgId). El codigo se cambia por un
  refresh_token que no vence; el access_token (dura 1 hora) se renueva solo. Todo se guarda cifrado con DPAPI
  (`satcom_core.guardar_secreto`), nunca en archivos, bitacora ni mensajes. El unico POST va al servidor de cuentas de Zoho
  (accounts.zoho.*) para el token; a Desk siempre es GET.
- Un token pegado a mano (v1.0, `zoho_desk_token`) sigue funcionando mientras no se configure el refresh_token.
- Los errores muestran el codigo HTTP y una pista corta, sin secretos.
- Solo Escritorio (como el Recomendador).
"""
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import recomendador as R

VERSION = "1.1"
SECRETO_TOKEN = "zoho_desk_token"             # v1.0: access_token pegado a mano (vence a la hora)
SECRETO_ORG = "zoho_desk_org"
SECRETO_DOMINIO = "zoho_desk_dominio"         # opcional: desk.zoho.com (defecto), desk.zoho.eu, desk.zoho.com.au...
SECRETO_CLIENT_ID = "zoho_desk_client_id"
SECRETO_CLIENT_SECRET = "zoho_desk_client_secret"
SECRETO_REFRESH = "zoho_desk_refresh"
DOMINIO = "desk.zoho.com"
MAX_MENSAJE = 6000

_CACHE = {"valor": "", "vence": 0.0}          # access_token en memoria (nunca a disco)

PISTAS = {
    400: "solicitud no valida; revisa el Client ID, el Secret y el codigo",
    401: "token invalido o vencido",
    403: "falta un permiso (scope) o el usuario no tiene acceso",
    404: "no existe",
    429: "demasiadas consultas; espera un minuto",
}


class ErrorZoho(Exception):
    """Mensaje corto y sin secretos. `codigo` = codigo HTTP si lo hubo."""

    def __init__(self, mensaje, codigo=None):
        Exception.__init__(self, mensaje)
        self.codigo = codigo


def _mensaje_http(codigo, donde="Zoho Desk"):
    return "%s respondio HTTP %d: %s" % (donde, codigo, PISTAS.get(codigo, "revisa la configuracion de Zoho"))


def limpiar_texto(texto):
    """Sin HTML y con [oculto] en lugar de contrasenas, claves, usuarios de acceso remoto y tokens."""
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", str(texto or ""))
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t).strip()
    return R.ocultar_secretos(t)


def numero_de_ticket(texto):
    """Si el texto es solo un numero de ticket (4 a 6 digitos, con # opcional), ese numero; si no, None."""
    m = re.fullmatch(r"#?(\d{4,6})", str(texto or "").strip())
    return int(m.group(1)) if m else None


def _secreto(nombre):
    """Lee un secreto; fuera de Windows (sin DPAPI) devuelve ''."""
    import satcom_core as C
    try:
        return C.leer_secreto(nombre) or ""
    except NotImplementedError:
        return ""


def _dominio_valido(dominio):
    return bool(re.fullmatch(r"[A-Za-z0-9.\-]+", dominio or "")) and "zoho" in dominio


def dominio_cuentas(dominio):
    """desk.zoho.com -> accounts.zoho.com (igual para .eu, .in, .com.au...)."""
    return re.sub(r"^desk\.", "accounts.", dominio or DOMINIO)


def configurado():
    """True si hay refresh_token o un token pegado a mano. Puede lanzar NotImplementedError (fuera de Windows)."""
    import satcom_core as C
    return bool(C.leer_secreto(SECRETO_REFRESH) or C.leer_secreto(SECRETO_TOKEN))


def _refrescable():
    return bool(_secreto(SECRETO_CLIENT_ID) and _secreto(SECRETO_CLIENT_SECRET) and _secreto(SECRETO_REFRESH))


def _pedir(url, token, org_id, abrir):
    req = urllib.request.Request(url, method="GET", headers={
        "Authorization": "Zoho-oauthtoken " + token, "orgId": str(org_id), "Accept": "application/json"})
    try:
        with abrir(req, timeout=20) as r:
            crudo = r.read().decode("utf-8", "replace")
        return json.loads(crudo) if crudo.strip() else {}
    except ErrorZoho:
        raise
    except urllib.error.HTTPError as ex:
        raise ErrorZoho(_mensaje_http(ex.code), ex.code)
    except ValueError:
        raise ErrorZoho("Zoho devolvio algo que no se entiende")
    except Exception as ex:
        raise ErrorZoho("No se pudo consultar Zoho Desk (%s)" % type(ex).__name__)


def _pedir_token(params, dominio, abrir):
    """POST al servidor de cuentas de Zoho (unico POST del modulo). Devuelve el JSON; nunca incluye secretos en los errores."""
    cuentas = dominio_cuentas(dominio)
    if not _dominio_valido(cuentas):
        raise ErrorZoho("Dominio de Zoho no valido")
    req = urllib.request.Request("https://%s/oauth/v2/token" % cuentas, data=urllib.parse.urlencode(params).encode(),
                                 method="POST", headers={"Accept": "application/json"})
    try:
        with abrir(req, timeout=20) as r:
            d = json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as ex:
        raise ErrorZoho(_mensaje_http(ex.code, "Zoho Cuentas"), ex.code)
    except ValueError:
        raise ErrorZoho("Zoho Cuentas devolvio algo que no se entiende")
    except Exception as ex:
        raise ErrorZoho("No se pudo consultar Zoho Cuentas (%s)" % type(ex).__name__)
    if not isinstance(d, dict):
        raise ErrorZoho("Zoho Cuentas devolvio algo que no se entiende")
    if d.get("error"):
        motivo = re.sub(r"[^A-Za-z0-9_ ]", "", str(d["error"]))[:40]
        raise ErrorZoho("Zoho rechazo la autorizacion (%s). Si es invalid_code, genera un codigo nuevo en el Self Client" % motivo)
    return d


def _guardar_cache(d):
    try:
        dura = int(d.get("expires_in") or d.get("expires_in_sec") or 3600)
    except (TypeError, ValueError):
        dura = 3600
    _CACHE["valor"] = str(d.get("access_token") or "")
    _CACHE["vence"] = time.time() + max(60, dura - 120)


def configurar(client_id, client_secret, codigo, org_id, dominio=None, abrir=urllib.request.urlopen):
    """Cambia el codigo del Self Client por un refresh_token y guarda todo cifrado (DPAPI). No guarda nada si algo falla."""
    import satcom_core as C
    client_id, client_secret, codigo, org_id = (str(x or "").strip() for x in (client_id, client_secret, codigo, org_id))
    dominio = (dominio or "").strip() or DOMINIO
    if not (client_id and client_secret and codigo and org_id):
        raise ErrorZoho("Faltan datos: Client ID, Client Secret, codigo y orgId")
    if not re.fullmatch(r"\d{1,30}", org_id):
        raise ErrorZoho("El orgId son solo numeros")
    if not _dominio_valido(dominio):
        raise ErrorZoho("Dominio de Zoho no valido")
    d = _pedir_token({"grant_type": "authorization_code", "client_id": client_id, "client_secret": client_secret,
                      "code": codigo}, dominio, abrir)
    refresh = str(d.get("refresh_token") or "")
    if not refresh:
        raise ErrorZoho("Zoho no devolvio refresh_token: el codigo ya se uso o vencio; genera otro")
    try:
        C.guardar_secreto(SECRETO_CLIENT_ID, client_id)
        C.guardar_secreto(SECRETO_CLIENT_SECRET, client_secret)
        C.guardar_secreto(SECRETO_REFRESH, refresh)
        C.guardar_secreto(SECRETO_ORG, org_id)
        C.guardar_secreto(SECRETO_DOMINIO, "" if dominio == DOMINIO else dominio)
        C.guardar_secreto(SECRETO_TOKEN, "")                       # el token pegado a mano ya no hace falta
    except NotImplementedError:
        raise ErrorZoho("Zoho Desk solo se usa en Windows")
    _guardar_cache(d)


def olvidar():
    """Borra todo lo de Zoho (para volver a configurar)."""
    import satcom_core as C
    for n in (SECRETO_CLIENT_ID, SECRETO_CLIENT_SECRET, SECRETO_REFRESH, SECRETO_ORG, SECRETO_DOMINIO, SECRETO_TOKEN):
        C.guardar_secreto(n, "")
    _CACHE.update(valor="", vence=0.0)


def _access_token(dominio, abrir, forzar=False):
    """access_token vigente: el de memoria, uno nuevo con el refresh_token, o el pegado a mano (v1.0)."""
    if not _refrescable():
        return _secreto(SECRETO_TOKEN)
    if not forzar and _CACHE["valor"] and time.time() < _CACHE["vence"]:
        return _CACHE["valor"]
    d = _pedir_token({"grant_type": "refresh_token", "client_id": _secreto(SECRETO_CLIENT_ID),
                      "client_secret": _secreto(SECRETO_CLIENT_SECRET), "refresh_token": _secreto(SECRETO_REFRESH)},
                     dominio, abrir)
    if not d.get("access_token"):
        raise ErrorZoho("Zoho no devolvio un token de acceso; vuelve a configurar Zoho")
    _guardar_cache(d)
    return _CACHE["valor"]


def _leer(n, token, org_id, dominio, abrir):
    base = "https://%s/api/v1" % dominio
    d = _pedir("%s/tickets/search?%s" % (base, urllib.parse.urlencode({"ticketNumber": n})), token, org_id, abrir)
    datos = d.get("data") or []
    if not datos:
        raise ErrorZoho("No encontre el ticket %d" % n)
    tid = str(datos[0].get("id") or "")
    if not re.fullmatch(r"\d{1,30}", tid):
        raise ErrorZoho("Respuesta de Zoho inesperada")
    asunto = str(datos[0].get("subject") or "")
    hilos = (_pedir("%s/tickets/%s/threads" % (base, tid), token, org_id, abrir).get("data") or [])
    mensaje = ""
    if hilos:
        primero = sorted(hilos, key=lambda h: str(h.get("createdTime") or ""))[0]
        hid = str(primero.get("id") or "")
        if re.fullmatch(r"\d{1,30}", hid):
            det = _pedir("%s/tickets/%s/threads/%s" % (base, tid, hid), token, org_id, abrir)
            mensaje = str(det.get("content") or det.get("summary") or "")
    return {"asunto": limpiar_texto(asunto)[:300], "primer_mensaje": limpiar_texto(mensaje)[:MAX_MENSAJE]}


def leer_ticket(numero, abrir=urllib.request.urlopen, token=None, org_id=None, dominio=None):
    """{'asunto', 'primer_mensaje'} del ticket por su numero. Solo GET a Desk. Lanza ErrorZoho con mensaje corto."""
    try:
        n = int(numero)
        if n <= 0 or isinstance(numero, bool):
            raise ValueError
    except (TypeError, ValueError):
        raise ErrorZoho("Numero de ticket no valido")
    org_id = _secreto(SECRETO_ORG) if org_id is None else org_id
    dominio = (_secreto(SECRETO_DOMINIO) if dominio is None else dominio) or DOMINIO
    if not _dominio_valido(dominio):
        raise ErrorZoho("Dominio de Zoho no valido")
    propio = token is not None                                     # token dado por quien llama: no se renueva
    if not propio:
        token = _access_token(dominio, abrir)
    if not token or not org_id:
        if sys.platform != "win32" and not propio:
            raise ErrorZoho("Zoho Desk solo se usa en Windows")
        raise ErrorZoho("Falta configurar Zoho Desk (Client ID, Secret, codigo y orgId; se escriben una sola vez en el dashboard)")
    try:
        return _leer(n, token, org_id, dominio, abrir)
    except ErrorZoho as ex:
        if ex.codigo == 401 and not propio and _refrescable():     # token vencido: se renueva una vez
            return _leer(n, _access_token(dominio, abrir, forzar=True), org_id, dominio, abrir)
        raise


def recomendar_ticket(numero, tipo_cliente="", edicion="escritorio", **kw):
    """Trae el ticket y lo pasa al Recomendador (asunto + primer mensaje, ya limpios)."""
    t = leer_ticket(numero, **kw)
    return R.recomendar(t["asunto"] + "\n" + t["primer_mensaje"], tipo_cliente, edicion)
