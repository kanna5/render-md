# render-md

A single-file Python script that renders Markdown previews like GitHub.

## Dependencies

Requires Python 3.9+ and [cmark-gfm](https://github.com/github/cmark-gfm) on
your `PATH` (install `cmark-gfm` with your package manager).

The generated page loads CSS and JavaScript from
[jsDelivr](https://www.jsdelivr.com/):

- [github-markdown-css](https://github.com/sindresorhus/github-markdown-css) for
  Markdown styling.
- [AnchorJS](https://www.bryanbraun.com/anchorjs/) for generating links for
  Markdown headings.
- [highlight.js](https://highlightjs.org/) for syntax highlighting, loaded on
  demand.
- [Pele](https://pele.run/) for Mermaid diagrams, loaded on demand.
- [MathJax](https://www.mathjax.org/) for rendering math expressions, loaded on
  demand.

## Usage

Generate an HTML file:

```sh
./render-md README.md
# Generates README.md-preview.html
```

Serve a live preview and open it in your browser with `-s` or `--serve`:

```sh
./render-md --serve README.md
# The default port is 3033. Use -p to specify a different port.
# Press Ctrl+C to stop.
```

Add `--no-open` if you don't want it to open a browser.

See `--help` for more info.

## Developing

After editing `template.html`, run `python3 update-template.py` to embed it into
`render-md`.
