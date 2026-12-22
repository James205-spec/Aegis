"""Stand-in for llama.cpp's conversion script in tests: same call, writes a small file instead of a model."""
import os
import sys

model, out = sys.argv[1], sys.argv[sys.argv.index("--outfile") + 1]
if not os.path.isdir(model) or not any(name.endswith((".safetensors", ".npz")) for name in os.listdir(model)):
    raise SystemExit(f"error: no weights in {model}")
with open(out, "wb") as handle:
    handle.write(b"GGUF" + (b" image part" if "--mmproj" in sys.argv else b" f16") + b"\0" * 4000)
    if os.environ.get("AEGIS_FAKE_LLAMA_MB"):  # a size worth showing on the page
        handle.truncate(int(os.environ["AEGIS_FAKE_LLAMA_MB"]) * 1_000_000)
