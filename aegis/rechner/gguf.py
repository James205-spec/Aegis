"""Finished trainings as GGUF files (roadmap T14).

Until 0.110 Ægis handed Ollama the merged weights (safetensors) or the bare adapter and let Ollama do the rest. Since
version 0.34.1 Ollama accepts neither: "LoRA adapters are no longer supported", and safetensors go to its MLX runtime,
which only exists on Macs. So Ægis now builds the model file itself, with the tools of llama.cpp – the same ones Ollama is
built on:

1. ``convert_hf_to_gguf.py`` turns the merged model into one GGUF file with 16-bit weights (image models get a second
   file for the image part).
2. ``llama-imatrix`` reads sample text and notes which weights matter most (importance matrix). Rounding then spares
   exactly those – a Q4 file loses noticeably less this way.
3. ``llama-quantize`` writes the small file: Q4_K_M, Q5_K_M or Q8_0.

This works with every Ollama version. Shared by the Mac (``finetune/service.py``) and the training PC (``training.py``);
standard library only, no imports from Ægis. Programs and scripts are pinned to one llama.cpp version (the one Ollama
0.40 uses) and every file is checked against its SHA-256 before it runs."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

TAG = "b12973"
RELEASE = "https://github.com/ggml-org/llama.cpp/releases/download/{tag}/llama-{tag}-bin-{name}"
RAW = "https://raw.githubusercontent.com/ggml-org/llama.cpp/{tag}/{path}"
# Vulkan on Windows: runs on every graphics card with nothing but its driver (the CUDA build needs 400 MB more)
PROGRAMS = {
    ("windows", "x86_64"): ("win-vulkan-x64.zip", "773341304d3cec928b746586ecc2d7d08a8a03e12dbaef13bc01b5353b1de87e"),
    ("windows", "arm64"): ("win-cpu-arm64.zip", "2320f956b28cd5cca150f891c1b1ad28c1d24637c45170a4ac4ebe984e7140b5"),
    ("darwin", "arm64"): ("macos-arm64.tar.gz", "532a020383a8f6a6431a5ea84bf8c65e5cfa8e6be6a89d1f6ef40d5a283b366e"),
    ("darwin", "x86_64"): ("macos-x64.tar.gz", "2a80b40f2e5aab0fea20d3bd06e9ab3cae88188d15dcc2d5957609b08b2365b3"),
    ("linux", "x86_64"): ("ubuntu-x64.tar.gz", "ab43171d0d7abe93d89c5eb87f4e0979ed1f576a151e60ffda3562d6fd347b04"),
    ("linux", "arm64"): ("ubuntu-arm64.tar.gz", "465f5a667489d0f5505cafe40157e19b85d41cc1850cf3cac4d8e5189933d265"),
}
SCRIPTS = {
    "convert_hf_to_gguf.py":
        "e816a9d7a0d10433009a2fa594e95e8d942f5ba5a40a57d3747708bd43884133",
    "conversion/__init__.py":
        "b91275e7cd6d031bcbf69c5111bf4c8867896fc875cc512b7cb1491ce5c6ac64",
    "conversion/base.py":
        "083e73fe823660b48780513e33569be77683c7ba33c300ad3f9b45261bf8a162",
    "conversion/gemma.py":
        "e0704e560cdbedea9a89a7d5b49a570e7482971301dc80389ce39ac9ac3c9aac",
    "conversion/llama.py":
        "9bfa155bc5439619813202130757dc07623dd6f21928a59f129ff295e2355a3d",
    "conversion/qwen.py":
        "7b864f7e4aaaf4afc78a80131f77cde3eb2bf8e701cd6250b06f2f40fbe7460b",
    "conversion/qwen3vl.py":
        "4a8ae0c0b8f5fa89fd0fcdefdf82a1475de4a5e625a111e0a0cc815ed414ad60",
    "conversion/qwenvl.py":
        "ec8fb850a2ebf19191893a861f18f9db4cfc23ff059543036b7227e5feda73ea",
    "gguf-py/gguf/__init__.py":
        "3ccfc0104cd7ea88c6028743b7bf3f2c89b5f474425de03a217a6072320d7c2f",
    "gguf-py/gguf/constants.py":
        "88d87ef179f3a8e154a685b9d09e0f37d82f0bc9bd6e3ae8d71cc879c197cdb7",
    "gguf-py/gguf/gguf.py":
        "f0c0eeedad0911784b52ffed8e162a0eb5ae6d535ce35705bc16196e46597a72",
    "gguf-py/gguf/gguf_reader.py":
        "d665e1b9f909688a8cea7a78e1012df6ed253ceb9c068241ce498ba646806e34",
    "gguf-py/gguf/gguf_writer.py":
        "1232b2de102152e3b2ba8e7efe86386304a60a036659d94d0d763a545ee6a0e8",
    "gguf-py/gguf/lazy.py":
        "dbcf8b7376284ab2d920103657cc52c1c62e93fec3856a08a1ae638394e6a7c1",
    "gguf-py/gguf/metadata.py":
        "7cedac3b8457271a3f58e5531a7e6958fdecb9ea072f7895ba5d7f6693c9db29",
    "gguf-py/gguf/quants.py":
        "f896726209ba8c91afd083dd87031c2d39dc4ef6a78e8a6c12763eeb8ed6ff84",
    "gguf-py/gguf/tensor_mapping.py":
        "ba01f36ec29f8b07471794cd9965da9102a08e14f5674fedfcc87d99027ed500",
    "gguf-py/gguf/utility.py":
        "da920e2c62166ec9f30e407e9fb35ec29fda671310ffbf0f8ce856b62f1c70d7",
    "gguf-py/gguf/vocab.py":
        "fce519b621f873213973c8186b010d7c41d6bb22134e411c8d47bf3a3e63f807",
}

ADAPTERS_UNTIL = (0, 34, 0)   # the last Ollama version that took LoRA adapters and converted safetensors itself
# Bits per weight including the parts that stay finer (measured on 7–8B models, llama.cpp documentation)
BITS = {"q4_K_M": 4.9, "q5_K_M": 5.7, "q8_0": 8.5}
LABELS = {"q4_K_M": "Q4_K_M", "q5_K_M": "Q5_K_M", "q8_0": "Q8_0"}
CHOICES = ("auto", *BITS)
CHUNKS = 48                   # × 512 tokens of sample text for the importance matrix; more hardly helps
MIN_SAMPLE = 6_000            # characters; below that the matrix would be noise
MAX_SAMPLE = 160_000

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class GgufError(Exception):
    pass


class Cancelled(GgufError):
    pass


# --- Decisions -----------------------------------------------------------------------------------------------------
def version_tuple(text: str) -> tuple[int, int, int]:
    match = re.match(r"v?(\d+)\.(\d+)(?:\.(\d+))?", str(text or "").strip())
    return (int(match[1]), int(match[2]), int(match[3] or 0)) if match else (0, 0, 0)


def takes_adapters(ollama_version: str) -> bool:
    """Does this Ollama still accept a LoRA adapter on top of a base model? Unknown version: assume it does – if not, it
    says so and Ægis merges."""
    found = version_tuple(ollama_version)
    return found <= ADAPTERS_UNTIL


def file_gb(params_b: float, quant: str) -> float:
    return params_b * BITS.get(quant, 16.0) / 8


def pick(params_b: float, usable_gb: float, wish: str = "auto") -> str:
    """Quantization for one device. ``auto``: the finest one that still leaves plenty of graphics memory for long chats
    and for other models – Q8_0 up to 30 % of the memory, Q5_K_M up to 45 %, otherwise Q4_K_M."""
    if wish in BITS:
        return wish
    if usable_gb <= 0:
        return "q4_K_M"
    if file_gb(params_b, "q8_0") <= usable_gb * 0.30:
        return "q8_0"
    if file_gb(params_b, "q5_K_M") <= usable_gb * 0.45:
        return "q5_K_M"
    return "q4_K_M"


def disk_gb(params_b: float, quant: str = "q4_K_M") -> float:
    """Free space needed while building: 16-bit file and result (the merged weights are deleted after converting)."""
    return params_b * 2.0 + file_gb(params_b, quant)


# --- Tools ---------------------------------------------------------------------------------------------------------
def _platform() -> tuple[str, str]:
    machine = platform.machine().lower()
    return platform.system().lower(), "arm64" if machine in ("arm64", "aarch64") else \
        "x86_64" if machine in ("amd64", "x86_64") else machine


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _fetch(url: str, target: Path, sha: str) -> None:
    """Download and check; three attempts, a file with another content never stays."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    error: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=120) as response, open(part, "wb") as out:  # noqa: S310
                shutil.copyfileobj(response, out)
            if _sha(part) != sha:
                raise GgufError(f"{target.name}: Prüfsumme stimmt nicht – die Datei wird nicht benutzt.")
            os.replace(part, target)
            return
        except (OSError, GgufError) as exc:
            error = exc
            part.unlink(missing_ok=True)
            time.sleep(1.5 * attempt)
    raise GgufError(f"Werkzeug {target.name} ließ sich nicht laden: {error}")


