# n19 (02/12/2026): cambios por anclas (texto de antes con 3 líneas de contexto). Cada bloque se aplica solo si su
# texto de antes aparece UNA vez en el archivo; si un bloque no calza, ese archivo NO se toca y se dice cuál falló.
# Uso, desde la carpeta DashboardSatcom: python aplicar_n19.py cambios_n19.json [--ensayo]
import hashlib, json, sys
todo = json.load(open(sys.argv[1], encoding="utf-8"))
ensayo = "--ensayo" in sys.argv
mal = 0
for nombre, pares in todo.items():
    s = open(nombre, encoding="utf-8", newline="").read()
    crlf = "\r\n" in s
    if crlf:
        s = s.replace("\r\n", "\n")
    fallos, ya = [], 0
    for i, (antes, despues) in enumerate(pares, 1):
        if s.count(despues) == 1 and s.count(antes) == 0:
            ya += 1
            continue
        if s.count(antes) != 1:
            fallos.append("bloque %d (%d coincidencias): %s" % (i, s.count(antes), antes.strip().splitlines()[0][:90] if antes.strip() else "?"))
            continue
        s = s.replace(antes, despues)
    if fallos:
        mal += 1
        print(nombre, "NO se toca:", len(fallos), "bloque(s) no calzan")
        for f in fallos:
            print("   ", f)
        continue
    try:
        compile(s, nombre, "exec")
    except SyntaxError as ex:
        mal += 1
        print(nombre, "NO se toca: no compila (%s)" % ex)
        continue
    out = s.replace("\n", "\r\n") if crlf else s
    if not ensayo:
        open(nombre, "w", encoding="utf-8", newline="").write(out)
    print(nombre, "OK" if not ensayo else "calza (ensayo)", "%d bloques%s" % (len(pares), (", %d ya estaban" % ya) if ya else ""),
          hashlib.sha256(out.encode("utf-8")).hexdigest()[:8])
sys.exit(1 if mal else 0)
