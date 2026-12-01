#!/usr/bin/env bash
# Genera docs/keymaps.pdf desde docs/keymaps.md: carta, dos columnas.
# Requiere pandoc y un navegador Chromium (CHROME para elegir otro binario).
set -euo pipefail

docs="$(cd "$(dirname "$0")/../docs" && pwd)"
chrome="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

{
  cat <<'HTML'
<!doctype html>
<html lang="es">
<meta charset="utf-8">
<title>Neovim · Atajos de teclado</title>
<style>
  @page {
    size: Letter;
    margin: 9mm 9mm 14mm;
    @bottom-center {
      content: "Neovim · atajos — " counter(page) "/" counter(pages);
      font: 7pt Arial, sans-serif;
      color: #444;
    }
  }
  html { font: 7.4pt/1.28 Inter, -apple-system, "Helvetica Neue", Arial, sans-serif; color: #111; }
  body { margin: 0; column-count: 2; column-gap: 7mm; }
  h1, h1 + p, h1 + p + p { column-span: all; }
  h1 { font-size: 15pt; margin: 0 0 1mm; }
  p { margin: 0 0 2mm; }
  /* La línea de prefijos, justo después de la introducción. */
  h1 + p + p { background: #f1f3f6; border-left: 3px solid #3b5b92; padding: 1.2mm 2mm; margin-bottom: 3mm; }
  h2 { font-size: 9.6pt; color: #1f3a5f; border-bottom: 1px solid #1f3a5f; margin: 3mm 0 1mm; padding-bottom: 0.6mm; break-after: avoid; }
  h2:first-of-type { margin-top: 0; }
  table { width: 100%; border-collapse: collapse; margin-bottom: 2mm; }
  thead { display: none; }
  /* pandoc reparte las columnas a partes iguales; que mande el contenido. */
  col { width: auto !important; }
  tr { break-inside: avoid; border-bottom: 1px solid #d9dde3; }
  tr:nth-child(even) { background: #f6f7f9; }
  td { padding: 0.7mm 1.2mm; vertical-align: top; }
  td:first-child { white-space: nowrap; }
  code { font: 6.6pt "DejaVu Sans Mono", Menlo, monospace; background: #eceef2; border-radius: 2px; padding: 0 0.6mm; }
  td:first-child code, h2 code, strong code { font-weight: bold; color: #1f3a5f; }
  strong { color: #1f3a5f; }
  h1 + p strong { color: inherit; }
</style>
HTML
  pandoc --from gfm --to html "$docs/keymaps.md"
} > "$work/keymaps.html"

"$chrome" --headless --disable-gpu --no-pdf-header-footer \
  --print-to-pdf="$docs/keymaps.pdf" "file://$work/keymaps.html" 2>/dev/null

echo "$docs/keymaps.pdf"
