// No submitted text is evaluated as Python or JavaScript.
let handle;
async function boot() {
    const root = new URL("./pyodide/", import.meta.url);
    const bundle = new URL("./compiler.zip", import.meta.url);
    bundle.search = self.location.search;
    const { loadPyodide } = await import(new URL("pyodide.mjs", root));
    const [python, response] = await Promise.all([loadPyodide({ indexURL: root.href }), fetch(bundle)]);
    if (!response.ok) throw Error("无法下载 Y 编译器，HTTP " + response.status);
    self.postMessage({ status: "正在初始化 Y 编译器…" });
    python.FS.writeFile("/tmp/compiler.zip", new Uint8Array(await response.arrayBuffer()));
    handle = python.runPython(`
import sys, zipfile
with zipfile.ZipFile("/tmp/compiler.zip") as compiler:
    compiler.extractall("/home/y")
sys.path.insert(0, "/home/y")
from browser_lab.session import Lab
Lab().handle
`);
}

self.onmessage = async ({ data }) => {
    try {
        if (!handle) await boot();
        self.postMessage({ status: "正在编译或执行…", ready: true });
        self.postMessage({ result: JSON.parse(handle(JSON.stringify(data))) });
    } catch (error) {
        const detail = String(error.message || error).trim().split("\n").at(-1);
        self.postMessage({ error: detail.slice(0, 500), fatal: !handle });
        console.error(error);
    }
};
