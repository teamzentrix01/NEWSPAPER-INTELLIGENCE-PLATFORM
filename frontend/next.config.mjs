
const backend = (process.env.BACKEND_URL || "http://127.0.0.1:8000").replace(
  /\/$/,
  "",
);

/** @type {import('next').NextConfig} */
const nextConfig = {
  turbopack: {
    root: process.cwd(),
  },

  experimental: {
    proxyClientMaxBodySize: "52mb",
  },

  async redirects() {
    return [
      {
        source: "/news",
        destination: "/",
        permanent: true,
      },
    ];
  },

  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: backend + "/api/:path*",
      },
    ];
  },
};

export default nextConfig;
