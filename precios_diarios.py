#!/usr/bin/env python3
"""Precios del día para la app.

Junta los precios de Cardmarket (euros) y de TCGplayer (dólares) de todas las
cartas del catálogo en un archivo pequeño que la app descarga una vez al día.

    python3 precios_diarios.py mapa      # tras regenerar el catálogo (construir_base.py ya lo llama)
    python3 precios_diarios.py generar   # cada día, después de las 03:00 (hora peninsular)

«mapa» apunta qué producto de cada tienda es cada carta. Sale de los precios que
da TCGdex (cache/, junto a este programa) y se guarda en precios/mapa_tiendas.json.gz.

«generar» descarga los precios de hoy y deja en precios/publicar/:
    version.json                      lo primero que mira la app
    precios-AAAAMMDD-HHMM.json.gz     los precios (en céntimos)

Cada madrugada lo ejecuta una tarea de GitHub, en el repositorio
gcdeduardo/precios-cartas, que publica esos dos archivos en
https://gcdeduardo.github.io/precios-cartas/. El repositorio lleva una copia de
este programa y del mapa; en el Mac, datos/subir_precios_github.sh sube los dos
después de cambiarlos.

Fuentes:
- Cardmarket publica cada día su guía de precios de Pokémon en un solo archivo
  (price_guide_6.json, unos 16 MB, hacia las 02:45 hora peninsular).
- TCGplayer, a través de tcgcsv.com, que copia sus precios una vez al día (hacia
  las 20:00 UTC). Pide menos de 10.000 consultas al día, una pausa entre consultas
  y un User-Agent propio; aquí son unas 225.
"""
import gzip
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
CACHE = RAIZ / "cache"
CATALOGO = RAIZ.parent / "app" / "assets" / "catalogo" / "cartas.db"
DIR = RAIZ / "precios"
MAPA = DIR / "mapa_tiendas.json.gz"
PUBLICAR = DIR / "publicar"
GUARDAR_DIAS = 3  # archivos de precios que se quedan en «publicar»

URL_CARDMARKET = "https://downloads.s3.cardmarket.com/productCatalog/priceGuide/price_guide_6.json"
URL_TCGCSV = "https://tcgcsv.com"
CATEGORIA_TCGPLAYER = 3  # Pokémon. Las japonesas no tienen precio de TCGplayer en TCGdex.
AGENTE = "cartas-app-precios/0.1"
PAUSA = 0.2  # segundos entre consultas a tcgcsv
FORMATO = 1

# Orden de los valores en el archivo; es el de las columnas de la tabla «precios».
CAMPOS_CM = ("low", "avg", "trend", "avg1", "avg7", "avg30")  # bajo, medio, tendencia, media1, media7, media30
CAMPOS_TP = ("lowPrice", "midPrice", "marketPrice")  # bajo, medio, mercado


# ---------- utilidades ----------

def pedir(url, intentos=4):
    for n in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENTE})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            ultimo = e
        except Exception as e:  # red, tiempo de espera…
            ultimo = e
        time.sleep(2 ** n * 2)
    raise RuntimeError(f"No responde: {url} ({ultimo})")


def pedir_json(url):
    datos = pedir(url)
    return json.loads(datos.decode("utf-8")) if datos is not None else None


def leer_gz(ruta):
    with gzip.open(ruta, "rt", encoding="utf-8") as f:
        return json.load(f)


