// Boot the backend for the browser tests (`make e2e`) on a fresh, throwaway
// encrypted database, so the tests never touch the real dev DB in the OS
// app-data directory. Written in Node (not bash) so it runs unchanged on
// macOS and Windows; the temp dir lives under the OS temp folder.
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const port = process.argv[2] ?? "8765";
const dataDir = mkdtempSync(join(tmpdir(), "recon-e2e-"));
console.log(`e2e backend: port ${port}, data dir ${dataDir}`);

const backendDir = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "backend");
// The venv lays out its executables differently per OS.
const uvicorn =
  process.platform === "win32"
    ? join(backendDir, ".venv", "Scripts", "uvicorn.exe")
    : join(backendDir, ".venv", "bin", "uvicorn");

const child = spawn(uvicorn, ["app.main:app", "--host", "127.0.0.1", "--port", port], {
  cwd: backendDir,
  env: { ...process.env, RECON_DATA_DIR: dataDir },
  stdio: "inherit",
});
child.on("exit", (code) => process.exit(code ?? 0));
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => child.kill(sig));
