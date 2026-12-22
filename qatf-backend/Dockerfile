FROM python:3.12-slim AS codex
ARG TARGETARCH
RUN python - <<'PY'
import base64, hashlib, shutil, tarfile, tempfile, urllib.request
import os
arch, digest = {
    "amd64": ("x64", "4+3scHuHLyLkwveuIEifTvBeNJq+P66Y1S/e/b6DhJ07egobs0yjfLqDt4eLgrKHqGjjZOZGPC7D6ExlGWBMqA=="),
    "arm64": ("arm64", "lC8ru79BqsM45MgS5GD7oRYKucRp7KrKrSPkk9WMecOZPJ2M9HQc/RAHn7kujvevS5UDQG1d+eBAExAvL9jTzg=="),
}[os.environ["TARGETARCH"]]
url = f"https://registry.npmjs.org/@openai/codex/-/codex-0.179.0-linux-{arch}.tgz"
with tempfile.TemporaryFile() as package, urllib.request.urlopen(url, timeout=120) as response:
    shutil.copyfileobj(response, package)
    package.seek(0)
    if hashlib.file_digest(package, "sha512").digest() != base64.b64decode(digest):
        raise ValueError("Codex package checksum mismatch")
    package.seek(0)
    with tarfile.open(fileobj=package) as archive, open("/codex", "wb") as out:
        binary = next(m for m in archive if m.isfile() and m.name.endswith("/bin/codex"))
        shutil.copyfileobj(archive.extractfile(binary), out)
PY

# ffmpeg is a hard runtime dependency of stages 1 and 5, so it goes in the image
# rather than being assumed on PATH.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core fonts-noto-extra \
 && rm -rf /var/lib/apt/lists/*
# fonts-noto-extra carries Noto Naskh Arabic. Without an Arabic-capable face
# installed IN THIS IMAGE, libass falls back silently and renders tofu — the
# rendering host is the server, not the caller's machine.

# Tajawal is the pill caption style's face (constants.PILL_FONT) and is not in
# Debian's font packages, so the Bold file ships in the repo (SIL OFL 1.1, the
# licence beside it). Bold only: the caption Style line draws Bold and the
# measurer asks fontconfig for `Tajawal:bold`. Without it the pill style falls
# back to `pop` with a warning, and /healthz reports caption_pill_ready: false.
COPY fonts/ /usr/local/share/fonts/qatf/
RUN fc-cache -f /usr/local/share/fonts/qatf

WORKDIR /app
COPY pyproject.toml README.md ./
COPY qatf ./qatf
# The shipped vocabulary the enhancement pass matches against. Without it
# `enhance.load_vocab()` returns an empty list in the container and the pass
# silently finds almost nothing — correct behaviour, and indistinguishable from
# a broken feature.
COPY prompts ./prompts

# [all] = api + every provider SDK. Use [api,anthropic] to keep the image small
# when only one provider is ever used.
RUN pip install --no-cache-dir -e ".[all]"

# CTranslate2's CUDA runtime. Without these the image is a liar in the most
# expensive way: `ctranslate2.get_cuda_device_count()` sees the GPU, so
# `resolve_device()` picks cuda and /healthz reports `transcribe_device: cuda`,
# and then the FIRST ENCODE dies with `Library libcublas.so.12 is not found`.
# faster-whisper constructs the model lazily, so nothing fails until minutes
# into a job — the exact two-layer trap `pipeline.asr.transcribe` documents
# (its try/except wraps construction AND the first encode for this reason).
#
# Installed as separate wheels rather than switching to an nvidia/cuda base
# image: they are the only pieces CTranslate2 links against, and the slim base
# keeps the image a fraction of the size. The compose file reserves the GPU;
# this is what makes that reservation usable.
RUN pip install --no-cache-dir nvidia-cublas-cu12 nvidia-cudnn-cu12

# The wheels drop their .so files inside site-packages, which is not on the
# loader path. Setting this in the image rather than the compose file means a
# plain `docker run` gets a working GPU too.
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib:/usr/local/lib/python3.12/site-packages/nvidia/cuda_nvrtc/lib

ENV QATF_DATA_DIR=/data \
    QATF_MEDIA_ROOT=/media \
    QATF_HOST=0.0.0.0 \
    QATF_PORT=8000

# Not root. Stage 1 and stage 5 hand caller-supplied media to ffmpeg, which is a
# large C parsing surface with a long CVE history — and the API has no auth of
# its own, so anything in front of it is the only gate. A demuxer bug should not
# also be a root shell.
RUN useradd --create-home --uid 10001 qatf \
 && mkdir -p /data /media /home/qatf/.cache/huggingface \
 && chown -R qatf:qatf /data /media /app /home/qatf
COPY --from=codex --chmod=755 /codex /usr/local/bin/codex
RUN install -d -m 700 -o qatf -g qatf /home/qatf/.codex
USER qatf

VOLUME ["/data", "/media"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/healthz', timeout=4).status==200 else 1)"

CMD ["python", "-m", "qatf.api"]
