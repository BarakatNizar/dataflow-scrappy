import type { NextConfig } from "next";

const apiBase = process.env.DATAFLOW_API_INTERNAL_URL || "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: apiBase + "/api/:path*" }];
  },
};

export default nextConfig;
