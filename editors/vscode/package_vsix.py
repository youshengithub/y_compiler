"""Package the local Y editor extension with Python's standard library."""

import argparse
import json
from os import fdopen
from pathlib import Path
from tempfile import mkstemp
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


HERE = Path(__file__).resolve().parent
FILES = (
    "package.json", "extension.js", "native-locals.js", "test-explorer.js",
    "runtime-inspector.js", "runtime-inspector/history.js", "runtime-inspector/timeline.js",
    "runtime-inspector/view.js", "runtime-inspector/view.css",
    "README.md", "language-configuration.json", "syntaxes/y.tmLanguage.json",
)
CONTENT_TYPES = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="json" ContentType="application/json"/>
  <Default Extension="js" ContentType="application/javascript"/>
  <Default Extension="css" ContentType="text/css"/>
  <Default Extension="md" ContentType="text/markdown"/>
  <Default Extension="vsixmanifest" ContentType="text/xml"/>
</Types>
"""


def _add(archive, name, contents):
    entry = ZipInfo(name)
    entry.compress_type = ZIP_DEFLATED
    entry.create_system = 3
    entry.external_attr = 0o100644 << 16
    archive.writestr(entry, contents)


def package(output):
    manifest = json.loads((HERE / "package.json").read_text(encoding="utf-8"))
    content = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata>
    <Identity Id={quoteattr(manifest["name"])} Language="en-US"
              Publisher={quoteattr(manifest["publisher"])} Version={quoteattr(manifest["version"])}/>
    <DisplayName>{escape(manifest["displayName"])}</DisplayName>
    <Description>{escape(manifest["description"])}</Description>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value={quoteattr(manifest["engines"]["vscode"])}/>
    </Properties>
  </Metadata>
  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true"/>
  </Assets>
</PackageManifest>
"""
    destination = output or HERE.parents[1] / "output" / f'{manifest["name"]}-{manifest["version"]}.vsix'
    if destination.suffix.lower() != ".vsix":
        raise ValueError("the extension output must use the .vsix suffix")
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = mkstemp(prefix=".yc-vsix-", suffix=".vsix", dir=destination.parent)
    pending = Path(name)
    try:
        with fdopen(descriptor, "w+b") as stream, ZipFile(stream, "w") as archive:
            _add(archive, "[Content_Types].xml", CONTENT_TYPES)
            _add(archive, "extension.vsixmanifest", content)
            for filename in FILES:
                _add(archive, f"extension/{filename}", (HERE / filename).read_bytes())
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
    return destination.resolve()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", type=Path)
    print(package(parser.parse_args().output))
