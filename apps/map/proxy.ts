import { NextResponse, type NextRequest } from "next/server";
import { SESSION_COOKIE, getPasscode, verifySession } from "@/lib/auth";

/**
 * Owner gate. When HOOKYARD_OWNER_PASSCODE is set, every page and API route needs a valid session cookie,
 * except the login page and login endpoint. When it is not set this does nothing (the app is then either
 * demo-only or, with a database, read-only and demo-profiles-only: see lib/access.ts).
 */
export async function proxy(req: NextRequest) {
  const passcode = getPasscode();
  if (!passcode) return NextResponse.next();

  const { pathname } = req.nextUrl;
  if (pathname === "/login" || pathname === "/api/login") return NextResponse.next();
  if (await verifySession(passcode, req.cookies.get(SESSION_COOKIE)?.value)) return NextResponse.next();

  if (pathname.startsWith("/api/") || (req.method !== "GET" && req.method !== "HEAD")) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }
  const url = req.nextUrl.clone();
  url.pathname = "/login";
  url.search = "";
  if (pathname !== "/") url.searchParams.set("next", pathname);
  return NextResponse.redirect(url);
}

export const config = {
  // The web-app manifest and the generated icons carry no data and must load before sign-in (home-screen install).
  matcher: ["/((?!_next/static|_next/image|favicon.ico|manifest.webmanifest|icon/|apple-icon).*)"],
};
