"""Candidate release: prebuilt immutable images, no serving Wrangler defaults."""
import json
import os
import re
import subprocess
from tempfile import NamedTemporaryFile

from evals.inventory import CONFIG


def pin(cfg, env):
    account = env["CLOUDFLARE_ACCOUNT_ID"]
    if not re.fullmatch("[a-f0-9]{32}", account):
        raise ValueError("account")
    keys = ("ENGINE", "OFFICE", "PROCESSOR")[: len(cfg["containers"])]
    for container, key in zip(cfg["containers"], keys, strict=True):
        image = env.get("PROCESSOR_IMAGE", env["ENGINE_IMAGE"]) if key == "PROCESSOR" else env[key + "_IMAGE"]
        pattern = rf"registry\.cloudflare\.com/{account}/[a-z0-9_-]+@sha256:[0-9a-f]{{64}}"
        if not re.fullmatch(pattern, image):
            raise ValueError("immutable image required")
        container.pop("image_build_context", None)
        container["image"] = image
    return cfg


def wrangler(cfg, env, message, dry=False):
    directory = CONFIG.parent
    with NamedTemporaryFile("w", dir=directory, suffix=".json") as config:
        json.dump(pin(cfg, env), config)
        config.flush()
        args = ["npx", "--no-install", "wrangler", "deploy", "--config", config.name,
                "--message", message]
        if dry:
            args.append("--dry-run")
        credentials = {k: env[k] for k in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")}
        subprocess.run(args, cwd=directory, check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,
                       env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"],
                            "WRANGLER_SEND_METRICS": "false", **credentials})


def revision():
    if subprocess.check_output(["git", "status", "--porcelain"]):
        raise ValueError("dirty checkout")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
