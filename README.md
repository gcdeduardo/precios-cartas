# Precios de cartas

Los precios del día que usa la app de cartas.

Cada madrugada, la tarea de [`.github/workflows/precios.yml`](.github/workflows/precios.yml) ejecuta `precios_diarios.py generar` y publica el resultado en GitHub Pages:

- [`version.json`](https://gcdeduardo.github.io/precios-cartas/version.json): lo que consulta la app para saber si hay precios nuevos.
- `precios-AAAAMMDD-HHMM.json.gz`: los precios, en céntimos. Su nombre viene en `version.json`.

`precios/mapa_tiendas.json.gz` dice qué producto de cada tienda es cada carta.

Los precios salen de la guía pública de Cardmarket y de TCGplayer, a través de [tcgcsv.com](https://tcgcsv.com). Este repositorio no tiene relación con esas tiendas.
