import { mkdir, copyFile } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const target = resolve(process.argv[2] ?? "dist");
const source = fileURLToPath(new URL("./app.json", import.meta.url));
await mkdir(target, { recursive: true });
await copyFile(source, resolve(target, "app.json"));
console.log("Built a data-only module package.");
