import type { MetadataRoute } from "next";

/** Installable web app: opens straight on the phone approve screen. */
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Hookyard Approve",
    short_name: "Approve",
    description: "Approve or hold what the Hookyard studio wants to post or spend.",
    id: "/approve",
    start_url: "/approve",
    scope: "/",
    display: "standalone",
    orientation: "portrait",
    background_color: "#eef1f5",
    theme_color: "#1f4fe0",
    icons: [
      { src: "/icon/192", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icon/512", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icon/maskable", sizes: "512x512", type: "image/png", purpose: "maskable" },
      { src: "/apple-icon", sizes: "180x180", type: "image/png" },
    ],
  };
}
