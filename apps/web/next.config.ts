import { fileURLToPath } from "node:url";

import type { NextConfig } from "next";

const config: NextConfig = {
  output: "standalone",
  outputFileTracingRoot: fileURLToPath(new URL("../..", import.meta.url)),
  poweredByHeader: false,
  // Görüntü küçültme ucu (/_next/image) kullanılmaz; kapalı durur.
  images: { unoptimized: true },
  reactStrictMode: true,
};

export default config;
