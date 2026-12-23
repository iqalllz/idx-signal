import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Only this computer can open the development server: the page names signals.
export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5173 },
});
