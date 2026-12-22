# qatf-motion

The Remotion render service behind qatf's "Finished" clips and its promos. The Python backend
sends it a render request (a source clip, its captions and a template choice) and
it returns a rendered video, streaming progress as it goes. It is one Node
process, `server.mjs`, with the template under `src/`.

It has **no authentication**. By default it binds `127.0.0.1`; the Docker image
binds `0.0.0.0` and compose publishes no port, so only the `qatf` service can
reach it at `http://motion:3001`. Do not publish that port. It refuses any
request carrying an `Origin` header, and any `POST /render` that is not
`application/json`.

## Licence

Remotion is source-available, not open source. It is free for individuals and
companies of up to 3 people; a company of 4 or more needs a Remotion company
licence. Read <https://www.remotion.dev/license> before using this commercially.

`REMOTION_LICENSE_KEY` carries a company key. Unset or empty means no key. A
company key makes every render report usage to Remotion over the network. That
is the one exception to "the render needs no internet": with a key, the
container needs outbound access. Never commit a key; pass it through the
environment (`docker compose` forwards `REMOTION_LICENSE_KEY` from your shell or
`.env`).

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `MOTION_ROOT` | none, required | The directory renders may read and write. The service refuses to start without it. |
| `PORT` | `3001` | Listen port. |
| `MOTION_HOST` | `127.0.0.1` | Bind address. The image sets `0.0.0.0`. |
| `MOTION_GPU` | unset | `1` draws and encodes on an NVIDIA card, and draws a clip again in software if the card fails. Under Docker Desktop use [`docker-compose.gpu.yaml`](../docker-compose.gpu.yaml), which sets up the drivers too. |
| `MOTION_GL` | `swangle`, or `angle-egl` with `MOTION_GPU` | Chrome GL backend, by hand. The log names what Chrome really draws with. |
| `REMOTION_LICENSE_KEY` | unset | See above. |

## Docker

```bash
docker compose build motion
docker compose up -d qatf motion
docker compose exec qatf python -c "import urllib.request;print(urllib.request.urlopen('http://motion:3001/healthz').read())"
```

The image downloads Chrome headless shell and bundles the template at build
time, and the fonts are bundled files, so a render fetches nothing, with one exception: a company licence key makes
each render report usage to Remotion over the network (see Licence).

## Without Docker

```bash
cd qatf-motion
npm ci && npm run build
MOTION_ROOT=/path/to/qatf-data npm start
```

## Working on a template

Two compositions: `Finished` (a clip) and `Promo` (a trailer for an episode, copied from
the hand-made one in `reference/promo/`). Each opens on its own sample in `sample/`:

```bash
npx remotion studio src/index.ts
npx remotion still src/index.ts Promo out/promo.jpg --frame=300 --gl=angle
```

The samples hold words and texts only. Their video and pictures are the owner's, so they
are not in the repository: `public/sample/` is git-ignored, and you fill it by hand.
[`scripts/sample-media.md`](scripts/sample-media.md) says with what. To draw another
manifest, pass `--props` a file holding `{"manifest": { ... }}`.

## Tests

`npm test` runs the vitest suite. Some tests plant symlinks and skip where the
OS forbids that (Windows without developer mode); run them on Linux too:
`docker build --target test -t qatf-motion-test qatf-motion && docker run --rm qatf-motion-test`.
