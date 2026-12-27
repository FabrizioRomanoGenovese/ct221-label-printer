# clabel-ct221b

A small label editor for the CLabel CT221B thermal printer on Linux and NixOS,
over USB or Bluetooth.

Unofficial: not made by or affiliated with the printer's manufacturer.

## Run

    nix run .                 # start the app
    nix profile install .     # add it to your application menu

## Features

- Label sizes 50×80, 50×30, 40×30, 30×20 mm, or your own
- Text, pictures, PDF and LibreOffice documents, QR codes, barcodes
- Frames, shapes and symbols
- Alignment, spacing, snapping, undo, copy and paste
- One label per row from a CSV or `.xlsx` file, with `{column}` in any text
- `{date}`, `{time}` and `{#}` / `{###}` numbering

## MCP server

`clabel-mcp` lets AI agents preview and print labels.

    nix profile install .
    claude mcp add --scope user clabel -- clabel-mcp

- `preview_label` returns the label as a picture and opens it on your screen.
- `print_label` prints it. More than 10 labels needs `confirm_many`.
- `recent_labels` lists the last 50 printed, from the app or an agent, so one
  can be reprinted with changes. Kept in `~/.local/share/clabel/recent.json`.

It uses the printer, connection mode and darkness saved by the app.

## Printer setup

- **USB:** your user needs to be in the `lp` group.
- **Bluetooth:** do not pair; there is no PIN. Use
  *Printer ▸ Find Bluetooth printer* once.
- Opening `.odt` / `.docx` files needs `soffice` (LibreOffice) on your `PATH`.

Tested on one CT221B with 50×80 mm labels. Placement on narrower labels is
not verified. Protocol and hardware findings are in [NOTES.md](NOTES.md).

## Development

    nix develop
    python -m unittest discover -s tests -t .
    python -m clabel

`testprint.py` prints a bare test label without the app.

## License

[MIT](LICENSE)
