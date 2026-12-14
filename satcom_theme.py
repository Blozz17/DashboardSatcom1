#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
satcom_theme.py - Tema compartido "El Diablo" de las herramientas de SatcomLa.

Negro carbono mate, azul Quartararo para lo tecnico, rojo Diablo SOLO para el boton
principal y verde volt para lo que quedo listo. Geometria: tarjetas 16 px, inputs y
badges 6 px, botones secundarios en pastilla, bordes hairline de 1 px.

Basado en la estructura del DESIGN.md de AuthKit (monocromo con un solo acento,
bordes finos, jerarquia de texto en 4 niveles, etiquetas en mayusculas mono),
con el violeta cambiado por el azul cobalto (y el rojo para errores) y la densidad ajustada
a herramientas de trabajo.

Lo usan satcom_dashboard.py, reproceso_comprobantes.py y flip_rx.py. Si este archivo
no esta junto a ellos, cada uno sigue con su tema propio de siempre.

    import satcom_theme as ST
    ST.preparar(app)                 # carga las fuentes de la carpeta fuentes/
    app.setStyleSheet(ST.hoja(QSS_PROPIO, ST.TEMA))
    ST.pulir(ventana)                # etiquetas en mayusculas y brillo del boton principal

Fuentes (opcionales, licencia OFL): carpeta fuentes/ junto a este archivo con
Inter, Space Grotesk y JetBrains Mono. Sin ellas se usan Segoe UI, Bahnschrift y Cascadia Mono.
"""
import os

VERSION = "2.5"  # cambio v2.5 (11/12): desplegables y pestañas sin fondo blanco. Antes v2.4 (04/12): filas de 5+ botones bajan de linea (FilaFlexible, sin textos cortados). Antes 2.3.1: el trazo de las secciones no revienta con los temas del
# dashboard que no traen line_fuerte (Negro y dorado, Negro y plata, Crema y dorado) (prueba completa 27/11/2026)
# cambio v2.3: ajustes() para el modo portable (satcom_sesion)

# --------------------------------------------------------------------------
# Tokens. Mismas llaves que ya usan los tres scripts, mas algunas nuevas.
# Todo opaco: QColor lee #AARRGGBB (no #RRGGBBAA) y los pinceles necesitan color solido.
# --------------------------------------------------------------------------
OSCURO = dict(
    canvas="#07080B",        # negro carbono mate (el cuero de los guantes)
    surface="#0E1016",       # paneles y tablas: vidrio oscuro
    surface2="#13161E",      # inputs, menus, superficie elevada (steel plate)
    line="#1D2128",          # hairline de 1 px (escarcha al 12 % sobre el negro)
    line_fuerte="#323A44",   # hairline al pasar el mouse
    ink_alto="#E8F1FC",      # titulares (ice highlight)
    ink="#D3E2F7",           # texto principal (frost glow)
    muted="#9BA8BE",         # texto secundario (steel mist)
    ayuda="#76839A",         # texto de ayuda y firma (carbon ash, aclarado para pasar 4.5:1)
    eyebrow="#9BA8BE",       # etiquetas de seccion en mayusculas mono
    accent="#1373E7",        # azul Quartararo: foco, seleccion, enlaces, lo tecnico
    accent_hover="#4A97F2",
    accent_soft="#08172A",
    on_accent="#FFFFFF",
    cta="#E52521",           # rojo Diablo: SOLO el boton principal
    cta_hover="#D21F1B",     # mas oscuro al pasar (el mas claro no pasa contraste con texto blanco)
    cta_pressed="#B51915",
    on_cta="#FFFFFF",
    titulo_arriba="#F4F8FF", titulo_abajo="#85BCFA",    # degradado de los titulares
    titulo_destello="#FFFFFF",
    dato="#7AB8FF",          # numeros en JSON/XML
    ok="#B8E600", ok_soft="#1A200A",          # verde volt: listo / exito (telemetria)
    warn="#F5B53D", warn_soft="#2A1D07",
    bad="#F2555A", bad_soft="#2A0E10",        # errores: rojo mas rosado que el del boton
)

CLARO = dict(
    canvas="#F2F5FA", surface="#FFFFFF", surface2="#F6F8FC", line="#D7DEEA", line_fuerte="#B7C3D6",
    ink_alto="#0A0F1A", ink="#141B28", muted="#4B5568", ayuda="#5A6478", eyebrow="#4B5568",
    accent="#0B5FC0", accent_hover="#094C9A", accent_soft="#DDE8F8", on_accent="#FFFFFF",
    cta="#C8201C", cta_hover="#A91B17", cta_pressed="#8E1512", on_cta="#FFFFFF",
    titulo_arriba="#0A1222", titulo_abajo="#0B5FC0", titulo_destello="#4A97F2", dato="#0B4A94",
    ok="#3F6200", ok_soft="#EAF5C8", warn="#8A5A00", warn_soft="#FBEBC8", bad="#B42A24", bad_soft="#FADBD9",
)

NOMBRE = "El Diablo"         # como aparece en el menú de temas del dashboard

TEMA = OSCURO

F_DISPLAY = ["Space Grotesk", "Bahnschrift", "Inter Display", "Segoe UI"]
F_TEXTO = ["Inter", "Segoe UI Variable Text", "Segoe UI", "Helvetica Neue", "Arial"]
F_MONO = ["JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Menlo"]

# --------------------------------------------------------------------------
# Hoja de estilos comun. Va DESPUES de la hoja propia de cada script, asi que
# manda en los selectores que comparten (botones, inputs, tablas, menus...).
# Radios: Qt quita la esquina si el radio pasa de la mitad del alto del boton,
# por eso cada boton tiene alto minimo y un radio un poco menor que esa mitad.
# --------------------------------------------------------------------------
QSS_TEMA = """
QWidget { color: @ink; font-family: @f_texto; font-size: 13px; }
QMainWindow, #raiz, QDialog { background: @canvas; }
#panel, #panelInterior { background: @surface; }
#raya { background: @line; }

