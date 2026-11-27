const backend = (process.env.BACKEND_URL || "http://127.0.0.1:8002").replace(
  /\/$/,
  "",
);
export default {
  experimental: { proxyClientMaxBodySize: "52mb" },
  async redirects() {
    return [{ source: "/news", destination: "/", permanent: true }];
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: backend + "/api/:path*" }];
  },
};
