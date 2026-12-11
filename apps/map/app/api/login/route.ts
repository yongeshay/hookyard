import { NextResponse, type NextRequest } from "next/server";
import { SESSION_COOKIE, SESSION_TTL_MS, getPasscode, passcodeMatches, safeNext, signSession } from "@/lib/auth";
import { clientKey, loginLimiter } from "@/lib/rate-limit";

export const dynamic = "force-dynamic";

function back(req: NextRequest, error: string, next: string) {
  const url = new URL("/login", req.url);
  url.searchParams.set("error", error);
  if (next !== "/") url.searchParams.set("next", next);
  return NextResponse.redirect(url, 303);
}

export async function POST(req: NextRequest) {
  const passcode = getPasscode();
  if (!passcode) return NextResponse.redirect(new URL("/", req.url), 303);

  // Same-origin form posts only.
  const origin = req.headers.get("origin");
  if (origin && origin !== req.nextUrl.origin) return NextResponse.json({ error: "bad origin" }, { status: 403 });

  const form = await req.formData().catch(() => null);
  const submitted = form?.get("passcode");
  const next = safeNext(typeof form?.get("next") === "string" ? (form?.get("next") as string) : "/");
  const ip = await clientKey(req.headers);

  if (loginLimiter.blocked(ip) > 0) return back(req, "rate", next);
  if (typeof submitted !== "string" || submitted.length > 512 || !(await passcodeMatches(passcode, submitted))) {
    loginLimiter.fail(ip);
    await new Promise((r) => setTimeout(r, 400));
    return back(req, "bad", next);
  }
  loginLimiter.succeed(ip);

  const res = NextResponse.redirect(new URL(next, req.url), 303);
  res.cookies.set(SESSION_COOKIE, await signSession(passcode), {
    httpOnly: true,
    sameSite: "lax",
    secure: req.nextUrl.protocol === "https:",
    path: "/",
    maxAge: Math.floor(SESSION_TTL_MS / 1000),
  });
  return res;
}