#titulo { font-family: @f_display; font-size: 26px; font-weight: 500; color: @ink_alto; letter-spacing: -0.3px; }
#seccion { font-family: @f_mono; font-size: 11px; font-weight: 500; color: @eyebrow; letter-spacing: 1.6px; }
#vacioTitulo { font-family: @f_display; font-size: 22px; font-weight: 500; color: @ink_alto; }
#suave { color: @muted; }
#firma { color: @ayuda; font-size: 11px; }
#dato, #archivo, #ruta { font-family: @f_mono; font-size: 12px; color: @muted; }
#hora { font-family: @f_display; font-size: 34px; font-weight: 400; color: @ink_alto; }

QLineEdit { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 7px 10px;
            selection-background-color: @accent; selection-color: @on_accent; }
QLineEdit:hover { border-color: @line_fuerte; }
QLineEdit:focus { border-color: @accent; }
QLineEdit#buscar { font-family: @f_mono; font-size: 14px; padding: 8px 12px; }

QPushButton { border-radius: 8px; padding: 8px 14px; font-weight: 600; }
QPushButton#primario { background: @cta; color: @on_cta; border: 1px solid @cta_hover;
                       min-height: 22px; padding: 9px 22px; border-radius: 6px; font-size: 14px; }
QPushButton#primario:hover { background: @cta_hover; }
QPushButton#primario:pressed { background: @cta_pressed; }
QPushButton#primario:focus { border: 1px solid @ink_alto; }
QPushButton#primario:disabled { background: @surface2; border-color: @line; color: @ayuda; }
QPushButton#secundario { background: @surface2; color: @ink_alto; border: 1px solid @line_fuerte;
                         min-height: 18px; padding: 7px 18px; border-radius: 16px; font-weight: 500; }
QPushButton#secundario:hover, QPushButton#secundario:focus { border-color: @accent; color: @accent_hover; }
QPushButton#secundario:pressed { background: @accent_soft; }
QPushButton#secundario:disabled { color: @ayuda; border-color: @line; }
QPushButton#plano { background: transparent; border: 1px solid transparent; color: @accent_hover;
                    padding: 4px 8px; border-radius: 6px; font-weight: 600; }
QPushButton#plano:hover { background: @accent_soft; }
QPushButton#plano:focus { border-color: @accent; }
QPushButton#plano:disabled { color: @ayuda; }
QPushButton#opcion { background: transparent; border: 1px solid @line; color: @muted; min-height: 16px;
                     padding: 7px 14px; border-radius: 14px; font-weight: 500; }
QPushButton#opcion:hover, QPushButton#opcion:focus { border-color: @line_fuerte; color: @ink; }
QPushButton#opcion:checked { background: @accent_soft; border-color: @accent; color: @accent_hover; font-weight: 600; }
QPushButton#vista { background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
                    color: @muted; padding: 6px 2px; margin-right: 16px; font-weight: 500; }
QPushButton#vista:hover, QPushButton#vista:focus { color: @ink; }
QPushButton#vista:checked { color: @accent_hover; border-bottom: 2px solid @accent; font-weight: 600; }

QTableWidget { background: @surface; border: 1px solid @line; border-radius: 12px;
               gridline-color: transparent; outline: none; }
QTableWidget::item { padding: 0 10px; border-bottom: 1px solid @line; }
QTableWidget::item:selected { background: @accent_soft; color: @ink_alto; }
QHeaderView { background: transparent; }
QHeaderView::section { background: @surface2; color: @eyebrow; border: none; border-bottom: 1px solid @line;
                       padding: 9px 10px; font-family: @f_mono; font-size: 11px; font-weight: 600; letter-spacing: 0.6px; }
QTableCornerButton::section { background: @surface; border: none; }
QTableWidget QLineEdit { padding: 0 8px; border-radius: 0; border: 1px solid @accent; font-family: @f_mono; font-size: 12px; }

QTextBrowser, QPlainTextEdit { background: @surface; border: 1px solid @line; border-radius: 12px; padding: 6px;
                               selection-background-color: @accent; selection-color: @on_accent; }
QPlainTextEdit { font-family: @f_mono; font-size: 12px; color: @muted; }

QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 4px 0; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 0 4px; }
QScrollBar::handle { background: @line_fuerte; border-radius: 4px; min-height: 28px; min-width: 28px; }
QScrollBar::handle:hover { background: @accent; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { height: 0; width: 0; background: transparent; }
QAbstractScrollArea::corner { background: transparent; }
QSplitter::handle { background: transparent; }

QToolTip { background: @surface2; color: @ink; border: 1px solid @line_fuerte; border-radius: 6px; padding: 6px 9px; }
QMenu { background: @surface2; border: 1px solid @line; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 22px 7px 12px; border-radius: 6px; }
QMenu::item:selected { background: @accent_soft; color: @accent_hover; }
QMenu::separator { height: 1px; background: @line; margin: 5px 8px; }
QMessageBox { background: @surface; }
QMessageBox QLabel { font-size: 13px; }

/* cambio 2.5 (11/12): sin fondos blancos en desplegables y pestañas */
QComboBox QAbstractItemView, QComboBox QListView { background: @surface2; color: @ink; border: 1px solid @line_fuerte;
                       outline: none; selection-background-color: @accent_soft; selection-color: @accent_hover; }
QComboBox QAbstractItemView::item { min-height: 24px; padding: 4px 10px; color: @ink; background: transparent; }
QComboBox QAbstractItemView::item:selected, QComboBox QAbstractItemView::item:hover { background: @accent_soft; color: @accent_hover; }
QListView, QListWidget, QTreeView, QTreeWidget { background: @surface; color: @ink; border: 1px solid @line; }
QTabWidget::pane { background: @surface; border: 1px solid @line; border-radius: 10px; top: -1px; }
QTabBar { background: transparent; }
QTabBar::tab { background: transparent; color: @muted; padding: 7px 14px; border: 1px solid transparent; }
QTabBar::tab:selected { color: @accent_hover; border-bottom: 2px solid @accent; font-weight: 600; }
QTabBar::tab:hover { color: @ink; }
QGroupBox { background: transparent; }
"""


def hoja(qss_propio="", tema=None):
    """Hoja propia del script + la del tema, con los @tokens reemplazados."""
    tema = tema or TEMA
    valores = dict(tema, f_display=", ".join('"%s"' % f for f in F_DISPLAY),
                   f_texto=", ".join('"%s"' % f for f in F_TEXTO), f_mono=", ".join('"%s"' % f for f in F_MONO))
    texto = (qss_propio or "") + "\n" + QSS_TEMA
    for clave in sorted(valores, key=len, reverse=True):         # accent_soft antes que accent
        texto = texto.replace("@" + clave, valores[clave])
    return texto


def carpeta_fuentes():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "fuentes")


def preparar(app):
    """Carga las fuentes de fuentes/ (si existen) y la preferencia de animación. Devuelve las familias cargadas."""
    from PySide6.QtGui import QFontDatabase, QIcon
    cargar_preferencia()
    ico = os.path.join(os.path.dirname(os.path.abspath(__file__)), "satcom.ico")
    if os.path.isfile(ico) and not app.windowIcon().availableSizes():
        app.setWindowIcon(QIcon(ico))                # el mismo icono en todas las ventanas (como .py o .exe)
    familias = set()
    carpeta = carpeta_fuentes()
    if os.path.isdir(carpeta):
        for nombre in sorted(os.listdir(carpeta)):
            if nombre.lower().endswith((".ttf", ".otf")):
                i = QFontDatabase.addApplicationFont(os.path.join(carpeta, nombre))
                if i >= 0:
                    familias.update(QFontDatabase.applicationFontFamilies(i))
    return sorted(familias)


def pulir(ventana, brillo=True, tema=None, mayus=True):
    """Retoques que QSS no hace: etiquetas de seccion en mayusculas y halo en el boton
    principal y el titulo. Se puede volver a llamar al cambiar de tema: actualiza el color
    del halo, y con brillo=False o mayus=False quita lo que habia puesto."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtGui import QColor, QFont
    from PySide6.QtWidgets import QGraphicsDropShadowEffect, QLabel, QPushButton
    tema = tema or TEMA

    for et in ventana.findChildren(QLabel, "seccion"):
        f = et.font()
        f.setCapitalization(QFont.Capitalization.AllUppercase if mayus else QFont.Capitalization.MixedCase)
        et.setFont(f)

    class _Encendido(QObject):
        """Apaga el halo cuando el boton esta deshabilitado."""
        def eventFilter(self, obj, e):
            if e.type() == QEvent.Type.EnabledChange and obj.graphicsEffect():
                obj.graphicsEffect().setEnabled(obj.isEnabled())
            return False

    vigia = getattr(ventana, "_satcom_vigia", None)
    if vigia is None:
        vigia = _Encendido(ventana)
        ventana._satcom_vigia = vigia                # que no lo recoja el recolector

    def halo(w, alfa, radio):
        ef = w.graphicsEffect()
        if not brillo:
            if getattr(w, "_satcom_halo", False):
                w.setGraphicsEffect(None)
                w._satcom_halo = False
            return None
        if ef is not None and not getattr(w, "_satcom_halo", False):
            return None                              # el script ya le puso otro efecto: no se toca
        if ef is None:
            ef = QGraphicsDropShadowEffect(w)
            ef.setOffset(0, 0)
            ef.setBlurRadius(radio)
            w.setGraphicsEffect(ef)
            w._satcom_halo = True
        c = QColor(tema.get("cta", tema["accent"]) if w.objectName() == "primario" else tema["accent"])
        c.setAlpha(alfa)
        ef.setColor(c)
        return ef

    for b in ventana.findChildren(QPushButton, "primario"):
        ef = halo(b, 80, 22)
        if ef is not None:
            ef.setEnabled(b.isEnabled())
            b.removeEventFilter(vigia)
            b.installEventFilter(vigia)
    for et in ventana.findChildren(QLabel, "titulo"):
        halo(et, 55, 28)
    _vivo(ventana, tema, brillo)                         # v2.0: degradado del titular, trazos, foco y brillo del CTA
    try:
        envolver_filas(ventana)                          # nuevo v2.4: filas de muchos botones bajan de línea (sin cortes)
        cabeceras_completas(ventana)                     # nuevo v2.4: títulos de columna sin cortar
    except Exception:
        pass


def cabeceras_completas(raiz):
    """nuevo v2.4: cada columna de las tablas al menos tan ancha como su título («estado_comprobante» salía
    «do_comproba»). Las tablas que se llenan después siguen ajustándose a su contenido."""
    from PySide6.QtWidgets import QTableWidget
    tablas = ([raiz] if isinstance(raiz, QTableWidget) else []) + raiz.findChildren(QTableWidget)   # cambio: también la raíz
    for t in tablas:
        h = t.horizontalHeader()
        fm = h.fontMetrics()
        for c in range(t.columnCount()):
            it = t.horizontalHeaderItem(c)
            if it is not None:
                ancho = fm.horizontalAdvance(it.text()) + 34
                if h.sectionSize(c) < ancho:
                    h.resizeSection(c, ancho)


# nuevo v2.4 (04/12/2026, CAPS de MARINA): en pantallas de 1366-1440 px las filas de 8-9 botones se cortaban
# («el camino de lo sele», «opiar requerimient»). Una fila con 5 o más botones pasa a un layout que baja de línea
# cuando no cabe: cada botón conserva su ancho natural y el texto se ve completo.
MIN_BOTONES_ENVOLVER = 5
_CLASE_FLUJO = None


def FilaFlexible(parent=None, espacio=8):
    """QLayout que acomoda los widgets de izquierda a derecha y baja de línea cuando no caben."""
    global _CLASE_FLUJO
    if _CLASE_FLUJO is None:
        from PySide6.QtCore import QPoint, QRect, QSize, Qt
        from PySide6.QtWidgets import QLayout

        class _Flujo(QLayout):
            def __init__(self, parent=None, espacio=8):
                super().__init__(parent)
                self._items, self._esp = [], espacio

            def addItem(self, item):
                self._items.append(item)

            def count(self):
                return len(self._items)

            def itemAt(self, i):
                return self._items[i] if 0 <= i < len(self._items) else None

            def takeAt(self, i):
                return self._items.pop(i) if 0 <= i < len(self._items) else None

            def expandingDirections(self):
                return Qt.Orientation(0)

            def hasHeightForWidth(self):
                return True

            def heightForWidth(self, ancho):
                return self._acomodar(QRect(0, 0, ancho, 0), True)

            def setGeometry(self, rect):
                super().setGeometry(rect)
                self._acomodar(rect, False)

            def sizeHint(self):
                return self.minimumSize()

            def minimumSize(self):
                s = QSize()
                for it in self._items:
                    s = s.expandedTo(it.minimumSize())
                m = self.contentsMargins()
                return s + QSize(m.left() + m.right(), m.top() + m.bottom())

            def _acomodar(self, rect, solo_medir):
                m = self.contentsMargins()
                r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
                x, y, alto_fila = r.x(), r.y(), 0
                for it in self._items:
                    w = it.widget()
                    if w is not None and w.isHidden():
                        continue
                    hint = it.sizeHint()
                    if x + hint.width() > r.right() + 1 and alto_fila > 0:
                        x, y, alto_fila = r.x(), y + alto_fila + self._esp, 0
                    if not solo_medir:
                        it.setGeometry(QRect(QPoint(x, y), hint))
                    x += hint.width() + self._esp
                    alto_fila = max(alto_fila, hint.height())
                return y + alto_fila - rect.y() + m.bottom()

        _CLASE_FLUJO = _Flujo
    return _CLASE_FLUJO(parent, espacio)


def _envolvible(lay, minimo):
    from PySide6.QtWidgets import QAbstractButton
    botones = 0
    for i in range(lay.count()):
        it = lay.itemAt(i)
        if it.layout() is not None:
            return False                                  # filas compuestas: se dejan como están
        w = it.widget()
        if w is not None and isinstance(w, QAbstractButton):
            botones += 1
    return botones >= minimo


def envolver_filas(raiz, minimo=MIN_BOTONES_ENVOLVER):
    """nuevo v2.4: cambia por FilaFlexible las QHBoxLayout de la ventana que tengan 'minimo' botones o más.
    Devuelve cuántas cambió. Se puede llamar varias veces (las ya cambiadas no se tocan)."""
    from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QLineEdit, QWidget
    hechas = 0

    def revisar(lay):
        nonlocal hechas
        if lay is None:
            return
        for i in range(lay.count()):
            sub = lay.itemAt(i).layout()
            if sub is None:
                continue
            if type(sub) is QHBoxLayout and isinstance(lay, QBoxLayout) and _envolvible(sub, minimo):
                nuevo = FilaFlexible()
                nuevo.setContentsMargins(sub.contentsMargins())
                widgets = []
                while sub.count():
                    x = sub.takeAt(0)
                    if x.widget() is not None:
                        widgets.append(x.widget())
                for w in widgets:
                    if isinstance(w, QLineEdit):
                        w.setMinimumWidth(max(w.minimumWidth(), 260))
                    nuevo.addWidget(w)
                lay.takeAt(i)
                sub.setParent(None)
                lay.insertLayout(i, nuevo)
                hechas += 1
            else:
                revisar(sub)

    for w in [raiz] + raiz.findChildren(QWidget):
        revisar(w.layout())
    return hechas


_cache_atmosfera = {}


def atmosfera(w, h, tema=None):
    """Capa de ambiente (rejilla tipo plano + foco de luz arriba al centro), en un QPixmap
    transparente. Se calcula una vez por tamaño; pintarla cada cuadro es barato."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QBrush, QColor, QConicalGradient, QPainter, QPen, QPixmap, QRadialGradient
    tema = tema or TEMA
    clave = (w, h, tema["accent"], tema["line"])
    if clave in _cache_atmosfera:
        return _cache_atmosfera[clave]
    if len(_cache_atmosfera) > 6:
        _cache_atmosfera.clear()
    pm = QPixmap(max(w, 1), max(h, 1))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    def c(k, a):
        q = QColor(tema[k])
        q.setAlphaF(a)
        return q

    # rejilla de 80 px
    p.setPen(QPen(c("eyebrow", 0.07), 1))
    paso = 80
    x0 = (w // 2) % paso                                   # centrada respecto al medio
    for x in range(x0, w, paso):
        p.drawLine(x, 0, x, h)
    for y in range(0, h, paso):
        p.drawLine(0, y, w, y)
    # foco de luz: cuña que baja desde arriba al centro
    foco = QConicalGradient(QPointF(w / 2, -0.06 * h), 270)    # 270 = hacia abajo; simetrico a ambos lados
    foco.setColorAt(0.0, c("accent", 0.085))
    foco.setColorAt(0.025, c("accent", 0.05))
    foco.setColorAt(0.075, c("accent", 0.0))
    foco.setColorAt(0.925, c("accent", 0.0))
    foco.setColorAt(0.975, c("accent", 0.05))
    foco.setColorAt(1.0, c("accent", 0.085))
    p.fillRect(pm.rect(), QBrush(foco))
    # todo se desvanece hacia los bordes y hacia abajo
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    mascara = QRadialGradient(QPointF(w / 2, 0), max(w, h) * 0.85)
    mascara.setColorAt(0.0, QColor(0, 0, 0, 255))
    mascara.setColorAt(0.55, QColor(0, 0, 0, 120))
    mascara.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(pm.rect(), QBrush(mascara))
    p.end()
    _cache_atmosfera[clave] = pm
    return pm


# --------------------------------------------------------------------------
# Animación compartida (v1.1). Una sola preferencia para todos los módulos:
# si se apaga en uno (o en el dashboard), queda apagada en todos.
# --------------------------------------------------------------------------
_PREF = ("SatcomLa", "Comun")
ANIMAR = [True]
FORZADO = [False]            # --sin-animacion en la línea de comandos manda sobre lo guardado


def ajustes(org, app):                                  # nuevo: en modo portable las preferencias van a la sesion
    """QSettings del modulo: .ini dentro de la carpeta de sesion (portable) o el registro de siempre."""
    try:
        import satcom_sesion
        return satcom_sesion.ajustes(org, app)
    except ImportError:
        from PySide6.QtCore import QSettings
        return QSettings(org, app)


def animaciones_activas():
    """Modo liviano: animaciones APAGADAS por defecto (el fondo repintaba la ventana ~30 veces por segundo
    y recargaba la PC). Una sola vez se apaga la preferencia ya guardada; el usuario puede volver a encenderla."""
    s = ajustes(*_PREF)
    if not s.value("liviano_v1", False) in (True, "true", "1", 1):
        s.setValue("liviano_v1", True)
        s.setValue("animar", False)
    return str(s.value("animar", False)).lower() in ("true", "1")


def cargar_preferencia():
    if not FORZADO[0]:
        ANIMAR[0] = animaciones_activas()
    return ANIMAR[0]


def sin_animacion():
    """Para --sin-animacion: apaga todo en esta ejecución, sin guardarlo."""
    FORZADO[0] = True
    ANIMAR[0] = False


def poner_animaciones(si):
    ANIMAR[0] = bool(si)
    ajustes(*_PREF).setValue("animar", bool(si))         # cambio: ajustes() (portable)


def animar(dueno, clave, desde, hasta, ms, paso, curva=None, fin=None):
    """Interpola un número de 'desde' a 'hasta' llamando paso(v). Sin animación salta al final."""
    from PySide6.QtCore import QEasingCurve, QVariantAnimation
    previas = getattr(dueno, "_animaciones", None)
    if previas is None:
        previas = {}
        dueno._animaciones = previas
    vieja = previas.pop(clave, None)
    if vieja is not None:
        vieja.stop()
    if not ANIMAR[0] or ms <= 0 or desde == hasta:
        paso(float(hasta))
        if fin:
            fin()
        return None
    an = QVariantAnimation(dueno)
    an.setStartValue(float(desde))
    an.setEndValue(float(hasta))
    an.setDuration(ms)
    an.setEasingCurve(curva if curva is not None else QEasingCurve.Type.OutCubic)
    an.valueChanged.connect(lambda v: paso(float(v)))
    if fin:
        an.finished.connect(fin)
    previas[clave] = an
    an.start()
    return an


def mezcla(a, b, f):
    """Color entre a y b (f de 0 a 1)."""
    from PySide6.QtGui import QColor
    a, b = QColor(a), QColor(b)
    f = min(max(f, 0.0), 1.0)
    return QColor.fromRgbF(*(a.getRgbF()[i] + (b.getRgbF()[i] - a.getRgbF()[i]) * f for i in range(4)))


def alfa(color, a):
    from PySide6.QtGui import QColor
    c = QColor(color)
    c.setAlphaF(max(0.0, min(1.0, a)))
    return c


def fundir(widget, ms=220):
    """El widget aparece con un fundido corto; al terminar se quita el efecto para que el texto quede nítido."""
    from PySide6.QtWidgets import QGraphicsOpacityEffect
    if not ANIMAR[0] or not widget.isVisible() or widget.graphicsEffect() is not None:
        return
    ef = QGraphicsOpacityEffect(widget)
    ef.setOpacity(0.15)
    widget.setGraphicsEffect(ef)
    animar(widget, "fundido", 0.15, 1.0, ms, ef.setOpacity, fin=lambda: widget.setGraphicsEffect(None))


def pulso(boton, activo, tema=None):
    """El botón principal 'respira' (su halo crece y baja) mientras activo=True."""
    from PySide6.QtCore import QEasingCurve, QVariantAnimation
    from PySide6.QtWidgets import QGraphicsDropShadowEffect
    tema = tema or TEMA
    ef = boton.graphicsEffect()
    actual = getattr(boton, "_satcom_pulso", None)
    if not isinstance(ef, QGraphicsDropShadowEffect):
        return
    if activo and ANIMAR[0] and boton.isEnabled():
        if actual is None:
            an = QVariantAnimation(boton)
            an.setStartValue(0.0)
            an.setKeyValueAt(0.5, 1.0)
            an.setEndValue(0.0)
            an.setDuration(2400)
            an.setLoopCount(-1)
            an.setEasingCurve(QEasingCurve.Type.InOutSine)

            def paso(v, ef=ef):
                t = tema() if callable(tema) else tema
                ef.setBlurRadius(14 + 22 * float(v))
                ef.setColor(alfa(t.get("cta", t["accent"]), 0.25 + 0.4 * float(v)))
            an.valueChanged.connect(paso)
            an.start()
            boton._satcom_pulso = an
    elif actual is not None:
        actual.stop()
        boton._satcom_pulso = None
        t = tema() if callable(tema) else tema
        ef.setBlurRadius(22)
        ef.setColor(alfa(t.get("cta", t["accent"]), 80 / 255))


def aviso(padre, tema=None):
    """Tarjeta flotante abajo a la derecha de 'padre' que entra deslizándose y se va sola.
    Uso: a = aviso(raiz, T); a.mostrar("✓ Guardado", "bien")."""
    return _clases()["Aviso"](padre, tema or TEMA)


def boton_animacion(al_cambiar=None):
    """Botón plano «Animación: sí/no» que cambia la preferencia común."""
    from PySide6.QtWidgets import QPushButton
    b = QPushButton("", objectName="plano")
    b.setToolTip("Apágala si el equipo va lento o entras por escritorio remoto (vale para todos los módulos)")

    def rotular():
        b.setText("Animación: " + ("sí" if ANIMAR[0] else "no"))

    def cambiar():
        poner_animaciones(not ANIMAR[0])
        rotular()
        if al_cambiar:
            al_cambiar(ANIMAR[0])
    b.clicked.connect(cambiar)
    rotular()
    return b


# --------------------------------------------------------------------------
# v2.0: animaciones del tema El Diablo, sin tocar el código de cada módulo.
#   titular   texto con degradado hielo y un destello que lo cruza cada tanto
#   trazo     las etiquetas de sección se prolongan en una línea que se desvanece y se dibuja al abrir
#   foco      los campos de texto se encienden en azul al entrar y se apagan al salir
#   brillo    el botón rojo recibe una franja de luz que lo cruza al pasar el mouse
#   barrido   línea de escáner que baja por la rejilla del fondo (la llama el dashboard)
# Todo respeta la preferencia común de animación y se puede volver a aplicar al cambiar de tema.
# --------------------------------------------------------------------------
def _vivo(ventana, tema, brillo=True):
    from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QVariantAnimation, QEasingCurve
    from PySide6.QtGui import QBrush, QColor, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
    from PySide6.QtWidgets import QGraphicsDropShadowEffect, QLabel, QLineEdit, QPushButton

    estado = getattr(ventana, "_satcom_vivo", None)
    if estado is None:
        class _Vivo(QObject):
            tema = None

            def eventFilter(self, obj, e):
                t = self.tema
                tipo = e.type()
                nombre = obj.objectName()
                try:
                    if tipo == QEvent.Type.Paint:
                        if nombre == "titulo" and isinstance(obj, QLabel) and "titulo_arriba" in t:
                            return self._titular(obj, t)
                        if nombre == "seccion" and isinstance(obj, QLabel):
                            QLabel.paintEvent(obj, e)
                            self._trazo(obj, t)
                            return True
                        if nombre == "primario" and isinstance(obj, QPushButton) and "cta" in t:
                            QPushButton.paintEvent(obj, e)
                            self._brillo(obj)
                            return True
                    elif tipo == QEvent.Type.Enter and nombre == "primario" and obj.isEnabled():
                        animar(obj, "satcom_brillo", 0.0, 1.0, 750, lambda v, o=obj: (setattr(o, "_satcom_brillo", v), o.update()),
                               QEasingCurve.Type.InOutCubic, fin=lambda o=obj: setattr(o, "_satcom_brillo", 0.0))
                    elif isinstance(obj, QLineEdit) and tipo in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
                        self._foco(obj, t, tipo == QEvent.Type.FocusIn)
                except RuntimeError:                     # el widget se destruyó a mitad de la animación
                    pass
                return False

            def _titular(self, et, t):
                p = QPainter(et)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
                p.setFont(et.font())
                r = et.contentsRect()
                fm = QFontMetrics(et.font())
                alto = fm.height()
                y0 = r.top() + (r.height() - alto) / 2
                g = QLinearGradient(0, y0, 0, y0 + alto)
                g.setColorAt(0.0, QColor(t["titulo_arriba"]))
                g.setColorAt(1.0, QColor(t["titulo_abajo"]))
                p.setPen(QPen(QBrush(g), 1))
                flags = int(et.alignment())
                p.drawText(r, flags, et.text())
                v = getattr(et, "_satcom_destello", 0.0)
                if 0.0 < v < 1.0:                        # destello que cruza el titular
                    ancho = fm.horizontalAdvance(et.text())
                    x = r.left() - 80 + (ancho + 160) * v
                    h = QLinearGradient(x - 60, 0, x + 60, 0)
                    luz = t.get("titulo_destello", "#FFFFFF")
                    h.setColorAt(0.0, alfa(luz, 0.0))
                    h.setColorAt(0.5, alfa(luz, 0.85))
                    h.setColorAt(1.0, alfa(luz, 0.0))
                    p.setPen(QPen(QBrush(h), 1))
                    p.drawText(r, flags, et.text())
                p.end()
                return True

            def _trazo(self, et, t):
                if int(et.alignment()) & int(Qt.AlignmentFlag.AlignHCenter):
                    return
                fm = QFontMetrics(et.font())
                x0 = et.contentsRect().left() + fm.horizontalAdvance(et.text()) + 12
                x1 = et.width() - 2
                if x1 - x0 < 40:
                    return
                k = getattr(et, "_satcom_trazo", 1.0)
                if k <= 0.01:
                    return
                fin = x0 + (x1 - x0) * k
                y = et.height() / 2 + 0.5
                p = QPainter(et)
                g = QLinearGradient(x0, 0, x1, 0)
                linea = t.get("line_fuerte") or t.get("line") or "#323A44"   # v2.3.1: los temas propios no la traen
                g.setColorAt(0.0, alfa(linea, 1.0))
                g.setColorAt(1.0, alfa(linea, 0.0))
                p.setPen(QPen(QBrush(g), 1))
                p.drawLine(QPointF(x0, y), QPointF(fin, y))
                if 0.0 < k < 1.0:                        # la punta del trazo brilla en azul mientras se dibuja
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(alfa(t["accent"], 0.9 * (1 - k)))
                    p.drawEllipse(QPointF(fin, y), 2.2, 2.2)
                p.end()

            def _brillo(self, b):
                v = getattr(b, "_satcom_brillo", 0.0)
                if not (0.0 < v < 1.0):
                    return
                p = QPainter(b)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                caja = QRectF(b.rect()).adjusted(1, 1, -1, -1)
                borde = QPainterPath()
                borde.addRoundedRect(caja, 6, 6)
                p.setClipPath(borde)
                x = caja.left() - 70 + (caja.width() + 140) * v
                g = QLinearGradient(x - 50, 0, x + 50, 0)
                g.setColorAt(0.0, alfa("#FFFFFF", 0.0))
                g.setColorAt(0.5, alfa("#FFFFFF", 0.28))
                g.setColorAt(1.0, alfa("#FFFFFF", 0.0))
                p.translate(x, caja.center().y())
                p.shear(-0.35, 0)                        # franja inclinada
                p.translate(-x, -caja.center().y())
                p.fillRect(QRectF(x - 50, caja.top(), 100, caja.height()), QBrush(g))
                p.end()

            def _foco(self, campo, t, entra):
                ef = campo.graphicsEffect()
                if ef is not None and not getattr(campo, "_satcom_foco", False):
                    return                               # el módulo le puso otro efecto
                if entra:
                    if not ANIMAR[0]:
                        return
                    if ef is None:
                        ef = QGraphicsDropShadowEffect(campo)
                        ef.setOffset(0, 0)
                        ef.setBlurRadius(0)
                        campo.setGraphicsEffect(ef)
                        campo._satcom_foco = True

                    def paso(v, ef=ef):
                        ef.setBlurRadius(18 * v)
                        ef.setColor(alfa(t["accent"], 0.55 * v))
                    animar(campo, "satcom_foco", getattr(campo, "_satcom_foco_v", 0.0), 1.0, 260,
                           lambda v, c=campo: (setattr(c, "_satcom_foco_v", v), paso(v)))
                elif ef is not None:
                    def quitar(c=campo):
                        c.setGraphicsEffect(None)
                        c._satcom_foco = False
                        c._satcom_foco_v = 0.0

                    def paso2(v, ef=ef, c=campo):
                        c._satcom_foco_v = v
                        ef.setBlurRadius(18 * v)
                        ef.setColor(alfa(t["accent"], 0.55 * v))
                    animar(campo, "satcom_foco", getattr(campo, "_satcom_foco_v", 1.0), 0.0, 320, paso2, fin=quitar)

        estado = _Vivo(ventana)
        ventana._satcom_vivo = estado
        estado.instalados = set()
        estado.destellos = []
    estado.tema = tema

    objetivos = (ventana.findChildren(QLabel, "titulo") + ventana.findChildren(QLabel, "seccion")
                 + ventana.findChildren(QPushButton, "primario") + ventana.findChildren(QLineEdit))
    nuevos = []
    for w in objetivos:
        if id(w) not in estado.instalados:
            w.installEventFilter(estado)
            estado.instalados.add(id(w))
            nuevos.append(w)
        w.update()

    # trazos de las secciones: se dibujan en cascada la primera vez
    secciones = [w for w in nuevos if w.objectName() == "seccion"]
    for i, et in enumerate(secciones):
        if ANIMAR[0] and brillo:
            et._satcom_trazo = 0.0
            animar(et, "satcom_trazo", 0.0, 1.0, 700 + 40 * i,
                   lambda v, o=et: (setattr(o, "_satcom_trazo", v), o.update()), QEasingCurve.Type.OutCubic)
        else:
            et._satcom_trazo = 1.0

    # destello periódico de los titulares
    for an in estado.destellos:
        an.stop()
    estado.destellos = []
    if ANIMAR[0] and brillo:
        for et in ventana.findChildren(QLabel, "titulo"):
            an = QVariantAnimation(et)
            an.setStartValue(0.0)
            an.setKeyValueAt(0.22, 1.0)                  # cruza en ~1.5 s y descansa el resto del ciclo
            an.setEndValue(1.0)
            an.setDuration(7000)
            an.setLoopCount(-1)
            an.setEasingCurve(QEasingCurve.Type.Linear)

            def paso(v, o=et):
                v = float(v)
                o._satcom_destello = v if v < 1.0 else 0.0
                if v < 1.0 or getattr(o, "_satcom_ultimo", 0.0) < 1.0:
                    o.update()
                o._satcom_ultimo = v
            an.valueChanged.connect(paso)
            an.start()
            estado.destellos.append(an)
    else:
        for et in ventana.findChildren(QLabel, "titulo"):
            et._satcom_destello = 0.0
            et.update()


def barrido(p, w, h, t, tema=None):
    """Línea de escáner azul que baja por la rejilla del fondo cada ~9 s (para fondos animados)."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QBrush, QLinearGradient
    tema = tema or TEMA
    ciclo = (t % 9.0) / 9.0
    if ciclo > 0.55:
        return
    k = ciclo / 0.55
    y = -40 + (h * 0.75 + 80) * k
    fuerza = 1.0 - k                                     # se apaga al bajar
    g = QLinearGradient(0, y - 46, 0, y + 2)
    g.setColorAt(0.0, alfa(tema["accent"], 0.0))
    g.setColorAt(0.92, alfa(tema["accent"], 0.07 * fuerza))
    g.setColorAt(1.0, alfa(tema["accent_hover"], 0.35 * fuerza))
    p.save()
    p.fillRect(QRectF(0, y - 46, w, 48), QBrush(g))
    p.restore()


_CLASES = {}


def _clases():
    if _CLASES:
        return _CLASES
    from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
    from PySide6.QtWidgets import QWidget
    from PySide6.QtCore import QEasingCurve

    def fuente(px, peso):
        f = QFont()
        f.setFamilies(F_TEXTO)
        f.setPixelSize(px)
        f.setWeight(peso)
        return f

    class Aviso(QWidget):
        def __init__(self, padre, tema):
            super().__init__(padre)
            self._tema = tema
            self.texto, self.tono, self.vida = "", "bien", 0.0
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.apagar = QTimer(self)
            self.apagar.setSingleShot(True)
            self.apagar.timeout.connect(lambda: animar(self, "vida", self.vida, 0.0, 320, self._vida,
                                                       QEasingCurve.Type.InCubic))
            self.hide()

        def tema(self):
            return self._tema() if callable(self._tema) else self._tema

        def _vida(self, v):
            self.vida = v
            self.setVisible(v > 0.01)
            self.update()

        def mostrar(self, texto, tono="bien", ms=4500):
            self.texto, self.tono = texto, tono
            fm = QFontMetrics(fuente(13, QFont.Weight.DemiBold))
            ancho = min(fm.horizontalAdvance(texto) + 64, 600)
            padre = self.parentWidget()
            self.setGeometry(padre.width() - ancho - 24, padre.height() - 96, ancho, 56)
            self.raise_()
            animar(self, "vida", self.vida, 1.0, 380, self._vida, QEasingCurve.Type.OutBack)
            self.apagar.start(ms)

        def paintEvent(self, _):
            t = self.tema()
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            v = max(0.0, min(self.vida, 1.15))
            p.setOpacity(min(v, 1.0))
            p.translate(0, (1.0 - v) * 22)
            caja = QRectF(self.rect()).adjusted(1, 1, -1, -9)
            clave = {"bien": "ok", "alerta": "warn", "mal": "bad"}.get(self.tono, self.tono)
            color = QColor(t.get(clave, t["accent"]))
            p.setPen(QPen(alfa(color, 0.7), 1))
            p.setBrush(QColor(t["surface2"]))
            p.drawRoundedRect(caja, 12, 12)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alfa(color, 0.18))
            p.drawEllipse(QPointF(caja.left() + 22, caja.center().y()), 9, 9)
            p.setBrush(color)
            p.drawEllipse(QPointF(caja.left() + 22, caja.center().y()), 4, 4)
            p.setPen(QColor(t["ink"]))
            p.setFont(fuente(13, QFont.Weight.DemiBold))
            texto = p.fontMetrics().elidedText(self.texto, Qt.TextElideMode.ElideRight, int(caja.width() - 52))
            p.drawText(caja.adjusted(40, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, texto)

    _CLASES["Aviso"] = Aviso
    return _CLASES


# --------------------------------------------------------------------------
# Acceso con clave: ninguna herramienta abre sin ella. Aqui solo vive su huella (PBKDF2), nunca la clave.
# Al entrar por el Centro de herramientas, los modulos que abre ya no la vuelven a pedir.
# --------------------------------------------------------------------------
import hashlib as _hashlib
import hmac as _hmac

_SAL = bytes.fromhex("f8dd5343e44403f5cd9aeb7f4663da88")
_HUELLA = "b292acddeb3ccf4a4be67800ad50bee8486d2b43edb2236579d2824b7c82db28"
_VUELTAS = 400000
_INTENTOS = 5


def _pase():
    return _hashlib.sha256(("satcom-pase|" + _HUELLA).encode()).hexdigest()


def acceso_concedido():
    return os.environ.get("SATCOM_PASE", "") == _pase()


def _clave_ok(texto):
    h = _hashlib.pbkdf2_hmac("sha256", (texto or "").encode("utf-8"), _SAL, _VUELTAS).hex()
    return _hmac.compare_digest(h, _HUELLA)


def exigir_clave(titulo="Herramientas SatcomLa"):
    """Pide la clave antes de abrir cualquier herramienta. True = puede entrar. Crea la QApplication si falta."""
    if acceso_concedido():
        return True
    import sys
    import time
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                                   QVBoxLayout)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    if not getattr(app, "_satcom_preparada", False):
        app.setStyle("Fusion")
        try:
            preparar(app)
        except Exception:
            pass
    t = TEMA
    d = QDialog()
    d.setWindowTitle(titulo)
    d.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
    d.setMinimumWidth(420)
    d.setStyleSheet(hoja("""
        QDialog { background: @canvas; }
        #candadoTitulo { font-family: @f_display; font-size: 22px; font-weight: 500; color: @ink_alto; }
        #candadoAviso { color: @bad; }
        #candadoAyuda { color: @muted; }
    """, t))
    v = QVBoxLayout(d)
    v.setContentsMargins(28, 24, 28, 22)
    v.setSpacing(10)
    v.addWidget(QLabel("Acceso restringido", objectName="candadoTitulo"))
    ayuda = QLabel(f"Escribe la clave para abrir {titulo}.", objectName="candadoAyuda")
    ayuda.setWordWrap(True)
    v.addWidget(ayuda)
    campo = QLineEdit()
    campo.setEchoMode(QLineEdit.EchoMode.Password)
    campo.setPlaceholderText("Clave")
    ver = QPushButton("Ver", objectName="plano")
    ver.setCheckable(True)
    ver.toggled.connect(lambda si: campo.setEchoMode(QLineEdit.EchoMode.Normal if si else QLineEdit.EchoMode.Password))
    fila = QHBoxLayout()
    fila.addWidget(campo, 1)
    fila.addWidget(ver)
    v.addLayout(fila)
    aviso = QLabel("", objectName="candadoAviso")
    v.addWidget(aviso)
    pie = QHBoxLayout()
    pie.addStretch(1)
    salir = QPushButton("Salir", objectName="secundario")
    entrar = QPushButton("Entrar", objectName="primario")
    entrar.setDefault(True)
    pie.addWidget(salir)
    pie.addWidget(entrar)
    v.addLayout(pie)
    estado = {"fallos": 0}
    salir.clicked.connect(d.reject)

    def probar():
        if not entrar.isEnabled():
            return
        if _clave_ok(campo.text()):
            os.environ["SATCOM_PASE"] = _pase()
            d.accept()
            return
        estado["fallos"] += 1
        quedan = _INTENTOS - estado["fallos"]
        campo.clear()
        if quedan <= 0:
            d.reject()
            return
        espera = min(2 ** estado["fallos"], 16)        # cada intento fallido espera mas
        aviso.setText(f"Clave incorrecta. Te quedan {quedan} intento(s). Espera {espera} s.")
        entrar.setEnabled(False)
        campo.setEnabled(False)

        def soltar():
            entrar.setEnabled(True)
            campo.setEnabled(True)
            campo.setFocus()
        QTimer.singleShot(espera * 1000, soltar)
    entrar.clicked.connect(probar)
    campo.returnPressed.connect(probar)
    campo.setFocus()
    return d.exec() == QDialog.DialogCode.Accepted


def exigir_clave_o_salir(titulo="Herramientas SatcomLa"):
    import sys
    if not exigir_clave(titulo):
        sys.exit(0)
