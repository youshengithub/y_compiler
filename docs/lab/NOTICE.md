# Browser runtime

The files in `pyodide/` are unmodified runtime files from the [Pyodide 314.0.8 npm distribution](https://registry.npmjs.org/pyodide/-/pyodide-314.0.8.tgz). They are served from the same origin as the lab. The remaining Y compiler and lesson code is maintained in this repository.

- [Pyodide 314.0.8 source and build instructions](https://github.com/pyodide/pyodide/tree/314.0.8) and [MPL 2.0](pyodide-LICENSE.txt)
- [CPython 3.14.2 source](https://github.com/python/cpython/tree/v3.14.2) and [license](python-LICENSE.txt)
- [Emscripten 5.0.3 source](https://github.com/emscripten-core/emscripten/tree/5.0.3) and [license](emscripten-LICENSE.txt)

To restore the runtime, download the linked npm archive and run `python browser_lab/build.py --runtime pyodide-314.0.8.tgz` from the repository root. The builder checks that the archive matches the npm SHA-512 integrity value before extracting the five runtime files. Routine lab builds reuse those files and do not require network access.
