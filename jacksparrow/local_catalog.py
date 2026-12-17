"""The local model catalog: what can be downloaded, what is installed, downloads.

Local mode hears with Whisper (faster-whisper, CTranslate2 models from
Hugging Face) and speaks with Kokoro (kokoro-onnx, ONNX model and voice files
from its GitHub releases). Nothing here is needed unless local mode is used.

The catalog starts from a built-in list, and "Refresh catalog" updates it from
the sources themselves: the installed faster-whisper's own model list plus
Hugging Face for sizes, and the kokoro-onnx GitHub releases for the newest
model files. The refreshed catalog is cached in state/jacksparrow/catalog.json.
Models are downloaded into state/jacksparrow/models/, which git ignores.
"""

import asyncio
import json
import os
import shutil
import time

WHISPER_NOTES = {
    "tiny": "fastest, rough", "base": "fast, fair", "small": "good balance",
    "medium": "accurate, slower", "large-v3": "most accurate, needs a strong machine",
    "large-v3-turbo": "near large accuracy, much faster", "distil-large-v3": "fast and accurate, English",
    "distil-large-v3.5": "fast and accurate, English", "distil-small.en": "small and quick, English",
    "distil-medium.en": "quick, English",
}
BUILTIN_WHISPER = {
    "tiny.en": ("Systran/faster-whisper-tiny.en", 75), "base.en": ("Systran/faster-whisper-base.en", 145),
    "small.en": ("Systran/faster-whisper-small.en", 484), "medium.en": ("Systran/faster-whisper-medium.en", 1530),
    "small": ("Systran/faster-whisper-small", 484), "medium": ("Systran/faster-whisper-medium", 1530),
    "large-v3": ("Systran/faster-whisper-large-v3", 3090),
    "large-v3-turbo": ("mobiuslabsgmbh/faster-whisper-large-v3-turbo", 1620),
    "distil-large-v3": ("Systran/faster-distil-whisper-large-v3", 1510),
}
KOKORO_REPO = "thewh1teagle/kokoro-onnx"
KOKORO_BASE = "https://github.com/{}/releases/download/model-files-v1.1/".format(KOKORO_REPO)
BUILTIN_KOKORO = {
    "kokoro-v1.0.int8": {"file": "kokoro-v1.0.int8.onnx", "mb": 88, "note": "smallest, fast on CPU"},
    "kokoro-v1.0.fp16": {"file": "kokoro-v1.0.fp16.onnx", "mb": 169, "note": "half size, near full quality"},
    "kokoro-v1.0": {"file": "kokoro-v1.0.onnx", "mb": 310, "note": "full quality"},
}
KOKORO_VOICES = {"file": "voices-v1.0.bin", "mb": 27}
# British male voices suit a ship's quartermaster; the rest are listed after download.
VOICE_HINT = ["bm_george", "bm_fable", "bm_lewis", "bm_daniel"]


def packages():
    """Which local engines are installed in this Python."""
    out = {}
    for name, module in (("whisper", "faster_whisper"), ("kokoro", "kokoro_onnx")):
        try:
            mod = __import__(module)
            out[name] = {"installed": True, "version": getattr(mod, "__version__", None)}
        except ImportError:
            out[name] = {"installed": False, "version": None}
    return out


