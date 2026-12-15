#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
satcom_app.py - Punto de entrada del .exe del Centro de herramientas SatcomLa.

El .exe lleva adentro Python, PySide6, pyodbc y todos los modulos. La primera vez (y cada vez que el .exe traiga
una version nueva) deja los scripts en la carpeta "Herramientas SatcomLa" junto al .exe; ahi quedan tambien los
ajustes y logs de cada modulo, igual que en la carpeta de siempre.

    SatcomHerramientas.exe                         abre el Centro de herramientas (pide la clave)
    SatcomHerramientas.exe --ejecutar x.py [...]   lo usa el Centro para abrir cada modulo en su propio proceso

Seguridad: '--ejecutar' NO es un ejecutor libre de scripts. Solo corre los modulos propios que estan en la carpeta
de trabajo (cada uno pide la clave al abrir) o, si el Centro ya se abrio con la clave, los modulos extra que el
usuario agrego al Centro. Cualquier otra cosa se rechaza.
"""
import os
import runpy
import shutil
import sys

VERSION = "1.6.4"                            # cambio 07/12/2026 1.6.4: envio_trama.py (Buscar en EnvioTrama). 04/12/2026 1.6.3: pulso_centro.py (Centro de control que decide). 1.6.2: estado_documento.py (estado en el buscador). 1.6.1: satcom_core.py (núcleo común). Antes 1.6, 01/12/2026: Cheques de Micros (v3.8). Antes 1.5: Reemisión Costa Rica (v3.7). Antes 1.4: Reenvío Simphony
CARPETA = "Herramientas SatcomLa"
DATOS = ("catalogo_bolivia.json", "reglas_pais.json")   # cambio: se copian solo si no existen (el usuario los puede cambiar)
_PROPIOS_TODOS = {"satcom_dashboard.py", "reproceso_comprobantes.py", "flip_rx.py", "doctor_tramas.py", "in_a_dto.py",
           "reprocesador_tramas.py", "rescate_ftp.py", "diagnostico_mysatcom.py",
           "mapa_buckets.py", "conciliador.py", "satcom_sesion.py", "cargar_logs_bd.py",
           "reproceso_web.py", "revisor_simphony.py", "reenvio_simphony.py", "reprocesador_simphony.py",
           "reemision_cr.py", "micros_carga.py", "pendientes.py", "cierre.py", "informe_dia.py", "seguimiento.py", "brujula.py", "avisos_ui.py", "desofuscar.py", "resumen_hoy.py",
           "diagnostico_sp.py", "visor_json.py", "satcom_core.py", "estado_documento.py", "pulso_centro.py",
           "envio_trama.py"}  # nuevo 07/12: Buscar en EnvioTrama  # nuevo 03/12: núcleo común. n33: Diagnóstico de SP y visor JSON  # nuevo: Pendientes (dashboard 3.9)                                          # nuevo v1.5: Reemisión Costa Rica                           # cambio: modulos nuevos v3.1, v3.2 y v3.3

try:                                         # nuevo 15/12/2026: ediciones Escritorio / Servidor (manifiesto ediciones.json)
    import ediciones as _EDI
except ImportError:
    _EDI = None


def propios(edicion=None):
    """Modulos que '--ejecutar' deja correr en esa edicion. Sin edicion indicada ni fijada (carpeta de desarrollo)
    o sin manifiesto: la lista completa de siempre."""
    if _EDI is not None:
        ed = edicion or _EDI.edicion_explicita()
        p = set(_EDI.propios_de(ed)) if ed else set()
        if p:
            return p
    return set(_PROPIOS_TODOS)


def _conocidos():
    c = set(_PROPIOS_TODOS)
    if _EDI is not None:
        m = _EDI.cargar_manifiesto()
        for e in (m.get("herramientas") or {}).values():
            c.update(a for a in e.get("archivos", []) if a.endswith(".py"))
        c.update(a for a in m.get("comunes", []) if a.endswith(".py"))
        for v in (m.get("apoyo") or {}).values():
            c.update(v)
    return c


PROPIOS = propios()                          # alias: la edicion fijada (o todos, en desarrollo)


def _origen():
    return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "app")


def _destino():
    base = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    return os.path.join(base, CARPETA)


def _igual(a, b):
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, "rb") as x, open(b, "rb") as y:
            return x.read() == y.read()
    except OSError:
        return False


def desplegar():
    """Copia los modulos del .exe a la carpeta de trabajo (solo lo que cambio). Devuelve la carpeta."""
    org, dst = _origen(), _destino()
    os.makedirs(dst, exist_ok=True)
    for raiz, _, archivos in os.walk(org):
        rel = os.path.relpath(raiz, org)
        destino = os.path.join(dst, rel) if rel != "." else dst
        os.makedirs(destino, exist_ok=True)
        for n in archivos:
            a, b = os.path.join(raiz, n), os.path.join(destino, n)
            if n in DATOS and os.path.exists(b) and not _mas_nuevo(a, b):
                continue
            if n in DATOS and os.path.exists(b):         # nuevo v1.3: el del .exe trae una version mayor (reglas_pais
                shutil.copy2(b, b + ".anterior")         # v2 = catalogo de rechazos): se guarda el del usuario y se actualiza
            if not _igual(a, b):
                shutil.copy2(a, b)
    return dst


def _version_json(ruta):                                  # nuevo v1.3
    try:
        import json
        with open(ruta, encoding="utf-8-sig") as f:
            return float(json.load(f).get("version") or 0)
    except (OSError, ValueError, AttributeError, TypeError):
        return 0.0


def _mas_nuevo(a, b):
    """nuevo v1.3: True si el JSON de datos del .exe (a) tiene "version" mayor que el de la carpeta de trabajo (b)."""
    return a.lower().endswith(".json") and _version_json(a) > _version_json(b)


def _avisar(texto):
    """Mensaje visible aunque el .exe no tenga consola."""
    sys.stderr.write(texto + "\n")
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, texto, "Herramientas SatcomLa", 0x10)
        except Exception:
            pass


def permitido(script):
    """True si '--ejecutar' puede correr este archivo (ver 'Seguridad' arriba)."""
    ruta = os.path.realpath(script)
    if not (ruta.lower().endswith(".py") and os.path.isfile(ruta)):
        return False
    carpeta = os.path.normcase(os.path.realpath(_destino()))
    base = os.path.basename(ruta).lower()
    if os.path.normcase(os.path.dirname(ruta)) == carpeta:
        if base in propios():
            return True                          # modulo propio de esta edicion: pide la clave por su cuenta
        if base in _conocidos():
            return False                         # es nuestro pero de la otra edicion: no se abre ni con clave
    try:                                         # modulo extra: solo si el Centro ya se abrio con la clave
        sys.path.insert(0, _destino())
        import satcom_theme
        return bool(satcom_theme.acceso_concedido())
    except Exception:
        return False
    finally:
        if sys.path and sys.path[0] == _destino():
            sys.path.pop(0)


def correr(script, args):
    """Ejecuta un modulo .py como si fuera 'python script args' (las librerias vienen dentro del .exe)."""
    carpeta = os.path.dirname(os.path.abspath(script))
    sys.path.insert(0, carpeta)
    os.chdir(carpeta)
    sys.argv = [script] + list(args)
    runpy.run_path(script, run_name="__main__")


def main():
    a = sys.argv[1:]
    if len(a) >= 2 and a[0] == "--ejecutar":
        if not permitido(a[1]):
            _avisar("No se puede abrir '%s' por fuera del Centro de herramientas." % os.path.basename(a[1]))
            sys.exit(2)
        correr(a[1], a[2:])
        return
    dst = desplegar()
    correr(os.path.join(dst, "satcom_dashboard.py"), [dst] + a)


if __name__ == "__main__":
    main()
