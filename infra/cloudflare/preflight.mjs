// Preserve the CLI without a second, weaker inventory or a serving deployment path.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const modes = {
  inventory: ["evals.inventory", process.env.SERVING_ENV],
  candidate: ["evals.candidate", "preflight"],
};
const mode = process.argv[2];
if (!Object.hasOwn(modes, mode) || !process.env.SERVING_ENV) {
  console.error("Specify inventory or candidate and export SERVING_ENV");
  process.exit(1);
}
try {
  execFileSync(process.env.PYTHON || ".venv/bin/python", ["-m", ...modes[mode]], {
    cwd: fileURLToPath(new URL("../../", import.meta.url)),
    stdio: "inherit",
  });
} catch {
  process.exit(1);
}
