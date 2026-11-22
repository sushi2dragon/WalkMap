"""Fetch pinned Apache-2.0 DA3 Small/Base weights with byte and SHA-256 checks."""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

MODELS = {
    "small": ("DA3-SMALL", "e08cab65ca0ec38e7826075418411ab90cab4da3", {
        "config.json": (1202, "a486e29e82b7ab4a7d4cefc1ea4526cfe2ae438a572c8ca98917cfbcde7447d2"),
        "model.safetensors": (137248940, "364492e38a3a06d221ac75da7f6621ada3f2361cd24fde11ba79091e9f40efcf"),
    }),
    "base": ("DA3-BASE", "f4a6c9b3c95e41c82048423d3493a81ec3fa810e", {
        "config.json": (1205, "5e34115ebc17bd2d8d43033c5f72e9446ac8833fd61d3fa160b7e67e0bb5b7b5"),
        "model.safetensors": (541518028, "e01067dc1659613083d9145a9a2547ccdbe6ccbbf83c4fe7b3e8a4e2bdae78b5"),
    }),
}


def fetch(model, output):
    name, revision, files = MODELS[model]
    repo = "depth-anything/" + name
    output.mkdir(parents=True, exist_ok=True)
    records = []
    for filename, (size, digest) in files.items():
        path = output / filename
        if not path.exists():
            temporary = output / (filename + ".partial")
            downloaded = 0
            with urlopen(f"https://huggingface.co/{repo}/resolve/{revision}/{filename}", timeout=60) as response:
                with temporary.open("xb") as target:
                    while chunk := response.read(1024 * 1024):
                        downloaded += len(chunk)
                        if downloaded > size:
                            raise ValueError("Download exceeds pinned size")
                        target.write(chunk)
            if downloaded != size or hashlib.sha256(temporary.read_bytes()).hexdigest() != digest:
                raise ValueError("Downloaded checkpoint does not match pinned artifact")
            temporary.rename(path)
        if path.stat().st_size != size or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Existing checkpoint does not match pinned artifact")
        records.append({"name": filename, "bytes": size, "sha256": digest})
    (output / "provenance.json").write_text(json.dumps({"repo": repo, "revision": revision, "files": records}, indent=2))
    print(f"Verified {repo} at {revision}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, default="small")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fetch(args.model, args.output)


if __name__ == "__main__":
    main()
