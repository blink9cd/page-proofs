// Prints the Chrome executable path chrome-launcher resolves from Lighthouse's manifest.
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const located = createRequire(process.argv[2]).resolve("chrome-launcher");
const launcher = await import(pathToFileURL(located).href);
process.stdout.write(launcher.getChromePath());
