import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { bundle } from "@remotion/bundler";
import {
  openBrowser,
  renderMedia,
  renderStill,
  selectComposition,
} from "@remotion/renderer";

function parseArgs(argv) {
  let specPath = null;
  for (let i = 2; i < argv.length; i += 1) {
    if (argv[i] === "--spec" && argv[i + 1]) {
      specPath = argv[i + 1];
      i += 1;
    }
  }
  if (!specPath) {
    throw new Error("Uso: node render_batch.mjs --spec <arquivo.json>");
  }
  return path.resolve(specPath);
}

async function main() {
  const specPath = parseArgs(process.argv);
  const spec = JSON.parse(fs.readFileSync(specPath, "utf-8"));
  const entryPoint = path.resolve(spec.entryPoint || "remotion/index.ts");
  const publicDir = path.resolve(spec.publicDir || "public");
  const browserExecutable = spec.browserExecutable
    ? path.resolve(spec.browserExecutable)
    : undefined;

  const serveUrl = await bundle({
    entryPoint,
    publicDir,
  });

  const browserInstance = await openBrowser("chrome-headless-shell", {
    browserExecutable,
  });

  const renderedStills = [];
  const renderedVideos = [];

  try {
    for (const item of spec.stills || []) {
      const output = path.resolve(item.output);
      fs.mkdirSync(path.dirname(output), { recursive: true });
      const inputProps = item.props || {};
      const composition = await selectComposition({
        serveUrl,
        id: item.id,
        inputProps,
        browserInstance,
      });
      const safeFrame = Math.max(
        0,
        Math.min(
          Math.max(0, (composition.durationInFrames || 1) - 1),
          Number.isFinite(item.frame) ? Math.trunc(item.frame) : 0,
        ),
      );
      await renderStill({
        composition,
        serveUrl,
        output,
        frame: safeFrame,
        inputProps,
        browserInstance,
        overwrite: true,
      });
      renderedStills.push({ id: item.id, frame: safeFrame, output });
    }

    for (const item of spec.videos || []) {
      const output = path.resolve(item.output);
      fs.mkdirSync(path.dirname(output), { recursive: true });
      const inputProps = item.props || {};
      const composition = await selectComposition({
        serveUrl,
        id: item.id,
        inputProps,
        browserInstance,
      });
      const maxEnd = Math.max(0, (composition.durationInFrames || 1) - 1);
      const frameRange = Array.isArray(item.frameRange)
        ? [
            Math.max(0, Math.trunc(item.frameRange[0])),
            Math.min(maxEnd, Math.max(0, Math.trunc(item.frameRange[1]))),
          ]
        : [0, maxEnd];

      await renderMedia({
        composition,
        serveUrl,
        codec: "h264",
        outputLocation: output,
        inputProps,
        frameRange,
        browserInstance,
        crf: Number.isFinite(item.crf) ? item.crf : 24,
        concurrency: Number.isFinite(item.concurrency) ? item.concurrency : 2,
        overwrite: true,
        muted: Boolean(item.muted),
      });
      renderedVideos.push({ id: item.id, frameRange, output });
    }
  } finally {
    await browserInstance.close({ silent: true });
  }

  console.log(
    JSON.stringify({
      status: "ok",
      stills: renderedStills,
      videos: renderedVideos,
    }),
  );
}

main().catch((err) => {
  console.error(err?.stack || String(err));
  process.exit(1);
});
