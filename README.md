# render-md

A single-file Python script that renders Markdown previews like GitHub.

## Dependencies

Requires Python 3.9+ and `cmark-gfm` on your `PATH`.

## Usage

Generate an HTML file:

```sh
./render-md README.md
# Generates README.md-preview.html
```

Serve a live preview with `-s` or `--serve`:

```sh
./render-md --serve README.md
# The default port is 3033. Use -p to specify a different port.
# Press Ctrl+C to stop.
```

See `--help` for more info.

## Developing

After editing `template.html`, run `python3 update-template.py` to embedded it into `render-md`.