class Catalog:
    def __init__(self, own_state, http=None):
        self.models_dir = os.path.join(own_state, "models")
        self.cache_path = os.path.join(own_state, "catalog.json")
        self.http = http
        self.jobs = {}

    # ---------------------------------------------------------------- listing

    def _builtin(self):
        whisper = {name: {"repo": repo, "mb": mb, "note": WHISPER_NOTES.get(name.replace(".en", ""), "")
                          + (" (English only)" if name.endswith(".en") else "")}
                   for name, (repo, mb) in BUILTIN_WHISPER.items()}
        voices = dict(KOKORO_VOICES, url=KOKORO_BASE + KOKORO_VOICES["file"])
        kokoro = {name: dict(info, url=KOKORO_BASE + info["file"], voices=voices)
                  for name, info in BUILTIN_KOKORO.items()}
        return {"whisper": whisper, "kokoro": kokoro, "fetched_at": None}

    def load(self):
        try:
            with open(self.cache_path, encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return self._builtin()

    def stale(self, days=7):
        fetched = self.load().get("fetched_at")
        return not fetched or time.time() - fetched > days * 86400

    def whisper_dir(self, name):
        return os.path.join(self.models_dir, "whisper", name)

    def kokoro_path(self, name):
        info = self.load()["kokoro"].get(name) or BUILTIN_KOKORO.get(name) or {}
        return os.path.join(self.models_dir, "kokoro", info.get("file", name + ".onnx"))

    def voices_path(self, name):
        info = (self.load()["kokoro"].get(name) or {}).get("voices") or KOKORO_VOICES
        return os.path.join(self.models_dir, "kokoro", info["file"])

    def installed(self):
        catalog = self.load()
        whisper = [n for n in catalog["whisper"]
                   if os.path.exists(os.path.join(self.whisper_dir(n), "model.bin"))]
        kokoro = [n for n in catalog["kokoro"]
                  if os.path.exists(self.kokoro_path(n)) and os.path.exists(self.voices_path(n))]
        return {"whisper": whisper, "kokoro": kokoro}

    def view(self):
        """Everything the Settings page needs to draw the Local tab."""
        return {"catalog": self.load(), "installed": self.installed(), "packages": packages(),
                "jobs": self.jobs, "voice_hint": VOICE_HINT}

    # ---------------------------------------------------------------- refresh

    async def refresh(self):
        """Update the catalog from faster-whisper, Hugging Face and GitHub."""
        catalog = self._builtin()
        notes = []
        try:
            from faster_whisper import utils as fw_utils
            for name, repo in getattr(fw_utils, "_MODELS", {}).items():
                if name in ("large", "turbo") or name in catalog["whisper"]:
                    continue
                base = name.replace(".en", "")
                catalog["whisper"][name] = {"repo": repo, "mb": None,
                                            "note": WHISPER_NOTES.get(base, "")
                                            + (" (English only)" if name.endswith(".en") else "")}
        except ImportError:
            notes.append("faster-whisper is not installed, so its newest model names are not listed")
        for name, info in catalog["whisper"].items():
            size = await self._hf_size(info["repo"])
            if size:
                info["mb"] = size
        try:
            await self._kokoro_release(catalog)
        except Exception as exc:  # noqa: BLE001 - keep the built-in Kokoro entries
            notes.append("Kokoro release check failed: {}".format(exc))
        catalog["fetched_at"] = time.time()
        catalog["notes"] = notes
        os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
        tmp = self.cache_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(catalog, handle)
        os.replace(tmp, self.cache_path)
        return catalog

    async def _hf_size(self, repo):
        url = "https://huggingface.co/api/models/{}?blobs=true".format(repo)
        try:
            async with self.http.get(url, timeout=15) as response:
                if response.status != 200:
                    return None
                data = await response.json()
        except Exception:  # noqa: BLE001 - size is optional
            return None
        total = sum((s.get("size") or 0) for s in data.get("siblings", []))
        return round(total / 1e6) or None

    async def _kokoro_release(self, catalog):
        url = "https://api.github.com/repos/{}/releases?per_page=20".format(KOKORO_REPO)
        async with self.http.get(url, timeout=15,
                                 headers={"Accept": "application/vnd.github+json"}) as response:
            response.raise_for_status()
            releases = await response.json()
        for release in releases:
            assets = {a["name"]: a for a in release.get("assets", [])}
            models = [n for n in assets if n.startswith("kokoro-") and n.endswith(".onnx")]
            voices = [n for n in assets if n.startswith("voices-") and n.endswith(".bin")]
            if not models or not voices:
                continue
            catalog["kokoro"] = {}
            for name in sorted(models):
                key = name[:-5]
                # kokoro-v1.0.int8.onnx pairs with voices-v1.0.bin; v1.1-zh with voices-v1.1-zh.bin
                version = key[len("kokoro-"):].split(".int8")[0].split(".fp16")[0]
                vname = "voices-{}.bin".format(version)
                if vname not in assets:
                    continue
                old = BUILTIN_KOKORO.get(key, {})
                note = old.get("note", "") or ("Chinese" if "zh" in version else "")
                catalog["kokoro"][key] = {
                    "file": name, "url": assets[name]["browser_download_url"],
                    "mb": round(assets[name]["size"] / 1e6), "note": note,
                    "release": release.get("tag_name"),
                    "voices": {"file": vname, "url": assets[vname]["browser_download_url"],
                               "mb": round(assets[vname]["size"] / 1e6)}}
            return

    # ---------------------------------------------------------------- downloads

    def start_download(self, kind, name):
        job_id = "{}:{}".format(kind, name)
        if self.jobs.get(job_id, {}).get("state") == "running":
            return job_id
        self.jobs[job_id] = {"state": "running", "done_mb": 0, "total_mb": None, "error": None}
        asyncio.ensure_future(self._download(job_id, kind, name))
        return job_id

    async def _download(self, job_id, kind, name):
        job = self.jobs[job_id]
        catalog = self.load()
        try:
            if kind == "whisper":
                info = catalog["whisper"][name]
                job["total_mb"] = info.get("mb")
                await self._download_whisper(job, info["repo"], self.whisper_dir(name))
            elif kind == "kokoro":
                info = catalog["kokoro"][name]
                job["total_mb"] = info.get("mb")
                await self._download_file(job, info["url"], self.kokoro_path(name))
                if not os.path.exists(self.voices_path(name)):
                    voices = info.get("voices") or dict(KOKORO_VOICES, url=KOKORO_BASE + KOKORO_VOICES["file"])
                    job["total_mb"] = (job["total_mb"] or 0) + (voices.get("mb") or 0)
                    await self._download_file(job, voices["url"], self.voices_path(name), add=True)
            else:
                raise ValueError("unknown model kind")
            job["state"] = "done"
        except Exception as exc:  # noqa: BLE001 - shown on the Settings page
            job["state"] = "failed"
            job["error"] = str(exc)[:300]

    async def _download_file(self, job, url, path, add=False):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".part"
        base = job["done_mb"] if add else 0
        got = 0
        async with self.http.get(url, timeout=None) as response:
            response.raise_for_status()
            with open(tmp, "wb") as handle:
                async for chunk in response.content.iter_chunked(1 << 20):
                    handle.write(chunk)
                    got += len(chunk)
                    job["done_mb"] = base + round(got / 1e6)
        os.replace(tmp, path)

    async def _download_whisper(self, job, repo, target):
        try:
            from huggingface_hub import snapshot_download
        except ImportError:
            raise RuntimeError("install the local engines first (faster-whisper brings huggingface_hub)")
        tmp = target + ".part"
        os.makedirs(tmp, exist_ok=True)
        task = asyncio.ensure_future(asyncio.to_thread(snapshot_download, repo_id=repo, local_dir=tmp))
        while not task.done():
            job["done_mb"] = round(_dir_size(tmp) / 1e6)
            await asyncio.sleep(1)
        task.result()
        if os.path.exists(target):
            shutil.rmtree(target)
        os.replace(tmp, target)
        job["done_mb"] = round(_dir_size(target) / 1e6)

    def delete(self, kind, name):
        if kind == "whisper":
            shutil.rmtree(self.whisper_dir(name), ignore_errors=True)
        elif kind == "kokoro":
            try:
                os.remove(self.kokoro_path(name))
            except OSError:
                pass
        self.jobs.pop("{}:{}".format(kind, name), None)


def _dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total