def _unpack(archive: Path, folder: Path) -> None:
    """All files flat into ``folder`` – only plain names, links between libraries included."""
    folder.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for member in zf.namelist():
                name = Path(member).name
                if name and not member.endswith("/"):
                    (folder / name).write_bytes(zf.read(member))
        return
    links = []
    with tarfile.open(archive) as tf:
        for member in tf:
            name = Path(member.name).name
            if member.isfile():
                source = tf.extractfile(member)
                assert source is not None
                with open(folder / name, "wb") as out:
                    shutil.copyfileobj(source, out)
                os.chmod(folder / name, 0o755)
            elif member.issym() or member.islnk():
                links.append((name, Path(member.linkname).name))
    for name, goal in links:
        (folder / name).unlink(missing_ok=True)
        os.symlink(goal, folder / name)


def tools_ready(root: Path) -> bool:
    return (Path(root) / TAG / "fertig").exists()


def ensure_tools(root: Path) -> Path:
    """The pinned llama.cpp programs and conversion scripts (~40 MB, once). ``AEGIS_LLAMA_CPP`` names a folder that
    already has them (``bin/``, ``convert_hf_to_gguf.py`` …) – for tests and for machines without internet."""
    given = os.environ.get("AEGIS_LLAMA_CPP", "").strip()
    if given:
        return Path(given)
    folder = Path(root) / TAG
    if tools_ready(root):
        return folder
    entry = PROGRAMS.get(_platform())
    if not entry:
        raise GgufError(f"Für {platform.system()} {platform.machine()} gibt es keine fertigen llama.cpp-Programme.")
    for path, sha in SCRIPTS.items():
        target = folder / path
        if not target.exists() or _sha(target) != sha:
            _fetch(RAW.format(tag=TAG, path=path), target, sha)
    name, sha = entry
    archive = folder / name
    _fetch(RELEASE.format(tag=TAG, name=name), archive, sha)
    _unpack(archive, folder / "bin")
    archive.unlink(missing_ok=True)
    for old in Path(root).iterdir():  # programs of an earlier pinned version
        if old.is_dir() and re.fullmatch(r"b\d+", old.name) and old.name != TAG:
            shutil.rmtree(old, ignore_errors=True)
    (folder / "fertig").write_text(TAG, encoding="utf-8")
    return folder


