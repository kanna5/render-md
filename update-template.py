import base64
import gzip
import re
import textwrap
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    template = (root / "template.html").read_bytes()
    encoded = base64.b64encode(
        gzip.compress(template, mtime=0, compresslevel=9)
    ).decode("ascii")
    replacement = 'TPL_ENC = """\n' + "\n".join(textwrap.wrap(encoded, 100)) + '\n"""'

    script = root / "render-md"
    source, count = re.subn(
        r'TPL_ENC = """.*?"""',
        lambda _: replacement,
        script.read_text(encoding="utf-8"),
        flags=re.DOTALL,
    )
    if count != 1:
        raise SystemExit("Expected exactly one TPL_ENC block in render-md")
    script.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
