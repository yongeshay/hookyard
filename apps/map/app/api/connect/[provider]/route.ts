import { NextResponse, type NextRequest } from "next/server";
import { getAccess } from "@/lib/access";
import { isConnectProvider } from "@/lib/connect";

export const dynamic = "force-dynamic";

/**
 * PLACEHOLDER. Connect does not start any OAuth flow yet and never accepts passwords or tokens.
 * It stays like this until the owner has created the developer apps (docs/PROGRESS.md, Parking lot).
 * When it goes live it will redirect to the platform's own sign-in page; tokens will arrive from the platform's
 * OAuth callback and be stored with lib/tokens.ts (encrypted with HOOKYARD_TOKEN_KEY).
 */
export async function POST(req: NextRequest, { params }: { params: Promise<{ provider: string }> }) {
  const access = await getAccess();
  if (!access.canWrite) return NextResponse.json({ error: "owner only" }, { status: 403 });
  const origin = req.headers.get("origin");
  if (origin && origin !== req.nextUrl.origin) return NextResponse.json({ error: "cross-site request refused" }, { status: 403 });
  const { provider } = await params;
  if (!isConnectProvider(provider)) return NextResponse.json({ error: "unknown platform" }, { status: 404 });
  return NextResponse.json(
    {
      status: "placeholder",
      provider,
      message:
        "Connect is not switched on yet. The owner first creates the developer app for this platform and sets HOOKYARD_TOKEN_KEY. No sign-in was started and nothing was stored.",
    },
    { status: 501 },
  );
}