def needs_torch(tools: Path) -> bool:
    return "import torch" in (Path(tools) / "convert_hf_to_gguf.py").read_text(encoding="utf-8")


def _program(tools: Path, name: str) -> str:
    return str(tools / "bin" / (name + (".exe" if os.name == "nt" else "")))


# --- Running -------------------------------------------------------------------------------------------------------
class Runner:
    """Starts the programs one after the other; ``cancel()`` from another thread ends the current one."""

    def __init__(self, env: dict | None = None):
        self.env = env
        self.proc: subprocess.Popen | None = None
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()

    def __call__(self, cmd: list[str], timeout: float, line: Callable[[str], None] | None = None) -> str:
        if self.cancelled:
            raise Cancelled("abgebrochen")
        self.proc = proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,  # noqa: S603
                                            stdin=subprocess.DEVNULL, env=self.env, creationflags=_NO_WINDOW)
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        tail: list[str] = []
        try:
            assert proc.stdout
            for raw in proc.stdout:
                text = raw.decode("utf-8", errors="replace").strip()
                if text:
                    tail[:] = (tail + [text[:300]])[-30:]
                    if line:
                        line(text)
            proc.wait()
        finally:
            timer.cancel()
            self.proc = None
        if self.cancelled:
            raise Cancelled("abgebrochen")
        if proc.returncode != 0:
            wrong = [t for t in tail if re.search(r"error|failed|not supported|exception", t, re.I)] or tail
            raise GgufError(f"{Path(cmd[0]).stem}: {wrong[-1] if wrong else f'Code {proc.returncode}'}"[:400])
        return "\n".join(tail)


_CONVERT = ("import runpy, sys; root = sys.argv[1]; sys.path.insert(0, root); sys.argv = sys.argv[2:]; "
            "runpy.run_path(root + '/convert_hf_to_gguf.py', run_name='__main__')")


