# 02/12/2026: aplica los cambios de la noche sobre las versiones instaladas (sha exacto antes y despues; si no
# coincide, NO toca ese archivo). Correr desde la carpeta DashboardSatcom: python aplicar_noche.py
import hashlib, json, sys
TODO = json.loads(open(sys.argv[1] if len(sys.argv) > 1 else "cambios_noche3.json", encoding="utf-8").read())
mal = 0
for nombre, antes, despues, ops in TODO:
    raw = open(nombre, "rb").read()
    h = hashlib.sha256(raw).hexdigest()
    if h.startswith(despues):
        print(nombre, "ya estaba aplicado"); continue
    if not h.startswith(antes):
        print(nombre, "NO es la version esperada (%s): no se toca" % h[:8]); mal += 1; continue
    lineas = raw.decode("utf-8").splitlines(keepends=True)
    for i1, i2, nuevo in reversed(ops):
        lineas[i1:i2] = [nuevo] if nuevo else []
    out = "".join(lineas).encode("utf-8")
    if not hashlib.sha256(out).hexdigest().startswith(despues):
        print(nombre, "el resultado no da el sha esperado: no se toca"); mal += 1; continue
    open(nombre, "wb").write(out)
    print(nombre, "OK", despues)
sys.exit(1 if mal else 0)
