import { ImageResponse } from "next/og";
import { MarkImage } from "@/lib/mark";

/** App icons generated in code (no image files): /icon/192, /icon/512 and /icon/maskable. */
export function generateImageMetadata() {
  return [
    { id: "192", size: { width: 192, height: 192 }, contentType: "image/png" },
    { id: "512", size: { width: 512, height: 512 }, contentType: "image/png" },
    { id: "maskable", size: { width: 512, height: 512 }, contentType: "image/png" },
  ];
}

export default async function Icon({ id }: { id: Promise<string | number> }) {
  const which = String(await id);
  const size = which === "192" ? 192 : 512;
  return new ImageResponse(<MarkImage size={size} maskable={which === "maskable"} />, { width: size, height: size });
}
