import { fileURLToPath } from "node:url";

const __dirname = fileURLToPath(new URL(".", import.meta.url));

/** @type {import("next").NextConfig} */
const nextConfig = {
  outputFileTracingRoot: __dirname,
  async rewrites() {
    return [
      {
        source: "/api/world/:path*",
        destination: "http://127.0.0.1:3018/api/world/:path*",
      },
    ];
  },
};

export default nextConfig;
