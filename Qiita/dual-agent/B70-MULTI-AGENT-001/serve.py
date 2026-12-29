"""Optional local B-Line launcher. Set up the driver and server executable first."""

import argparse
import json
import os
from pathlib import Path
from string import Template
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent


def main():
    endpoints = json.loads((HERE / "servers.example.json").read_text())
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("role", choices=sorted(endpoints))
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--model-dir", type=Path, required=True)
    p.add_argument("--draft-dir", type=Path, required=True)
    p.add_argument("--qat-dir", type=Path)
    p.add_argument("--qsa-dir", type=Path)
    p.add_argument("--device", type=int, required=True, help="Level Zero ordinal on your machine")
    p.add_argument("--port", type=int)
    p.add_argument(
        "--key-file", type=Path, help="Optional local API key file, keep it outside this repository"
    )
    p.add_argument(
        "--show", action="store_true", help="Print argv and model-specific settings without starting"
    )
    args = p.parse_args()
    family = "M" if args.role == "M" else "Q"
    if family == "M" and not (args.qat_dir and args.qsa_dir):
        p.error("Muse requires both --qat-dir and --qsa-dir")
    port = args.port or urlsplit(endpoints[args.role]["base_url"]).port
    if not 1 <= port <= 65535 or args.device < 0:
        p.error("invalid port or device")
    model = json.loads((HERE / "reference/models.json").read_text())[family]
    paths = {k.upper(): str(v.resolve()) for k, v in vars(args).items() if k.endswith("_dir") and v}
    argv = [str(args.exe.resolve())] + [Template(v).substitute(paths) for v in model["argv"]]
    argv += ["--port", str(port)]
    if args.key_file:
        argv += ["--api-key-file", str(args.key_file.resolve())]
    settings = {k: Template(v).substitute(paths) for k, v in model["env"].items()}
    settings.update(
        ZE_AFFINITY_MASK=str(args.device),
        ONEAPI_DEVICE_SELECTOR="level_zero:0",
        ZE_FLAT_DEVICE_HIERARCHY="FLAT",
    )
    if args.show:
        print(json.dumps(dict(env=settings, argv=argv), indent=2))
        return
    if not args.exe.is_file() or not all(Path(v).is_dir() for v in paths.values()):
        p.error("check executable and weight paths")
    os.execve(argv[0], argv, {**os.environ, **settings})


if __name__ == "__main__":
    main()