def escribir_gz(ruta, datos):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    texto = json.dumps(datos, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    tmp = ruta.with_suffix(".tmp")
    # mtime=0: el mismo contenido da el mismo archivo.
    with open(tmp, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", compresslevel=9, mtime=0) as gz:
        gz.write(texto)
    tmp.replace(ruta)
    return ruta.stat().st_size


def centimos(x):
    if x is None:
        return None
    return int(round(float(x) * 100))


def variante_tcgplayer(sub):
    """«Reverse Holofoil» → «reverse-holofoil», como las claves de TCGdex."""
    return "-".join((sub or "normal").lower().split())


def bloques_precio(d):
    """Los mismos bloques y en el mismo orden que precios_de() en construir_base.py."""
    bloques = []
    if d.get("pricing"):
        bloques.append(d["pricing"])
    for v in d.get("variants_detailed") or []:
        if v.get("pricing"):
            bloques.append(v["pricing"])
    return bloques


# ---------- mapa: producto de cada tienda para cada carta ----------

def crear_mapa(catalogo=CATALOGO, destino=MAPA):
    con = sqlite3.connect(f"file:{catalogo}?mode=ro", uri=True)
    uids = {r[0] for r in con.execute("SELECT uid FROM impresiones")}
    generado = con.execute("SELECT valor FROM meta WHERE clave = 'generado'").fetchone()
    con.close()
    cm, tp = {}, {}
    for lang, region in (("en", "int"), ("ja", "jp")):
        for archivo in sorted((CACHE / lang / "card").glob("*.json")):
            d = json.loads(archivo.read_text(encoding="utf-8"))
            if not d:
                continue
            uid = f"{region}:{d['id']}"
            if uid not in uids:
                continue
            ids_cm, ids_tp = [], []
            for b in bloques_precio(d):
                i = (b.get("cardmarket") or {}).get("idProduct")
                if i and i not in ids_cm:
                    ids_cm.append(i)
                for v in (b.get("tcgplayer") or {}).values():
                    p = v.get("productId") if isinstance(v, dict) else None
                    if p and p not in ids_tp:
                        ids_tp.append(p)
            if ids_cm:
                cm[uid] = ids_cm
            if ids_tp:
                tp[uid] = ids_tp
    bytes_ = escribir_gz(destino, {
        "formato": FORMATO,
        "catalogo": generado[0] if generado else None,
        "cm": cm,
        "tp": tp,
    })
    print(f"Mapa: {len(cm)} cartas con producto de Cardmarket, {len(tp)} con producto de TCGplayer "
          f"({bytes_ / 1024:.0f} KB) → {destino}")


# ---------- descargas ----------

def descargar_cardmarket():
    guia = pedir_json(URL_CARDMARKET)
    if not guia or not guia.get("priceGuides"):
        raise RuntimeError("La guía de precios de Cardmarket ha llegado vacía.")
    creada = datetime.strptime(guia["createdAt"], "%Y-%m-%dT%H:%M:%S%z")
    por_id = {e["idProduct"]: e for e in guia["priceGuides"] if e.get("idProduct")}
    print(f"Cardmarket: {len(por_id)} productos, guía del {guia['createdAt']}")
    return por_id, creada


def descargar_tcgplayer():
    """Precios de TCGplayer por número de producto. Si falla, devuelve ({}, None):
    la app se queda con los que ya tenía."""
    try:
        hecho = (pedir(f"{URL_TCGCSV}/last-updated.txt") or b"").decode().strip() or None
        grupos = (pedir_json(f"{URL_TCGCSV}/tcgplayer/{CATEGORIA_TCGPLAYER}/groups") or {}).get("results") or []
        if not grupos:
            raise RuntimeError("sin grupos")
        filas = {}
        for n, g in enumerate(grupos, 1):
            time.sleep(PAUSA)
            r = pedir_json(f"{URL_TCGCSV}/tcgplayer/{CATEGORIA_TCGPLAYER}/{g['groupId']}/prices") or {}
            for x in r.get("results") or []:
                filas.setdefault(x["productId"], []).append(x)
            if n % 50 == 0:
                print(f"  TCGplayer: {n}/{len(grupos)} expansiones")
        print(f"TCGplayer: {len(filas)} productos de {len(grupos)} expansiones, datos del {hecho}")
        return filas, hecho
    except Exception as e:
        print(f"TCGplayer no responde ({e}): el archivo sale sin sus precios.", file=sys.stderr)
        return {}, None


# ---------- generar el archivo del día ----------

def valores_cm(entrada, sufijo):
    vals = [entrada.get(f"{k}{sufijo}") for k in CAMPOS_CM]
    if not any(x not in (None, 0) for x in vals):
        return None
    return [centimos(x) for x in vals]


def juntar(mapa, guia, filas_tp):
    """Misma regla que el catálogo: por cada variante vale el primer producto con precio."""
    cm = {}
    for uid, ids in mapa["cm"].items():
        normal = brillante = None
        for i in ids:
            e = guia.get(i)
            if not e:
                continue
            normal = normal or valores_cm(e, "")
            brillante = brillante or valores_cm(e, "-holo")
        if normal or brillante:
            cm[uid] = (normal or [None] * 6) + (brillante or [None] * 6)
    tp = {}
    for uid, ids in mapa["tp"].items():
        variantes = {}
        for p in ids:
            for fila in filas_tp.get(p, []):
                v = variante_tcgplayer(fila.get("subTypeName"))
                vals = [centimos(fila.get(k)) for k in CAMPOS_TP]
                if v not in variantes and any(x is not None for x in vals):
                    variantes[v] = vals
        if variantes:
            tp[uid] = variantes
    return cm, tp


def generar(destino=PUBLICAR):
    mapa = leer_gz(MAPA)
    guia, creada = descargar_cardmarket()
    filas_tp, hecho_tp = descargar_tcgplayer()
    cm, tp = juntar(mapa, guia, filas_tp)

    # Si de repente casi nada cruza, algo ha cambiado en la fuente: mejor no publicar.
    if len(cm) < 0.5 * len(mapa["cm"]):
        raise RuntimeError(f"Solo {len(cm)} de {len(mapa['cm'])} cartas tienen precio de Cardmarket hoy.")

    ahora = datetime.now(timezone.utc)
    utc = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fuentes = {"cardmarket": utc(creada)}
    if hecho_tp:
        try:
            fuentes["tcgplayer"] = utc(datetime.strptime(hecho_tp.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z"))
        except ValueError:
            fuentes["tcgplayer"] = hecho_tp
    generado = utc(ahora)
    datos = {
        "formato": FORMATO,
        "generado": generado,
        # Día de la guía de Cardmarket en hora peninsular: es el que ve la persona.
        "fecha": creada.strftime("%Y-%m-%d"),
        "fuentes": fuentes,
        "cm": cm,
        "tp": tp,
    }
    nombre = f"precios-{ahora.strftime('%Y%m%d-%H%M')}.json.gz"
    bytes_ = escribir_gz(destino / nombre, datos)
    version = {
        "formato": FORMATO,
        "generado": generado,
        "fecha": datos["fecha"],
        "archivo": nombre,
        "bytes": bytes_,
        "cartas_cardmarket": len(cm),
        "cartas_tcgplayer": len(tp),
        "fuentes": fuentes,
    }
    (destino / "version.json").write_text(json.dumps(version, ensure_ascii=False, indent=1), encoding="utf-8")
    for viejo in sorted(destino.glob("precios-*.json.gz"))[:-GUARDAR_DIAS]:
        viejo.unlink()
    print(f"Listo: {len(cm)} cartas con precio de Cardmarket y {len(tp)} con TCGplayer, "
          f"{bytes_ / 1024:.0f} KB → {destino / nombre}")
    return destino / nombre


if __name__ == "__main__":
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    if orden == "mapa":
        crear_mapa()
    elif orden == "generar":
        generar()
    else:
        print(__doc__)
        sys.exit(1)
