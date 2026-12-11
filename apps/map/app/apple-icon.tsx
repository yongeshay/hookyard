import { ImageResponse } from "next/og";
import { MarkImage } from "@/lib/mark";

export const size = { width: 180, height: 180 };
export const contentType = "image/png";

/** Home-screen icon for iPhone (iOS adds its own rounded corners, so the background is filled). */
export default function AppleIcon() {
  return new ImageResponse(<MarkImage size={180} maskable />, size);
}