def build(model_dir: Path, out_dir: Path, *, tools: Path, python: str, quant: str = "q4_K_M", sample: str = "",
          vision: bool = False, memory_gb: float = 0.0, runner: Runner | None = None, consume: bool = False,
          step: Callable[[str, float | None], None] | None = None) -> dict:
    """Merged model (safetensors) → ``out_dir/model.gguf`` (and ``mmproj.gguf`` for image models).

    ``sample``: text for the importance matrix, on disk only while it is read. ``memory_gb``: main memory of this
    computer – the matrix needs the 16-bit model in memory; too large, too little text or an error in this step means:
    build without it (never fail because of it). ``consume``: delete the merged weights once they are converted."""
    if quant not in BITS:
        raise GgufError(f"Unbekannte Komprimierung: {quant}")
    run = runner or Runner()
    say = step or (lambda name, share: None)
    model_dir, out_dir = Path(model_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    full, final, projector = out_dir / "voll.gguf", out_dir / "model.gguf", out_dir / "mmproj.gguf"
    text_file, matrix = out_dir / "probe.txt", out_dir / "matrix.gguf"
    note, chunks = "", 0

    def convert(target: Path, *extra: str) -> None:
        run([python, "-I", "-c", _CONVERT, str(tools), "convert_hf_to_gguf.py", str(model_dir), "--outfile",
             str(target), *extra], timeout=7200)
        if not target.exists():
            raise GgufError("Die Umwandlung hat keine Datei erzeugt.")

    try:
        say("umwandeln", None)
        convert(full, "--outtype", "auto")
        if vision:  # the image part stays at 16 bit: small, and rounding it costs accuracy on screenshots
            convert(projector, "--mmproj", "--outtype", "f16")
        if consume:
            shutil.rmtree(model_dir, ignore_errors=True)
        size_gb = full.stat().st_size / 1024 ** 3
        if quant == "q8_0":
            note = "bei Q8_0 nicht nötig"
        elif len(sample) < MIN_SAMPLE:
            note = "zu wenig Beispieltext"
        elif memory_gb and size_gb > memory_gb * 0.7:
            note = "Modell zu groß für den Arbeitsspeicher"
        else:
            say("wichtigkeit", 0.0)
            text_file.touch(mode=0o600)
            text_file.write_text(sample[:MAX_SAMPLE], encoding="utf-8")

            def progress(line: str) -> None:
                nonlocal chunks
                for number in re.findall(r"\[(\d+)\]", line):
                    chunks = max(chunks, int(number))
                say("wichtigkeit", min(1.0, chunks / CHUNKS))

            for device in ((), ("-ngl", "0")):  # graphics card first, then the processor alone
                try:
                    run([_program(tools, "llama-imatrix"), "-m", str(full), "-f", str(text_file), "-o", str(matrix),
                         "--chunks", str(CHUNKS), "-c", "512", *device], timeout=5400, line=progress)
                    break
                except Cancelled:
                    raise
                except GgufError as exc:
                    matrix.unlink(missing_ok=True)
                    note = str(exc)[:200]
            text_file.unlink(missing_ok=True)
            if matrix.exists():
                note = ""
        say("komprimieren", None)
        weights = ["--imatrix", str(matrix)] if matrix.exists() else []
        run([_program(tools, "llama-quantize"), *weights, str(full), str(final), LABELS[quant]], timeout=7200)
        if not final.exists():
            raise GgufError("Beim Komprimieren ist keine Datei entstanden.")
        files = {"model.gguf": final, **({"mmproj.gguf": projector} if vision else {})}
        return {"files": files, "quant": quant, "imatrix": matrix.exists(), "imatrix_note": note,
                "bytes": sum(p.stat().st_size for p in files.values()), "full_bytes": int(size_gb * 1024 ** 3),
                "seconds": round(time.time() - started, 1)}
    finally:
        for path in (full, text_file, matrix):
            path.unlink(missing_ok=True)


def public(info: dict) -> dict:
    """What goes into the result of a training (no paths)."""
    return json.loads(json.dumps({k: info[k] for k in ("quant", "imatrix", "imatrix_note", "bytes", "full_bytes",
                                                       "seconds")}))


def chat_setup(show: dict) -> dict[str, Any]:
    """How the base model talks, from Ollama's ``/api/show``: template, stop words and – for newer families such as
    Qwen3-VL – the names of the built-in renderer and parser. Without them Ollama guesses, and tool calls or images get
    lost."""
    out: dict[str, Any] = {}
    for key in ("template", "renderer", "parser"):
        if show.get(key):
            out[key] = str(show[key])
    return out
