# -*- coding: utf-8 -*-
"""Zoho Desk (solo lectura): trae el asunto y el primer mensaje de un ticket para que el Recomendador sugiera herramientas.

- Solo GET. No escribe archivos. El texto sale limpio (sin contrasenas, claves, usuarios de acceso remoto ni tokens).
- El token (Self Client con Desk.tickets.READ, Desk.basic.READ, Desk.search.READ) lo escribe Julian en el dashboard;
  se guarda cifrado con DPAPI (`satcom_core.guardar_secreto`). Nunca va en archivos, bitacora ni mensajes.
- Solo Escritorio (como el Recomendador).
"""
import html
import json
import re
import urllib.parse
import urllib.request

import recomendador as R

VERSION = "1.0"
SECRETO_TOKEN = "zoho_desk_token"
SECRETO_ORG = "zoho_desk_org"
SECRETO_DOMINIO = "zoho_desk_dominio"         # opcional: desk.zoho.com (defecto), desk.zoho.eu, desk.zoho.com.au...
DOMINIO = "desk.zoho.com"
MAX_MENSAJE = 6000


class ErrorZoho(Exception):
    """Mensaje corto y sin secretos."""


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


def _pedir(url, token, org_id, abrir):
    req = urllib.request.Request(url, method="GET", headers={
        "Authorization": "Zoho-oauthtoken " + token, "orgId": str(org_id), "Accept": "application/json"})
    try:
        with abrir(req, timeout=20) as r:
            crudo = r.read().decode("utf-8", "replace")
        return json.loads(crudo) if crudo.strip() else {}
    except ErrorZoho:
        raise
    except ValueError:
        raise ErrorZoho("Zoho devolvio algo que no se entiende")
    except Exception as ex:
        raise ErrorZoho("No se pudo consultar Zoho Desk (%s)" % type(ex).__name__)


def leer_ticket(numero, abrir=urllib.request.urlopen, token=None, org_id=None, dominio=None):
    """{'asunto', 'primer_mensaje'} del ticket por su numero. Solo GET. Lanza ErrorZoho con mensaje corto."""
    try:
        n = int(numero)
        if n <= 0 or isinstance(numero, bool):
            raise ValueError
    except (TypeError, ValueError):
        raise ErrorZoho("Numero de ticket no valido")
    if token is None or org_id is None or dominio is None:
        import satcom_core as C
        try:
            token = C.leer_secreto(SECRETO_TOKEN) if token is None else token
            org_id = C.leer_secreto(SECRETO_ORG) if org_id is None else org_id
            dominio = (C.leer_secreto(SECRETO_DOMINIO) if dominio is None else dominio) or DOMINIO
        except NotImplementedError:
            raise ErrorZoho("Zoho Desk solo se usa en Windows")
    dominio = dominio or DOMINIO
    if not token or not org_id:
        raise ErrorZoho("Falta el token de Zoho Desk (se escribe una sola vez en el dashboard)")
    if not re.fullmatch(r"[A-Za-z0-9.\-]+", dominio) or "zoho" not in dominio:
        raise ErrorZoho("Dominio de Zoho no valido")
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


def recomendar_ticket(numero, tipo_cliente="", edicion="escritorio", **kw):
    """Trae el ticket y lo pasa al Recomendador (asunto + primer mensaje, ya limpios)."""
    t = leer_ticket(numero, **kw)
    return R.recomendar(t["asunto"] + "\n" + t["primer_mensaje"], tipo_cliente, edicion)
