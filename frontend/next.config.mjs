/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // The backend base URL is exposed deliberately and is NOT a secret.
  // All upstream API keys stay server-side in the FastAPI backend.
  env: { NEXT_PUBLIC_API_BASE: process.env.NEXT_PUBLIC_API_BASE || 'http://127.0.0.1:8000' },
};
export default nextConfig;
